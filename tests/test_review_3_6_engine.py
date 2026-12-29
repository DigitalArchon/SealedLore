"""The review before 3.6.0, the engine: what a story knows of itself when a
passage is written again, changed, or stands at the start of a branch, and
what each of its models is sent and is paid for.

The stories here are scripted: each model answers by what it was asked
(`Answers`), so a test can say what the storyteller writes and what the read
after it finds.
"""

from __future__ import annotations

import copy
import json
import re
import threading
from collections.abc import Callable
from pathlib import Path

import pytest

from sealedlore.engine.plot_draft import PlotWishes
from sealedlore.engine.plot_md import parse_plot_markdown
from sealedlore.engine.retrieval import fitted_entry
from sealedlore.engine.session import SessionNotice, StorySession, TurnRequest
from sealedlore.engine.tokens import TokenEstimator, fallback_counter
from sealedlore.models.character import Character
from sealedlore.models.config import Config, ProviderConfig
from sealedlore.models.image import ImageRef
from sealedlore.models.lore import LoreEntry
from sealedlore.models.node import Usage
from sealedlore.providers.base import ChatRequest, StreamCancelled
from sealedlore.providers.mock import MockChatProvider
from sealedlore.storage.repository import load_story_bundle, read_api_log, save_story_bundle
from sealedlore.storage.scenario import bundle_from_scenario

GATE = """---
title: The Gate
start: Day 1, 08:00
---
# World
A road and a gate.

# Characters
## Ada
- role: player

A walker.
## Bram
- role: storyteller
- hidden: yes

A gatekeeper with a lantern.

# Places
## The gate
- keywords: gate

The gate.

# Facts
- met_bram: no (no, yes) — whether they have met

# Timeline
## Bram comes out
- when: day 1
- pacing: any time
- brings: Bram
- sets: met_bram = yes
- tell: Bram comes out of the gatehouse and asks Ada her name.

# Opening
- location: The gate
- mode: as written

Ada stands before the gate.
"""
# Bram comes only when he is called for, or the author brings him in.
CALLED = GATE.replace("- pacing: any time\n", "- pacing: any time\n- trigger: Ada calls out.\n")
COMES = "Bram comes out of the gatehouse with a lantern"


class Answers(MockChatProvider):
    """Each reply made from its request."""

    def __init__(self, reply: Callable[[ChatRequest], str]) -> None:
        super().__init__([""])
        self.reply = reply

    def stream(self, request: ChatRequest):
        self.responses = [self.reply(request)]
        yield from super().stream(request)

    def sent_to(self, model: str) -> list[str]:
        """What each request to `model` said, in full."""
        return [
            "\n\n".join(message.text for message in request.messages)
            for request in self.requests
            if request.model == model
        ]


class Gate:
    """The Gate's models. The storyteller writes Bram's arrival when the plot
    begins it, unless told not to; the reads find what the passage says."""

    def __init__(self) -> None:
        self.passages = 0
        self.arrives = True
        # Fields the scene read adds to whatever it finds.
        self.scene: dict[str, object] = {}

    def __call__(self, request: ChatRequest) -> str:
        user = request.messages[-1].text
        if request.model == "m-story":
            self.passages += 1
            if COMES[:33] in user and self.arrives:
                return f"Passage {self.passages}. {COMES} and asks her name."
            return f"Passage {self.passages}. The wind moves over the road."
        if request.model == "m-scene":
            passage = user.split("THE LATEST PASSAGE:\n\n")[-1]
            if "THE CLOCK, before" in user:
                found: dict[str, object] = {
                    "elapsed": {"amount": 30, "unit": "minutes", "quote": ""}
                }
                expected = re.search(r"EVENTS EXPECTED IN THIS PASSAGE:\n- (\S+?):", user)
                if expected and COMES in passage:
                    found["happened"] = [{"event": expected[1], "quote": COMES}]
                return json.dumps(found)
            if "Bram comes out" in passage:
                arrived = [{"name": "Bram", "how": "came out of the gatehouse"}]
                return json.dumps({"arrived": arrived, **self.scene})
            return json.dumps(self.scene)
        return "{}"


def gate(
    tmp_path: Path,
    *,
    plot: str = GATE,
    scene_reads: str = "every_turn",
    **config: object,
) -> tuple[StorySession, Answers, Gate]:
    """The Gate, its opening written, nothing played yet."""
    bundle = bundle_from_scenario(parse_plot_markdown(plot).scenario)
    bundle.story.defaults.main_model = "m-story"
    bundle.story.held_character_id = bundle.cast[0].id
    save_story_bundle(bundle, root=tmp_path)
    settings = Config(
        providers=[
            ProviderConfig(name="nano", base_url="https://nano-gpt.com/api/v1", model="m-story")
        ],
        active_provider_name="nano",
        scene_model="m-scene",
        plot_model="m-plot",
        scene_reads=scene_reads,
        lore_selector="similarity",
        **config,
    )
    script = Gate()
    provider = Answers(script)
    session = StorySession(
        bundle,
        settings,
        provider,
        root=tmp_path,
        estimator=TokenEstimator(counter=fallback_counter),
        learn_corrections=False,
    )
    list(session.begin(bundle.cast[0].id))
    return session, provider, script


def say(session: StorySession, text: str) -> None:
    held = session.story.held_character_id
    list(session.send(TurnRequest(speaker_id=held, user_text=text, controlled_character_id=held)))


# --- the lore the picture's prompt writer reads (finding 3) ----------------------------


def asked_for_a_picture(session: StorySession, provider: Answers) -> str:
    """What the prompt writer was sent for a picture of the present moment."""
    session.config.image_prompt_model = "m-pictures"
    with pytest.raises(ValueError):
        session.write_image_prompt("the moment")  # its reply is no prompt
    return provider.sent_to("m-pictures")[-1]


@pytest.mark.parametrize("way", ["taken back", "edited", "another branch", "switched off"])
def test_the_picture_writer_gets_no_lore_of_a_turn_that_is_no_longer_there(
    tmp_path: Path, way: str
):
    session, provider, _ = gate(tmp_path, lore_whole_share=0.0)
    well = LoreEntry(
        title="The old well", content="SOMETHING-LIVES-IN-IT", keywords=["well"], priority=1
    )
    well.until_mentioned = way != "switched off"
    session.bundle.lore.append(well)
    say(session, "I walk up the road.")
    if way == "another branch":
        turn = session.full_path()[1]
        list(session.rewrite_from(turn.id, "I look down the well.", name="The well"))
    else:
        say(session, "I look down the well.")
    assert "SOMETHING-LIVES-IN-IT" in provider.sent_to("m-story")[-1]
    assert "SOMETHING-LIVES-IN-IT" in asked_for_a_picture(session, provider)

    turn = session.full_path()[-2]
    if way == "taken back":
        session.delete_from(turn.id, take_back=True)
    elif way == "another branch":
        session.switch_branch(None)
    elif way == "edited":
        session.edit_node(turn.id, "I look down the road.")
    else:
        well.enabled = False
    assert "SOMETHING-LIVES-IN-IT" not in asked_for_a_picture(session, provider)


# --- after a private scene that left no summary (findings 7 and 8) ---------------------


def a_scene_apart(session: StorySession, keep: str) -> None:
    """A private scene of one turn, ended with nothing carried over but
    itself: its messages stay on the page, and no other model is sent them."""
    session.enter_private(keep=keep, provider=MockChatProvider(["Whispers."]), model="m-private")
    say(session, "I whisper through the gate.")
    list(session.close_private(""))


@pytest.mark.parametrize("keep", ["memory", "disk"])
def test_a_branch_begun_right_after_a_private_scene_keeps_its_name(tmp_path: Path, keep: str):
    session, _, _ = gate(tmp_path)
    say(session, "I wait.")
    a_scene_apart(session, keep)
    say(session, "I walk on.")
    first = session.full_path()[-2]
    list(session.rewrite_from(first.id, "I turn back.", name="The way back"))
    assert [branch.name for branch in session.branch_list()] == ["Main", "The way back"]

    session.delete_from(session.full_path()[-2].id, take_back=True)
    say(session, "I turn back at once.")
    assert [branch.name for branch in session.branch_list()] == ["Main", "The way back"]


@pytest.mark.parametrize("keep", ["memory", "disk"])
def test_a_look_chosen_right_after_a_private_scene_is_shown(tmp_path: Path, keep: str):
    session, _, _ = gate(tmp_path)
    ada = session.cast[0]
    ada.reference_images = [ImageRef(id="p", file="a.png"), ImageRef(id="cloak", file="b.png")]
    say(session, "I wait.")
    a_scene_apart(session, keep)
    session.show_look(ada.id, "cloak")
    assert session.looks_now() == {ada.id: "cloak"}
    say(session, "I walk on.")
    assert session.looks_now() == {ada.id: "cloak"}


@pytest.mark.parametrize("keep", ["memory", "disk"])
def test_a_question_asked_right_after_a_private_scene_stands_where_the_page_ends(
    tmp_path: Path, keep: str
):
    session, provider, _ = gate(tmp_path)
    say(session, "I wait.")
    last_public = session.full_path()[-1].id
    a_scene_apart(session, keep)
    ends_on = session.full_path()[-1].id
    list(session.ask("Who keeps the gate?"))
    assert [aside.question for aside in session.asides_at(ends_on)] == ["Who keeps the gate?"]
    # A second one knows of the first.
    list(session.ask("And since when?"))
    assert "Who keeps the gate?" in provider.sent_to("m-story")[-1]

    # On disk the scene's messages may be left out; the Questions never are.
    session.save()
    kept = load_story_bundle(session.story.id, root=tmp_path)
    assert [aside.question for aside in kept.asides] == ["Who keeps the gate?", "And since when?"]
    expected = last_public if keep == "memory" else ends_on
    assert {aside.anchor_node_id for aside in kept.asides} == {expected}
    assert expected in {node.id for node in kept.nodes}


# --- {{user}} and {{char}} in a private scene, and on the scene card (finding 5) --------


def private_prompt_sent(session: StorySession) -> str:
    provider = MockChatProvider(["Whispers."])
    session.enter_private(keep="disk", provider=provider, model="m-private")
    say(session, "I whisper through the gate.")
    return "\n\n".join(message.text for message in provider.requests[-1].messages)


@pytest.mark.parametrize("mode", ["compact", "full", "custom"])
def test_a_private_scenes_rules_go_out_with_the_names_in(tmp_path: Path, mode: str):
    session, _, _ = gate(tmp_path)
    session.story.style.notes = "The gate never opens for {{user}}."
    session.story.private_prompt.mode = mode
    session.story.private_prompt.notes = "Be gentle with {{user}}."
    session.story.private_prompt.custom = "Write what {{user}} hears."
    sent = private_prompt_sent(session)
    assert "Be gentle with Ada." in sent
    assert ("Write what Ada hears." in sent) == (mode == "custom")
    assert ("The gate never opens for Ada." in sent) == (mode != "custom")
    assert "{{" not in sent
    # As written in the story itself.
    assert session.story.private_prompt.notes == "Be gentle with {{user}}."


def test_a_hand_edited_style_goes_to_the_private_model_with_the_names_in(tmp_path: Path):
    session, _, _ = gate(tmp_path)
    session.story.style.detached = True
    session.story.style.custom_text = "Stay close to {{user}}."
    assert "Stay close to Ada." in private_prompt_sent(session)


def test_every_model_reads_the_scene_card_with_the_names_in(tmp_path: Path):
    session, provider, _ = gate(tmp_path)
    scene = session.story.scene.model_copy(deep=True)
    scene.situation = "{{user}} is at the door."
    scene.still_open = ["{{user}} owes the gatekeeper a coin"]
    session.set_scene(scene)
    say(session, "I knock.")
    read = next(text for text in provider.sent_to("m-scene") if "Passage 1." in text)
    for sent in (provider.sent_to("m-story")[-1], read):
        assert "Ada is at the door." in sent and "Ada owes the gatekeeper a coin" in sent
        assert "{{user}}" not in sent
    assert session.story.scene.situation == "{{user}} is at the door."
    assert "Ada is at the door." in private_prompt_sent(session)


def test_a_story_with_no_placeholder_is_sent_as_it_is(tmp_path: Path):
    session, _, _ = gate(tmp_path)
    names = session.placeholder_names()
    assert names.story(session.story) is session.story
    assert names.scene(session.story.scene) is session.story.scene


# --- every reply paid for is on record and in the story's cost (finding 6) --------------


def logged(session: StorySession, kind: str) -> list[dict]:
    log = read_api_log(session.story.id, root=session.root)
    return [entry for entry in log if entry["kind"] == kind]


def test_a_reply_asked_for_again_is_counted_with_the_one_before_it(tmp_path: Path):
    """A plot writer that reasoned to its limit and wrote nothing is asked
    once more: the first reply is most of what the plot cost."""
    session, provider, _ = gate(tmp_path)
    provider.usage = Usage(
        prompt_tokens=8000, completion_tokens=32000, cost=0.5, cost_reported=True
    )
    replies = iter(["", "No plot at all.", "Nor now."])  # the last: asked to put it right

    def reply(_request: ChatRequest) -> str:
        text = next(replies)
        provider.finish_reason = "stop" if text else "length"
        return text

    provider.reply = reply
    session.unreported_usage.clear()
    with pytest.raises(ValueError):
        list(session.draft_plot(PlotWishes()))
    answers = [entry["usage"] for entry in logged(session, "plot_draft_response")]
    assert [usage["completion_tokens"] for usage in answers] == [64000, 32000]
    assert [usage["cost"] for usage in answers] == [1.0, 0.5]
    assert sum(usage.cost for usage in session.unreported_usage) == 1.5


def test_a_directors_reply_that_cant_be_read_is_on_record(tmp_path: Path):
    asked = GATE.replace("- pacing: any time\n", "- pacing: any time\n- trigger: Ada calls out.\n")
    session, provider, script = gate(tmp_path, plot=asked)
    provider.reply = lambda request: (
        "I would begin it now." if request.model == "m-plot" else script(request)
    )
    say(session, "I call out.")
    assert len(provider.sent_to("m-plot")) == 1
    [answer] = logged(session, "director_response")
    assert answer["text"] == "I would begin it now." and answer["usage"]["prompt_tokens"]
    assert "directions" not in answer


class Beside(Answers):
    """Can make calls beside each other, as a real endpoint's client can. The
    scene read answers only once it is stopped."""

    def __init__(self, reply: Callable[[ChatRequest], str]) -> None:
        super().__init__(reply)
        self.scene_out = threading.Event()
        self.others_back = threading.Semaphore(0)

    def stream(self, request: ChatRequest):
        if request.model == "m-scene" and "THE CLOCK, before" not in request.messages[-1].text:
            self.scene_out.wait(10)
            raise StreamCancelled()
        yield from super().stream(request)

    def complete(self, request: ChatRequest):
        reply = super().complete(request)
        self.others_back.release()
        return reply

    def cancel(self) -> None:
        super().cancel()
        self.scene_out.set()

    def beside(self) -> Beside:
        other = copy.copy(self)  # its own cancel; the script and the events shared
        return other

    sibling = detached = beside


def test_what_had_come_back_when_the_reads_are_stopped_is_on_record(tmp_path: Path):
    session, provider, script = gate(tmp_path, scene_reads="manual")
    session.config.scene_reads = "every_turn"
    session.config.lore_selector = "picker"
    session.config.lore_model = "m-lore"
    session.config.lore_whole_share = 0.0
    beside = Beside(
        lambda request: '{"pick": [1]}' if request.model == "m-lore" else script(request)
    )
    session.provider = beside
    session.unreported_usage.clear()
    before = len(logged(session, "chronicle_response"))
    held = session.story.held_character_id
    job = session.send(
        TurnRequest(speaker_id=held, user_text="I wait.", controlled_character_id=held)
    )
    for event in job:
        if isinstance(event, SessionNotice) and event.waiting_since is not None:
            break
    # The clock's read and the lore pick are back; the scene read never is.
    assert beside.others_back.acquire(timeout=10) and beside.others_back.acquire(timeout=10)
    for thread in threading.enumerate():
        if thread.name == "lore-pick":
            thread.join(10)
    beside.cancel()
    job.close()

    assert not logged(session, "scene_response")
    [clock] = logged(session, "chronicle_response")[before:]
    assert clock["request_log_ref"] == logged(session, "chronicle_request")[-1]["id"]
    assert clock["usage"]["prompt_tokens"]
    assert len(logged(session, "lore_pick_response")) == 1
    assert len(session.unreported_usage) == 2
    # Nothing is taken from a read that was stopped; the pick is for the next turn.
    passage = session.full_path()[-1]
    assert passage.meta.chronicle is None
    assert passage.meta.lore_picks == [session.bundle.lore[0].id]


# --- an older passage written again knows no more than it did (finding 4) ---------------


@pytest.mark.parametrize("way", ["regenerated", "changed", "pictured"])
@pytest.mark.parametrize("whole", [True, False])
def test_an_older_passage_written_again_is_not_told_what_comes_later(
    tmp_path: Path, way: str, whole: bool
):
    share = {} if whole else {"lore_whole_share": 0.0}
    session, provider, _ = gate(tmp_path, plot=CALLED, **share)
    well = LoreEntry(
        title="The old well",
        content="SOMETHING-LIVES-IN-IT",
        keywords=["well"],
        until_mentioned=True,
        always_on=True,
    )
    session.bundle.lore.append(well)
    keeper = Character(name="Old Marta", full_description="MARTA-IS-A-SPY", plot_hidden=True)
    session.supporting.append(keeper)

    def told(sent: str) -> list[bool]:
        """Bram's card, the well, and old Marta by name."""
        return ["A gatekeeper with a lantern." in sent, "SOMETHING" in sent, "Marta" in sent]

    say(session, "I walk up the road.")
    first, [as_sent] = session.full_path()[-1], provider.sent_to("m-story")
    assert told(as_sent) == [False, False, False]
    say(session, "I wait.")
    session.bring_in(session.cast[1].id)
    session.bring_in(keeper.id)
    say(session, "I look down the well.")
    say(session, "I ask old Marta about it.")
    assert told(provider.sent_to("m-story")[-1]) == [True, True, True]

    if way == "regenerated":
        list(session.regenerate(first.id))
        assert provider.sent_to("m-story")[-1] == as_sent
    elif way == "changed":
        list(session.revise_passage(first.id, "Say more of the wind."))
        assert provider.sent_to("m-story")[-1].startswith(as_sent)
    else:
        session.config.image_prompt_model = "m-pictures"
        with pytest.raises(ValueError):
            session.write_image_prompt("the moment", anchor_id=first.id)
        assert told(provider.sent_to("m-pictures")[-1]) == [False, False, False]
    # And the story goes on knowing what it knew.
    say(session, "I ask old Marta again.")
    assert told(provider.sent_to("m-story")[-1]) == [True, True, True]


def test_the_latest_passage_written_again_knows_whom_the_author_just_brought_in(tmp_path: Path):
    session, provider, _ = gate(tmp_path, plot=CALLED)
    say(session, "I walk up the road.")
    session.bring_in(session.cast[1].id)
    list(session.regenerate())
    assert "A gatekeeper with a lantern." in provider.sent_to("m-story")[-1]


# --- a long entry cut to the room it has -----------------------------------------------


def test_a_long_list_is_cut_without_being_read_over_and_over():
    """Each count reads its text from the start: a word at a time, a long
    entry with no full stop took seconds before a turn and in its preview."""
    sheet = "\n".join(f"- blade {n}, shield {n}, mail {n}" for n in range(3000))
    read = 0

    def count(text: str) -> int:
        nonlocal read
        read += len(text)
        return len(text.split())

    entry = LoreEntry(title="The armoury", content=sheet)
    cut = fitted_entry(entry, 4000, "a blade", count)
    assert cut is not None
    # As much as fits, to the word: the title's line and the two gap marks aside.
    kept = cut.content.removesuffix(" […]")
    assert sheet.startswith(kept) and len(kept.split()) == 4000 - 3 - 2
    assert read < 20 * len(sheet)
