"""What a review by kind of fault found (Dec 30 2026), the part about replies
that come in a shape or a size nobody expects: each fails on 80d55912 but
where it says it is a guard."""

from __future__ import annotations

import base64
import hashlib
import json
import random
import re
import threading
import time
import tracemalloc
from types import SimpleNamespace

import httpx
import pytest

from sealedlore import threads
from sealedlore.engine import (
    authoring,
    jsonreply,
    picture_shapes,
    places,
    plot_draft,
    session_portraits,
)
from sealedlore.engine import portraits as card_pictures
from sealedlore.engine import session as session_module
from sealedlore.engine.authoring import parse_generated, parse_review, settings_view
from sealedlore.engine.card_fill import parse_card_fill
from sealedlore.engine.catalog import chat_models, model_info, short_count
from sealedlore.engine.director import NOT_YET, parse_gap
from sealedlore.engine.jsonreply import extract_json
from sealedlore.engine.plot_draft import read_reply, tidy_reply
from sealedlore.engine.plot_file import render_plot_markdown
from sealedlore.engine.portraits import fallback_prompt, parse_portrait_prompts
from sealedlore.engine.session import StorySession
from sealedlore.engine.tokens import TokenEstimator, fallback_counter
from sealedlore.engine.video_price import pictures_worth, quote_video, seedance_tokens
from sealedlore.messages import ContentPart, PromptMessage
from sealedlore.models.character import Character
from sealedlore.models.config import Config, ModelPrice, ModelReasoning, ProviderConfig
from sealedlore.models.lore import LoreEntry
from sealedlore.models.node import Usage
from sealedlore.models.story_suggestion import StorySuggestion
from sealedlore.models.supporting import CharacterSuggestion
from sealedlore.providers import images as picture_replies
from sealedlore.providers import streaming
from sealedlore.providers.base import ChatRequest, ProviderError, StreamCancelled, side_by_side
from sealedlore.providers.chutes_e2ee import listed_models
from sealedlore.providers.endpoints import EndpointsProvider
from sealedlore.providers.images import ImageModelInfo, build_image_payload, parse_image_models
from sealedlore.providers.mock import MockChatProvider
from sealedlore.providers.openai_compat import OpenAICompatibleProvider
from sealedlore.providers.streaming import read_lines
from sealedlore.providers.tee_price import Carried
from sealedlore.providers.tinfoil_direct import listing_entries
from sealedlore.providers.videos import (
    VideoModelInfo,
    VideoParam,
    _schema_param,
    parse_nanogpt_video_models,
    parse_openrouter_video_models,
)
from sealedlore.storage.archive import read_archive, write_archive
from sealedlore.storage.atomic import outside_json
from sealedlore.storage.repository import (
    CONFIG_LOCK,
    StoryBundle,
    load_config,
    load_story_bundle,
    read_api_log,
)
from tests.test_anthropic import provider_with as anthropic_with
from tests.test_authoring import DRAFT
from tests.test_background_archival import notices
from tests.test_background_archival import session as archiving  # noqa: F401
from tests.test_background_archival import turn as waiting_turn
from tests.test_images import PNG, image_client
from tests.test_plot_v2 import make_session as plot_session
from tests.test_plot_v2 import turn as ann_says
from tests.test_portraits import reply as portraits
from tests.test_portraits import session_on as doomsville
from tests.test_portraits import style_of, written
from tests.test_session import make_config, turn

# --- a reply in tiny pieces ------------------------------------------------------------


def _streamed(pieces) -> httpx.Response:
    client = httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, content=iter(pieces)))
    )
    return client.send(client.build_request("GET", "https://x.test/"), stream=True)


def _in_pieces(data: bytes, size: int) -> list[bytes]:
    return [data[i : i + size] for i in range(0, len(data), size)]


EVENT = b'data: {"choices":[{"delta":{"content":"ab"}}]}\n\n'


def _as_it_comes(data: bytes, size: int):
    """The pieces made as they are read, as a connection makes them."""
    return (data[i : i + size] for i in range(0, len(data), size))


def test_a_reply_sent_two_bytes_at_a_time_isnt_held_at_many_times_its_size():
    """An endpoint chooses the pieces its reply comes in, and each piece of a
    TEE reply was kept as it came: sent two bytes at a time, a reply was held
    at about 28 times its size, 0.9 GB for one of 32 MB."""
    data = EVENT * (160_000 // len(EVENT))
    carried = Carried()
    tracemalloc.start()
    try:
        lines = sum(1 for _line in read_lines(_streamed(_as_it_comes(data, 2)), carried))
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert lines == 2 * (len(data) // len(EVENT))
    assert carried.data == data and carried.hexdigest() == hashlib.sha256(data).hexdigest()
    assert peak < 4 * len(data), f"{peak / len(data):.0f} times the reply was held"


def test_a_long_line_sent_two_bytes_at_a_time_isnt_held_at_many_times_its_size():
    """The line not yet ended was kept as a list of the pieces it came in,
    so one long line sent the same way did the same to any model's reply."""
    data = b"data: " + b"x" * 100_000 + b"\n"
    tracemalloc.start()
    try:
        (line,) = read_lines(_streamed(_as_it_comes(data, 2)))
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert line == data[:-1].decode()
    # A few thousand loose pieces at most, whatever the line's length: a
    # quarter of a megabyte, which is most of this for a line so short.
    assert peak < 8 * len(data), f"{peak / len(data):.0f} times the line was held"


def test_a_very_long_line_in_small_pieces_still_costs_its_length(monkeypatch):
    """A guard: the pieces of a long line are made one a few thousand at a
    time, never the whole line again at each."""
    monkeypatch.setattr(streaming, "LINE_PIECES", 3)
    text = "data: " + "é–x" * 5000
    for size in (1, 2, 5, 64):
        (line,) = read_lines(_streamed(_in_pieces((text + "\r\n").encode(), size)))
        assert line == text


STREAM = (
    "\n\ndata: one\r\ndata: two\rdata: thrée\n\ndata: four\r\n\r\n\r\n\n\r"
    ": comment\n\r\ndata: five\r\r\r" + "data: " + "sïx " * 3000 + "\n\n\n\nlast"
).encode()


@pytest.mark.parametrize("gather", [1, 5, 64, 64 * 1024])
@pytest.mark.parametrize("size", [1, 2, 7, len(STREAM)])
def test_the_lines_and_the_hash_are_the_same_whatever_the_pieces(size, gather, monkeypatch):
    """A guard: gathered or not, joined or not, every line is as it was and
    the bytes hashed and kept are the stream's own, in order."""
    monkeypatch.setattr(streaming, "GATHER_BYTES", gather)
    monkeypatch.setattr(streaming, "LINE_PIECES", 4)
    whole = list(_streamed([STREAM]).iter_lines())
    expected = [line for index, line in enumerate(whole) if line or index == 0 or whole[index - 1]]
    digest, carried = hashlib.sha256(), Carried()
    assert list(read_lines(_streamed(_in_pieces(STREAM, size)), digest)) == expected
    assert list(read_lines(_streamed(_in_pieces(STREAM, size)), carried)) == expected
    assert digest.hexdigest() == carried.hexdigest() == hashlib.sha256(STREAM).hexdigest()
    assert carried.data == STREAM


class _Fed:
    """What a stream's reader was handed, in the order it came."""

    def __init__(self) -> None:
        self.data = b""

    def update(self, piece: bytes) -> None:
        assert isinstance(piece, bytes), "a piece is kept: never one that changes later"
        self.data += piece


class _Pieces:
    """A response of these pieces, which says how far it was read."""

    def __init__(self, pieces, fails_after: int | None = None) -> None:
        self.pieces, self.fails_after, self.taken = pieces, fails_after, 0

    def iter_bytes(self):
        for piece in self.pieces:
            if self.taken == self.fails_after:
                raise httpx.ReadError("the connection was lost")
            self.taken += 1
            yield piece


def test_what_was_gathered_is_handed_over_however_the_reading_ends(monkeypatch):
    """A guard: pieces waiting to be gathered reach the hash when the stream
    ends, when whoever reads it walks away, and when it fails."""
    pieces = _in_pieces(EVENT * 40, 3)
    # Read to its end.
    fed = _Fed()
    list(read_lines(_Pieces(pieces), fed))
    assert fed.data == b"".join(pieces)
    # Walked away from after a line: every piece taken from the stream is there.
    fed, response = _Fed(), _Pieces(pieces)
    lines = read_lines(response, fed)
    assert next(lines) == EVENT.decode().strip()
    lines.close()
    assert 0 < response.taken < len(pieces) and fed.data == b"".join(pieces[: response.taken])
    # The connection lost partway.
    fed, response = _Fed(), _Pieces(pieces, fails_after=50)
    with pytest.raises(httpx.ReadError):
        list(read_lines(response, fed))
    assert fed.data == b"".join(pieces[:50])
    # A line with no end, refused: the piece that was one too many is there too, as before.
    monkeypatch.setattr(streaming, "MAX_LINE_CHARS", 100)
    fed, response = _Fed(), _Pieces(_in_pieces(b"x" * 400, 3))
    with pytest.raises(ProviderError, match="a line of more than"):
        list(read_lines(response, fed))
    assert fed.data == b"x" * 3 * response.taken and response.taken == 34


def test_large_pieces_are_handed_on_as_they_are_and_in_order(monkeypatch):
    """A guard: a piece large enough is never copied, and what waited before
    it goes first."""
    monkeypatch.setattr(streaming, "GATHER_BYTES", 8)
    pieces = [b"ab", b"c" * 8, b"d" * 9, b"e", b"f", b"g" * 6, b"h", b"i" * 20, b"j"]
    handed: list[bytes] = []
    list(read_lines(_streamed(pieces), SimpleNamespace(update=handed.append)))
    assert handed == [b"ab", b"c" * 8, b"d" * 9, b"ef" + b"g" * 6, b"h", b"i" * 20, b"j"]
    carried = Carried()
    list(read_lines(_streamed(pieces), carried))
    assert carried.data == b"".join(pieces)


# --- a reply with a long run of blank lines ----------------------------------------------

PLOT = (
    "# Facts\n\n- alarm: no — whether the town is roused\n\n"
    "# Events\n\n## **The bell**\n- **pacing**: any time\n- **trigger:** Someone rings it.\n\n"
    "The bell rings.\n"
)


def _cpu(work) -> float:
    began = time.process_time()
    work()
    return time.process_time() - began


@pytest.mark.parametrize("pad", ["\n", " \n", "\t\n", " ", "\t", "\r", "\n\n- "])
def test_a_plot_padded_with_blank_lines_is_read_at_once(pad):
    """A model stuck writing newlines until its limit, or one that pads the
    end of a good plot with them: the plot's fence and bold settings were
    looked for from every blank line across all that followed, 3 s for 20,000
    newlines and four times that for each doubling, with Stop able only to
    let go of it."""
    run = pad * (60_000 // len(pad))
    for reply in (PLOT + run, run + PLOT, PLOT + run + "## Another\n\nIt rings again.\n", run):
        assert _cpu(lambda reply=reply: tidy_reply(reply)) < 1.0
    document = read_reply("```markdown\n" + PLOT + "```" + run).document
    assert [event.title for event in document.events] == ["The bell"]
    assert document.events[0].pacing == "any" and document.events[0].trigger == "Someone rings it."


@pytest.mark.parametrize("pad", ["\n", " \n", " ", "\t", "\r\n"])
def test_a_json_reply_with_a_long_run_of_blank_lines_is_read_at_once(pad):
    """Every JSON reply has its fence taken off first, and the closing fence
    was looked for from every space of a run of them: a second and a half for
    40,000 newlines inside a reply, four times that for each doubling."""
    run = pad * (120_000 // len(pad))
    replies = {
        '{"location": "The gate",' + run + '"situation": "x"}': {
            "location": "The gate",
            "situation": "x",
        },
        "Here it is:" + run + '{"location": "The gate"}': {"location": "The gate"},
        "```json\n" + run + '{"location": "The gate"}' + run + "```": {"location": "The gate"},
        '{"location": "The gate"}' + run + "Hope that helps.": {"location": "The gate"},
    }
    for reply, expected in replies.items():
        found: list = []
        took = _cpu(lambda reply=reply, found=found: found.append(extract_json(reply, dict, "s")))
        assert took < 1.0 and found == [expected]


# The patterns as they were, for what they took off.
_OLD_JSON_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)
_OLD_PLOT_FENCE = re.compile(r"^\s*(?:```|~~~)[\w-]*\s*$", re.MULTILINE)
_OLD_BOLD_KEY = re.compile(r"^(\s*[-*]\s+)\*\*([A-Za-z][A-Za-z _-]*?)(:?)\*\*(:?)", re.MULTILINE)


def test_a_json_replys_fence_comes_off_exactly_as_before():
    """A guard: for any text, what is left once the fence is off is what was
    left before."""
    chance = random.Random(31)
    pieces = ["```", "```json", "``", " ", "  ", "\n", "\n\n", "\t", "\r\n", "{", "}", '"a"']
    pieces += ["x", "json"]
    for _ in range(6000):
        text = "".join(chance.choice(pieces) for _ in range(chance.randint(0, 14)))
        assert jsonreply._FENCE.sub("", text) == _OLD_JSON_FENCE.sub("", text), repr(text)


def test_bold_settings_are_made_plain_exactly_as_before():
    """A guard: the same for a plot's settings written in bold."""
    chance = random.Random(32)
    pieces = ["- ", "* ", "-", "*", "**when**:", "**when:**", "**Three** crates", "**a b**"]
    pieces += [" ", "  ", "\n", "\n\n", "\t", "day 3", ":", "**", "\u00a0", "\r"]
    for _ in range(6000):
        text = "".join(chance.choice(pieces) for _ in range(chance.randint(0, 12)))
        old = _OLD_BOLD_KEY.sub(plot_draft._plain_key, text)
        assert plot_draft._BOLD_KEY.sub(plot_draft._plain_key, text) == old, repr(text)


def _old_tidy(text: str) -> str:
    text = _OLD_PLOT_FENCE.sub("", text.replace("\r\n", "\n"))
    text = _OLD_BOLD_KEY.sub(plot_draft._plain_key, text)
    return plot_draft._BOLD_HEADING.sub(r"\1 \2", text)


def _less_blank_lines(text: str) -> str:
    return re.sub(r"\n[^\S\n]*(?=\n)", "", text).strip()


@pytest.mark.parametrize(
    "reply",
    [
        "```markdown\n" + PLOT + "```",
        "```\n" + PLOT + "```\n",
        "Here is your plot.\n\n```markdown\n" + PLOT + "```\n\nI hope it suits the story.",
        "Here is your plot.\n\n   ```md\n\n" + PLOT + "\n  ```  \n",
        "~~~\n" + PLOT + "\n\n~~~\n\n",
        "\n\n```plot-file\r\n" + PLOT.replace("\n", "\r\n") + "```\r\n",
        PLOT + "\n```\n\n```\n" + "## Another\n- when: day 2\n\nIt rings again.\n",
        PLOT,
    ],
)
def test_a_plots_fence_comes_off_as_before_on_ordinary_replies(reply):
    """A guard: the fence a model wraps a plot in is taken off as it was,
    with spaces before it, a blank line before it or a name after it. Only
    the blank lines beside it stay where they were once taken with it, and
    the plot read from the reply is the same."""
    tidied = tidy_reply(reply)
    assert "```" not in tidied and "~~~" not in tidied
    assert _less_blank_lines(tidied) == _less_blank_lines(_old_tidy(reply))
    read = plot_draft.read_plot_document(tidied)
    was = plot_draft.read_plot_document(_old_tidy(reply))
    assert render_plot_markdown(read.document).text == render_plot_markdown(was.document).text
    assert read.problems == was.problems


def test_a_new_places_title_is_cut_from_a_location_with_a_long_gap_at_once():
    """A guard beside those: the same kind of pattern cut a new place's
    title from the scene's location, which a model writes."""
    gap = " " * 60_000
    found = []
    assert _cpu(lambda: found.append(places.place_title("the gate" + gap + "x"))) < 1.0
    assert found == ["The gate"]
    assert places.place_title("the old gate \u2014 at night") == "The old gate"
    assert places.place_title("  Main street,\n Hellsville") == "Main street"
    assert places.place_title("the gate" + gap + "- by the wall") == "The gate"
    old = re.compile(r"\s+[—–-]\s+|;|,\s")
    chance = random.Random(33)
    pieces = [" ", "  ", "\n", "-", "—", "–", ";", ",", "gate", "the", "x"]
    for _ in range(4000):
        text = "".join(chance.choice(pieces) for _ in range(chance.randint(0, 10)))
        # The title is what stands before the first cut.
        assert places._CUT.split(text, maxsplit=1)[0] == old.split(text, maxsplit=1)[0], repr(text)
        assert (
            places._CUT.split(text.strip(), maxsplit=1)[0]
            == (old.split(text.strip(), maxsplit=1)[0])
        ), repr(text)


# --- the repairs of a reply that isn't quite JSON -----------------------------------------


def _old_without_trailing_commas(text: str) -> str:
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
        elif char == "," and text[index + 1 :].lstrip()[:1] in ("}", "]"):
            continue
        out.append(char)
    return "".join(out)


def _old_escape_inner_quotes(text: str) -> str:
    out: list[str] = []
    in_string = escaped = False
    for index, char in enumerate(text):
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                rest = text[index + 1 :].lstrip()
                if rest and rest[0] not in ",}]:":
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


def test_the_repairs_of_a_reply_give_what_they_gave():
    """A guard: the two repairs, as they were written before, give the same
    text for any reply."""
    chance = random.Random(34)
    pieces = ["{", "}", "[", "]", ",", ",", '"', '"', "\\", ":", " ", "  ", "\n", "\t", "\r\n"]
    pieces += ["\u00a0", "\u2028", "\u3000", "\x1c", "\x85", "a", "1", "true", "é"]
    for _ in range(8000):
        text = "".join(chance.choice(pieces) for _ in range(chance.randint(0, 24)))
        assert jsonreply._without_trailing_commas(text) == _old_without_trailing_commas(text)
        assert jsonreply._escape_inner_quotes(text) == _old_escape_inner_quotes(text)
    # White space is what `str.lstrip` takes off, every character of it.
    for code in range(0x3100):
        char = chr(code)
        assert (jsonreply._SPACE.fullmatch(char) is not None) == (not char.strip()), hex(code)
    assert jsonreply._next(" \n\u2028\t}", 0) == "}" and jsonreply._next("x  ", 1) == ""


@pytest.mark.parametrize(
    ("reply", "kind"),
    [
        ('{"a": [1' + "," * 400_000 + "]}", None),
        ('{"a": [' + "1, " * 130_000 + "]}", dict),
        ('{"quote": "' + 'He said "no" and then "yes". ' * 14_000 + '"}', dict),
        ('{"a": "' + '" ' * 200_000 + '"}', dict),
    ],
    ids=["a run of commas", "a comma after every item", "dialogue unescaped", "quotation marks"],
)
def test_a_long_reply_that_needs_repair_is_read_in_time_by_its_length(reply, kind):
    """A comma or a quotation mark was judged by what follows it, looked for
    in a copy of all the rest of the reply: a run of 400,000 commas took four
    seconds and four times that for each doubling, and a reply may be 32 MB."""
    found = []

    def read() -> None:
        try:
            found.append(extract_json(reply, dict, "scene"))
        except ValueError:
            found.append(None)

    assert _cpu(read) < 2.0
    assert found[0] is None if kind is None else isinstance(found[0], kind)


# --- how deep a model's reply may nest ----------------------------------------------------


def _session(tmp_path, story, cast, lore=()) -> StorySession:
    return StorySession(
        StoryBundle(story=story, cast=cast, lore=list(lore)),
        make_config(),
        MockChatProvider(),
        root=tmp_path,
        estimator=TokenEstimator(counter=fallback_counter),
        learn_corrections=False,
    )


def _nested(levels: int):
    value: object = "x"
    for _ in range(levels):
        value = [value]
    return value


def test_a_review_nested_far_deeper_than_any_review_is_refused(tmp_path, story, cast):
    """A reply was held to the 200 levels a file from outside may nest, and
    a review's values are kept with the story some levels further down: one
    nested 194 deep was taken, and from then on every backup of the story
    was a file the app itself refused to read back."""
    session = _session(tmp_path, story, cast)
    list(session.send(turn()))
    reply = {
        "summary": "Colder.",
        "changes": [
            {
                "kind": "lore_add",
                "value": {"title": "The Calf", "content": "An island.", "keywords": _nested(194)},
                "reason": "r",
            },
            {"kind": "world", "value": "A colder world.", "reason": "r"},
        ],
    }
    session.provider = MockChatProvider([json.dumps(reply)])
    with pytest.raises(ValueError, match="the review was nested deeper than 20 levels"):
        session.review_settings("Too warm.", replies=0, model="x")
    assert session.bundle.reviews == []
    backup = tmp_path / "story.sealedlore.json"
    write_archive(backup, load_story_bundle(story.id, root=tmp_path), [])
    assert read_archive(backup)[0].story.id == story.id
    # A review as deep as one is asked for is taken as before.
    reply["changes"][0]["value"]["keywords"] = ["calf", "island"]
    reply["changes"].append(
        {
            "kind": "character_add",
            "value": {"name": "Ben Ward", "summary": "s", "skills": [{"name": "boats"}]},
            "reason": "r",
        }
    )
    session.provider = MockChatProvider([json.dumps(reply)])
    review = session.review_settings("Too warm.", replies=0, model="x")
    assert [change.kind for change in review.changes][:2] == ["lore_add", "world"]
    write_archive(backup, session.bundle, [])
    assert len(read_archive(backup)[0].reviews) == 1


def test_a_reply_may_nest_twenty_levels_and_no_more():
    """Whatever the reply is for: no shape that is asked for nests past
    seven. Counted in what is taken from the reply, so brackets in the words
    round it, or in an attempt the model gave up on, refuse nothing."""
    assert jsonreply.MAX_REPLY_NESTING == 20
    deepest = json.dumps({"a": _nested(19)})
    assert extract_json(deepest, dict, "scene") == {"a": _nested(19)}
    assert extract_json("[[[[ no, again:\n" * 30 + deepest, dict, "scene") == {"a": _nested(19)}
    shallow = json.dumps({"b": 1})
    for text in (
        json.dumps({"a": _nested(20)}),
        json.dumps({"a": _nested(20)})[:-1],  # its closer forgotten
        json.dumps({"a": _nested(20), "b": 1}).replace(', "b": 1', ', "b": 1,'),  # repaired
        json.dumps([{"a": _nested(19)}]),
        "Here: " + shallow + " and then " + json.dumps({"a": _nested(150)}) + "}",
    ):
        with pytest.raises(ValueError, match="the scene was nested deeper than 20 levels"):
            extract_json(text, list if text.startswith("[") else dict, "scene")
    # A reply that corrects itself means its last object, as before.
    corrected = "Here: " + json.dumps({"a": _nested(150)}) + " and then " + shallow + "}"
    assert extract_json(corrected, dict, "scene") == {"b": 1}
    with pytest.raises(ValueError, match="the scene was nested deeper than 200 levels"):
        extract_json(json.dumps({"a": _nested(300)}), dict, "scene")


# --- prompts for the cards' pictures ------------------------------------------------------


@pytest.mark.parametrize("value", [7, True, "John", 0.5, {"name": "John", "prompt": "A man."}])
def test_card_prompts_given_as_anything_but_a_list_are_no_prompts(value, tmp_path, monkeypatch):
    """Draw pictures for the cards…: a writer that answered {"portraits": 7}
    failed the whole job with "'int' object is not iterable", every row left
    empty, the prompts another call had written (and been paid for) with it."""
    monkeypatch.setattr(session_portraits, "PORTRAIT_BATCH", 1)
    odd = json.dumps({"portraits": value, "lore": value})
    session, provider = doomsville(tmp_path, [portraits(("John", "A tired man.")), odd])
    john, jane = session.without_pictures()[0]
    assert parse_portrait_prompts(odd, [john, jane]) == {}
    prompts, problem = session.write_card_prompts([john, jane])
    assert len(provider.payloads) == 2
    assert prompts[john.id] == written(session, "A tired man.")
    assert prompts[jane.id] == fallback_prompt(jane, image_style=style_of(session))
    assert problem == ("The prompt writer left out Jane: their prompts are built from their cards.")


def _unread(text, people, entries):
    """A reply the parser fails on in a way of its own, for one card."""
    if "tired woman" in text:
        raise RuntimeError("a shape nobody met")
    return parse_portrait_prompts(text, people, entries)


def test_a_call_for_card_prompts_that_fails_in_any_way_costs_only_its_own_cards(
    tmp_path, monkeypatch
):
    """Whatever goes wrong with one call is that call's: the prompts the
    others wrote stay, its own cards are built from their cards, and it is
    said (and kept in the log, to be found)."""
    monkeypatch.setattr(session_portraits, "PORTRAIT_BATCH", 1)
    monkeypatch.setattr(session_portraits, "parse_portrait_prompts", _unread)
    replies = [portraits(("Jane", "A tired woman.")), portraits(("John", "A tired man."))]
    session, provider = doomsville(tmp_path, replies)
    john, jane = session.without_pictures()[0]
    prompts, problem = session.write_card_prompts([jane, john])
    assert prompts[john.id] == written(session, "A tired man.")
    assert prompts[jane.id] == fallback_prompt(jane, image_style=style_of(session))
    assert problem == (
        "The prompt writer failed (RuntimeError: a shape nobody met): their prompts are "
        "built from their cards."
    )
    kinds = [entry["kind"] for entry in read_api_log(session.story.id, root=tmp_path)]
    assert kinds.count("portrait_prompt_response") == 2 and "side_call_error" in kinds


def test_the_second_line_of_card_prompts_never_ends_without_a_word(tmp_path, monkeypatch):
    """With two calls at a time, the same on the second line ended its
    thread: nothing was said but that the writer had left those cards out."""
    here = threading.current_thread()

    def unread_on_the_second_line(text, people, entries):
        if threading.current_thread() is not here:
            raise RuntimeError("a shape nobody met")
        return parse_portrait_prompts(text, people, entries)

    monkeypatch.setattr(session_portraits, "PORTRAIT_BATCH", 1)
    monkeypatch.setattr(session_portraits, "parse_portrait_prompts", unread_on_the_second_line)
    died: list[str] = []
    monkeypatch.setattr(threading, "excepthook", lambda args: died.append(repr(args.exc_value)))
    # Each answers for both: a call's reply is read for its own cards only.
    both = portraits(("John", "A tired man."), ("Jane", "A tired woman."))
    session, provider = doomsville(tmp_path, [both])
    other = MockChatProvider([both])
    # Each line has its call before the other's comes back: one card each.
    asked, taken = threading.Event(), threading.Event()
    first, second = provider.stream, other.stream

    def held(request):
        asked.set()
        assert taken.wait(30)
        return first(request)

    def taking(request):
        taken.set()
        assert asked.wait(30)
        return second(request)

    provider.stream, other.stream = held, taking
    provider.sibling = lambda: other
    john, jane = session.without_pictures()[0]
    prompts, problem = session.write_card_prompts([john, jane])
    assert died == []
    assert len(provider.payloads) == 1 and len(other.payloads) == 1
    theirs, ours = (john, jane) if "John" in json.dumps(other.payloads[0]) else (jane, john)
    assert prompts[theirs.id] == fallback_prompt(theirs, image_style=style_of(session))
    assert prompts[ours.id] == written(session, f"A tired {'man' if ours is john else 'woman'}.")
    assert problem and problem.startswith("The prompt writer failed (RuntimeError: a shape")


# --- a listing's numbers --------------------------------------------------------------------

# What a listing may write where a context length belongs: an unsigned 64-bit
# "no limit", 400 digits, one past what a signed 64-bit number holds, and the
# rest of what JSON can say.
NO_LENGTHS = [2**64 - 1, 10**400, 2**63, 10**9 + 1, -5, 0, True, 131072.5, "131072", None, [1]]


@pytest.mark.parametrize("odd", NO_LENGTHS, ids=lambda odd: repr(odd)[:24])
def test_a_context_length_that_cant_be_one_is_not_stated(odd):
    """One model listed with a context length of 18446744073709551615 (a
    server's "no limit"), or of 400 digits, and the model list couldn't be
    opened at all: for every endpoint, for as long as that one listed it."""
    entry = {"context_length": odd, "max_output_tokens": odd}
    info = model_info("m", {**entry, "top_provider": {"max_completion_tokens": odd}})
    assert info.context_length is None and info.max_output_tokens is None
    assert short_count(odd if isinstance(odd, int) else None) == ""
    # Chutes' list, Tinfoil's and Anthropic's copy the number: the same there.
    chute = "9ecb73cc-909b-5334-9cd8-74985945cff5"
    item = {"id": "Maker/Model-TEE", "chute_id": chute, "context_length": odd}
    (listed,) = listed_models({"data": [{**item, "max_output_length": odd}]}).values()
    assert "context_length" not in listed and "max_output_tokens" not in listed
    (listed,) = listing_entries({"data": [{"type": "chat", "id": "m", "context_window": odd}]})
    assert (
        "context_length"
        not in listing_entries({"data": [{"type": "chat", "id": "m", "context_window": odd}]})[
            listed
        ]
    )
    if isinstance(odd, float):
        return  # (httpx writes no such JSON; the others cover the reading)
    page = {"data": [{"id": "claude-x", "max_input_tokens": odd, "max_tokens": odd}]}
    reply = json.dumps(page).encode()
    provider = anthropic_with(lambda request: httpx.Response(200, content=reply))
    listing = provider.fetch_model_prices()
    assert listing["claude-x"].get("context_length") is None
    assert listing["claude-x"].get("max_output_tokens") is None
    info = chat_models(listing)["claude-x"]
    assert info.context_length is None and info.max_output_tokens is None


def test_a_real_context_length_is_read_as_before():
    """A guard."""
    info = model_info("m", {"context_length": 1_048_576, "max_output_tokens": 65_536})
    assert (info.context_length, info.max_output_tokens) == (1_048_576, 65_536)
    assert model_info("m", {"context_length": 10**9}).context_length == 10**9
    top = {"top_provider": {"max_completion_tokens": 8192}}
    assert model_info("m", top).max_output_tokens == 8192
    assert [short_count(n) for n in (None, 0, 512, 8192, 200_000, 1_048_576)] == [
        "",
        "",
        "512",
        "8k",
        "200k",
        "1M",
    ]
    chute = "9ecb73cc-909b-5334-9cd8-74985945cff5"
    item = {"id": "Maker/Model-TEE", "chute_id": chute, "context_length": 262144}
    (listed,) = listed_models({"data": [{**item, "max_output_length": 65536}]}).values()
    assert (listed["context_length"], listed["max_output_tokens"]) == (262144, 65536)
    tinfoil = listing_entries({"data": [{"type": "chat", "id": "m", "context_window": 131072}]})
    assert tinfoil["m"]["context_length"] == 131072
    page = {"data": [{"id": "claude-x", "max_input_tokens": 1_000_000, "max_tokens": 128_000}]}
    provider = anthropic_with(lambda request: httpx.Response(200, json=page))
    info = chat_models(provider.fetch_model_prices())["claude-x"]
    assert (info.context_length, info.max_output_tokens) == (1_000_000, 128_000)


# --- a picture model's listed sizes ---------------------------------------------------------

# What a listing may write where a size belongs, and no size can be read from.
NO_SIZES = [
    "²x²",
    "٣٢x٣٢",
    "１０２４x１０２４",
    "9" * 400 + "x1",
    "1x" + "9" * 400,
    "9" * 5000 + "x" + "9" * 5000,
    "1234567890123x1",
    "0x0",
    "5x0",
    "0x5",
    "1024x",
    "x",
    "1024x1024x3",
    "-1x-1",
    "1e3x1e3",
    "1024 x 1024",
    "nanxnan",
    "1k",
    "16:9",
    "",
]


def _sizes_read(model: ImageModelInfo, config: Config) -> list:
    """Every reader of a model's sizes, and what each made of them."""
    someone, somewhere = Character(name="Jane Moss"), LoreEntry(title="Hellsville", content="x")
    return [
        card_pictures.picture_size(model),
        card_pictures.picture_size(model, landscape=True),
        card_pictures.portrait_size(model),
        card_pictures.full_length_size(model),
        card_pictures.card_size(someone, model),
        card_pictures.card_size(someone, model, "full"),
        card_pictures.card_size(somewhere, model),
        card_pictures.size_like(model, 800, 1200),
        card_pictures.size_like(model, 1200, 800),
        places.place_size(model),
        [(s.key, s.width, s.height) for s in picture_shapes.picture_shapes(config)],
    ]


def _listed(*sizes: str) -> tuple[ImageModelInfo, Config]:
    params = {"resolutions": list(sizes), "max_input_images": 2}
    body = {"data": [{"id": "portrait-model", "name": "P", "supported_parameters": params}]}
    (model,) = parse_image_models(body)
    return model, Config(image_models=body["data"], portrait_model="portrait-model")


@pytest.mark.parametrize("odd", NO_SIZES, ids=lambda odd: repr(odd)[:14])
def test_a_listed_size_that_is_no_size_is_passed_over(odd):
    """A picture model listed with a size of "²x²" (a digit to `isdigit`,
    not to `int`), or of thousands of digits, and no picture could be added
    from disk at all: the shapes a picture is cropped to are read from the
    portrait model's sizes, and so are a portrait's, a place's and an edit's."""
    good = ["1024x1024", "1024x1536", "1536x1024", "832*1248", "1360x768"]
    assert _sizes_read(*_listed(odd, *good)) == _sizes_read(*_listed(*good))
    assert _sizes_read(*_listed(*good[:2], odd, *good[2:])) == _sizes_read(*_listed(*good))
    # Listed with nothing else: no fault either, and the shapes are the usual
    # ones, as for a model whose sizes are names ("1k").
    shapes = {key: (w, h) for key, w, h in _sizes_read(*_listed(odd))[-1]}
    for kind in (picture_shapes.PORTRAIT, picture_shapes.PICTURE):
        assert shapes[kind] == picture_shapes.FALLBACK[kind]
    assert picture_shapes.size_ratio(odd) is None


def test_listed_sizes_are_read_as_before():
    """A guard."""
    assert picture_shapes.size_ratio("1024x1536") == (2, 3)
    assert picture_shapes.size_ratio("1536*1024") == (3, 2)
    assert picture_shapes.size_ratio("123456789012x1") == (123456789012, 1)
    model, config = _listed("512x512", "1024x1024", "1024x1536", "832x1248", "1360x768", "2k")
    assert _sizes_read(model, config)[:10] == [
        "512x512",
        "1360x768",
        "1024x1536",
        "1024x1536",
        "1024x1536",
        "1024x1536",
        "1360x768",
        "1024x1536",
        "1360x768",
        "1360x768",
    ]
    shapes = {key: (w, h) for key, w, h in _sizes_read(model, config)[10]}
    assert shapes[picture_shapes.PORTRAIT] == (2, 3)
    assert shapes[picture_shapes.PICTURE] == (85, 48)


# --- a video model's listing ----------------------------------------------------------------


def _nano_video(params=None, pricing=None) -> VideoModelInfo:
    item = {
        "id": "odd-video",
        "name": "Odd",
        "capabilities": {"text_to_video": True},
        "supported_parameters": {
            "parameters": params
            or {
                "duration": {"type": "select", "options": ["5", "10"], "default": "5"},
                "resolution": {"type": "select", "options": ["480p"], "default": "480p"},
            }
        },
        "pricing": pricing or {"per_second_by_resolution": {"480p": 0.18}},
    }
    (model,) = parse_nanogpt_video_models(outside_json(json.dumps({"data": [item]})))
    return model


def _router_video(**more) -> VideoModelInfo:
    item = {
        "id": "odd-video",
        "name": "Odd",
        "supported_durations": [5],
        "supported_resolutions": ["720p"],
        "supported_aspect_ratios": ["16:9"],
        "pricing_skus": {"video_tokens": "0.000002"},
        **more,
    }
    (model,) = parse_openrouter_video_models(outside_json(json.dumps({"data": [item]})))
    return model


def _quoted(model: VideoModelInfo, **chosen):
    return quote_video(model, model.clean(chosen))


@pytest.mark.parametrize(
    "pricing",
    [
        {"per_second": -0.5, "default_duration": 5},
        {"per_second": 0.5, "default_duration": -5},
        {"per_second": 0.5, "default_duration": 1e300},
        {"per_video": 1e300},
        {"per_video": -3},
        {"per_video": 2_000_000},
        {"per_second_by_resolution": {"480p": -0.18}},
        {"per_duration": {"5": 1.0}, "audio_multiplier": -2.0},
        {"per_duration": {"5": -1.0}},
        {"per_resolution": {"480p": -1}},
        {"base_prices_by_resolution": {"480p": 1.0}, "duration_multipliers": {"5": -4}},
        {"base_prices_by_resolution": {"480p": 1.0}, "duration_multiplier": 1e300},
        {"base_price": 1.0, "base_duration": 5, "per_extra_second": -9e9},
        {"base_price": -1.0, "base_duration": 5, "per_extra_second": 0.1},
    ],
    ids=lambda pricing: json.dumps(pricing)[:44],
)
def test_a_video_is_never_priced_below_zero_or_past_all_sense(pricing):
    """A video model listed at $-0.50 a second was offered as "Generate
    video ($-2.50)", and one at 1e300 a video made a button of 322
    characters: a price that can be none is no price, and the dialog asks
    for an unknown one to be accepted."""
    params = {
        "duration": {"type": "select", "options": ["5", "10"], "default": "5"},
        "resolution": {"type": "select", "options": ["480p"], "default": "480p"},
        "generate_audio": {"type": "boolean", "default": True},
    }
    model = _nano_video(params=params, pricing=pricing)
    for chosen in ({}, {"duration": "10"}):
        quote = _quoted(model, **chosen)
        assert quote.amount is None or 0 <= quote.amount <= 1_000_000, quote
        if quote.amount is None:
            assert quote.basis and "$-" not in quote.basis


@pytest.mark.parametrize(
    "ratio", ["nan:1", "inf:1", "1:inf", "0:1", "-16:9", "1e300:1", "16:9:1", "wide", ":", "²:1"]
)
def test_an_aspect_ratio_that_is_none_gives_no_price(ratio):
    """Priced by tokens, a video's size is worked out from its aspect ratio:
    listed as nan:1 or inf:1, the video dialog couldn't be opened."""
    if ratio != "1e300:1":  # (two numbers, and a count of tokens no price comes of)
        assert seedance_tokens("720p", ratio, 5) is None
    model = _router_video(supported_aspect_ratios=[ratio])
    quote = _quoted(model)
    assert quote.amount is None and "can't read" in quote.basis
    # (The words are the ones a price the app can't read always had.)


def test_a_video_priced_in_a_way_that_is_read_costs_what_it_did():
    """A guard: the prices checked live are worked out as before."""
    model = _nano_video()
    assert _quoted(model).amount == pytest.approx(0.90)
    assert _quoted(model).basis == "$0.18 a second × 5 s"
    assert _quoted(model, duration="10").amount == pytest.approx(1.80)
    assert _quoted(_nano_video(pricing={"per_video": 0.35})).amount == 0.35
    audio = {"per_duration": {"5": 1.0}, "audio_multiplier": 2.0}
    params = {
        "duration": {"type": "select", "options": ["5"], "default": "5"},
        "generate_audio": {"type": "boolean", "default": True},
    }
    assert _quoted(_nano_video(params=params, pricing=audio)).amount == 2.0
    extra = {"base_price": 1.0, "base_duration": 5, "per_extra_second": 0.1}
    assert _quoted(_nano_video(pricing=extra), duration="10").amount == pytest.approx(1.5)
    tokens = seedance_tokens("720p", "16:9", 5)
    assert tokens == pytest.approx(1280 * 720 * 24 * 5 / 1024)
    quote = _quoted(_router_video())
    assert quote.amount == pytest.approx(0.000002 * tokens) and "video tokens" in quote.basis
    assert _quoted(_router_video(pricing_skus={"duration_seconds": "0.1"})).amount == 0.5
    assert _quoted(_router_video(pricing_skus={"duration_seconds": "-0.1"})).amount is None
    assert [pictures_worth(n) for n in (0.01, 0.9, 9.0)] == [1, 10, 100]


@pytest.mark.parametrize("odd", [float("nan"), float("inf"), -float("inf"), -4.0, 1e300, 10**400])
def test_what_a_video_is_worth_in_pictures_is_always_a_number(odd):
    """A guard: whatever amount reaches the comparison the dialog makes."""
    assert pictures_worth(odd) >= 1


def test_a_duration_that_is_no_number_is_no_duration():
    """A guard beside the sizes: a duration listed as "²" is a digit to
    `isdigit` and not to `int`."""
    params = {
        "duration": {"type": "select", "options": ["²", "5", "9" * 5000], "default": "5"},
        "resolution": {"type": "select", "options": ["480p"], "default": "480p"},
    }
    pricing = {"base_prices_by_resolution": {"480p": 1.0}, "duration_multiplier": 2}
    model = _nano_video(params=params, pricing=pricing)
    assert _quoted(model).amount == 1.0


def test_a_number_settings_default_that_is_no_number_is_not_set():
    """A number setting whose default has 400 digits was kept as it came,
    and the video dialog couldn't be opened for that model until another was
    chosen or the day-old listing was fetched again."""
    params = {
        "duration": {"type": "select", "options": ["5"], "default": "5"},
        "cfg": {"type": "number", "min": 0, "max": 1, "default": "BIG"},
        "steps": {"type": "integer", "min": 1, "max": 50, "default": 30},
        "strength": {"type": "number", "min": 0, "max": 1, "default": 0.5},
        "shift": {"type": "number", "default": "three"},
        "odd": {"type": "number", "default": [1]},
        "on": {"type": "number", "default": True},
        "text": {"type": "number", "default": "3"},
    }
    item = {"id": "odd-video", "supported_parameters": {"parameters": params}, "pricing": {}}
    text = json.dumps({"data": [item]}).replace('"BIG"', "9" * 400)
    (model,) = parse_nanogpt_video_models(outside_json(text))
    defaults = {param.key: param.default for param in model.params}
    assert defaults["cfg"] is None and defaults["shift"] is None
    assert defaults["odd"] is None and defaults["on"] is None
    # A number is kept as it is written: a whole one stays whole. So is one
    # written as text, which the dialog had always shown (it was dropped
    # here at first, and the box said "—"): its number is what goes.
    assert defaults["steps"] == 30 and type(defaults["steps"]) is int
    assert defaults["strength"] == 0.5 and defaults["text"] == "3"
    assert "cfg" not in model.defaults() and model.defaults()["steps"] == 30
    assert model.defaults()["text"] == 3
    # WaveSpeed's settings (a JSON schema) the same.
    for odd in (10**400, float("nan"), "seven", [7], True):
        assert _schema_param("cfg", {"type": "number", "default": odd}).default is None
        assert _schema_param("n", {"type": "integer", "default": odd}).default is None
    assert _schema_param("cfg", {"type": "number", "default": 7.5}).default == 7.5
    assert _schema_param("n", {"type": "integer", "default": 7}).default == 7
    assert _schema_param("n", {"type": "integer", "default": "7"}).default == "7"
    assert VideoParam("cfg", "Cfg", "number", default=None).allows(0.5)


# --- how many things one reply may add ------------------------------------------------------


def _name(index: int) -> str:
    """A name no other shares a word of."""
    one = "".join(chr(97 + (index // 26**k) % 26) for k in range(4))
    return f"{one.capitalize()}ren {one[::-1].capitalize()}ley"


def _people(count: int) -> str:
    return json.dumps(
        [{"name": _name(i), "aliases": [], "description": "A guard."} for i in range(count)]
    )


def test_a_scan_that_names_hundreds_keeps_so_many_and_says_so(tmp_path, story, cast):
    """Every name a scan for new characters gave was kept as a suggestion: a
    reply naming 50,000 people left 50,000 on the Cast board, 12 MB saved
    with the story, all named in each later scan's request and to be
    dismissed one at a time."""
    session = _session(tmp_path, story, cast)
    list(session.send(turn()))
    session.provider = MockChatProvider([_people(400)])
    (said,) = list(session.scan_recent())
    kept = session_module.SCAN_KEEPS
    assert len(session.character_suggestions) == kept == 50
    assert said.text.startswith(f"Found {kept} new character(s): {_name(0)}, ")
    assert said.text.endswith(
        " 350 more were left out: a scan suggests 50 at most, and no more once 500 are waiting."
    )
    assert len(load_story_bundle(story.id, root=tmp_path).supporting.suggestions) == kept
    # A scan that finds a few says nothing of the kind.
    session.provider = MockChatProvider([_people(403)[:-1] + ', {"name": "Corporal Patel"}]'])
    assert len(session.scan_for_characters(session.path())) == kept
    session.provider = MockChatProvider(['[{"name": "Dana Whitlock"}]'])
    (said,) = list(session.scan_recent())
    assert said.text == "Found 1 new character(s): Dana Whitlock."


def test_with_hundreds_suggested_already_no_scan_is_made(tmp_path, story, cast):
    """And they went on being added to, a call for each stretch archived,
    however many waited unlooked at."""
    session = _session(tmp_path, story, cast)
    list(session.send(turn()))
    most = session_module.SUGGESTED_MOST
    waiting = [CharacterSuggestion(name=_name(i)) for i in range(most - 3)]
    session.bundle.supporting.suggestions.extend(waiting)
    # Room for three more: three of what a scan finds are kept.
    session.provider = MockChatProvider([_people(most + 20)])
    assert len(session.scan_for_characters(session.path())) == 3
    assert len(session.character_suggestions) == most
    # Full: neither asked for after an archive, nor at the author's word.
    session.provider = MockChatProvider(["[]"])
    assert list(session.suggest_characters_after_archive(session.path())) == []
    with pytest.raises(ValueError, match="500 suggested characters are waiting already"):
        list(session.scan_recent())
    assert session.provider.requests == []
    # A card asked for by name is still written from the story, and theirs.
    session.provider = MockChatProvider(
        ['[{"name": "Sergeant Hale", "description": "Keeps the gate."}, {"name": "Lucy Park"}]']
    )
    card, filled = session.card_for("Sergeant Hale")
    assert filled and card.summary == "Keeps the gate." and card in session.supporting
    assert len(session.character_suggestions) == most


def test_the_scan_beside_the_chapters_keeps_no_more_either(archiving):  # noqa: F811
    """The same on the path a story takes by itself: the scan made in the
    background as chapters are written."""
    session = archiving
    background = session.provider.background
    answered = background.complete

    def complete(request):
        text, completed = answered(request)
        return (_people(300), completed) if background.calls[-1] == "scan" else (text, completed)

    background.complete = complete
    list(session.send(waiting_turn()))
    job = session._archive_job
    assert job is not None and job.done.wait(5) and job.scan is not None
    session.story.defaults.context_token_budget = int(
        session.assemble(waiting_turn()).full_total * 0.9
    )
    said = notices(session.send(waiting_turn()))
    assert len(session.character_suggestions) == session_module.SCAN_KEEPS
    (found,) = [text for text in said if text.startswith("New characters to consider")]
    assert found.endswith(
        " 250 more were left out: a scan suggests 50 at most, and no more once 500 are waiting."
    )


def test_with_hundreds_suggested_already_no_scan_is_started_beside_the_chapters(
    archiving,  # noqa: F811
):
    session = archiving
    session.bundle.supporting.suggestions.extend(
        CharacterSuggestion(name=_name(i)) for i in range(session_module.SUGGESTED_MOST)
    )
    list(session.send(waiting_turn()))
    job = session._archive_job
    assert job is not None and job.done.wait(5) and job.scan is None
    assert "scan" not in session.provider.background.calls
    assert "summary" in session.provider.background.calls


def test_a_draft_sets_up_only_so_many_of_each():
    """A draft's cast, supporting characters and lore were read however many
    the reply held: a cast of 50,000 became 50,000 cards in the system
    block's making."""
    draft = json.loads(json.dumps(DRAFT))
    draft["cast"] = [{"name": _name(i), "summary": "One of many."} for i in range(400)]
    draft["supporting"] = [{"name": _name(1000 + i), "summary": "s"} for i in range(400)]
    draft["lore"] = [{"title": f"Place {i}", "content": "c"} for i in range(900)]
    draft["play_as"] = _name(0)
    draft["starting_scene"]["present"] = [_name(i) for i in range(400)]
    draft["starting_scene"]["nearby"] = [{"name": _name(5000 + i)} for i in range(400)]
    scenario, warnings = parse_generated(json.dumps(draft))
    assert len(scenario.cast) == authoring.DRAFT_CAST_MOST == 50
    assert len(scenario.supporting) == authoring.DRAFT_SUPPORTING_MOST == 100
    assert len(scenario.lore) == authoring.DRAFT_LORE_MOST == 300
    assert "left out 350 more of the cast: 50 at most are taken" in warnings
    assert "left out 300 more supporting characters: 100 at most are taken" in warnings
    assert "left out 600 more lore entries: 300 at most are taken" in warnings
    assert "left out 250 more names in the starting scene: 150 at most are taken" in warnings
    assert "left out 250 more people near the starting scene: 150 at most are taken" in warnings
    assert len(warnings) < 320, "a warning for what was left out, not one for each"
    # A draft of ordinary size is read as it was.
    scenario, warnings = parse_generated(json.dumps(DRAFT))
    assert [c.name for c in scenario.cast] == ["Jane Moss", "John Carver"]
    assert not any("at most" in warning for warning in warnings)


def test_a_review_proposes_only_so_many_changes(tmp_path, story, cast):
    """A review of 50,000 changes took seconds to read, and each was then a
    row of the dialog."""
    session = _session(tmp_path, story, cast)
    change = {"kind": "style", "field": "notes", "value": "More talk.", "reason": "r"}
    reply = {
        "summary": "Talk more.",
        "changes": [change | {"value": f"Note {i}."} for i in range(1500)],
        "cannot_fix": [f"Nothing changes thing {i}." for i in range(1500)],
        "app_findings": [{"problem": f"Problem {i}."} for i in range(1500)],
    }
    review = parse_review(json.dumps(reply), session.bundle)
    # (A thousand of each: a hundred, as it was at first, is within reach of
    # an honest review of a lorebook of a few hundred entries.)
    most = authoring.REVIEW_CHANGES_MOST
    assert len(review.changes) == most == 1_000 and review.changes[-1].value == "Note 999."
    assert len(review.app_findings) == authoring.REVIEW_NOTES_MOST == 1_000
    assert len(review.cannot_fix) == 1_003
    assert review.cannot_fix[-3:] == [
        "The review left out 500 more notes: 1,000 at most are taken.",
        "The review left out 500 more findings about SealedLore: 1,000 at most are taken.",
        "The review left out 500 more proposed changes: 1,000 at most are taken.",
    ]
    # One of ordinary size is taken whole, with nothing said.
    reply = {"summary": "s", "changes": [change] * 3, "cannot_fix": ["A note."]}
    review = parse_review(json.dumps(reply), session.bundle)
    assert len(review.changes) == 3 and review.cannot_fix == ["A note."]


def _pictures(count: int, cost: float | None = 0.09) -> httpx.Response:
    one = {"b64_json": base64.b64encode(PNG).decode()}
    body: dict = {"created": 1, "data": [one] * count}
    if cost is not None:
        body["cost"] = cost
    return httpx.Response(200, json=body)


@pytest.mark.parametrize(("asked", "came"), [(1, 33), (2, 500), (4, 5000)])
def test_no_more_pictures_are_kept_than_any_model_makes_at_once(asked, came):
    """Every picture in a reply was kept, however many it held: an endpoint
    that answered one request with thousands had them all put in the story.
    (Held at first to the number asked for, which dropped without a word
    what a model that answers one request with a set of four had charged
    for: the limit is the number no model makes, whatever was asked.)"""
    most = picture_replies.PICTURES_MOST
    client = image_client(lambda request: _pictures(came))
    reply = client.generate(build_image_payload("m", "A lantern.", "1k", asked, []))
    assert len(reply.images) == most and reply.images[0] == PNG
    assert reply.cost == 0.09 and not reply.problem
    assert reply.raw[picture_replies.LEFT_OUT] == came - most == reply.left_out
    # Up to that many are taken as they come: those asked for, fewer, more.
    for count in (asked, 1, asked + 3, most):
        client = image_client(lambda request, count=count: _pictures(count))
        reply = client.generate(build_image_payload("m", "A lantern.", "1k", asked, []))
        assert len(reply.images) == count and picture_replies.LEFT_OUT not in reply.raw


def test_links_to_more_pictures_than_any_model_makes_are_not_all_fetched():
    """A guard: whoever answered, no reply's pictures are fetched past a
    number no model makes at once."""
    fetched = []

    def handler(request):
        fetched.append(str(request.url))
        return httpx.Response(200, content=PNG)

    client = image_client(handler)
    links = [f"https://pictures.example/{i}.png" for i in range(500)]
    reply = client._gathered(links, {"id": "p"}, 0.5)
    assert len(reply.images) == len(fetched) == picture_replies.PICTURES_MOST == 32
    assert reply.raw == {"id": "p", picture_replies.LEFT_OUT: 468}


# --- a value that isn't the text it should be -----------------------------------------------


def test_an_account_that_isnt_text_is_no_account():
    """An account of a skipped-over event that came back as a list or an
    object was kept as Python writes one ("['He left at dawn.']"), and told
    to the storyteller so."""
    reply = {
        "accounts": [
            {"event": "raid", "account": ["He left at dawn.", "  Nobody saw  him go. "]},
            {"event": "flood", "account": {"text": "The river rose."}},
            {"event": "fire", "account": [{"text": "The barn burned."}]},
            {"event": "frost", "account": ["The frost came.", 7]},
            {"event": "feast", "account": 7},
            {"event": "fair", "account": True},
            {"event": "thaw", "account": "The thaw\ncame early."},
            {"event": "bell", "not_yet": True},
        ]
    }
    ids = ["raid", "flood", "fire", "frost", "feast", "fair", "thaw", "bell"]
    assert parse_gap(json.dumps(reply), ids) == {
        # Sentences given one by one are the account; anything else is none,
        # as if the reply had left the event out.
        "raid": "He left at dawn. Nobody saw him go.",
        "thaw": "The thaw came early.",
        "bell": NOT_YET,
    }


def test_a_profiles_field_that_isnt_text_is_not_shown_as_python_writes_it():
    """Write with AI: a field given as a list of objects was offered to the
    author as "{'line': 'Hello.'}"."""
    reply = {
        "name": "Ruth Calder",
        "aliases": ["Ruthie", {"name": "the smuggler"}, " Cal "],
        "examples": [{"line": "Hello."}, "<START>", "Ruth: Not here."],
        "description": {"text": "A smuggler."},
        "personality": [{"trait": "wary"}],
        "voice": True,
        "summary": 26,
    }
    fields = parse_card_fill(json.dumps(reply)).fields
    assert fields == {
        "name": "Ruth Calder",
        "aliases": "Ruthie, Cal",
        "examples": "<START>\nRuth: Not here.",
        "summary": "26",
    }
    with pytest.raises(ValueError, match="held no profile"):
        parse_card_fill(json.dumps({"description": [{"text": "A smuggler."}]}))


# --- a Stop before a provider's other lines exist -------------------------------------------

ANSWER = (
    b'data: {"id":"x","choices":[{"delta":{"content":"{}"},"finish_reason":"stop"}]}\n\n'
    b"data: [DONE]\n\n"
)


class _Line(OpenAICompatibleProvider):
    """A client whose requests, and its siblings', are answered here and counted."""

    arrived: list[str]

    def __init__(self, config: ProviderConfig, arrived: list[str] | None = None) -> None:
        self.arrived = [] if arrived is None else arrived

        def answer(request: httpx.Request) -> httpx.Response:
            self.arrived.append(request.url.path)
            return httpx.Response(200, content=ANSWER)

        super().__init__(config, client=httpx.Client(transport=httpx.MockTransport(answer)))

    def _twin(self) -> _Line:
        return _Line(self.config, self.arrived)


def _asked(line) -> str:
    message = PromptMessage(role="user", parts=(ContentPart(text="hello"),))
    try:
        text, _completed = line.complete(ChatRequest(model="m", messages=[message]))
    except StreamCancelled:
        return "stopped"
    return f"answered {text}"


def _endpoint() -> ProviderConfig:
    return ProviderConfig(name="local", base_url="https://chat.example/v1", api_key="k", model="m")


def test_a_stop_before_a_clients_other_lines_exist_reaches_them():
    """The reads after a passage go out side by side on a client and its
    siblings, made the first time they are asked for. A Stop pressed just
    before stopped the first read only: the second and third were sent and
    paid for, and the job waited for them with nothing left to stop them."""
    first = _Line(_endpoint())
    first.cancel()  # Stop, on the window's thread
    lines = side_by_side(first, 3)  # the job's thread, a moment later
    assert len(lines) == 3
    assert [_asked(line) for line in lines] == ["stopped"] * 3
    assert first.arrived == []
    # The next job begins with every line clear, as it always did.
    first.reset_cancel()
    assert [_asked(line) for line in lines] == ["answered {}"] * 3
    assert len(first.arrived) == 3
    # And a Stop with the lines there reaches each, as before.
    first.cancel()
    assert [_asked(line) for line in lines] == ["stopped"] * 3
    first.reset_cancel()
    # A client for work in the background is nobody's to stop: a Stop of the
    # turn, standing as it is made, doesn't stop it.
    first.cancel()
    assert _asked(first.detached()) == "answered {}"


def test_a_stop_before_the_other_lines_of_all_the_endpoints_exist_reaches_them():
    """The same through the provider the app plays on, which hands each
    request to its endpoint's client."""
    arrived: list[str] = []
    config = Config(providers=[_endpoint()], active_provider_name="local")
    provider = EndpointsProvider(config, make=lambda settings: _Line(settings, arrived))
    provider.cancel()
    lines = side_by_side(provider, 3)
    assert len(lines) == 3
    assert [_asked(line) for line in lines] == ["stopped"] * 3
    assert arrived == []
    provider.reset_cancel()
    assert [_asked(line) for line in lines] == ["answered {}"] * 3
    assert len(arrived) == 3
    provider.cancel()
    assert [_asked(line) for line in lines] == ["stopped"] * 3
    assert _asked(provider.detached()) == "answered {}"
    assert len(arrived) == 4


# --- the settings' lock on the window's thread ----------------------------------------------


class _SaveHeldUp:
    """Another thread's save of the settings, held up by the disk or the
    keychain: it has the settings' lock until told to go on."""

    def __init__(self) -> None:
        self.holding, self.release = threading.Event(), threading.Event()
        self.thread = threading.Thread(target=self._hold)

    def _hold(self) -> None:
        with CONFIG_LOCK:
            self.holding.set()
            self.release.wait(8)  # (only a failing test waits it out)

    def __enter__(self) -> _SaveHeldUp:
        self.thread.start()
        assert self.holding.wait(10)
        return self

    def __exit__(self, *exc) -> None:
        self.release.set()
        self.thread.join()

    @property
    def still_held(self) -> bool:
        return self.thread.is_alive() and not self.release.is_set()


def _learning(tmp_path, story, cast) -> StorySession:
    """A session that has read the endpoint's lists, with models whose price
    and facts the settings don't hold yet."""
    session = _session(tmp_path, story, cast)
    session._save_config()
    session._listed_prices = {
        name: ModelPrice(prompt=1.0, completion=2.0) for name in ("new/model", "other/model")
    }
    session._listed = {name: ModelReasoning() for name in ("new/model", "other/model")}
    return session


def test_the_windows_thread_never_waits_long_for_the_settings_lock(
    tmp_path, story, cast, monkeypatch
):
    """A price or a model's facts learned on the window's thread (it adopts
    chapters written again and condensed cards on its polls, and closes a
    story) were put in the settings behind another thread's save with no
    limit: with that save held up by the disk or the keychain, the window
    stood still for as long as it took. Its own saves give up after a
    second."""
    session = _learning(tmp_path, story, cast)
    monkeypatch.setattr(threads, "_window", threading.get_ident())
    monkeypatch.setattr(session_module, "WINDOW_SAVE_SECONDS", 0.05)
    spent = Usage(prompt_tokens=1_000_000, completion_tokens=500_000)
    with _SaveHeldUp() as save:
        priced = session.priced(spent, "new/model")
        facts = session.side_params("new/model")
        session._save_config()
        assert save.still_held, "none of the three waited for the save to end"
        # What was learned is used and kept, in memory.
        assert priced.cost == pytest.approx(2.0) and facts is not None
        assert session.config.model_prices["new/model"].prompt == 1.0
        assert "new/model" in session.config.model_reasoning
        assert "new/model" not in load_config(tmp_path).model_prices
    # And the next save of the settings has it.
    session._save_config()
    saved = load_config(tmp_path)
    assert "new/model" in saved.model_prices and "new/model" in saved.model_reasoning


def test_off_the_windows_thread_what_is_learned_waits_for_the_save_as_before(
    tmp_path, story, cast, monkeypatch
):
    """A guard: a job's thread waits for the save before it, and saves."""
    session = _learning(tmp_path, story, cast)
    monkeypatch.setattr(threads, "_window", None)
    spent = Usage(prompt_tokens=1_000_000, completion_tokens=500_000)
    done = threading.Event()

    def on_a_jobs_thread() -> None:
        session.priced(spent, "other/model")
        session.side_params("other/model")
        done.set()

    job = threading.Thread(target=on_a_jobs_thread)
    with _SaveHeldUp() as save:
        job.start()
        # Nothing shows that a thread is waiting but that it hasn't gone on.
        assert not done.wait(0.3) and save.still_held
        assert "other/model" not in session.config.model_prices
    assert done.wait(10)
    job.join()
    saved = load_config(tmp_path)
    assert "other/model" in saved.model_prices and "other/model" in saved.model_reasoning


# --- suggestions that name what the plot is hiding again ------------------------------------


def _sent(request) -> str:
    return "\n".join(part.text for message in request.messages for part in message.parts)


def test_a_waiting_suggestion_about_someone_hidden_again_is_named_to_no_model(tmp_path):
    """An event brought Mara in and the story suggested changes about her;
    the turns were then taken back to before she came, so the plot hides her
    again. Her name still went to the summarisation model, under what was
    already suggested or turned down, and to the review, in what is waiting."""
    session = plot_session(tmp_path, ["One."], suggest_story_changes=True)
    mara = session.character_by_name("Mara")
    cellar = next(entry for entry in session.bundle.lore if entry.title == "The Cellar")
    mill = next(entry for entry in session.bundle.lore if entry.title == "The Mill")
    list(session.send(ann_says(session, "I wait by the fire.")))
    assert {mara.id, cellar.id} <= session.hidden_ids()
    session.story.story_suggestions.extend(
        [
            StorySuggestion(kind="card_change", target_id=mara.id, title="Mara", content="Limps."),
            StorySuggestion(kind="lore_new", title="Mara's ledger", content="Debts."),
            StorySuggestion(kind="lore_change", target_id=cellar.id, title="The Cellar"),
            StorySuggestion(kind="lore_new", title="Under the cellar", content="A well."),
            StorySuggestion(kind="lore_change", target_id=mill.id, title="The Mill", content="x"),
            StorySuggestion(kind="lore_new", title="The grain road", content="North."),
        ]
    )
    session.story.suggestions_declined.extend(
        ["lore:mara's knife", "lore:the cellar door", "lore:the millrace"]
    )

    def told() -> tuple[str, str]:
        """What the summarisation model is told was suggested already, and
        what the review is told is waiting."""
        reader = _sent(session.story_suggestion_request("Ann sat by the fire at the mill."))
        session.provider = MockChatProvider(['{"summary": "s", "changes": []}'])
        session.review_settings("Too slow.", replies=0, model="x")
        return reader, _sent(session.provider.requests[-1])

    def waiting() -> list[str]:
        view = settings_view(session.bundle, hidden_ids=session.hidden_ids(), path=session.path())
        return view["playthrough"]["suggestions_waiting"]

    reader, review = told()
    assert "Mara" not in reader and "ledger" not in reader
    assert "Cellar" not in reader and "cellar" not in reader
    assert "- The Mill\n- The grain road\n- the millrace" in reader
    # (The review's own instructions have a Mara of their own, in an example.)
    for words in ("card change: Mara", "Mara's ledger", "The Cellar", "Under the cellar"):
        assert words not in review
    assert '"lore change: The Mill"' in review and '"lore new: The grain road"' in review
    assert waiting() == ["lore change: The Mill", "lore new: The grain road"]
    # Nothing is taken from the story: all six still wait for the author...
    assert len(session.story_suggestions) == 6 and len(session.story.suggestions_declined) == 3
    # ...and where the story has brought them in, they are named again.
    session.bring_in(mara.id)
    session.bring_in(cellar.id)
    reader, review = told()
    for title in ("- Mara\n", "- Mara's ledger", "- The Cellar", "- Under the cellar"):
        assert title in reader
    assert "- mara's knife" in reader and "- the cellar door" in reader
    assert '"card change: Mara"' in review and '"lore change: The Cellar"' in review
    assert len(waiting()) == 6


def test_a_suggestion_about_lore_held_back_until_mentioned_waits_unsaid(tmp_path, story, cast):
    """The same for lore the author keeps back until they name it: the
    summarisation model isn't told its title in what was suggested."""
    kept = LoreEntry(title="The Grey Tithe", content="A tax.", until_mentioned=True)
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
    reader = _sent(session.story_suggestion_request("Serrik put his shoulder to the door."))
    assert "Tithe" not in reader and "- The north gate" in reader
    # Named by the author, it is no longer kept back, nor the suggestions.
    list(session.send(turn("I ask who collects the Grey Tithe.")))
    reader = _sent(session.story_suggestion_request("Serrik put his shoulder to the door."))
    assert "- The Grey Tithe" in reader and "- Who pays the Grey Tithe" in reader
