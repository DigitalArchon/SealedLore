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
from sealedlore.models.node import DIRECTOR_SPEAKER_ID, Usage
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
# As the plot tells the storyteller of it, and as the passage does.
DIRECTED = "Bram comes out of the gatehouse"
COMES = f"{DIRECTED} with a lantern"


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
        # What the storyteller writes next, when not the script's own.
        self.says = ""
        # Fields the scene read adds to whatever it finds.
        self.scene: dict[str, object] = {}

    def __call__(self, request: ChatRequest) -> str:
        user = request.messages[-1].text
        if request.model == "m-story":
            self.passages += 1
            if self.says:
                said, self.says = self.says, ""
                return said
            if DIRECTED in user and self.arrives:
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


# --- a passage that stands where another did (finding 1) --------------------------------


def stands(session: StorySession) -> tuple[str, bool, bool, int]:
    """Bram's event, whether Ada has met him, whether he is in the scene, and
    the hour, as the story stands."""
    chronicle = session.chronicle
    (event,) = chronicle.events.values()
    bram = next(c for c in session.cast if c.name == "Bram")
    here = bram.id in session.story.scene.present_character_ids
    return event.state, chronicle.facts["met_bram"] == "yes", here, chronicle.minutes // 60


def told_and_a_turn_on(tmp_path: Path, **config: object) -> tuple[StorySession, Answers, Gate]:
    """The Gate played on from its event: Bram has come out, and a turn after."""
    session, provider, script = gate(tmp_path, **config)
    say(session, "I walk up the road.")
    assert COMES in session.path()[-1].content
    assert stands(session) == ("happened", True, True, 9)
    say(session, "I tell him my name.")
    provider.requests.clear()
    return session, provider, script


def told_to_begin_it(provider: Answers) -> bool:
    """Whether the last passage's turn asked for Bram's arrival."""
    last = [request for request in provider.requests if request.model == "m-story"][-1]
    return DIRECTED in last.messages[-1].text


def reads_of(provider: Answers, words: str) -> int:
    """How many reads were asked of a passage saying `words`."""
    return sum(
        words in sent.split("THE LATEST PASSAGE:\n\n")[-1] for sent in provider.sent_to("m-scene")
    )


@pytest.mark.parametrize("scene_reads", ["every_turn", "manual"])
@pytest.mark.parametrize("text", ["the same", "a word changed", "without him"])
def test_a_branch_begun_from_a_passage_goes_on_from_where_that_stood(
    tmp_path: Path, text: str, scene_reads: str
):
    session, provider, script = told_and_a_turn_on(tmp_path)
    session.config.scene_reads = scene_reads
    passage = session.path()[-3]
    words = {
        "the same": passage.content,
        "a word changed": passage.content.replace("with a lantern", "with a lantern lit"),
        "without him": "Nobody comes. The road is empty.",
    }[text]
    list(session.rewrite_from(passage.id, words, name="Another way"))
    # On the window's own thread: nothing asked of any model.
    assert provider.requests == []
    assert stands(session) == ("happened", True, True, 9)

    script.arrives = text == "without him"
    say(session, "I nod to him.")
    assert told_to_begin_it(provider) is (text == "without him")
    # The author's own words are read once, before the turn after them.
    each = 2 if scene_reads == "every_turn" else 1
    assert reads_of(provider, words) == (0 if text == "the same" else each)
    assert stands(session)[0] == "happened"
    session.delete_from(session.path()[-2].id, take_back=True)
    say(session, "I nod.")
    again = 1 if scene_reads == "manual" else 0  # with no scene read, nothing says it was read
    assert reads_of(provider, words) == (0 if text == "the same" else each + again)


@pytest.mark.parametrize("then", ["delete", "take back"])
@pytest.mark.parametrize("way", ["regenerate", "change"])
def test_a_take_the_story_steps_back_to_stands_where_the_one_before_it_did(
    tmp_path: Path, way: str, then: str
):
    session, provider, script = told_and_a_turn_on(tmp_path)
    passage, turn = session.path()[-3], session.path()[-2]
    script.says = f"A dog barks. {COMES} and nods."
    if way == "regenerate":
        list(session.regenerate(passage.id))
    else:
        list(session.revise_passage(passage.id, "a dog"))
    assert provider.sent_to("m-scene") == []  # the story stands after it: nothing to read
    session.delete_from(turn.id, take_back=then == "take back")
    assert session.path()[-1].content.startswith("A dog barks.")
    assert stands(session) == ("happened", True, True, 9)

    say(session, "I nod to him.")
    assert not told_to_begin_it(provider)
    assert reads_of(provider, "A dog barks.") == 2
    assert stands(session) == ("happened", True, True, 9)


@pytest.mark.parametrize("how", ["unreadable", "a fault"])
def test_a_read_that_fails_before_a_turn_costs_neither_the_turn_nor_where_the_story_stood(
    tmp_path: Path, how: str
):
    session, provider, script = told_and_a_turn_on(tmp_path)
    passage = session.path()[-3]
    list(session.rewrite_from(passage.id, f"{COMES} and yawns."))
    deaf(provider)
    if how == "a fault":
        reads, faults = provider.reply, [RuntimeError("odd")]

        def reply(request: ChatRequest) -> str:
            if request.model == "m-scene" and faults:
                raise faults.pop()
            return reads(request)

        provider.reply = reply
    say(session, "I nod to him.")
    assert session.path()[-1].content.startswith("Passage ")
    assert stands(session) == ("happened", True, True, 9)


def test_a_passage_read_before_a_turn_says_nothing_of_a_private_scene_after_it(tmp_path: Path):
    session, provider, _ = told_and_a_turn_on(tmp_path)
    passage = session.path()[-3]
    list(session.rewrite_from(passage.id, f"{COMES} and yawns."))
    a_scene_apart(session, "disk")
    say(session, "I nod to him.")
    assert reads_of(provider, "and yawns.") == 2
    for request in provider.requests:
        sent = "\n".join(message.text for message in request.messages)
        assert "whisper" not in sent.lower()


def deaf(provider: Answers) -> None:
    """Every read's reply from now on is unreadable."""
    reply = provider.reply
    provider.reply = lambda request: "" if request.model == "m-scene" else reply(request)


@pytest.mark.parametrize("way", ["continue", "time skipped"])
def test_a_failed_read_of_the_clock_leaves_it_where_it_stood(tmp_path: Path, way: str):
    session, provider, script = gate(tmp_path)
    if way == "continue":
        script.arrives = False
        say(session, "I walk up the road.")
        assert stands(session) == ("directed", False, False, 9)
        script.says = f"Then {COMES}."
        deaf(provider)
        list(session.continue_passage())
    else:
        deaf(provider)
        held = session.story.held_character_id
        skip = TurnRequest(
            speaker_id=DIRECTOR_SPEAKER_ID,
            user_text="Two hours pass.",
            controlled_character_id=held,
        )
        list(session.send(skip))
    # He is in the passage, so his event has begun; the hour is as it was.
    state, met, _, hour = stands(session)
    assert (state, met, hour) == ("happened", True, 9 if way == "continue" else 10)


# --- what the author set by hand at a passage (finding 2) -------------------------------


CELLAR = "The cellar, by hand"


def by_hand(session: StorySession) -> None:
    """The author corrects the scene card: they are in the cellar, alone."""
    scene = session.story.scene.model_copy(deep=True)
    scene.location = CELLAR
    scene.tracked = True
    scene.present_character_ids = [session.cast[0].id]
    session.set_scene(scene)


@pytest.mark.parametrize("scene_reads", ["every_turn", "manual"])
@pytest.mark.parametrize(
    "way", ["regenerate", "stopped", "change", "continue", "older", "older changed", "another take"]
)
def test_the_scene_card_the_author_set_stands_at_every_version_of_its_passage(
    tmp_path: Path, way: str, scene_reads: str
):
    session, provider, script = gate(tmp_path, plot=CALLED, scene_reads=scene_reads)
    say(session, "I walk up the road.")
    if way == "another take":
        list(session.regenerate())
    by_hand(session)
    passage = session.path()[-1]
    script.scene = {"location": "The road again"} if way != "continue" else {}
    provider.requests.clear()
    if way.startswith("older") or way == "another take":
        script.scene = {}
        say(session, "I wait.")
    if way in ("regenerate", "older"):
        list(session.regenerate(passage.id))
    elif way == "stopped":
        for event in (stream := session.regenerate()):
            if not isinstance(event, SessionNotice):
                break
        stream.close()
    elif way in ("change", "older changed"):
        list(session.revise_passage(passage.id, "shorter"))
    elif way == "continue":
        list(session.continue_passage())
    else:
        # The other take has no card of its own: a read of it failed, or none
        # was asked.
        session.takes(passage.id)[0].meta.scene = None
        session.switch_take(passage.id, -1)
    assert (passage in session.path()) is (way == "continue")
    assert session.story.scene.location == CELLAR
    assert session.story.scene.present_character_ids == [session.cast[0].id]
    # And from there on, for every take after it.
    if not way.startswith("older") and way != "another take":
        list(session.regenerate())
        assert session.story.scene.location == CELLAR
    say(session, "I sit down.")
    assert CELLAR in provider.sent_to("m-story")[-1]


def test_an_author_is_told_the_card_was_kept(tmp_path: Path):
    session, _, _ = gate(tmp_path, plot=CALLED)
    say(session, "I walk up the road.")
    by_hand(session)
    said = [event.text for event in session.regenerate() if isinstance(event, SessionNotice)]
    assert "Scene: kept as you set it for this passage." in said


def test_whoever_comes_in_the_part_continue_adds_joins_the_card_the_author_set(tmp_path: Path):
    session, provider, script = gate(tmp_path, plot=CALLED)
    bram = session.cast[1].id
    session.bring_in(bram)
    script.says = "Bram comes out, Ada thinks, but it is only the wind."
    say(session, "I walk up the road.")
    assert bram in session.story.scene.present_character_ids
    by_hand(session)

    provider.requests.clear()
    script.says = "Then Bram comes out at last."
    list(session.continue_passage())
    asked = next(sent for sent in provider.sent_to("m-scene") if "THE CARD, before" in sent)
    card, rest = asked.split("EARLIER PASSAGES, for context only:")
    assert CELLAR in card
    earlier, latest = rest.split("THE LATEST PASSAGE:")
    assert "I walk up the road." in earlier and "only the wind" in earlier
    assert latest.strip() == "Then Bram comes out at last."
    scene = session.story.scene
    assert scene.location == CELLAR and scene.present_character_ids == [session.cast[0].id, bram]

    # More of it, with the card as it now stands.
    script.says = "Rain falls."
    list(session.continue_passage())
    assert session.story.scene.location == CELLAR
    assert bram in session.story.scene.present_character_ids

    # Undo goes back to the card the author set, and no further.
    assert session.scene_changed_here()
    assert [change.name for change in session.story.scene.changes] == ["Bram"]
    assert session.undo_scene_update()
    assert session.story.scene.location == CELLAR
    assert session.story.scene.present_character_ids == [session.cast[0].id]
    assert not session.scene_changed_here() and not session.undo_scene_update()

    # Another take hasn't got what was added.
    script.says = "Then Bram comes out at last."
    list(session.continue_passage())
    assert bram in session.story.scene.present_character_ids
    list(session.regenerate())
    assert session.story.scene.present_character_ids == [session.cast[0].id]


def test_the_scene_that_ended_in_the_added_part_is_on_record_until_undone(tmp_path: Path):
    session, _, script = gate(tmp_path, plot=CALLED)
    say(session, "I walk up the road.")
    by_hand(session)
    script.scene = {"scene_closed": True, "gist": "Ada waited.", "location": "The road"}
    list(session.continue_passage())
    assert [entry.location for entry in session.scene_log_on_path()] == [CELLAR]
    assert session.story.scene.location == "The road"
    session.undo_scene_update()
    assert session.scene_log_on_path() == [] and session.story.scene.location == CELLAR


@pytest.mark.parametrize("way", ["regenerate", "change", "older", "another take", "private"])
def test_a_look_the_author_chose_stands_at_every_version_of_its_passage(tmp_path: Path, way: str):
    session, provider, _ = gate(tmp_path, plot=CALLED, look_picks="manual")
    ada = session.cast[0]
    ada.reference_images = [ImageRef(id="p", file="a.png"), ImageRef(id="cloak", file="b.png")]
    say(session, "I walk up the road.")
    if way == "another take":
        list(session.regenerate())
    if way == "private":
        session.enter_private(keep="memory", provider=provider, model="m-private")
        say(session, "I whisper.")
    session.show_look(ada.id, "cloak")
    passage = session.full_path()[-1]
    if way in ("older", "another take"):
        say(session, "I wait.")
    if way == "change":
        list(session.revise_passage(passage.id, "shorter"))
    elif way == "another take":
        session.switch_take(passage.id, -1)
    else:
        list(session.regenerate(passage.id))
    assert passage not in session.full_path()
    assert session.looks_now() == {ada.id: "cloak"}


def test_a_card_kept_by_hand_is_as_old_as_the_passage_it_was_set_at(tmp_path: Path):
    session, _, _ = gate(tmp_path, plot=CALLED, scene_reads="manual")
    say(session, "I walk up the road.")
    by_hand(session)
    for text in ("I wait.", "I wait on.", "I sit down."):
        say(session, text)
    assert session.scene_age() == 6
    list(session.regenerate(session.path()[-3].id))
    assert session.scene_age() == 6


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
