"""Reading JSON out of a model's reply.

Models asked for "JSON and nothing else" still wrap it in code fences or put
a sentence in front of it. Take the outermost object or array and parse that;
anything else is a plain-words ValueError the caller can show as a notice.

Four repairs, all from live replies (GLM 5.3). Dialogue copied into a
"quote" arrives with its quotation marks unescaped; a mark inside a string
that isn't followed by what can come after a string's end is taken as part
of it. A comma before a closing brace or bracket is dropped. A bracket the
reply forgot to close is closed (`_balanced`: GLM 5.3 Flash's furnishing
of a deck ended "]]}" for "]}]}", and the deck was refused whole; the other
refusal in those 11 decks broke off inside a string, which no repair should
guess at, and is asked for again). And a reply that corrects itself
("Wait — the scene moved. Corrected:" and a second object) means its last
object.
That one is tried last: looking for whole objects in a reply that failed to
parse finds the ones nested in it, and a scene read ending
'"scene_closed": {...},\n}' was taken for its scene_closed alone, the move
and the departure lost without a word.
"""

from __future__ import annotations

import json
import re
from typing import Any

from sealedlore.storage.atomic import (
    CONTAINERS_USUAL,
    MAX_NESTING,
    NestedTooDeep,
    TooManyItems,
    nests_deeper,
    outside_json,
    whole_characters,
)

# How deep what is taken from a reply may nest. No shape any prompt asks for
# nests past seven (a review's change that adds a character with skills); a
# file from outside may nest to MAX_NESTING, and what a reply gives is kept in
# files of our own some levels further down: a review's value nested 194 deep
# was taken and kept with the story, and from then on every backup of the
# story was one the app refused to read back.
MAX_REPLY_NESTING = 20

# The fence a reply is wrapped in. A closing one is taken with the white space
# before it, and that is looked for only from where a run of white space
# begins (`(?<!\s)`): looked for from every space of the run, a reply with
# 40,000 newlines in it took a second and a half, and four times that for each
# doubling. What comes off is the same for every text.
_FENCE = re.compile(r"^```(?:json)?\s*|(?:(?<!\s)\s*)?```$", re.MULTILINE)
_CLOSER = {"{": "}", "[": "]"}
# The most closers a reply may have left off its end for `_balanced` to add
# them: more is a reply cut short, not one that slipped.
MAX_MISSING = 2
# What may follow the quotation mark that closes a JSON string.
_AFTER_STRING = frozenset(",}]:")
# White space, as `str.lstrip` takes it off: matched from a place in the text.
_SPACE = re.compile(r"\s*")


def extract_json(text: str, kind: type[dict] | type[list], what: str) -> Any:
    """The reply's outermost JSON object (`dict`) or array (`list`).

    `what` names the thing expected ("list of characters") for the error.
    What is taken nests no deeper than MAX_REPLY_NESTING: counted in the
    value itself, whichever repair read it, so brackets in the words round it
    refuse nothing.
    """
    data = _extracted(text, kind, what)
    if nests_deeper(data, MAX_REPLY_NESTING):
        raise ValueError(f"the {what} was nested deeper than {MAX_REPLY_NESTING} levels")
    return data


def _extracted(text: str, kind: type[dict] | type[list], what: str) -> Any:
    opener, closer = ("{", "}") if kind is dict else ("[", "]")
    if _holds_too_many(text):
        # Before anything below looks at it: the fence, the depth and every
        # repair read a reply a character at a time, and the last repair
        # parses with a decoder of its own. A reply of four million empty
        # lists was refused by `outside_json`, taken for one that needed
        # repair, gone over four times more and then read all the same: ten
        # seconds and 400 MB for 12 MB of reply.
        raise ValueError(_too_many(what))
    cleaned = _FENCE.sub("", text.strip())
    if _nests_past(cleaned, MAX_NESTING):
        # Before any of the repairs below parses it: one reads its last whole
        # value with a decoder of its own, which reads any depth.
        raise ValueError(f"the {what} was nested deeper than {MAX_NESTING} levels")
    start, end = cleaned.find(opener), cleaned.rfind(closer)
    if start < 0:
        raise ValueError(f"the reply held no {what}")
    if end < start:  # its one closer forgotten
        data = _closed(cleaned[start:])
        if not isinstance(data, kind):
            raise ValueError(f"the reply held no {what}")
        return data
    span = cleaned[start : end + 1]
    try:
        data = outside_json(span)
    except TooManyItems as exc:
        # The reply's refusal, not a slip to repair: every repair would be
        # refused the same way, after going over all of it.
        raise ValueError(_too_many(what)) from exc
    except NestedTooDeep as exc:
        raise ValueError(f"the {what} was nested deeper than {MAX_NESTING} levels") from exc
    except json.JSONDecodeError as exc:
        data = _repaired(span)
        if data is None:
            data = _closed(cleaned[start:])
        if data is None:
            data = _last_whole(cleaned, opener, kind)
        if data is None:
            raise ValueError(f"the {what} wasn't valid JSON ({exc.msg})") from exc
    if not isinstance(data, kind):
        raise ValueError(f"the reply held no {what}")
    return data


def _holds_too_many(text: str) -> bool:
    """Whether the text holds more lists and objects than `outside_json`
    reads of anything from outside, counted as it counts them: in the text,
    brackets inside strings and in the words round the value too. No reply
    comes near (a review of a thousand changes holds a few thousand)."""
    if len(text) <= CONTAINERS_USUAL:
        return False  # each takes a character at least
    return text.count("[") + text.count("{") > CONTAINERS_USUAL


def _too_many(what: str) -> str:
    return f"the reply held millions of lists or objects, far more than any {what} holds"


def _nests_past(text: str, limit: int) -> bool:
    """Whether brackets outside strings nest past `limit` anywhere in the
    text: read once, as the model wrote it, before anything parses it."""
    depth = 0
    in_string = escaped = False
    for char in text:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char in "{[":
            depth += 1
            if depth > limit:
                return True
        elif char in "}]":
            depth = max(depth - 1, 0)
    return False


def _repaired(span: str) -> Any:
    """The span parsed after the repairs that keep it one value, or None."""
    for fixed in (
        _without_trailing_commas(span),
        _escape_inner_quotes(span),
        _without_trailing_commas(_escape_inner_quotes(span)),
    ):
        try:
            return outside_json(fixed)
        except json.JSONDecodeError:
            continue
    return None


def _closed(text: str) -> Any:
    """The value parsed once its forgotten closers are put back, with the
    other repairs if they are needed too, or None."""
    balanced = _balanced(text)
    if balanced is None:
        return None
    data = _parses(balanced)
    return data if data is not None else _repaired(balanced)


def _parses(text: str) -> Any:
    try:
        return outside_json(text)
    except json.JSONDecodeError:
        return None


def _balanced(text: str) -> str | None:
    """The first value in `text` with the closers it forgot put back: a
    closer that skips an open object or array closes that first, and what is
    still open at the end is closed. None when nothing was missing, when
    anything but white space follows the value (a reply that corrects itself
    is `_last_whole`'s), when a closer matches nothing open, or when the
    reply looks cut short (it stops inside a string, not on a closer, or
    with more than MAX_MISSING still open)."""
    out: list[str] = []
    stack: list[str] = []
    in_string = escaped = False
    repaired = False
    for index, char in enumerate(text):
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            out.append(char)
            continue
        if char == '"':
            in_string = True
        elif char in _CLOSER:
            stack.append(_CLOSER[char])
        elif char in "}]":
            if char not in stack:
                return None
            while stack[-1] != char:
                out.append(stack.pop())
                repaired = True
            stack.pop()
            out.append(char)
            if not stack:
                if text[index + 1 :].strip():
                    return None
                return "".join(out) if repaired else None
            continue
        out.append(char)
    tail = text.rstrip()
    if in_string or not stack or len(stack) > MAX_MISSING or tail[-1:] not in ("}", "]"):
        return None
    return "".join(out).rstrip() + "".join(reversed(stack))


def _without_trailing_commas(text: str) -> str:
    """Commas before a closing brace or bracket dropped, outside strings."""
    out: list[str] = []
    in_string = escaped = False
    for index, char in enumerate(text):
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char == "," and _next(text, index + 1) in ("}", "]"):
            continue
        out.append(char)
    return "".join(out)


def _next(text: str, index: int) -> str:
    """The first character from `index` on that isn't white space, or "" when
    there is none: looked at where it stands. Taken from a copy of the rest
    of the reply with its white space stripped, as it once was at every comma
    and every quotation mark, a repair took time by the square of the reply's
    length: seconds for a few hundred kilobytes, hours for what may be read."""
    at = _SPACE.match(text, index).end()
    return text[at : at + 1]


# The most the last repair spends on openers that begin no JSON, in
# characters json goes back over to say where each failed (about a second).
REPAIR_WORK = 4_000_000_000


def _last_whole(text: str, opener: str, kind: type) -> Any:
    """The last complete top-level value of `kind` in the text, if any parse.
    Nothing is read of a text `outside_json` would refuse for what it holds:
    the decoder here is json's own, which counts nothing.

    Nothing either of a text whose openers that begin no JSON cost more than
    `REPAIR_WORK`: json says where each failed by counting the lines from the
    start of the text, so the time went by the square of the reply (prose of
    2 MB with a bracketed aside every few words, which no model writes and an
    endpoint can send, held the job's thread for half a minute, out of Stop's
    reach)."""
    if _holds_too_many(text):
        return None
    decoder = json.JSONDecoder()
    found: Any = None
    spent = 0
    position = text.find(opener)
    while position >= 0:
        try:
            value, stop = decoder.raw_decode(text, position)
        except ValueError:
            # Not JSON from here; or a whole number of more digits than
            # Python reads, which json says with a bare ValueError.
            spent += position
            if spent > REPAIR_WORK:
                return None
            position = text.find(opener, position + 1)
            continue
        if isinstance(value, kind):
            found = value
        position = text.find(opener, stop)
    # A model's "\ud83d" is a lone surrogate, which nothing can save.
    return whole_characters(found)


def _escape_inner_quotes(text: str) -> str:
    out: list[str] = []
    in_string = escaped = False
    for index, char in enumerate(text):
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                after = _next(text, index + 1)
                if after and after not in _AFTER_STRING:
                    out.append('\\"')
                    continue
                in_string = False
            elif char == "\n":
                out.append("\\n")
                continue
        elif char == '"':
            in_string = True
        out.append(char)
    return "".join(out)
