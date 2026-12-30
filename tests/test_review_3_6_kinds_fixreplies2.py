"""What a reading of the fixes for replies, listings and streams found (Dec 30
2026): the cases beside the ones those fixes covered. Each fails on d0c968b8
but where it says it is a guard."""

from __future__ import annotations

import base64
import json
import time

import httpx
import pytest

from sealedlore.call_log import CALLS
from sealedlore.engine import authoring, jsonreply
from sealedlore.engine.authoring import parse_review
from sealedlore.engine.images import ImageRequest, run_image_request
from sealedlore.engine.jsonreply import extract_json
from sealedlore.engine.portraits import fallback_prompt, parse_portrait_prompts
from sealedlore.engine.session import StorySession
from sealedlore.engine.tokens import TokenEstimator, fallback_counter
from sealedlore.models.character import Character
from sealedlore.models.lore import LoreEntry
from sealedlore.models.story_suggestion import StorySuggestion
from sealedlore.providers import images as picture_replies
from sealedlore.providers.images import build_image_payload
from sealedlore.providers.mock import MockChatProvider
from sealedlore.providers.videos import (
    FrameInputs,
    VideoModelInfo,
    VideoParam,
    _schema_param,
    build_video_payload,
    parse_nanogpt_video_models,
)
from sealedlore.storage import atomic
from sealedlore.storage.repository import StoryBundle, read_api_log
from tests.test_images import PNG, image_client
from tests.test_images import saved as saved_story  # noqa: F401
from tests.test_portraits import session_on as doomsville
from tests.test_portraits import style_of, written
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


# --- a video model's number settings --------------------------------------------------------

DURATION = VideoParam("duration", "Duration", "select", (("5", "5 seconds"),), default="5")
NAN, INFINITY = float("nan"), float("inf")


def _video(*params: VideoParam, api: str = "nanogpt") -> VideoModelInfo:
    return VideoModelInfo(id="odd-video", name="Odd", api=api, params=(DURATION, *params))


def _sent_with(model: VideoModelInfo, **chosen) -> dict:
    """The request for what was chosen, less the model and the prompt."""
    payload = build_video_payload(model, "p", model.clean(chosen), FrameInputs())
    return {key: value for key, value in payload.items() if key not in ("model", "prompt")}


@pytest.mark.parametrize(
    "default",
    [10**400, NAN, INFINITY, -INFINITY, "five", "nan", "1e999", [5], {"a": 1}, True, -0.5, 7, "7"],
    ids=lambda default: repr(default)[:14],
)
def test_a_number_settings_default_it_doesnt_allow_is_never_sent(default):
    """A number setting whose listed default is no number, or is outside the
    setting's own lowest and highest, is shown as not set, and was sent all
    the same: what is sent starts from every listed default, checked by
    nothing, so the price and the approval were for a request without it."""
    cfg = VideoParam("cfg", "Cfg", "number", default=default, minimum=0.0, maximum=1.0)
    model = _video(cfg)
    assert "cfg" not in model.defaults()
    assert model.clean({"duration": "5"}) == {"duration": "5"}
    assert _sent_with(model, duration="5") == {"duration": "5"}
    # What the author then chooses is sent, as before.
    assert _sent_with(model, cfg=0.25) == {"duration": "5", "cfg": 0.25}


@pytest.mark.parametrize(
    "default",
    [10**400, NAN, INFINITY, "five", [5], True],
    ids=lambda default: repr(default)[:14],
)
def test_a_default_that_is_no_number_is_not_sent_for_a_setting_with_no_limits_either(default):
    """A setting that lists no lowest and highest allowed anything that
    compares with a number: an infinity, a whole number of 400 digits."""
    shift = VideoParam("shift", "Shift", "number", default=default)
    assert not shift.allows(default)
    assert _sent_with(_video(shift), duration="5") == {"duration": "5"}


@pytest.mark.parametrize(
    ("listed", "read"),
    [
        (0.5, 0.5),
        (1, 1),
        (0, 0),
        ("0.5", 0.5),
        ("1", 1),
        (" 0.25 ", 0.25),
        ("+1", 1),
        ("1e-05", 1e-05),
    ],
    ids=lambda value: repr(value),
)
def test_a_number_settings_default_it_allows_goes_as_the_number_it_states(listed, read):
    """A guard for a number; for one written as text, as a listing kept by
    an earlier version may hold it, the number read from it goes, and a
    whole one stays whole."""
    cfg = VideoParam("cfg", "Cfg", "number", default=listed, minimum=0.0, maximum=1.0)
    default = _video(cfg).defaults()["cfg"]
    assert default == read and type(default) is type(read)
    assert _sent_with(_video(cfg), duration="5") == {"duration": "5", "cfg": read}
    # With no limits listed.
    assert _video(VideoParam("cfg", "Cfg", "number", default=listed)).defaults()["cfg"] == read


def test_limits_kept_as_text_are_read_as_the_dialog_reads_them():
    """A kept listing's lowest and highest written as text: the dialog set
    its box by them, and choosing a value there raised (a number compared
    with text) as the request's settings were made."""
    cfg = VideoParam("cfg", "Cfg", "number", default="0.5", minimum="0", maximum="1")
    assert cfg.allows(0.5) and cfg.allows(1) and not cfg.allows(1.5) and not cfg.allows(-0.1)
    assert _sent_with(_video(cfg), cfg=0.75) == {"duration": "5", "cfg": 0.75}
    assert _sent_with(_video(cfg), cfg=7) == {"duration": "5", "cfg": 0.5}


def test_the_other_settings_defaults_go_as_they_did():
    """A guard: a choice's default and a switch's are what their controls
    show, and are sent as listed."""
    ratio = VideoParam("aspect_ratio", "Aspect ratio", "select", (("16:9", "16:9"),), "16:9")
    sound = VideoParam("generate_audio", "Generate audio", "switch", default=True)
    words = VideoParam("negative_prompt", "Negative prompt", "text", default="blurry")
    seed = VideoParam("seed", "Seed", "number", minimum=0)
    model = _video(ratio, sound, words, seed)
    assert model.defaults() == {
        "duration": "5",
        "aspect_ratio": "16:9",
        "generate_audio": True,
        "negative_prompt": "blurry",
    }
    assert model.clean({"generate_audio": False, "seed": 7})["seed"] == 7


def _nano_video(params: dict) -> VideoModelInfo:
    item = {"id": "odd-video", "supported_parameters": {"parameters": params}, "pricing": {}}
    (model,) = parse_nanogpt_video_models(atomic.outside_json(json.dumps({"data": [item]})))
    return model


def test_a_listing_that_writes_its_numbers_as_text_keeps_them():
    """A number setting's default written as text ("7", "2.5") was dropped
    as the listing was read, where the video dialog had shown it: the box
    said "—" for a setting the listing gives a default."""
    model = _nano_video(
        {
            "duration": {"type": "select", "options": ["5"], "default": "5"},
            "cfg": {"type": "number", "min": 0, "max": 10, "default": "7"},
            "shift": {"type": "number", "default": "2.5"},
            "steps": {"type": "integer", "min": "1", "max": "50", "default": "30"},
            "strength": {"type": "number", "min": 0, "max": 1, "default": 0.5},
        }
    )
    assert model.defaults() == {
        "duration": "5",
        "cfg": 7,
        "shift": 2.5,
        "steps": 30,
        "strength": 0.5,
    }
    assert [type(model.defaults()[key]) for key in ("cfg", "shift", "steps")] == [int, float, int]
    # Its lowest and highest are read the same way.
    steps = model.param("steps")
    assert (steps.minimum, steps.maximum) == (1.0, 50.0)
    assert steps.allows(50) and not steps.allows(51)
    # WaveSpeed's settings (a JSON schema) the same.
    assert _schema_param("cfg", {"type": "number", "default": "7"}).default == "7"
    assert _schema_param("n", {"type": "integer", "default": " 7 "}).default == " 7 "
    seconds = {"type": "integer", "minimum": "4", "maximum": "6", "default": "5"}
    duration = _schema_param("duration", seconds)
    assert [value for value, _ in duration.options] == ["4", "5", "6"] and duration.default == "5"


@pytest.mark.parametrize(
    "text",
    [
        "nan",
        "NaN",
        "inf",
        "-inf",
        "Infinity",
        "1e999",
        "-1e999",
        "9" * 400,
        "0x10",
        "1_000",
        "\u0967\u0968",  # digits to float() and to str.isdigit, and not ASCII
        "\u00b2",
        "7 seconds",
        "1,5",
        "1.2.3",
        "e5",
        ".",
        "+",
        "",
        "   ",
        "0." + "0" * 60 + "1",
    ],
    ids=lambda text: repr(text)[:16],
)
def test_text_that_is_no_number_is_no_default(text):
    """Only a plain decimal number of a few dozen characters is read from
    text: never NaN, an infinity, or one too large to be a number."""
    model = _nano_video({"cfg": {"type": "number", "min": text, "max": text, "default": text}})
    cfg = model.param("cfg")
    assert (cfg.default, cfg.minimum, cfg.maximum) == (None, None, None)
    assert model.defaults() == {}
    assert _schema_param("cfg", {"type": "number", "default": text}).default is None
    # Nor from a listing kept from before, which is read back as it was kept.
    kept = VideoParam("cfg", "Cfg", "number", default=text, minimum=text, maximum=text)
    assert _video(kept).defaults() == {"duration": "5"} and kept.allows(0.5)


# --- more pictures than were asked for ------------------------------------------------------


def _pictures(count: int, cost: float | None = 0.09) -> httpx.Response:
    one = {"b64_json": base64.b64encode(PNG).decode()}
    body: dict = {"created": 1, "data": [one] * count}
    if cost is not None:
        body["cost"] = cost
    return httpx.Response(200, json=body)


@pytest.mark.parametrize(("asked", "came"), [(1, 4), (1, 2), (2, 3), (4, 20), (1, 32)])
def test_every_picture_a_reply_brings_is_kept_whatever_number_was_asked_for(asked, came):
    """A model that answers a request for one picture with a set of four
    charges for four. Only as many as were asked for were kept and the rest
    dropped, counted in the API log alone: paid for whole, one shown, and
    nothing said to the author."""
    client = image_client(lambda request: _pictures(came))
    reply = client.generate(build_image_payload("m", "A lantern.", "1k", asked, []))
    assert len(reply.images) == came and set(reply.images) == {PNG}
    assert reply.cost == 0.09 and not reply.problem
    assert reply.left_out == 0 and picture_replies.LEFT_OUT not in reply.raw


def test_a_set_of_four_for_a_request_for_one_is_in_the_story_whole(
    tmp_path,
    saved_story,  # noqa: F811
):
    """All four are the story's, and what the reply charged is shared among
    the four of them."""
    request = ImageRequest(
        story_id=saved_story.story.id,
        model="hidream",
        prompt="A lantern.",
        size="1024x1024",
        n=1,
        references=(),
        anchor_node_id="a1",
    )
    records = run_image_request(image_client(lambda r: _pictures(4, 0.36)), request, tmp_path)
    assert len(records) == 4 and len({record.file for record in records}) == 4
    assert [record.cost for record in records] == [pytest.approx(0.09)] * 4
    answered = read_api_log(saved_story.story.id, root=tmp_path)[-1]
    assert answered["kind"] == "image_response" and len(answered["files"]) == 4
    assert answered["usage"]["cost"] == 0.36 and picture_replies.LEFT_OUT not in answered["usage"]


@pytest.mark.parametrize(("asked", "came"), [(1, 33), (4, 40), (4, 5000)])
def test_past_the_most_any_model_makes_the_rest_are_left_out_and_the_reply_says_so(asked, came):
    """Only past a number no model makes at once (32) is anything left out,
    whatever was asked for, and then the reply itself says how many, for the
    window to tell the author; the call's line under View → AI calls this
    session says it too."""
    most = picture_replies.PICTURES_MOST
    answers = iter([_pictures(came), _pictures(2)])
    client = image_client(lambda request: next(answers))
    reply = client.generate(build_image_payload("m", "A lantern.", "1k", asked, []))
    assert len(reply.images) == most == 32 and reply.cost == 0.09 and not reply.problem
    assert reply.left_out == came - most == reply.raw[picture_replies.LEFT_OUT]
    assert client.left_out == came - most
    call = CALLS.calls()[-1]
    assert call.status == "done" and call.detail == f"32 pictures, {came - most:,} more left out"
    # A reply that leaves nothing out says nothing, and the next call on the
    # same line starts from none.
    assert client.generate(build_image_payload("m", "p", "1k", 2, [])).left_out == 0
    assert client.left_out == 0 and CALLS.calls()[-1].detail == "2 pictures"


def test_what_is_left_out_is_only_counted_never_decoded():
    """A guard: past the limit a picture's base64 isn't decoded to be
    dropped, and what holds no picture isn't counted as one."""
    one = {"b64_json": base64.b64encode(PNG).decode()}
    odd = [{"b64_json": "!" * 9}, {"url": "http://plain.example/a.png"}, {"note": "x"}, 7, None]
    body = {"cost": 0.5, "data": [one] * 32 + odd + [{"url": "https://pictures.example/b.png"}]}
    client = image_client(lambda request: httpx.Response(200, json=body))
    reply = client.generate(build_image_payload("m", "p", "1k", 1, []))
    # The broken base64 and the https link past the limit would be pictures.
    assert len(reply.images) == 32 and reply.left_out == 2


# --- how many changes a review may propose --------------------------------------------------


def test_a_review_of_a_large_lorebook_is_taken_whole(tmp_path, story, cast):
    """A review was held to 100 changes, which an honest one reaches: asked
    to switch off every entry about later events in a lorebook of a few
    hundred (a change is some fifty tokens, and the review has its model's
    whole output limit), it was cut at the hundredth, with a note."""
    lore = [LoreEntry(title=f"Entry {i}", content=f"What happens in year {i}.") for i in range(320)]
    session = _session(tmp_path, story, cast, lore=lore)
    reply = {
        "summary": "Later events are switched off.",
        "changes": [
            {"kind": "lore_disable", "target": entry.title, "reason": "Not yet."} for entry in lore
        ],
        "cannot_fix": [f"Entry {i} names a year the story hasn't reached." for i in range(150)],
        "app_findings": [{"problem": f"Problem {i}."} for i in range(150)],
    }
    review = parse_review(json.dumps(reply), session.bundle)
    assert len(review.changes) == 320 and review.changes[-1].target == "Entry 319"
    assert len(review.cannot_fix) == 150 and len(review.app_findings) == 150
    assert not any("at most" in note for note in review.cannot_fix)
    assert authoring.REVIEW_CHANGES_MOST == authoring.REVIEW_NOTES_MOST == 1_000


def test_a_review_past_a_thousand_changes_still_says_how_many_were_left_out(tmp_path, story, cast):
    """A guard: a reply of tens of thousands is still cut, and says so."""
    session = _session(tmp_path, story, cast)
    change = {"kind": "style", "field": "notes", "value": "More talk.", "reason": "r"}
    reply = {"summary": "s", "changes": [change] * 1_250, "cannot_fix": ["A note."] * 3_000}
    review = parse_review(json.dumps(reply), session.bundle)
    assert len(review.changes) == 1_000
    assert review.cannot_fix[-2:] == [
        "The review left out 2,000 more notes: 1,000 at most are taken.",
        "The review left out 250 more proposed changes: 1,000 at most are taken.",
    ]


# --- small ones beside the fixes ------------------------------------------------------------


def test_a_wavespeed_duration_that_is_no_whole_number_goes_as_it_is_listed():
    """A duration listed as "\u00b2" is a digit to `isdigit` and not to `int`,
    and one of thousands of digits is more than `int` reads: chosen, either
    raised as the request was built and nothing could be sent."""
    long = "9" * 5000
    options = (("\u00b2", "\u00b2"), ("5", "5 seconds"), (long, "long"), ("5.5", "5.5 seconds"))
    duration = VideoParam("duration", "Duration", "select", options, default="5")
    model = VideoModelInfo(id="odd-video", name="Odd", api="wavespeed", params=(duration,))

    def sent(chosen: str):  # noqa: ANN202
        return build_video_payload(model, "p", model.clean({"duration": chosen}), FrameInputs())

    assert sent("\u00b2")["duration"] == "\u00b2"
    assert sent(long)["duration"] == long
    assert sent("5.5")["duration"] == "5.5"
    # A whole number of seconds goes as a number, as before.
    assert sent("5")["duration"] == 5 and type(sent("5")["duration"]) is int


@pytest.mark.parametrize(
    ("given", "read"),
    [
        (["A tired man.", "In a  coat."], "A tired man. In a coat."),
        ({"text": "A tired man."}, None),
        ([{"text": "A tired man."}], None),
        (["A tired man.", 7], None),
        (7, None),
        (True, None),
        ("  A tired\nman. ", "A tired man."),
    ],
    ids=lambda value: repr(value)[:24],
)
def test_a_cards_prompt_that_isnt_text_is_no_prompt(given, read):
    """A card's prompt that came back as a list or an object was written out
    as Python writes one ("['A tired man.', 'In a coat.']") and shown,
    ticked, in the portraits dialog, to be sent to the image model so."""
    john, farm = Character(name="John"), LoreEntry(title="The farmhouse", content="Stone.")
    reply = {
        "portraits": [{"name": "John", "prompt": given}],
        "lore": [{"title": "The farmhouse", "prompt": given}],
    }
    prompts = parse_portrait_prompts(json.dumps(reply), [john], [farm])
    # Sentences given one by one are the prompt; anything else is none, and
    # the card is one the writer left out.
    assert prompts == ({john.id: read, farm.id: read} if read else {})


def test_a_lore_entry_given_no_prompt_still_has_nothing_to_see():
    """A guard: no prompt at all for a lore entry says there is nothing of
    it to draw, as before; for a character it is a card left out."""
    john, farm = Character(name="John"), LoreEntry(title="The farmhouse", content="Stone.")
    for nothing in (None, "", "   "):
        reply = {
            "portraits": [{"name": "John", "prompt": nothing}],
            "lore": [{"title": "The farmhouse", "prompt": nothing}, {"title": "The farmhouse"}],
        }
        assert parse_portrait_prompts(json.dumps(reply), [john], [farm]) == {farm.id: ""}


def test_a_prompt_that_is_no_text_doesnt_stand_in_the_way_of_one_that_is():
    """The first prompt given for a card is the one kept, and one that
    wasn't text had been the first."""
    john = Character(name="John")
    reply = {
        "portraits": [{"name": "John", "prompt": {"a": 1}}, {"name": "John", "prompt": "A man."}]
    }
    assert parse_portrait_prompts(json.dumps(reply), [john]) == {john.id: "A man."}


def test_a_card_whose_prompt_wasnt_text_is_drawn_from_its_card_and_said(tmp_path):
    """In Draw pictures for the cards…: that card's prompt is built from the
    card, as for one the writer left out, and the dialog says so."""
    reply = {
        "portraits": [
            {"name": "John", "prompt": ["A tired man.", "In a coat."]},
            {"name": "Jane", "prompt": {"text": "A tired woman."}},
        ]
    }
    session, _provider = doomsville(tmp_path, [json.dumps(reply)])
    john, jane = session.without_pictures()[0]
    prompts, problem = session.write_card_prompts([john, jane])
    assert prompts[john.id] == written(session, "A tired man. In a coat.")
    assert prompts[jane.id] == fallback_prompt(jane, image_style=style_of(session))
    assert problem == "The prompt writer left out Jane: their prompts are built from their cards."
