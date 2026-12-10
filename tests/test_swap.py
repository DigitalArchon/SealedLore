"""A player's own character in the place of one of the story's (engine/swap.py,
StorySession.swap_in): their card under the original's id, the original's
part kept, and every text that named the original naming them."""

from __future__ import annotations

from pathlib import Path

import pytest

from sealedlore.engine.plot_md import parse_plot_markdown
from sealedlore.engine.session import StorySession
from sealedlore.engine.swap import name_pairs, renamer, swap_in, swappable
from sealedlore.models.character import Character
from sealedlore.models.config import Config
from sealedlore.providers.mock import MockChatProvider
from sealedlore.storage.scenario import bundle_from_scenario, scenario_from_bundle
from tests.conftest import make_exchange

SAMPLES = Path(__file__).resolve().parents[1] / "SampleStories"


def doomsville():
    scenario = parse_plot_markdown((SAMPLES / "Doomsville.md").read_text(encoding="utf-8")).scenario
    return bundle_from_scenario(scenario)


def merrin() -> Character:
    return Character(
        name="Merrin Vale",
        full_description="A hedge wizard who talks to crows.",
        is_player_available=True,
        swappable=False,
        part="something else",
    )


def card(bundle, name: str) -> Character:
    return next(c for c in (*bundle.cast, *bundle.supporting.characters) if c.name == name)


def test_names_are_renamed_whole_by_their_parts_and_names_only():
    elena = Character(name="Captain Elena Ruiz", aliases=["Ellie", "the medic"])
    sister = Character(name="Rosa Ruiz")
    pairs = dict(name_pairs(elena, Character(name="Merrin Vale"), [sister]))
    # The title is no name; Ruiz is her sister's too; an epithet isn't a name.
    assert pairs == {"Captain Elena Ruiz": "Merrin Vale", "Elena": "Merrin", "Ellie": "Merrin"}
    rename = renamer(name_pairs(elena, Character(name="Merrin Vale"), [sister]))
    text = "Ellie said Elena's kit was Elenara's. Captain Elena Ruiz and Rosa Ruiz left."
    assert rename(text) == (
        "Merrin said Merrin's kit was Elenara's. Merrin Vale and Rosa Ruiz left."
    )
    # A new name that isn't a given name and a family name is said whole.
    unit = dict(name_pairs(Character(name="Elowen Thistledown"), Character(name="Unit K-7")))
    assert unit == {
        "Elowen Thistledown": "Unit K-7",
        "Elowen": "Unit K-7",
        "Thistledown": "Unit K-7",
    }
    # One pass: a new name is never renamed again.
    swap_back = renamer([("Merrin", "Elena"), ("Elena", "Merrin")])
    assert swap_back("Merrin and Elena") == "Elena and Merrin"


def test_whom_the_player_may_swap_follows_each_card():
    bundle = doomsville()
    names = [character.name for character, _supporting in swappable(bundle)]
    # Its playable characters, and the doctor it marks swappable.
    assert names == ["John", "Jane", "Ben", "Elena Ruiz"]


def test_a_swap_keeps_the_part_and_renames_the_story():
    bundle = doomsville()
    elena = card(bundle, "Elena Ruiz")
    texts_before = bundle.story.plot.model_dump_json()
    assert "Elena" in texts_before
    record = swap_in(bundle, elena.id, merrin())
    newcomer = card(bundle, "Merrin Vale")
    # The original's id, place and part; the player's card otherwise.
    assert newcomer.id == elena.id and bundle.cast.index(newcomer) == 5
    assert newcomer.plot_hidden and not newcomer.is_player_available
    assert newcomer.swappable is True and newcomer.part == "the town's doctor"
    assert newcomer.full_description == "A hedge wizard who talks to crows."
    # Every text of the plot that named her names him.
    plot = bundle.story.plot.model_dump_json()
    assert "Elena" not in plot and "Merrin" in plot
    assert record.original.name == "Elena Ruiz" and record.texts_changed > 0
    assert ("Elena Ruiz", "Merrin Vale") in record.renamed
    assert bundle.story.swaps == [record]
    # What the plot ties to her by id is untouched: who an event brings in.
    brought = {i for event in bundle.story.plot.events for i in event.brings}
    assert elena.id in brought


def test_a_supporting_card_keeps_its_place_on_the_roster():
    bundle = doomsville()
    friend = Character(name="Old Tom", swappable=True, part="your neighbour")
    bundle.supporting.characters.append(friend)
    bundle.story.setup.starting_scene.present_others.append("Old Tom")
    bundle.story.world_bible += "\n\nOld Tom keeps the next farm."
    swap_in(bundle, friend.id, merrin())
    assert bundle.story.setup.starting_scene.present_others == ["Merrin Vale"]
    assert "Merrin Vale keeps the next farm." in bundle.story.world_bible
    assert card(bundle, "Merrin Vale").part == "your neighbour"


def test_unknown_cards_raise_and_a_begun_story_refuses(tmp_path: Path):
    bundle = doomsville()
    with pytest.raises(KeyError):
        swap_in(bundle, "nobody", merrin())
    session = StorySession(
        bundle, Config(), MockChatProvider([]), root=tmp_path, learn_corrections=False
    )
    session.save = lambda: None
    john = card(bundle, "John")
    session.swap_in(john.id, merrin())
    assert card(bundle, "Merrin Vale").id == john.id
    bundle.nodes.extend(make_exchange(1))
    with pytest.raises(ValueError, match="before the story begins"):
        session.swap_in(card(bundle, "Jane").id, merrin())


def test_a_new_playthrough_keeps_the_swap_and_what_was_there():
    bundle = doomsville()
    swap_in(bundle, card(bundle, "John").id, merrin())
    again = bundle_from_scenario(scenario_from_bundle(bundle))
    assert card(again, "Merrin Vale").swaps()
    assert again.story.swaps[0].original.name == "John"


@pytest.mark.parametrize(
    ("old", "pairs"),
    [
        # A title is no name: Teodor is the given name, Vance the family name.
        ("Investigator Teodor Vance", [("Teodor", "Zed"), ("Vance", "Quorrow")]),
        # An epithet is no surname: "the Unbound" alone stays as it is.
        ("Calix the Unbound", [("Calix", "Zed")]),
        # One part after a title is a family name.
        ("Captain Thorne", [("Thorne", "Quorrow")]),
        # A middle name is left alone.
        ("Mary Jane Watson", [("Mary", "Zed"), ("Watson", "Quorrow")]),
    ],
)
def test_a_name_is_paired_given_for_given_and_family_for_family(old, pairs):
    found = name_pairs(Character(name=old), Character(name="Zed Quorrow"))
    assert found[0] == (old, "Zed Quorrow")
    assert sorted(found[1:]) == sorted(pairs)
