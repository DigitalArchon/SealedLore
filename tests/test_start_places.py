"""Where a story begins, chosen by the player of the places a plot offers (an
Opening's `location: one of …`; the author, Dec 11 2026): read, carried, and
the places not chosen left out of the story for good."""

from __future__ import annotations

from pathlib import Path

import pytest

from sealedlore.engine.plot_file import (
    check_plot_document,
    read_plot_document,
    render_plot_markdown,
)
from sealedlore.engine.plot_md import parse_plot_markdown
from sealedlore.engine.story_plot import apply_document, document_from_story
from sealedlore.models.plot_file import start_choice
from sealedlore.storage.scenario import bundle_from_scenario, fresh_playthrough

PLOT = """---
title: After the fall
---

# World
The cities fell. A few survive in the hills.

# Opening
- location: one of The cabin, The camp or The farmhouse

# Characters

## The survivor
- role: player

# Places

## The cabin
- keywords: cabin

A log cabin up a mountain, snowed in half the year.

## The camp

Tonight's camp: every night a new one.

## The farmhouse

The farm the survivor grew up on.

## The bandit camp
- hidden: yes

A hundred bandits and their slaves.

# Facts
- warned: no (yes, no)

# Events

## A warning
- trigger: the survivor travels for days
- reveals: The bandit camp
- tell: Someone on the road warns of the bandits.
"""


def titles(bundle, ids) -> list[str]:
    by_id = {entry.id: entry.title for entry in bundle.lore}
    return [by_id[i] for i in ids]


def test_the_opening_offers_its_places_the_first_by_default():
    parsed = parse_plot_markdown(PLOT)
    assert parsed.ok, parsed.problems
    scenario = parsed.scenario
    by_id = {entry.id: entry.title for entry in scenario.lore}
    assert [by_id[i] for i in scenario.start_places] == ["The cabin", "The camp", "The farmhouse"]
    assert by_id[scenario.start_place_id] == "The cabin"
    assert scenario.starting_scene.location == "The cabin"
    # The plot knows where it begins (a location of "PLAYER CHOICE" was nowhere).
    assert scenario.plot.start_place == "The cabin"


@pytest.mark.parametrize(
    ("location", "said"),
    [
        ("one of The cabin, The lighthouse", "“The lighthouse” isn't one of the file's places"),
        ("one of The cabin, The bandit camp", "The bandit camp is hidden"),
    ],
)
def test_a_start_that_is_no_place_or_a_hidden_one_is_an_error(location: str, said: str):
    parsed = parse_plot_markdown(
        PLOT.replace("one of The cabin, The camp or The farmhouse", location)
    )
    assert not parsed.ok and any(said in p.message for p in parsed.problems)


def test_one_place_is_no_choice():
    parsed = parse_plot_markdown(PLOT.replace(", The camp or The farmhouse", ""))
    assert parsed.ok and parsed.scenario.start_places == []
    assert parsed.scenario.starting_scene.location == "The cabin"
    assert any("fewer than two places" in p.message for p in parsed.problems)


def session_of(bundle, tmp_path: Path, estimator):
    from sealedlore.engine.session import StorySession
    from sealedlore.models.config import Config
    from sealedlore.providers.mock import MockChatProvider

    return StorySession(
        bundle,
        Config(),
        MockChatProvider([]),
        root=tmp_path,
        estimator=estimator,
        learn_corrections=False,
    )


def test_the_places_not_chosen_reach_no_model_and_are_never_brought_in(tmp_path, estimator):
    session = session_of(
        bundle_from_scenario(parse_plot_markdown(PLOT).scenario), tmp_path, estimator
    )
    camp = next(e.id for e in session.bundle.lore if e.title == "The camp")
    session.choose_start(camp)
    setup = session.story.setup
    assert setup.starting_scene.location == "The camp"
    assert session.story.scene.location == "The camp"
    assert session.story.plot.start_place == "The camp"
    visible = [e.title for e in session.visible_lore()]
    assert "The camp" in visible and "The cabin" not in visible and "The farmhouse" not in visible
    assert set(session.plot_places()) == {"The camp"}, "nor any hidden place"
    aside = set(titles(session.bundle, session.starts_set_aside()))
    assert aside == {"The cabin", "The farmhouse"}
    assert aside <= set(titles(session.bundle, session.hidden_ids()))


def test_choosing_is_for_before_the_story_begins_and_of_what_it_offers(tmp_path, estimator):
    session = session_of(
        bundle_from_scenario(parse_plot_markdown(PLOT).scenario), tmp_path, estimator
    )
    hidden = next(e.id for e in session.bundle.lore if e.title == "The bandit camp")
    with pytest.raises(ValueError, match="doesn't offer"):
        session.choose_start(hidden)


def test_a_restart_offers_the_choice_again_with_the_last_one_first(tmp_path, estimator):
    bundle = bundle_from_scenario(parse_plot_markdown(PLOT).scenario)
    session = session_of(bundle, tmp_path, estimator)
    farm = next(e.id for e in bundle.lore if e.title == "The farmhouse")
    session.choose_start(farm)
    again = fresh_playthrough(session.bundle, "Again")
    setup = again.story.setup
    assert titles(again, setup.start_places) == ["The cabin", "The camp", "The farmhouse"]
    assert titles(again, [setup.start_place_id]) == ["The farmhouse"]
    # Every one of them is in the new playthrough, to be chosen again.
    assert {"The cabin", "The camp", "The farmhouse"} <= {e.title for e in again.lore}


def test_the_file_reads_and_writes_the_choice_as_it_was():
    document = read_plot_document(PLOT).document
    assert start_choice(document.opening.location) == ["The cabin", "The camp", "The farmhouse"]
    rendered = render_plot_markdown(document).text
    assert "- location: one of The cabin, The camp or The farmhouse" in rendered
    assert not [p for p in check_plot_document(document)[1] if p.error]


def test_renaming_a_place_follows_into_the_choice():
    document = read_plot_document(PLOT).document
    document.rename_place("The camp", "The night camp")
    assert start_choice(document.opening.location) == [
        "The cabin",
        "The night camp",
        "The farmhouse",
    ]


def test_a_story_in_the_editor_offers_its_choice_the_chosen_first_and_keeps_it(tmp_path, estimator):
    bundle = bundle_from_scenario(parse_plot_markdown(PLOT).scenario)
    session = session_of(bundle, tmp_path, estimator)
    session.choose_start(next(e.id for e in bundle.lore if e.title == "The farmhouse"))
    document = document_from_story(bundle)
    assert start_choice(document.opening.location) == ["The farmhouse", "The cabin", "The camp"]
    before = document.model_copy(deep=True)
    document.opening.location = "one of The camp, The cabin"
    apply_document(document, bundle, before=before, read=lambda _file: None)
    setup = bundle.story.setup
    assert titles(bundle, setup.start_places) == ["The camp", "The cabin"]
    assert titles(bundle, [setup.start_place_id]) == ["The camp"]


def test_a_fixed_location_can_start_with_one_office():
    assert start_choice("One office above the station") is None


def test_an_empty_start_choice_needs_places_even_after_a_file_round_trip():
    source = PLOT.replace("one of The cabin, The camp or The farmhouse", "one of")
    errors = check_plot_document(read_plot_document(source).document)[1]
    assert any(p.error and "starting places" in p.message for p in errors)


def test_opening_choices_round_trip_without_facts_or_events():
    parsed = parse_plot_markdown(PLOT.split("## The bandit camp")[0])
    bundle = bundle_from_scenario(parsed.scenario)
    assert bundle.story.plot is None
    document = document_from_story(bundle, whole=True)
    again = parse_plot_markdown(render_plot_markdown(document).text)
    assert again.ok, again.problems
    assert len(again.scenario.start_places) == 3


def test_events_and_variant_locations_follow_the_chosen_start(tmp_path, estimator):
    source = (
        PLOT
        + """
## Meet the farmer
- at: The farmhouse
- tell: The farmer waves.

## Get warm
- tell: Light the fire.

### At home
- at: The cabin

### At camp
- at: The camp
"""
    )
    session = session_of(
        bundle_from_scenario(parse_plot_markdown(source).scenario), tmp_path, estimator
    )
    by_title = {e.title: e.id for e in session.bundle.lore}
    session.choose_start(by_title["The camp"])
    play = session.plot_in_play()
    assert "Meet the farmer" not in [e.title for e in play.events]
    assert [v.title for v in play.events[-1].variants] == ["At camp"]
    assert session._places_named("The farmhouse") == set()
    assert "log cabin" not in session._cards([by_title["The cabin"]])
    assert session._cards([by_title["The camp"]])
    session.choose_start(by_title["The farmhouse"])
    assert "Meet the farmer" in [e.title for e in session.plot_in_play().events]
    assert "Get warm" not in [e.title for e in session.plot_in_play().events]


def test_played_story_sends_only_its_chosen_start_to_the_plot_writer(tmp_path, estimator):
    from sealedlore.models.node import Node

    session = session_of(
        bundle_from_scenario(parse_plot_markdown(PLOT).scenario), tmp_path, estimator
    )
    session.choose_start(next(e.id for e in session.bundle.lore if e.title == "The camp"))
    session.nodes.append(Node(kind="assistant", speaker_id="narrator", content="It rains."))
    shown = document_from_story(session.bundle, for_model=True)
    assert shown.opening.location == "The camp"
    assert {"The cabin", "The farmhouse"}.isdisjoint(e.name for e in [*shown.places, *shown.lore])
    assert len(start_choice(document_from_story(session.bundle, whole=True).opening.location)) == 3


def test_scenario_with_missing_duplicate_and_hidden_choices_keeps_the_surviving_place():
    scenario = parse_plot_markdown(PLOT).scenario
    camp = next(e.id for e in scenario.lore if e.title == "The camp")
    hidden = next(e.id for e in scenario.lore if e.plot_hidden)
    scenario.start_places = ["gone", hidden, camp, camp]
    scenario.start_place_id = "gone"
    story = bundle_from_scenario(scenario).story
    assert story.setup.start_places == []
    assert story.setup.start_place_id is None
    assert story.scene.location == story.setup.starting_scene.location == "The camp"
    assert story.plot.start_place == "The camp"
