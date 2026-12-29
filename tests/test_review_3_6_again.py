"""What a second review found in the fixes of the first (tests named
test_review_3_6_*): each fails on 05309433 but where it says it is a guard."""

from __future__ import annotations

from pathlib import Path

import pytest

from sealedlore.models.story import Story
from sealedlore.storage.repository import (
    StoryBundle,
)
from sealedlore.storage.scenario import (
    bundle_from_scenario,
    read_scenario,
    scenario_bytes,
    scenario_from_bundle,
)
from tests.test_review_3_6_plots import story, swap

# --- 1: words the author took out, in the templates a swap keeps -----------------------

FARM = """---
title: The Farm
---
# World
John keeps REMOVE-ME in the barn.

# Characters
## John Reed
- role: player

John mends fences.
## Elena Ruiz
- role: player

A medic who trusts John.

# Opening
- location: The barn
- mode: as written

John waits for Elena.
"""


def shared(bundle) -> tuple[str, StoryBundle]:
    """The scenario file made of the story, and a story made from it."""
    raw = scenario_bytes(scenario_from_bundle(bundle))
    return raw.decode(), bundle_from_scenario(read_scenario(Path("f.json"), raw))


def test_words_taken_out_of_a_text_arent_shared_in_its_template():
    from sealedlore.models.character import Character

    bundle = story(FARM)
    swap(bundle, "John Reed", Character(name="Mae Hollis"))
    assert bundle.story.world_bible == "Mae keeps REMOVE-ME in the barn."
    bundle.story.world_bible = "A farm."
    raw, theirs = shared(bundle)
    assert "REMOVE-ME" not in raw
    # A text left as it was still follows whoever plays the part next.
    swap(theirs, "Mae Hollis", Character(name="Tom Vale"))
    assert theirs.story.setup.opening_text == "Tom waits for Elena."
    assert theirs.story.world_bible == "A farm."


@pytest.mark.parametrize("after", ["edited", "as it was"])
def test_a_shared_entry_brought_from_sillytavern_says_only_what_it_says_now(after: str):
    from sealedlore.models.character import Character
    from sealedlore.models.lore import lore_fingerprint
    from sealedlore.storage.tavern_lore import lore_from_book

    raw_entry = {
        "uid": 0,
        "key": ["REMOVE-KEY", "mill", "/mil+s/i"],
        "comment": "REMOVE-TITLE",
        "content": "REMOVE-TEXT",
        "order": 7,
    }
    (entry,) = lore_from_book({"entries": {"0": raw_entry}}).entries
    entry.condensed, entry.condensed_from = "REMOVE-SHORT", lore_fingerprint(entry.content)
    card = Character(name="Ada", summary="A miller.", condensed="REMOVE-CARD", condensed_from="old")
    before = entry.model_dump()
    if after == "edited":
        entry.content, entry.title, entry.keywords = "A mill.", "The mill", ["mill"]
    bundle = StoryBundle(story=Story(title="The Farm"), lore=[entry], cast=[card])
    raw, theirs = shared(bundle)
    assert "REMOVE-CARD" not in raw and card.condensed == "REMOVE-CARD"  # the story's own stays
    if after == "edited":
        assert "REMOVE" not in raw
        assert theirs.lore[0].tavern.fields == {
            **before["tavern"]["fields"],
            "key": ["mill", "/mil+s/i"],
            "comment": "The mill",
            "content": "A mill.",
        }
    else:
        assert {**theirs.lore[0].model_dump(), "embedding_hash": None} == before


def test_a_template_kept_by_an_edited_text_still_follows_the_part():
    """A guard: the words the author wrote since name whoever plays it now."""
    from sealedlore.models.character import Character

    bundle = story(FARM)
    swap(bundle, "John Reed", Character(name="Mae Hollis"))
    bundle.story.world_bible = "Mae sweeps the barn."
    _raw, theirs = shared(bundle)
    swap(theirs, "Mae Hollis", Character(name="Tom Vale"))
    assert theirs.story.world_bible == "Tom sweeps the barn."
