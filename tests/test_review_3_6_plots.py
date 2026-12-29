"""Plot files, swapped parts and starting a story: what the review of 3.6
found, each held here (engine/part_words.py, engine/swap.py, engine/plot_md.py,
engine/plot_file.py, storage/scenario.py…)."""

from __future__ import annotations

from itertools import permutations

import pytest

from sealedlore.engine.part_words import Player, fill, keys_of, name_pairs
from sealedlore.engine.plot_md import parse_plot_markdown
from sealedlore.engine.swap import renamer, settle_templates, story_texts, swap_in
from sealedlore.models.character import Character
from sealedlore.storage.scenario import (
    bundle_from_scenario,
    fresh_playthrough,
    read_scenario,
    scenario_bytes,
    scenario_from_bundle,
)

ELENA = Character(id="e", name="Elena Ruiz", aliases=["Ellie"], gender="female")


def story(text: str):
    parsed = parse_plot_markdown(text, fallback_title="T")
    assert parsed.ok, [problem.describe() for problem in parsed.problems]
    bundle = bundle_from_scenario(parsed.scenario)
    settle_templates(bundle)
    return bundle


def card(bundle, name: str) -> Character:
    return next(c for c in (*bundle.cast, *bundle.supporting.characters) if c.name == name)


def swap(bundle, name: str, newcomer: Character):
    return swap_in(bundle, card(bundle, name).id, newcomer)


def said(bundle) -> dict[str, str]:
    return {key: read() for key, (read, _write) in story_texts(bundle).items() if read()}


# --- a newcomer's name where a part of the old one stood -------------------------


@pytest.mark.parametrize(
    ("name", "given", "family"),
    [
        ("Merrin Vale", "Merrin", "Vale"),
        ("Merrin", "Merrin", "Merrin"),
        # Articles and descriptions: nothing of them is said alone.
        ("The Wanderer", "The Wanderer", "The Wanderer"),
        ("A Nameless Knight", "A Nameless Knight", "A Nameless Knight"),
        ("Your Guardian Angel", "Your Guardian Angel", "Your Guardian Angel"),
        ("No One", "No One", "No One"),
        ("Unit K-7", "Unit K-7", "Unit K-7"),
        ("merrin vale", "merrin vale", "merrin vale"),
        # What someone is like, or a title: the one word that is a name.
        ("Old Tom", "Tom", "Tom"),
        ("Captain Vex", "Vex", "Vex"),
        ("Queen of Thorns", "Queen of Thorns", "Queen of Thorns"),
        # An epithet, after "the" or "of".
        ("Rowan the Unbound", "Rowan", "Rowan"),
        ("Aldric of Highmoor", "Aldric", "Aldric"),
        ("Lord Aldric Vane of the North", "Aldric", "Vane"),
        # Ranks, initials, suffixes, nicknames, a family name of two words.
        ("Dr. J. R. Hartley", "Hartley", "Hartley"),
        ("Thomas A. Reed Jr.", "Thomas", "Reed"),
        ('Jack "Red" Harlow', "Jack", "Harlow"),
        ("Ludwig van Aachen", "Ludwig", "Aachen"),
        ("Van Hollen", "Hollen", "Hollen"),
        ("Ben Carter", "Ben", "Carter"),
        ("Charles d'Aubrac", "Charles", "d'Aubrac"),
        # Other scripts: with capitals as any name, without them whole.
        ("Анна Ветрова", "Анна", "Ветрова"),
        ("山田 太郎", "山田 太郎", "山田 太郎"),
        ("राम शर्मा", "राम शर्मा", "राम शर्मा"),
    ],
)
def test_a_new_name_is_said_by_its_own_given_and_family_name_or_whole(name, given, family):
    newcomer = Character(name=name)
    rename = renamer(name_pairs(ELENA, newcomer))
    assert rename("Elena Ruiz. You trust Elena. Dr. Ruiz leaves.") == (
        f"{name}. You trust {given}. Dr. {family} leaves."
    )
    placeholders = "{Elena Ruiz}. You trust {Elena}. Dr. {Ruiz} leaves."
    assert fill(placeholders, [Player(ELENA, name, None)]) == (
        f"{name}. You trust {given}. Dr. {family} leaves."
    )


def test_a_first_name_two_share_is_said_as_a_first_name():
    # The same given name as before was dropped from the names to change, and
    # its placeholder said the whole new name.
    assert fill("{Elena} waits.", [Player(ELENA, "Elena Voss", None)]) == "Elena waits."


def test_an_epithet_of_place_is_no_family_name():
    elena = Character(name="Elena of Stonebridge")
    assert keys_of(elena) == ["Elena of Stonebridge", "Elena"]
    rename = renamer(name_pairs(elena, Character(name="Mara Voss")))
    assert rename("The road to Stonebridge is long. Elena waits.") == (
        "The road to Stonebridge is long. Mara waits."
    )


def test_a_name_goes_on_through_a_letters_mark():
    # A vowel sign or an accent of its own is no end of a word: "राम" is not
    # said in "रामा", nor "Jose" in a decomposed "José".
    rename = renamer([("राम", "Merrin"), ("Jose", "Merrin")])
    assert rename("रामा राम Jose\u0301 Jose") == "रामा Merrin Jose\u0301 Merrin"


NAMED_PLACES = """# World
The road to Hale leads past Hale Manor. Captain Hale keeps the gate; Rosa's inn is open.

# Opening
- location: Rosa's inn

Rosa Hale pours.

# Characters
## John
- role: player

A soldier.

## Rosa Hale
- role: storyteller
- swap: yes

Keeps the inn.

# Places
## Hale
- keywords: Hale village

A village.

## Hale Manor
Rosa was born here.

## Rosa's inn
Rosa's own.

# Facts
- lamp: no — the lamp is lit
"""


def test_a_place_keeps_its_name_where_a_swapped_name_is_in_it():
    bundle = story(NAMED_PLACES)
    swap(bundle, "Rosa Hale", Character(name="Mara Voss"))
    # "Captain Hale" can't be told from the village: left alone.
    assert bundle.story.world_bible == (
        "The road to Hale leads past Hale Manor. Captain Hale keeps the gate; Mara's inn is open."
    )
    assert bundle.story.setup.opening_text == "Mara Voss pours."
    # Where the story begins goes on naming the place the plot knows.
    assert bundle.story.setup.starting_scene.location == "Rosa's inn"
    keywords = {entry.title: entry.keywords for entry in bundle.lore}
    assert keywords["Hale"] == ["Hale", "Hale village"]
    assert [e.content for e in bundle.lore if e.title == "Hale Manor"] == ["Mara was born here."]


# --- several swaps at one start ---------------------------------------------------

THREE = """# World
John and Jane keep the farm. John trusts Jane. {Elena:They} patched John up, and Ruiz's lamp \
is lit.

# Opening
- location: The farm

Jane wakes John. Kate is not a name here.

# Characters
## John
- role: player

A soldier. Jane is his sister.

## Jane
- role: player

A scout. John is her brother.

## Elena Ruiz
- role: storyteller
- swap: yes
- gender: female
- part: the doctor

She owes John her life. Elena keeps a lamp lit.

## Marcus Webb
- role: storyteller

He distrusts John, Jane and Elena.
"""


def newcomers() -> dict[str, Character]:
    return {
        # A word of another part's name, twice over.
        "John": Character(
            name="Jane Marsh", full_description="Jane keeps crows. Her brother John drowned."
        ),
        "Jane": Character(name="Kate Ruiz", full_description="Kate owes John money."),
        "Elena Ruiz": Character(
            name="John Orr", gender="male", full_description="John and Elena never met."
        ),
    }


@pytest.mark.parametrize("order", list(permutations(["John", "Jane", "Elena Ruiz"])))
def test_swaps_at_one_start_come_out_the_same_in_any_order(order):
    bundle = story(THREE)
    ids = {name: card(bundle, name).id for name in order}
    new = newcomers()
    for name in order:
        swap_in(bundle, ids[name], new[name])
    texts = said(bundle)
    assert texts["world"] == (
        "Jane and Kate keep the farm. Jane trusts Kate. He patched Jane up, and Orr's lamp is lit."
    )
    assert texts["opening"] == "Kate wakes Jane. Kate is not a name here."
    marcus = card(bundle, "Marcus Webb")
    assert marcus.full_description == "He distrusts Jane, Kate and John."
    # A newcomer's own words are theirs, whoever else is swapped.
    for name, newcomer in new.items():
        played = next(c for c in bundle.cast if c.id == ids[name])
        assert (played.name, played.full_description) == (
            newcomer.name,
            newcomer.full_description,
        )
    # Each part as the story had it, for its backstory: the original's own
    # name, and the others' as they are played now.
    parts = {
        record.original.name: record.original.full_description for record in bundle.story.swaps
    }
    assert parts == {
        "John": "A soldier. Kate is his sister.",
        "Jane": "A scout. Jane is her brother.",
        "Elena Ruiz": "She owes Jane her life. Elena keeps a lamp lit.",
    }


def test_a_family_name_shared_when_the_story_was_written_stays_shared():
    text = THREE.replace("## Marcus Webb", "## Marcus Ruiz\n- swap: yes", 1)
    results = set()
    for order in permutations(["Elena Ruiz", "Marcus Ruiz"]):
        bundle = story(text)
        ids = {name: card(bundle, name).id for name in order}
        for name in order:
            swap_in(bundle, ids[name], Character(name="Mara Voss" if "E" in name else "Orin Vale"))
        results.add(bundle.story.world_bible)
    (only,) = results
    assert "Ruiz's lamp is lit" in only


def test_doomsville_with_the_storys_own_first_names_swapped_across():
    from pathlib import Path

    samples = Path(__file__).resolve().parents[1] / "SampleStories"
    bundle = story((samples / "Doomsville.md").read_text(encoding="utf-8"))
    before = said(bundle)
    john, jane = card(bundle, "John").id, card(bundle, "Jane").id
    swap_in(bundle, john, Character(name="Jane Marsh", full_description="Jane Marsh keeps crows."))
    swap_in(bundle, jane, Character(name="Kate Orr"))
    assert next(c for c in bundle.cast if c.id == john).full_description == (
        "Jane Marsh keeps crows."
    )
    rename = renamer([("John", "Jane"), ("Jane", "Kate")])
    after = said(bundle)
    for key, text in before.items():
        if not key.startswith((f"card {john}", f"card {jane}")):
            assert after[key] == rename(text), key


def test_a_part_swapped_again_after_a_restart_follows_every_name_and_pronoun():
    bundle = story(THREE)
    elena = card(bundle, "Elena Ruiz").id
    swap(bundle, "John", Character(name="Jack Stone"))
    swap(bundle, "Elena Ruiz", Character(name="Mara Voss", gender="female"))
    assert bundle.story.world_bible.endswith("She patched Jack up, and Voss's lamp is lit.")
    again = fresh_playthrough(bundle, "Again")
    settle_templates(again)
    # A text the author wrote since says who plays the parts now.
    again.story.setup.opening_text = "Mara Voss wakes Stone. Voss is tired."
    record = swap_in(again, elena, Character(name="Orin Vale", gender="male"))
    assert again.story.world_bible.endswith("He patched Jack up, and Vale's lamp is lit.")
    assert again.story.setup.opening_text == "Orin Vale wakes Stone. Vale is tired."
    swap(again, "Jack Stone", Character(name="The Wanderer"))
    assert again.story.setup.opening_text == "Orin Vale wakes The Wanderer. Vale is tired."
    # The part is still the one the story was written with, once.
    assert record.original.name == "Elena Ruiz"
    assert sorted(r.original.name for r in again.story.swaps) == ["Elena Ruiz", "John"]


def test_a_story_renamed_by_an_earlier_version_still_refills_its_pronouns():
    bundle = story(THREE)
    elena = card(bundle, "Elena Ruiz")
    record = swap(bundle, "Elena Ruiz", Character(name="Mara Voss", gender="female"))
    # As 3.6.0rc2 left it: the template as the plot wrote it, the names
    # renamed in the text beside it.
    bundle.story.part_templates = {"world": story(THREE).story.part_templates["world"]}
    assert "{@" not in bundle.story.part_templates["world"] and record.original.id == elena.id
    swap_in(bundle, elena.id, Character(name="Orin Vale", gender="male"))
    assert bundle.story.world_bible.endswith("He patched John up, and Vale's lamp is lit.")


def test_a_word_that_is_a_newcomers_name_by_chance_stays_a_word():
    bundle = story(THREE)
    jane = card(bundle, "Jane").id
    swap_in(bundle, jane, Character(name="Kate Orr"))
    again = fresh_playthrough(bundle, "Again")
    swap_in(again, jane, Character(name="Nell Pike"))
    assert again.story.setup.opening_text == "Nell wakes John. Kate is not a name here."


# --- texts written with placeholders ----------------------------------------------

PLACEHOLDERS = """# World
{Elena Ruiz} runs the clinic. Dr. {Ruiz} is tired. {Will} runs the ferry. Will anyone cross at \
night?

# Opening
- location: The ferry

{Elena:They} waits. Dr. Ruiz is late, and Will is asleep.

# Characters
## Will
- role: player

A ferryman.

## Elena Ruiz
- role: storyteller
- swap: yes
- gender: female

A doctor.
"""


@pytest.mark.parametrize(
    ("name", "world"),
    [
        ("Mara Elena Voss", "Mara Elena Voss runs the clinic. Dr. Voss is tired."),
        ("Ruiz Calder", "Ruiz Calder runs the clinic. Dr. Calder is tired."),
        ("Will Ruiz", "Will Ruiz runs the clinic. Dr. Ruiz is tired."),
    ],
)
def test_what_a_placeholder_was_filled_with_is_never_renamed(name, world):
    bundle = story(PLACEHOLDERS)
    swap(bundle, "Elena Ruiz", Character(name=name, gender="male"))
    swap(bundle, "Will", Character(name="Jack Stone"))
    assert bundle.story.world_bible == (f"{world} Jack runs the ferry. Will anyone cross at night?")
    # With no placeholder for the name, a name left plain is renamed.
    family = name.split()[-1]
    assert bundle.story.setup.opening_text == f"He waits. Dr. {family} is late, and Jack is asleep."


def test_a_name_left_plain_beside_its_placeholder_is_noted_on_import():
    parsed = parse_plot_markdown(PLACEHOLDERS)
    plain = [p.message for p in parsed.problems if "also written plainly" in p.message]
    assert len(plain) == 1 and "“Will”" in plain[0]


def test_opening_a_story_again_keeps_the_template_it_was_filled_from():
    bundle = story(PLACEHOLDERS.replace("Will anyone", "{Nobody} knows. Will anyone"))
    kept = dict(bundle.story.part_templates)
    # "{Nobody}" is left as written, and the text still holds a brace.
    assert not settle_templates(bundle)
    assert bundle.story.part_templates == kept and "{Elena Ruiz}" in kept["world"]


# --- what a shared scenario holds of swapped parts --------------------------------


def test_a_shared_scenario_holds_no_own_model_and_nobody_swapped_out_again(tmp_path):
    from sealedlore.engine.card_link import story_copy
    from sealedlore.models.swap import Swap

    bundle = story(THREE)
    john = card(bundle, "John")
    john.own_model, john.own_notes = "My home server::finetune", "notes for my model"
    # A new playthrough keeps the model; the swap keeps the card it had.
    bundle = fresh_playthrough(bundle, "Again")
    merrin = Character(name="Merrin Vale", full_description="In this story: a private backstory.")
    swap(bundle, "John", merrin)
    bundle.story.setup.opening_text = "Merrin Vale wakes. Vale is tired."
    again = fresh_playthrough(bundle, "Once more")
    kept = Character(name="Dax", full_description="The card's own words, private.")
    swap(again, "Merrin Vale", story_copy(kept, [kept], None))
    dax = card(again, "Dax")
    dax.summary, dax.full_description = "A scout.", "The story's words."
    # As a story saved before kept it: a record of each swap of the part.
    again.story.swaps.append(Swap(original=merrin.model_copy(update={"id": dax.id})))
    raw = scenario_bytes(scenario_from_bundle(again))
    text = raw.decode("utf-8")
    for private in ("finetune", "notes for my model", "backstory", "Merrin", "Vale", "own words"):
        assert private not in text, private
    # What a new playthrough of it needs is there.
    shared = read_scenario(tmp_path / "x.sealedlore-scenario.json", raw)
    assert [record.original.name for record in shared.swaps] == ["John"]
    fresh = bundle_from_scenario(shared)
    swap(fresh, "Dax", Character(name="Orin Vale"))
    assert fresh.story.world_bible.startswith("Orin and Jane keep the farm.")
    assert fresh.story.setup.opening_text == "Orin Vale wakes. Vale is tired."


def test_a_scenario_read_from_someone_else_brings_no_model_for_a_part(tmp_path):
    bundle = story(THREE)
    swap(bundle, "John", Character(name="Dax"))
    bundle.story.swaps[0].original.own_model = "Theirs::model"
    raw = scenario_from_bundle(bundle).model_dump_json().encode("utf-8")
    assert b"Theirs::model" in raw
    read = read_scenario(tmp_path / "x.sealedlore-scenario.json", raw)
    assert read.swaps[0].original.own_model is None


# --- a plot given to a story -------------------------------------------------------


KNOCK = """# World
A town with one clinic.

# Opening
- location: The clinic

Dawn.

# Characters
## John
- role: player

A soldier.

## Elena Ruiz
- role: storyteller
- swap: yes
- gender: female
- aliases: Ellie

A doctor.

# Places
## The clinic
White walls.

# Facts
- door: open (open, shut) — whether {Elena} has shut {Elena:their} door

# Timeline
## A knock
- when: day 1 to 9
- must happen: yes
- brings: Elena Ruiz
- aftermath: Elena Ruiz sweeps up, and Ellie laughs.

{Elena} hears a knock and drops {Elena:their} cup.
"""


def session_of(bundle, tmp_path, estimator):
    from sealedlore.engine.session import StorySession
    from sealedlore.models.config import Config
    from sealedlore.providers.mock import MockChatProvider

    return StorySession(
        bundle,
        Config(),
        MockChatProvider(["The kettle ticks.", "{}", "{}", "{}"]),
        root=tmp_path,
        estimator=estimator,
        learn_corrections=False,
    )


HERS = "Elena hears a knock and drops her cup. Elena Ruiz sweeps up, and Ellie laughs."
TOMS = "Tom hears a knock and drops his cup. Tom Reed sweeps up, and Tom laughs."
MARAS = "Mara hears a knock and drops her cup. Mara Voss sweeps up, and Mara laughs."


def add_plot(session, text: str) -> list[str]:
    """Story → Plot → Add a plot from a file…"""
    file = parse_plot_markdown(text, fallback_title="T").scenario
    return session.attach_plot(file.plot, people=[*file.cast, *file.supporting], lore=file.lore)


def tell(session) -> str:
    event = session.story.plot.events[0]
    return f"{event.tell or event.variants[0].tell} {event.aftermath}"


def test_a_plot_added_to_a_story_under_way_has_its_placeholders_filled(tmp_path, estimator):
    session = session_of(story(KNOCK), tmp_path, estimator)
    list(session.begin(card(session.bundle, "John").id))
    assert add_plot(session, KNOCK) == []
    assert tell(session) == HERS
    assert session.story.plot.facts[0].meaning == "whether Elena has shut her door"


def test_a_plot_added_before_a_story_begins_is_filled_again_by_a_swap(tmp_path, estimator):
    plain, _, _ = KNOCK.partition("# Facts")
    session = session_of(story(plain), tmp_path, estimator)
    assert add_plot(session, KNOCK) == []
    assert tell(session) == HERS
    swap(session.bundle, "Elena Ruiz", Character(name="Tom Reed", gender="male"))
    assert tell(session) == TOMS


@pytest.mark.parametrize("begun", [False, True])
def test_a_plot_added_after_a_swap_is_about_whoever_has_the_part_now(tmp_path, estimator, begun):
    session = session_of(story(KNOCK), tmp_path, estimator)
    swap(session.bundle, "Elena Ruiz", Character(name="Tom Reed", gender="male"))
    if begun:
        list(session.begin(card(session.bundle, "John").id))
    assert add_plot(session, KNOCK) == []
    assert tell(session) == TOMS
    tom = card(session.bundle, "Tom Reed")
    assert session.story.plot.events[0].brings == [tom.id]
    if not begun:
        swap(session.bundle, "Tom Reed", Character(name="Mara Voss", gender="female"))
        assert tell(session) == MARAS


def test_a_plot_written_since_a_swap_goes_on_to_the_next_to_have_the_part(tmp_path, estimator):
    # A file saved from the swapped story names whoever has the part.
    session = session_of(story(KNOCK), tmp_path, estimator)
    swap(session.bundle, "Elena Ruiz", Character(name="Tom Reed", gender="male"))
    theirs = KNOCK.replace("Elena Ruiz", "Tom Reed").replace("Elena", "Tom").replace("fem", "m")
    assert add_plot(session, theirs.replace("Ellie", "Tom")) == []
    assert tell(session) == TOMS
    swap(session.bundle, "Tom Reed", Character(name="Mara Voss", gender="female"))
    assert tell(session) == MARAS
    assert session.story.plot.facts[0].meaning == "whether Mara has shut her door"


def test_a_plot_names_someone_the_story_has_not_as_its_file_does(tmp_path, estimator):
    alone = KNOCK.replace("## Elena Ruiz", "## Ada Finch").replace("- aliases: Ellie\n", "")
    alone = alone.replace("- brings: Elena Ruiz\n", "").replace("{Elena", "{Ada")
    session = session_of(story(alone), tmp_path, estimator)
    list(session.begin(card(session.bundle, "John").id))
    assert len(add_plot(session, KNOCK)) == 1  # said: the event can't bring her in
    assert tell(session) == HERS


def test_a_plot_written_with_the_model_has_its_placeholders_filled(tmp_path, estimator):
    from sealedlore.engine.story_plot import document_from_story
    from sealedlore.models.plot_file import CharacterDoc, EntryDoc

    session = session_of(story(KNOCK), tmp_path, estimator)
    list(session.begin(card(session.bundle, "John").id))
    document = document_from_story(session.bundle)
    document.events[0].tell = "{Elena} opens {Elena:their} door to {Nils}."
    document.characters.append(CharacterDoc(name="Nils", description="{Elena:their} patient."))
    document.lore.append(EntryDoc(name="The ward", description="Where {Elena} sleeps."))
    session.set_plot_document(document, notes_by="model")
    assert tell(session).startswith("Elena opens her door to Nils. ")
    assert card(session.bundle, "Nils").full_description == "her patient."
    assert session.bundle.lore[-1].content == "Where Elena sleeps."


# --- where a placeholder is filled, and where it isn't -----------------------------


EVERYWHERE = """---
title: The night of {John}
description: "{John} comes home."
---

# World
A valley.

# Opening
- location: The cabin
- time: the hour {John} wakes

Dawn.

# Characters
## John
- role: player
- gender: male

A man.

## Elena Ruiz
- role: supporting
- swap: yes
- part: John's oldest friend, who taught {John:them} to read
- canon: The Songs of John, as {John} knows them
- aliases: Ellie, {John}'s friend

A doctor.
- picture: pictures/a.png | {John} and Elena

# Places
## The cabin
- keywords: the place where {John} lives

One room.

## {John}'s farm

Fields.

# Facts
- fear: nobody ({John}, nobody) — whom the valley fears
"""


def test_a_part_a_works_title_and_the_hour_have_their_placeholders_filled():
    bundle = story(EVERYWHERE)
    elena = card(bundle, "Elena Ruiz")
    assert elena.part == "John's oldest friend, who taught him to read"
    assert elena.canon == "The Songs of John, as John knows them"
    assert bundle.story.setup.starting_scene.time_of_day == "the hour John wakes"
    # A swapped-in character's words are theirs, but the part is the story's.
    swap(bundle, "Elena Ruiz", Character(name="Orin Vale", canon="John's own songs"))
    swap(bundle, "John", Character(name="Mara Voss", gender="female"))
    orin = card(bundle, "Orin Vale")
    assert orin.part == "Mara's oldest friend, who taught her to read"
    assert orin.canon == "John's own songs"
    assert bundle.story.setup.starting_scene.time_of_day == "the hour Mara wakes"


def test_the_canon_is_a_works_title_and_is_not_renamed():
    bundle = story(EVERYWHERE)
    swap(bundle, "John", Character(name="Mara Voss", gender="female"))
    # Only its placeholder is John's: the songs are still John's.
    assert card(bundle, "Elena Ruiz").canon == "The Songs of John, as Mara knows them"


def test_a_part_named_in_plain_words_follows_a_swap():
    bundle = story(EVERYWHERE.replace(", who taught {John:them} to read", ""))
    swap(bundle, "John", Character(name="Mara Voss"))
    assert card(bundle, "Elena Ruiz").part == "Mara's oldest friend"


def test_a_placeholder_where_none_is_filled_is_noted_on_import_and_in_the_editor():
    from sealedlore.engine.plot_file import check_plot_document, read_plot_document

    parsed = parse_plot_markdown(EVERYWHERE)
    lines = EVERYWHERE.split("\n")
    noted = {
        lines[p.line - 1]: p.message for p in parsed.problems if "isn't filled in" in p.message
    }
    assert set(noted) == {
        "title: The night of {John}",
        "- aliases: Ellie, {John}'s friend",
        "- picture: pictures/a.png | {John} and Elena",
        "## {John}'s farm",
        "- fear: nobody ({John}, nobody) — whom the valley fears",
    }
    assert "“{John}'s farm”" in noted["## {John}'s farm"]
    _parsed, problems = check_plot_document(read_plot_document(EVERYWHERE).document)
    assert len([p for p in problems if "isn't filled in" in p.message]) == 5


# --- a story saved as a plot file ---------------------------------------------------


def as_plot_file(bundle) -> str:
    from sealedlore.engine.plot_file import render_plot_markdown
    from sealedlore.engine.story_plot import document_from_story

    return render_plot_markdown(document_from_story(bundle, whole=True)).text


def test_a_story_saved_as_a_plot_file_keeps_its_placeholders():
    bundle = story(KNOCK)
    bundle.story.world_bible = "A town the author has changed since."
    text = as_plot_file(bundle)
    assert "{Elena} hears a knock and drops {Elena:their} cup." in text
    assert "whether {Elena} has shut {Elena:their} door" in text
    assert "changed since" in text
    # The story itself reads as it did.
    assert bundle.story.plot.facts[0].meaning == "whether Elena has shut her door"
    again = story(text)
    swap(again, "Elena Ruiz", Character(name="Tom Reed", gender="male"))
    assert again.story.plot.facts[0].meaning == "whether Tom has shut his door"


@pytest.mark.parametrize("newcomer", ["Tom Reed", "The Wanderer", "John Ruiz", "Elena Voss"])
def test_a_plot_file_of_a_swapped_story_reads_as_the_story_does(newcomer):
    bundle = story(PLACEHOLDERS.replace("# Characters", "# Characters\n## Sam Ruiz\nA guard.\n"))
    swap(bundle, "Elena Ruiz", Character(name=newcomer))
    text = as_plot_file(bundle)
    again = story(text)
    reads = said(bundle)
    for key in ("world", "opening", "starting scene: situation"):
        assert said(again).get(key) == reads.get(key), key
    # Its placeholders are the newcomer's now, and go on to the next.
    assert f"{{{newcomer}}} runs the clinic." in text and f"{{{newcomer}:They}} waits." in text
    assert not placeholder_notes(text)
    swap(again, newcomer, Character(name="Mara Quill", gender="female"))
    assert "Mara Quill" in again.story.world_bible
    assert newcomer not in again.story.world_bible


def placeholder_notes(text: str) -> list[str]:
    problems = parse_plot_markdown(text, fallback_title="T").problems
    return [p.message for p in problems if "names nobody" in p.message]


def test_a_story_opened_in_the_plot_editor_and_changed_there_is_filled_again(tmp_path, estimator):
    from sealedlore.engine.story_plot import document_from_story

    session = session_of(story(KNOCK), tmp_path, estimator)
    swap(session.bundle, "Elena Ruiz", Character(name="Tom Reed", gender="male"))
    before = document_from_story(session.bundle, whole=True)
    document = before.model_copy(deep=True)
    document.world = "{Tom Reed} is the only doctor, and {Tom:they} knows it. John too."
    session.set_story_document(document, before=before)
    assert session.story.world_bible == "Tom Reed is the only doctor, and he knows it. John too."
    assert tell(session) == TOMS
    swap(session.bundle, "Tom Reed", Character(name="Mara Voss", gender="female"))
    assert session.story.world_bible == "Mara Voss is the only doctor, and she knows it. John too."
    assert tell(session) == MARAS


def test_a_plots_writer_is_shown_the_story_as_it_reads():
    from sealedlore.engine.story_plot import document_from_story

    bundle = story(KNOCK)
    for shown in (document_from_story(bundle), document_from_story(bundle, for_model=True)):
        assert "{Elena" not in shown.model_dump_json()


# --- names turned into placeholders ---------------------------------------------------


def test_a_name_two_share_is_not_made_one_of_thems_placeholder():
    from sealedlore.engine.part_words import apply, mark

    marcus = Character(id="m", name="Marcus Ruiz", gender="male")
    text = "Marcus Ruiz guards the door. Dr. Ruiz sleeps. Elena Ruiz wakes, and Elena is late."
    for others in ([marcus], [marcus, ELENA]):
        made = mark(text, ELENA, "female", others)
        assert apply(text, made) == (
            "Marcus Ruiz guards the door. Dr. Ruiz sleeps. {Elena Ruiz} wakes, and {Elena} is late."
        )
        assert all(item.sure for item in made)


def test_a_first_name_within_someone_elses_whole_name_is_theirs():
    from sealedlore.engine.part_words import apply, mark

    ruiz = Character(id="r", name="Ruiz")
    text = "Elena Ruiz knocks. Ruiz sleeps. She waits."
    assert (
        apply(text, mark(text, ruiz, None, [ELENA]))
        == "Elena Ruiz knocks. {Ruiz} sleeps. She waits."
    )


def test_a_pronoun_of_one_of_two_with_a_first_name_says_the_whole_name():
    from sealedlore.engine.part_words import apply, mark

    other = Character(id="x", name="Elena Voss", gender="female")
    text = "Elena Ruiz sleeps. She snores."
    assert apply(text, mark(text, ELENA, "female", [other])) == (
        "{Elena Ruiz} sleeps. {Elena Ruiz:They} snores."
    )


def test_a_placeholder_that_could_be_two_is_noted_on_import():
    text = PLACEHOLDERS.replace("# Characters", "# Characters\n## Sam Ruiz\nA guard.\n")
    noted = [p.message for p in parse_plot_markdown(text).problems if "could be" in p.message]
    assert noted == [
        "A placeholder: {Ruiz} could be Sam Ruiz or Elena Ruiz: write the whole name in it."
    ]


# --- facts ------------------------------------------------------------------------


def test_a_fact_may_have_a_digit_in_its_name():
    from sealedlore.engine.plot_file import read_plot_document

    text = KNOCK.replace("- door: open", "- door2: open")
    text = text.replace("- must happen: yes", "- must happen: yes\n- requires: door2 = open")
    parsed = parse_plot_markdown(text)
    assert parsed.ok, [p.describe() for p in parsed.problems]
    assert [fact.name for fact in parsed.scenario.plot.facts] == ["door2"]
    assert [fact.name for fact in read_plot_document(text).document.facts] == ["door2"]


def test_a_line_among_the_facts_that_is_none_is_said_on_import():
    text = KNOCK.replace("\n# Timeline", "- 2nd door: open\n  and shut at night\n\n# Timeline")
    noted = [p for p in parse_plot_markdown(text).problems if "Not a fact" in p.message]
    lines = text.split("\n")
    assert [lines[p.line - 1] for p in noted] == ["- 2nd door: open", "  and shut at night"]


# --- a file made to be slow ---------------------------------------------------------


def named(count: int) -> list[str]:
    """Names of letters alone, each its own."""
    letters = "abcdefghij"
    return ["K" + "".join(letters[int(digit)] for digit in str(index)) for index in range(count)]


SPACES = " " * 200_000
SLOW = {
    "a fact's spaces": f"# Facts\n- door: open{SPACES}x\n",
    "a fact's brackets": "# Facts\n- door: " + "(" * 200_000 + "\n",
    "a location's spaces": f"# Opening\n- location: one of the farm{SPACES}x\n",
    "a location's words": "# Opening\n- location: "
    + "b " * 100_000
    + "\n\n# Places\n"
    + "".join(f"## B {name}\nx\n" for name in named(1000))
    + "# Events\n## E\nx\n",
    "a setting of many lines": "# Characters\n## C\n- voice: a\n" + "  b\n" * 400_000,
    "blank lines among settings": "# Characters\n## C\n- voice: a\n"
    + "\n" * 20_000
    + "- role: player\n",
    "characters": "# Characters\n"
    + "".join(f"## {name}\n- swap: yes\nShe waits.\n" for name in named(900))
    + f"\n# Lore\n## Bells\n{'She waits. ' * 2000}\n",
    "characters of one family": "# Characters\n"
    + "".join(f"## {name} Reed\nx\n" for name in named(900)),
    "hidden characters beside notes": "# Storyteller's notes\n"
    + "word " * 40_000
    + "\n\n# Characters\n"
    + "".join(f"## {name}\n- hidden: yes\nx\n" for name in named(900)),
}


@pytest.mark.parametrize("made", SLOW)
def test_a_file_made_to_be_slow_is_read_at_once(made):
    import time

    from sealedlore.engine.plot_file import check_plot_document, read_plot_document

    text = "# World\nThe valley.\n\n" + SLOW[made]
    for reads in (
        parse_plot_markdown,
        read_plot_document,
        lambda text: check_plot_document(read_plot_document(text).document),
    ):
        began = time.process_time()  # its own work, whatever else the machine does
        reads(text)
        assert time.process_time() - began < 3.0, "half a second at most; it was 3.6 to minutes"


def test_a_day_of_too_many_digits_is_an_error_and_not_a_crash():
    nines = "9" * 5000
    for old, new in (("day 1", f"day {nines}"), ("day 1", f"day 1-{nines}")):
        text = KNOCK.replace(f"- when: {old}", f"- when: {new}")
        assert text != KNOCK
        assert not parse_plot_markdown(text).ok
    assert not parse_plot_markdown(f"---\nstart: day {nines}, 08:00\n---\n{KNOCK}").ok


def test_more_of_something_than_a_plot_file_holds_is_an_error():
    def first(text: str) -> str:
        parsed = parse_plot_markdown("# World\nx\n\n" + text)
        return next(p.message for p in parsed.problems if p.error)

    people = "# Characters\n" + "".join(f"## {name}\nx\n" for name in named(1001))
    assert first(people) == "“# Characters” has 1,001 items: a plot file holds 1,000 at most."
    facts = "# Facts\n" + "".join(f"- {name}: no\n" for name in named(1001))
    assert first(facts) == "“# Facts” has 1,001 items: a plot file holds 1,000 at most."
    ways = "# Events\n## E\n" + "".join(f"### {name}\nx\n" for name in named(51))
    assert first(ways) == "“E” has 51 ways to go: an event has 50 at most."
    aliases = "# Characters\n## C\n- aliases: " + ", ".join(named(201)) + "\nx\n"
    assert first(aliases) == "`aliases` has more than 200 on one line."


def test_notes_past_what_can_be_read_are_counted_out_and_errors_are_not():
    lines = "".join(f"- {{Nobody}} {name}\n" for name in named(3000))
    people = "# Characters\n## Elena Ruiz\nx\n## C\n- role: nobody\nx\n"
    parsed = parse_plot_markdown(f"# World\n{lines}\n{people}")
    assert len(parsed.problems) <= 2001
    assert any(p.message == "There are more notes than are listed here." for p in parsed.problems)
    assert any(p.error for p in parsed.problems)


def test_fact_lines_and_starts_read_as_the_patterns_before_read_them():
    import random
    import re

    from sealedlore.engine.plot_md import _norm, fact_parts
    from sealedlore.models.plot_file import start_choice

    def fact_as_before(rest):
        watched = bool(re.search(r"\s*\[watch(?:ed)?\]\s*", rest, re.IGNORECASE))
        rest = re.sub(r"\s*\[watch(?:ed)?\]\s*", " ", rest, flags=re.IGNORECASE).strip()
        parts = re.split(r"\s+(?:—|–|--|-)\s+|—|–", rest, maxsplit=1)
        head, meaning = parts[0].strip(), parts[1].strip() if len(parts) > 1 else ""
        values = []
        if listed := re.search(r"\(([^)]*)\)\s*$", head):
            values = [v for v in map(_norm, re.split(r"[|,]", listed.group(1))) if v]
            head = head[: listed.start()].strip()
        return _norm(head), values, watched, " ".join(meaning.split())

    def start_as_before(location):
        names = re.split(r"\s*,\s*(?:or\s+)?|\s+or\s+", location, flags=re.IGNORECASE)
        return [name.strip() for name in names if name.strip()]

    rng = random.Random(3)
    pieces = [
        "no", " ", "  ", "\t", "(", ")", ",", "|", "[watch]", "[WATCHED]", "—", "–", "-", "--",
        " — ", "a", "open", "shut",
    ]  # fmt: skip
    for _ in range(20_000):
        line = "".join(rng.choice(pieces) for _ in range(rng.randint(0, 10)))
        initial, values, watched, meaning = fact_parts(line)
        read = (initial, values, watched, " ".join(meaning.split()))
        assert read == fact_as_before(line), repr(line)
    for _ in range(5_000):
        names = rng.choices(["the farm", "The Orchard", "Oriel", "a floor", "the harbour"], k=3)
        made = names[0] + "".join(rng.choice([", ", " or ", ", or ", " , "]) + n for n in names[1:])
        assert start_choice(f"one of {made}") == start_as_before(made) == names


def test_the_editor_says_a_plot_is_too_large_to_be_opened_as_a_file():
    from sealedlore.engine.plot_file import check_plot_document, render_plot_markdown
    from sealedlore.models.plot_file import PlotDocument

    document = PlotDocument(title="Long", world="The valley is wide. " * 110_000)
    said = [p.message for p in check_plot_document(document)[1]]
    size = len(render_plot_markdown(document).text.encode())
    assert said[0] == (
        f"As a file this is {size:,} bytes, and SealedLore opens plot files of up to 2,097,152: "
        f"take out {size - 2_097_152:,} bytes or more to save it as one."
    )


# --- a card's text through the plot editor ----------------------------------------


@pytest.mark.parametrize(
    "typed",
    [
        "A guard.\n\n## Appearance\nBent, one eye.",
        "A guard.\n\n# Notes\n\nHe lies.",
        "A guard.\n```\nnever closed",
        "A guard. <!-- to do",
        "- Hidden: yes, from the duke\nA guard.",
        "One line.\nAnother.",
    ],
)
@pytest.mark.parametrize("who", ["Elena Ruiz", "Ben Carter"])
def test_a_card_changed_in_the_plot_editor_is_the_new_storys_as_typed(tmp_path, who, typed):
    from sealedlore.engine.story_plot import apply_document, document_from_story

    text = f"{KNOCK}\n# Lore\n## Bells\nThey ring --> at noon.\n"
    text = text.replace("\n# Places", "\n## Ben Carter\n- role: supporting\n\nA smith.\n\n# Places")
    source = story(text)
    card(source, "John").full_description = "A soldier.\n\n## Appearance\n\nTall."
    before = document_from_story(source, whole=True)
    document = before.model_copy(deep=True)
    next(c for c in document.characters if c.name == who).description = typed
    new = fresh_playthrough(source, "New")
    apply_document(document, new, before=before)
    assert card(new, who).full_description == typed
    assert not card(new, who).plot_hidden
    # Nothing else of the story is touched, a heading in a card included.
    assert [c.name for c in (*new.cast, *new.supporting.characters)] == [
        c.name for c in (*source.cast, *source.supporting.characters)
    ]
    assert card(new, "John").full_description == card(source, "John").full_description
    assert [(e.title, e.content) for e in new.lore] == [(e.title, e.content) for e in source.lore]


def test_items_read_out_of_step_are_an_error_the_window_can_show():
    from sealedlore.engine.story_plot import made_of
    from sealedlore.models.plot_file import CharacterDoc, EntryDoc, PlotDocument
    from sealedlore.models.scenario import Scenario

    document = PlotDocument(characters=[CharacterDoc(name="Ann"), CharacterDoc(name="Bo")])
    ann, bo = Character(name="Ann"), Character(name="Bo")
    assert made_of(document, Scenario(title="T", cast=[ann, bo]))[0][1][1] is bo
    for cast in ([], [ann], [bo, ann], [ann, bo, Character(name="Cy")]):
        with pytest.raises(ValueError, match="read"):
            made_of(document, Scenario(title="T", cast=cast))
    with pytest.raises(ValueError, match="The mill"):
        made_of(PlotDocument(places=[EntryDoc(name="The mill")]), Scenario(title="T"))


# --- a location that begins "One of" ------------------------------------------------


FARMS = "One of the outlying farms, at dusk"


def test_a_location_that_begins_one_of_and_names_no_place_is_a_location():
    parsed = parse_plot_markdown(KNOCK.replace("location: The clinic", f"location: {FARMS}"))
    assert parsed.ok, [p.describe() for p in parsed.problems]
    assert parsed.scenario.starting_scene.location == FARMS
    assert parsed.scenario.start_places == []
    # Said, in case a choice was meant and every name is misspelt.
    assert [p.message for p in parsed.problems if "One of" in p.message] == [
        f"“{FARMS}” names none of the file's places, so it is the location as it stands "
        "and offers no choice of where to begin."
    ]


@pytest.mark.parametrize(
    "location",
    [FARMS, "One of two rooms over the tavern", "One of the wards, The clinic", "one of", "\\o/"],
)
def test_a_storys_location_goes_through_a_plot_file_unchanged(tmp_path, estimator, location):
    from sealedlore.engine.plot_draft import story_text
    from sealedlore.engine.story_plot import document_from_story

    session = session_of(story(KNOCK), tmp_path, estimator)
    session.story.setup.starting_scene.location = location
    parsed = parse_plot_markdown(as_plot_file(session.bundle))
    assert parsed.ok and parsed.scenario.starting_scene.location == location
    assert parsed.scenario.start_places == []
    # A plot written for it is taken, and the model is told the location as it is.
    document = document_from_story(session.bundle, for_model=True)
    assert f"- location: {location}\n" in story_text(document)
    session.set_plot_document(document_from_story(session.bundle))
    assert session.story.setup.starting_scene.location == location


# --- renaming a starting place --------------------------------------------------------


def test_a_starting_place_renamed_a_key_at_a_time_is_still_one_place():
    from sealedlore.engine.plot_file import read_plot_document

    text = KNOCK.replace("# Places", "# Places\n## The well\nDry.\n")
    text = text.replace("location: The clinic", "location: one of The clinic, The well")
    document = read_plot_document(text).document
    place = next(place for place in document.places if place.name == "The clinic")
    follow = document.references("place", place.name)
    for name in ("", "The clinic,", "The clinic, o", "The clinic o", "The old clinic"):
        place.name = name
        for write in follow:
            write(name)
    assert document.opening.location == "one of The old clinic, The well"


# --- the starting location in the author's own words -----------------------------------


def test_a_location_written_in_setup_stands_unless_another_start_is_chosen(tmp_path, estimator):
    text = KNOCK.replace("# Places", "# Places\n## The well\nDry.\n")
    text = text.replace("location: The clinic", "location: one of The clinic, The well")
    session = session_of(story(text), tmp_path, estimator)
    setup = session.story.setup
    clinic, well = setup.start_places
    # As Setup saves it, before Start.
    setup.starting_scene.location = "The clinic's cellar, behind the coal"
    session.choose_start(clinic)
    assert session.story.scene.location == "The clinic's cellar, behind the coal"
    assert session.story.plot.start_place == "The clinic"
    # A Restart, or a scenario file, has it too.
    again = fresh_playthrough(session.bundle, "Again").story
    assert again.setup.starting_scene.location == "The clinic's cellar, behind the coal"
    session.choose_start(well)
    assert session.story.scene.location == "The well"
    setup.starting_scene.location = " "
    session.choose_start(well)
    assert session.story.scene.location == "The well"


# --- a reply the connection cut off ---------------------------------------------------


def cut_off(replies: list[str]):
    """A provider whose replies end as a dropped connection ends them: no
    finish reason, and nothing to say it was the end."""
    from dataclasses import replace

    from sealedlore.providers.base import StreamCompleted
    from sealedlore.providers.mock import MockChatProvider

    class CutOff(MockChatProvider):
        def stream(self, request):
            for event in super().stream(request):
                if isinstance(event, StreamCompleted):
                    event = replace(event, finish_reason=None, unterminated=True)
                yield event

    return CutOff(replies)


def test_a_paste_sort_cut_off_or_of_another_shape_is_not_a_sort():
    import json

    from sealedlore.engine.paste_sorting import PasteSorting
    from sealedlore.engine.paste_start import parse_sort
    from sealedlore.models.generation import ReasoningConfig
    from tests.test_paste_start import PASTE, REPLY

    whole = json.dumps(REPLY)
    sorting = PasteSorting(cut_off([whole[:-40]]), PASTE, "m", reasoning=ReasoningConfig())
    list(sorting.stream())
    with pytest.raises(ValueError, match="the stream ended before the model said it was done"):
        sorting.result()
    for shape in (5, True, "Mara", {"1": "world"}):
        assert parse_sort(json.dumps({**REPLY, "characters": shape}), 8).player == "Mara"
        with pytest.raises(ValueError, match="it placed no paragraphs"):
            parse_sort(json.dumps({**REPLY, "paragraphs": shape}), 8)


def test_a_draft_cut_off_between_its_parts_says_so(tmp_path):
    import json

    from sealedlore.engine.drafting import StoryDraft
    from sealedlore.models.generation import ReasoningConfig

    reply = {"title": "The Harbour", "world": "Fog.", "cast": [{"name": "Ann", "summary": "x"}]}
    reasoning = ReasoningConfig()
    draft = StoryDraft(cut_off([json.dumps(reply)]), "A harbour", "m", reasoning=reasoning)
    list(draft.stream())
    _bundle, warnings = draft.build(root=tmp_path)
    assert warnings[0] == (
        "The draft may be missing its last parts: the stream ended before the model said it "
        "was done."
    )


def test_a_plot_or_a_follow_up_cut_off_is_put_right_or_refused(tmp_path):
    from sealedlore.engine.plot_draft import PlotWishes
    from sealedlore.engine.prompt_texts import PLOT_EXAMPLE
    from tests.test_followup import HARSHER
    from tests.test_plot_draft import harbour, run, session_for

    session = session_for(harbour(), tmp_path, [])
    session.provider = cut_off([PLOT_EXAMPLE])
    draft, _ = run(session.draft_plot(PlotWishes()))
    assert len(session.provider.requests) == 2
    again = session.provider.requests[-1].messages[-1].text
    assert "The reply was cut off before its end: write the whole plot." in again
    assert any(note.startswith("The plot may be missing its last part") for note in draft.notes)

    session = session_for(harbour(), tmp_path / "b", [])
    session.provider = cut_off([HARSHER])
    world = session.story.world_bible
    with pytest.raises(ValueError, match="nothing of the reply was used"):
        run(session.follow_up_story("Harsher."))
    assert session.story.world_bible == world
