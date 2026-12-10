"""The check of a swapped part (engine/swap_review.py): what the model is
shown, its findings held to the texts they name, and the changes made."""

from __future__ import annotations

import json

from sealedlore.engine.plot_md import parse_plot_markdown
from sealedlore.engine.swap import swap_in
from sealedlore.engine.swap_review import (
    THE_STORY,
    YOUR_CHARACTER,
    apply_finding,
    build_swap_review_messages,
    parse_swap_review,
    shown_texts,
)
from sealedlore.models.character import Character
from sealedlore.storage.scenario import bundle_from_scenario
from tests.test_swap_gui import PLOT


def swapped():
    bundle = bundle_from_scenario(parse_plot_markdown(PLOT).scenario)
    elena = bundle.supporting.characters[0]
    record = swap_in(
        bundle, elena.id, Character(name="Grak", full_description="An orc who never healed anyone.")
    )
    return bundle, record, bundle.supporting.characters[0]


def reply(*findings) -> str:
    return "```json\n" + json.dumps({"findings": list(findings)}) + "\n```"


def test_the_model_sees_the_original_the_player_s_character_and_the_story_by_key():
    bundle, record, grak = swapped()
    messages = build_swap_review_messages(bundle, record.original, grak)
    asked = messages[1].parts[0].text
    assert '"name": "Elena Ruiz"' in asked and '"part": "your closest friend"' in asked
    assert '"you: description": "An orc who never healed anyone."' in asked
    assert "[world]" in asked and "[event Grak is taken: tell]" in asked
    # The world and the plot whole; another text only when it names them.
    shown = shown_texts(bundle, grak)
    assert "John: description" not in shown
    assert "the program has already changed the old name" in messages[0].parts[0].text.lower()


def test_findings_are_held_to_the_texts_they_name():
    bundle, _record, grak = swapped()
    text = reply(
        {
            "about": "The part is a healer.",
            "why": "medic",
            "fix": "your character",
            "edits": [
                {
                    "where": "you: description",
                    "old": "never healed anyone",
                    "new": "learned to heal",
                },
                # Not his card: refused for this kind of fix.
                {"where": "world", "old": "medic", "new": "healer"},
            ],
        },
        {
            "about": "Words for a woman become his.",
            "why": "she",
            "fix": "the story",
            "edits": [
                {"where": "event Grak is taken: tell", "old": "nowhere to be found", "new": "x"},
                {"where": "you: description", "old": "An orc", "new": "A troll"},
            ],
        },
        {"about": "", "fix": "the story", "edits": []},
        {"about": "Odd", "fix": "the moon", "edits": []},
    )
    review = parse_swap_review(text, bundle, grak)
    assert [f.fix for f in review.findings] == [YOUR_CHARACTER]
    assert review.findings[0].edits[0].new == "learned to heal"
    # Two edits of the wrong kind or not found, two findings unreadable.
    assert review.dropped == 5


def test_an_addition_to_their_card_and_a_change_to_the_story_are_made():
    bundle, _record, grak = swapped()
    text = reply(
        {
            "about": "a",
            "why": "b",
            "fix": "your character",
            "edits": [{"where": "you: description", "old": "", "new": "He can set a bone."}],
        },
        {
            "about": "c",
            "why": "d",
            "fix": "the story",
            "edits": [
                {
                    "where": "event Grak is taken: tell",
                    "old": "from the clinic",
                    "new": "from the war camp",
                }
            ],
        },
    )
    review = parse_swap_review(text, bundle, grak)
    assert len(review.findings) == 2
    assert apply_finding(bundle, grak, review.findings[0]) == []
    assert grak.full_description == "An orc who never healed anyone.\n\nHe can set a bone."
    assert apply_finding(bundle, grak, review.findings[1]) == []
    assert "from the war camp" in bundle.story.plot.events[0].tell
    # Made once: the words are no longer there to change again.
    assert apply_finding(bundle, grak, review.findings[1])[0].endswith(
        "no longer says “from the clinic”"
    )


def test_no_findings_is_a_review_with_none():
    bundle, _record, grak = swapped()
    review = parse_swap_review('{"findings": []}', bundle, grak)
    assert review.findings == [] and review.dropped == 0 and review.name == "Grak"
    assert THE_STORY == "the story"
