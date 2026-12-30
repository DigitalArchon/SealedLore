"""What a reading of the fixes for replies, listings and streams found (Dec 30
2026): the cases beside the ones those fixes covered. Each fails on d0c968b8
but where it says it is a guard."""

from __future__ import annotations

import json
import time

import pytest

from sealedlore.engine import jsonreply
from sealedlore.engine.jsonreply import extract_json
from sealedlore.engine.session import StorySession
from sealedlore.engine.tokens import TokenEstimator, fallback_counter
from sealedlore.models.lore import LoreEntry
from sealedlore.models.story_suggestion import StorySuggestion
from sealedlore.providers.mock import MockChatProvider
from sealedlore.storage import atomic
from sealedlore.storage.repository import StoryBundle
from tests.test_session import make_config, turn

# --- a reply of millions of empty lists -----------------------------------------------------

# More lists than anything from outside may hold (`outside_json`), in under
# four megabytes: a reply may be thirty-two.
LISTS = "[]," * (atomic.CONTAINERS_USUAL + 200_000)
WHOLE = '{"present": [' + LISTS + "1]}"


@pytest.mark.parametrize(
    "reply",
    [
        WHOLE,
        "```json\n" + WHOLE + "\n```",
        # Its last closer forgotten: put back, then read.
        WHOLE[:-1],
        # A reply that corrects itself means its last object.
        '{"present": []}\n\nWait, more came in. Corrected:\n' + WHOLE,
        "[" + LISTS + "1]",
    ],
    ids=["whole", "fenced", "a closer forgotten", "corrected", "a list"],
)
def test_a_reply_of_millions_of_empty_lists_is_refused_at_once(reply):
    """A model's reply of nothing but millions of empty lists was refused by
    the reader of JSON from outside, taken for a reply that needed repair,
    gone over a character at a time four more times, and then read all the
    same by the last repair's own decoder: seconds on the job's thread and
    hundreds of megabytes for a few megabytes of reply."""
    kind = list if reply.startswith("[") else dict
    began = time.process_time()
    with pytest.raises(ValueError, match="millions of lists or objects") as refused:
        extract_json(reply, kind, "scene object")
    took = time.process_time() - began
    # The plain-words refusal every caller shows, not the parser's own error.
    assert not isinstance(refused.value, json.JSONDecodeError)
    assert str(refused.value).startswith("the reply held millions of lists or objects")
    # Counted before anything reads it: thousandths of a second. Read, it
    # took two seconds and more.
    assert took < 1, f"{took:.1f} s"


def test_the_last_repair_reads_nothing_the_first_reading_would_refuse():
    """The repair for a reply that corrects itself reads with a decoder of
    its own, which counts nothing: handed a text of millions of lists it
    made every one of them."""
    assert jsonreply._last_whole(WHOLE, "{", dict) is None
    assert jsonreply._last_whole("[" + LISTS + "1]", "[", list) is None


def test_a_reply_of_many_lists_but_no_more_than_may_be_read_is_taken_as_before():
    """A guard: the count is the one JSON from outside is held to, far past
    any reply (a review of a thousand changes holds a few thousand), and
    what stays under it is read and repaired as it was."""
    many = ['{"kind": "lore_edit", "value": {"keywords": ["a", "b"]}}'] * 5_000
    reply = '{"summary": "s", "changes": [' + ", ".join(many) + "]}"
    assert len(extract_json(reply, dict, "review")["changes"]) == 5_000
    assert len(extract_json(reply[:-1], dict, "review")["changes"]) == 5_000  # a closer forgotten
    corrected = '{"changes": []}\nCorrected:\n' + reply
    assert len(extract_json(corrected, dict, "review")["changes"]) == 5_000
    # Brackets in what a reply says count as the reader from outside counts
    # them, and a reply's worth of them refuses nothing.
    prose = "[see {the} notes] " * 10_000
    assert extract_json(prose + '{"a": 1}', dict, "choice") == {"a": 1}


# --- suggestions beside lore that is only switched off --------------------------------------


def _session(tmp_path, story, cast, lore=()) -> StorySession:
    return StorySession(
        StoryBundle(story=story, cast=cast, lore=list(lore)),
        make_config(),
        MockChatProvider(),
        root=tmp_path,
        estimator=TokenEstimator(counter=fallback_counter),
        learn_corrections=False,
    )


def _sent(request) -> str:
    return "\n".join(part.text for message in request.messages for part in message.parts)


def _listed(request) -> list[str]:
    """The titles a reading is given: the lorebook's own, then what was
    suggested or turned down already."""
    asked = [message for message in request.messages if message.role == "user"]
    lines = "\n".join(part.text for message in asked for part in message.parts).splitlines()
    return [line for line in lines if line.startswith("- ")]


def test_lore_that_is_only_switched_off_takes_no_suggestion_out_of_what_was_suggested(
    tmp_path, story, cast
):
    """What the summarisation model is told was suggested or turned down
    already left out every title naming a card or an entry it isn't shown,
    and it isn't shown lore that is switched off: one entry "Harrow" with the
    keywords "the town" and "market", switched off, took "Market day" and
    "The town well" out of the list, and the model suggested them again at
    every reading."""
    off = LoreEntry(
        title="Harrow", content="A market town.", keywords=["the town", "market"], enabled=False
    )
    on = LoreEntry(title="The mill", content="Grinds.", keywords=["mill"])
    session = _session(tmp_path, story, cast, lore=[off, on])
    list(session.send(turn()))
    assert not session.hidden_ids() and not session.held_back_ids()
    session.story.story_suggestions.extend(
        [
            StorySuggestion(kind="lore_new", title="Market day", content="Every sixth day."),
            StorySuggestion(kind="lore_new", title="The town well", content="Dry."),
            StorySuggestion(kind="lore_new", title="The mill race", content="Fast."),
        ]
    )
    session.story.suggestions_declined.extend(
        ["lore:the market cross", "lore:the town watch", "lore:the weir"]
    )
    request = session.story_suggestion_request("They walked through the town to the market.")
    assert _listed(request) == [
        "- The mill",  # the lorebook's own titles: the entry switched off isn't among them
        "- Market day",
        "- The town well",
        "- The mill race",
        "- the market cross",
        "- the town watch",
        "- the weir",
    ]
    # The entry itself is shown to the reading no more than it was...
    assert "Harrow" not in _sent(request) and "A market town." not in _sent(request)
    # ...and a new entry may still not take its title.
    reply = {
        "lore_new": [
            {"title": "Harrow", "content": "A town with a market.", "why": "Named."},
            {"title": "The toll bridge", "content": "A penny a cart.", "why": "Crossed."},
        ]
    }
    found = session.take_story_suggestions(json.dumps(reply), session.path())
    assert [suggestion.title for suggestion in found] == ["The toll bridge"]


def test_lore_switched_off_and_held_back_too_is_still_named_to_no_model(tmp_path, story, cast):
    """A guard: what the author keeps back until they name it stays unsaid
    whether or not it is switched off as well."""
    kept = LoreEntry(title="The Grey Tithe", content="A tax.", until_mentioned=True, enabled=False)
    session = _session(tmp_path, story, cast, lore=[kept])
    list(session.send(turn()))
    assert kept.id in session.held_back_ids()
    session.story.story_suggestions.extend(
        [
            StorySuggestion(kind="lore_change", target_id=kept.id, title="The Grey Tithe"),
            StorySuggestion(kind="lore_new", title="Who pays the Grey Tithe", content="All."),
            StorySuggestion(kind="lore_new", title="The north gate", content="Barred."),
        ]
    )
    session.story.suggestions_declined.append("lore:the grey tithe's collector")
    request = session.story_suggestion_request("Serrik put his shoulder to the door.")
    assert "Tithe" not in _sent(request) and "tithe" not in _sent(request)
    assert _listed(request) == ["- The north gate"]
