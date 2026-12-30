"""What a reading of the fixes for replies, listings and streams found (Dec 30
2026): the cases beside the ones those fixes covered. Each fails on d0c968b8
but where it says it is a guard."""

from __future__ import annotations

import json
import time

import pytest

from sealedlore.engine import jsonreply
from sealedlore.engine.jsonreply import extract_json
from sealedlore.storage import atomic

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
