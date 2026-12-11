"""Plot files: Markdown in, a scenario with facts and events out, problems by line."""

from __future__ import annotations

from pathlib import Path

import pytest

from sealedlore.engine.plot_md import parse_plot_markdown
from sealedlore.engine.session import StorySession
from sealedlore.engine.tokens import TokenEstimator, fallback_counter
from sealedlore.models.config import Config
from sealedlore.models.plot import Assignment, Condition
from sealedlore.providers.mock import MockChatProvider
from sealedlore.storage.repository import save_story_bundle
from sealedlore.storage.scenario import (
    bundle_from_scenario,
    fresh_playthrough,
    read_scenario,
    write_scenario,
)

SAMPLE = Path(__file__).resolve().parents[1] / "SampleStories" / "Doomsville.md"

MINIMAL = """\
---
title: Test
start: day 2, 08:30
---
# World
A cold place.

# Characters
## Ann
- role: player
- choose: start
## Bo
- role: player
- choose: start
## Cy
- present: yes

# Facts
- town: standing (standing, fallen) — the state of the town
- visited: no — yes once Ann has been there

# Timeline
## Attack
- when: day 3–5
- sets: town = fallen
### Here
- requires: visited = yes
- tell: The dead come.
### Away
- requires: not visited
- offscreen: yes

# Events
## Greeting
- requires: town = standing, attack not happened
- trigger: Ann arrives.
The mayor greets her.
"""


def problems(text: str) -> list[str]:
    return [problem.describe() for problem in parse_plot_markdown(text).problems]


def test_the_sample_parses_without_errors():
    parsed = parse_plot_markdown(SAMPLE.read_text(encoding="utf-8"))

    assert parsed.ok, [problem.describe() for problem in parsed.problems]
    scenario = parsed.scenario
    assert scenario.title == "Doomsville"
    assert scenario.world_bible and "four years after" in scenario.world_bible
    assert scenario.starting_scene.location.startswith("A seemingly abandoned farmhouse")
    names = {character.name: character for character in scenario.cast}
    assert set(names) == {"John", "Jane", "Ben", "Evan Stevens", "Marcus Webb", "Elena Ruiz"}
    assert scenario.choose_one_of == [names["John"].id, names["Jane"].id]
    assert not names["Marcus Webb"].is_player_available
    assert names["Ben"].is_player_available
    assert [entry.title for entry in scenario.lore] == [
        "The farmhouse",
        "Hellsville",
        "The Hidden Caves",
    ]

    plot = scenario.plot
    assert plot is not None
    assert plot.start_minutes == 15 * 60 + 30
    assert plot.fact("hellsville").values == ["standing", "under attack", "saved", "fallen"]
    fall = plot.event("the_fall_of_hellsville")
    assert fall.kind == "timed" and fall.window == (30, 50) and fall.lead_in
    assert [variant.offscreen for variant in fall.variants] == [False, False, True]
    assert fall.variants[2].sets == [
        Assignment(fact="hellsville", value="fallen"),
        Assignment(fact="elena", value="fleeing east"),
    ]
    assert plot.event("the_caves").kind == "optional"


def test_the_sample_has_nothing_to_note():
    assert problems(SAMPLE.read_text(encoding="utf-8")) == []


def test_shared_name_parts_are_pointed_out():
    text = MINIMAL.replace("## Cy\n", "## Ann Smith\n## Cy\n")
    assert any("Ann and Ann Smith both answer to “Ann”" in line for line in problems(text))


def test_events_fields_variants_and_conditions():
    parsed = parse_plot_markdown(MINIMAL)
    assert parsed.ok, problems(MINIMAL)
    plot = parsed.scenario.plot
    assert plot.start_minutes == 1440 + 8 * 60 + 30

    attack = plot.event("attack")
    # An event-level `sets` applies to every variant.
    assert all(v.sets == [Assignment(fact="town", value="fallen")] for v in attack.variants)
    assert attack.variants[1].requires == [Condition(fact="visited", value="no")]
    assert attack.variants[1].offscreen

    greeting = plot.event("greeting")
    assert greeting.requires == [
        Condition(fact="town", value="standing"),
        Condition(event_id="attack", happened=False),
    ]
    # Prose after the fields is what the storyteller is told.
    assert greeting.tell == "The mayor greets her."
    assert greeting.pacing == "quiet"


def test_present_and_choose():
    scenario = parse_plot_markdown(MINIMAL).scenario
    ids = {character.name: character.id for character in scenario.cast}
    assert scenario.starting_scene.present_character_ids == [ids["Cy"]]
    assert scenario.choose_one_of == [ids["Ann"], ids["Bo"]]


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (("- requires: visited = yes", "- requires: seen = yes"), "line 27: No fact called `seen`"),
        (("- requires: visited = yes", "- requires: town = razed"), "line 27: `town` can't be"),
        (("- when: day 3–5", "- when: soon"), "line 24: Can't read the days"),
        (("- when: day 3–5\n", ""), "is on the timeline but has no `when`"),
        (("attack not happened", "siege not happened"), "No event called “siege”"),
        (("- offscreen: yes", "- offscreen: maybe"), "should be yes or no"),
    ],
)
def test_problems_are_errors_with_line_numbers(change: tuple[str, str], expected: str):
    text = MINIMAL.replace(*change)
    parsed = parse_plot_markdown(text)
    assert not parsed.ok
    assert any(expected in line for line in problems(text)), problems(text)


def test_events_that_require_each_other_are_an_error():
    # Each waits for the other forever; nothing at play time says why.
    text = MINIMAL.replace(
        "- trigger: Ann arrives.", "- trigger: Ann arrives.\n- requires: attack happened"
    ).replace("- sets: town = fallen", "- sets: town = fallen\n- requires: greeting happened")
    parsed = parse_plot_markdown(text)
    assert not parsed.ok
    assert any("none of them can ever happen" in line for line in problems(text)), problems(text)
    alone = MINIMAL.replace(
        "- sets: town = fallen", "- sets: town = fallen\n- requires: attack happened"
    )
    assert any("requires itself" in line for line in problems(alone)), problems(alone)
    assert parse_plot_markdown(MINIMAL).ok


def test_a_bullet_list_in_a_description_stays_prose():
    text = MINIMAL.replace("- present: yes\n", "- present: yes\n\n- Strength: great\n")
    cy = next(c for c in parse_plot_markdown(text).scenario.cast if c.name == "Cy")
    assert cy.full_description == "- Strength: great"


def test_a_field_in_the_wrong_place_is_pointed_out():
    text = MINIMAL.replace("## Cy\n", "## Cy\n- when: day 3\n")
    assert any("`when` isn't used under “Cy”" in line for line in problems(text))


def test_comments_are_dropped_and_lines_still_count():
    text = MINIMAL.replace("# World\n", "# World\n<!-- a note\nover two lines -->\n")
    parsed = parse_plot_markdown(text.replace("- requires: visited = yes", "- requires: x = y"))
    assert parsed.scenario.world_bible == "A cold place."
    assert any("line 29" in problem.describe() for problem in parsed.problems)


def test_indented_lines_continue_a_field():
    text = MINIMAL.replace("- tell: The dead come.", "- tell: The dead come.\n  All of them.")
    attack = parse_plot_markdown(text).scenario.plot.event("attack")
    assert attack.variants[0].tell == "The dead come. All of them."


def test_a_file_with_no_facts_or_events_has_no_plot():
    parsed = parse_plot_markdown("# World\nSomewhere.\n", fallback_title="Plain")
    assert parsed.ok
    assert parsed.scenario.title == "Plain"
    assert parsed.scenario.plot is None


def test_the_plot_survives_a_scenario_file(tmp_path: Path):
    scenario = parse_plot_markdown(SAMPLE.read_text(encoding="utf-8")).scenario
    path = tmp_path / "doomsville.sealedlore-scenario.json"
    write_scenario(path, scenario)
    assert read_scenario(path) == scenario

    bundle = bundle_from_scenario(read_scenario(path))
    assert bundle.story.plot == scenario.plot
    assert bundle.story.setup.choose_one_of == scenario.choose_one_of


def make_session(tmp_path: Path) -> StorySession:
    bundle = bundle_from_scenario(parse_plot_markdown(MINIMAL).scenario)
    save_story_bundle(bundle, root=tmp_path)
    return StorySession(
        bundle,
        Config(scene_reads="manual"),
        MockChatProvider(["It begins."]),
        root=tmp_path,
        estimator=TokenEstimator(counter=fallback_counter),
        learn_corrections=False,
    )


def test_whoever_is_not_picked_never_enters_the_story(tmp_path: Path):
    session = make_session(tmp_path)
    ann = session.character_by_name("Ann")
    list(session.begin(ann.id))

    assert [character.name for character in session.cast] == ["Ann", "Cy"]
    assert [character.name for character in session.story.setup.set_aside] == ["Bo"]
    # A restart offers the choice again.
    again = fresh_playthrough(session.bundle, "Again")
    assert {character.name for character in again.cast} == {"Ann", "Bo", "Cy"}
    assert len(again.story.setup.choose_one_of) == 2
    assert again.story.setup.set_aside == []


def test_directing_keeps_everyone(tmp_path: Path):
    session = make_session(tmp_path)
    list(session.begin(None))
    assert [character.name for character in session.cast] == ["Ann", "Bo", "Cy"]


def test_lore_is_revealable_but_never_a_place():
    text = MINIMAL + (
        "\n# Places\n## The Mill\nAn old mill.\n\n"
        "# Lore\n## The Old Feud\n- hidden: yes\nWho burned the mill.\n"
    )
    text = text.replace("- tell:", "- reveals: The Old Feud\n- tell:", 1)
    parsed = parse_plot_markdown(text)
    assert parsed.ok, problems(text)
    assert [entry.title for entry in parsed.scenario.lore] == ["The Mill", "The Old Feud"]
    assert [place.name for place in parsed.scenario.plot.places] == ["The Mill"]
    feud = parsed.scenario.lore[1]
    assert any(
        feud.id in holder.reveals
        for event in parsed.scenario.plot.events
        for holder in (event, *event.variants)
    )
    # Lore is not somewhere to be.
    bad = MINIMAL.replace("- requires:", "- requires: at = The Old Feud,", 1) + (
        "\n# Lore\n## The Old Feud\nWho burned the mill.\n"
    )
    assert any("No place called “The Old Feud”" in line for line in problems(bad))


@pytest.mark.parametrize(
    "spelling",
    [
        "attack not happened",
        "attack has not happened",
        "attack hasn't happened",
        "attack hasn’t happened",
    ],
)
def test_every_spelling_of_not_happened_is_a_negation(spelling: str):
    # "hasn't happened" was read as "has happened": the check looked for "not".
    text = MINIMAL.replace("attack not happened", spelling)
    greeting = next(e for e in parse_plot_markdown(text).scenario.plot.events if e.id == "greeting")
    assert [(c.event_id, c.happened) for c in greeting.requires if c.event_id] == [
        ("attack", False)
    ]


def test_a_name_part_that_is_a_place_s_name_is_noted():
    """The review: "Mags, the Queen of the Undercroft" answered to
    "Undercroft", so every passage naming the place named her, and her
    hidden card came in early."""
    text = """---
title: Piers
---

# World

A city.

# Opening

It begins.

# Characters

## Mags Carroway
- role: player
- aliases: Mags, the Queen of the Undercroft

A smuggler.

# Places

## The Undercroft

The dark under the piers.
"""
    problems = [p.message for p in parse_plot_markdown(text).problems]
    assert any("answers to “Undercroft”" in m and "The Undercroft" in m for m in problems)


def test_prose_wrapped_in_the_file_reads_as_markdown_does():
    """The samples are wrapped at 80 columns, and the Cast page showed every
    card with its file's line breaks (Oct 18 2026)."""
    from sealedlore.engine.plot_md import _prose

    lines = [
        "A ranger of the Silverwood, an elf who looks thirty and is a hundred and",
        "ninety. She watches the forest's borders.",
        "",
        "She carries:",
        "- a heartwood longbow that",
        "  was her mother's",
        "- a green cloak",
        "# Not a heading here, but kept on its line",
        "First line of a poem,  ",
        "and the second, kept apart.",
    ]
    text = _prose(list(enumerate(lines)))
    assert text.split("\n") == [
        "A ranger of the Silverwood, an elf who looks thirty and is a hundred and ninety. "
        "She watches the forest's borders.",
        "",
        "She carries:",
        "- a heartwood longbow that was her mother's",
        "- a green cloak",
        "# Not a heading here, but kept on its line",
        "First line of a poem,",
        "and the second, kept apart.",
    ]
    parsed = parse_plot_markdown(
        (Path(__file__).resolve().parents[1] / "SampleStories" / "The Silverwood.md").read_text(
            encoding="utf-8"
        )
    )
    elowen = next(c for c in parsed.scenario.cast if c.name == "Elowen Thistledown")
    assert "\n" not in elowen.full_description


def test_a_file_that_names_no_start_begins_at_its_scene_s_time_of_day():
    text = """---
title: A knock
---
# World
A house.
# Opening
- time: just after dusk
- location: The hall
It begins in the hall.
# Characters
## Ann
- role: player
A person.
# Facts
- door: closed (closed, open)
# Events
## Knock
- trigger: Someone knocks.
A knock at the door.
"""
    parsed = parse_plot_markdown(text)
    assert not [p for p in parsed.problems if p.error]
    assert parsed.scenario.plot.start_minutes == 18 * 60 + 30
    # A start the file names stands, whatever the scene says.
    named = parse_plot_markdown(
        text.replace("title: A knock", "title: A knock\nstart: day 2, 07:00")
    )
    assert named.scenario.plot.start_minutes == 1440 + 7 * 60
    # A time that names no hour leaves the clock at 00:00, for the first read to set.
    vague = parse_plot_markdown(text.replace("just after dusk", "the third week of the siege"))
    assert vague.scenario.plot.start_minutes == 0


def test_a_plot_knows_the_place_its_story_opens_at():
    """Events `at:` the place a story opens at never began: no passage named
    the place in so many words, so the plot never knew anyone was there."""
    from sealedlore.engine.chronicle import initial_chronicle
    from sealedlore.engine.plot_md import starting_place

    places = [
        ("The farmhouse", ["farmhouse", "the farm"]),
        ("Hellsville", ["the town"]),
        ("Hollowmouth", []),
    ]
    at = "A seemingly abandoned farmhouse, five miles south of Hellsville"
    assert starting_place(at, places) == "The farmhouse"
    assert (
        starting_place("The east gate of Hellsville, in sight of the tower", places) == "Hellsville"
    )
    assert starting_place("The barracks, Hollowmouth", places) == "Hollowmouth"
    assert starting_place("The town square", places) == "Hellsville"
    # A place the scene is only measured from, or none at all: nothing is guessed.
    for elsewhere in (
        "The road north of Hellsville",
        "A hill above the town",
        "A cellar",
        "",
        None,
    ):
        assert starting_place(elsewhere, places) is None

    plot = parse_plot_markdown(SAMPLE.read_text(encoding="utf-8")).scenario.plot
    assert plot.start_place == "The farmhouse"
    start = initial_chronicle(plot)
    assert start.place == "The farmhouse" and start.visited == ["The farmhouse"]
    # A plot given to a story already under way assumes nowhere.
    late = initial_chronicle(plot, under_way=True)
    assert late.place is None and late.visited == []


def test_every_setting_the_editor_writes_is_one_the_importer_reads():
    # `tone` was written by the editor and read by the importer, but left off
    # the importer's list of known settings, so every file with a tone was
    # told "`tone` isn't a setting this format reads".
    from sealedlore.engine.plot_file import _FRONT_KEYS, read_plot_document, render_plot_markdown

    text = SAMPLE.read_text(encoding="utf-8").replace(
        "---\n", "---\ntone: gritty\nperspective: whole story\nlength: brief\n", 1
    )
    document = read_plot_document(text).document
    rendered = render_plot_markdown(document).text
    front = rendered.split("---", 2)[1]
    written = {
        line.split(":", 1)[0].replace(" ", "_") for line in front.splitlines() if ":" in line
    }
    assert {"tone", "perspective", "length"} <= written <= set(_FRONT_KEYS)
    problems = parse_plot_markdown(rendered).problems
    assert not [p for p in problems if "isn't a setting" in p.message]
    assert parse_plot_markdown(rendered).scenario.style.tone == "gritty"
