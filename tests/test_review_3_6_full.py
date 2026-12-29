"""What a full review of the branch found (Dec 29 2026): each fails on
4698cf82 but where it says it is a guard."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from sealedlore import cli
from sealedlore.engine.attestation_check import check_attestation
from sealedlore.engine.card_link import kept_from_story, story_copy
from sealedlore.engine.placeholders import names_for
from sealedlore.engine.plot_bring import bring_in, collection_offers, story_offers
from sealedlore.engine.plot_file import render_plot_markdown
from sealedlore.engine.plot_md import parse_plot_markdown
from sealedlore.engine.prompt import TurnRequest
from sealedlore.engine.session import StorySession
from sealedlore.engine.story_plot import apply_document, document_from_story, plot_changes
from sealedlore.engine.swap import swap_in, swappable
from sealedlore.engine.tokens import TokenEstimator, fallback_counter
from sealedlore.models.authoring import SettingsChange
from sealedlore.models.character import Character
from sealedlore.models.config import Config, ProviderConfig
from sealedlore.models.lore import LoreEntry
from sealedlore.models.node import Node, Usage
from sealedlore.models.plot_file import CharacterDoc, EventDoc, PlotDocument
from sealedlore.models.scene import SceneState
from sealedlore.models.story import Story
from sealedlore.models.tavern import TavernFields
from sealedlore.providers.base import ProviderError, StreamCompleted, TextDelta
from sealedlore.providers.mock import MockChatProvider
from sealedlore.providers.private_mode import PrivateModeProvider
from sealedlore.providers.tee import OUT_OF_REACH, TeeClient, TeeRefused
from sealedlore.storage import tavern_cards
from sealedlore.storage.repository import (
    StoryBundle,
    load_config,
    load_story_bundle,
    read_api_log,
    save_story_bundle,
)
from sealedlore.storage.scenario import (
    bundle_from_scenario,
    fresh_playthrough,
    scenario_from_bundle,
    write_scenario,
)
from sealedlore.storage.tavern_cards import (
    CardError,
    card_data,
    character_from_card,
    json_card,
    keep_placeholders,
    read_card,
)
from sealedlore.storage.tavern_lore import LorebookError, lorebook_of

# --- the network -------------------------------------------------------------------------


def test_the_session_never_sends_on_another_models_attestation(tmp_path, story, cast):
    story.mode = "chat"
    story.defaults.main_model = "TEE/second"
    session = StorySession(
        StoryBundle(story=story, cast=cast), Config(), MockChatProvider(), root=tmp_path
    )
    tee = TeeClient("https://nano-gpt.com/api/v1", "k", "TEE/first")
    tee.due = lambda: False
    session.private_tee = tee
    assert session._tee_waits()
    with pytest.raises(TeeRefused, match="TEE/second's enclave hasn't been attested"):
        session._tee_guard()
    tee.model = "TEE/second"  # a guard: its own opens it
    session._tee_guard()
    assert not session._tee_waits()


def test_configure_takes_the_same_key_for_a_new_address(tmp_path, capsys):
    def configure(*args: str) -> str:
        assert cli.main(["--data-dir", str(tmp_path), "configure", *args]) == 0
        return capsys.readouterr().err

    configure("--key-storage", "file", "--base-url", "https://one.example/v1", "--api-key", "sk")
    said = configure("--base-url", "https://two.example/v1")
    assert "isn't sent to https://two.example" in said, "a guard: a kept key stays where it was for"
    assert load_config(tmp_path).active_provider().sendable().key_withheld
    said = configure("--base-url", "https://two.example/v1", "--api-key", "sk")
    assert "isn't sent" not in said
    assert not load_config(tmp_path).active_provider().sendable().key_withheld
    # And over plain http to another machine, where it says it is sent.
    said = configure("--base-url", "http://192.168.7.9:8080/v1", "--api-key", "sk")
    assert "it is sent there" in said and "isn't sent" not in said
    assert not load_config(tmp_path).active_provider().sendable().key_withheld


def test_a_private_models_check_that_never_ran_is_no_refusal(monkeypatch):
    def out_of_reach(_self, *_args):
        failure = ProviderError("no address for nano-gpt.com")
        failure.unreached = OUT_OF_REACH
        raise failure

    monkeypatch.setattr(PrivateModeProvider, "still_offered", lambda _self, _model: None)
    monkeypatch.setattr(PrivateModeProvider, "attest", out_of_reach)
    endpoint = ProviderConfig(
        name="n", base_url="https://nano-gpt.com/api/v1", api_key="k", model="private/glm-5-3"
    )
    check = check_attestation(endpoint)
    assert check.outcome == "error" and "Refused" not in check.headline


# --- playing a story ---------------------------------------------------------------------


class Teller(MockChatProvider):
    """The passage, and the scene read's answer, as they are set."""

    def __init__(self) -> None:
        super().__init__(["x"])
        self.sent: list[str] = []
        self.text = "A passage."
        self.scene: dict = {}
        self.answer: Callable[[str], str | None] = lambda _body: None

    def fetch_model_prices(self):
        return {}

    def fetch_reasoning_defaults(self):
        return {}

    def stream(self, request):
        body = "\n".join(part.text for message in request.messages for part in message.parts)
        self.sent.append(body)
        text = self.answer(body)
        if text is None:
            read = "THE CARD, before the latest passage" in body
            text = json.dumps(self.scene) if read else self.text
        yield TextDelta(text=text)
        yield StreamCompleted(
            usage=Usage(prompt_tokens=10, completion_tokens=5),
            finish_reason="stop",
            raw_usage={"prompt_tokens": 10},
        )


def play_on(tmp_path: Path, bundle: StoryBundle, **settings) -> tuple[StorySession, Teller]:
    bundle.story.defaults.main_model = "m"
    bundle.story.defaults.models_settled = True
    save_story_bundle(bundle, root=tmp_path)
    teller = Teller()
    config = Config(
        providers=[
            ProviderConfig(name="n", base_url="https://e.invalid/v1", model="m", api_key="k")
        ],
        active_provider_name="n",
        scene_model="reader",
        private_provider=ProviderConfig(
            name="private", base_url="http://localhost:1/v1", model="near"
        ),
        **settings,
    )
    session = StorySession(
        bundle,
        config,
        teller,
        root=tmp_path,
        estimator=TokenEstimator(counter=fallback_counter),
        learn_corrections=False,
    )
    session._save_config = lambda: None
    return session, teller


def a_story(tmp_path: Path, **settings) -> tuple[StorySession, Teller]:
    orla = Character(name="Orla Finch", summary="A smith.", is_player_available=True)
    story = Story(title="The forge", held_character_id=orla.id)
    return play_on(tmp_path, StoryBundle(story=story, cast=[orla]), **settings)


def says(session: StorySession, text: str) -> None:
    held = session.story.held_character_id
    list(session.send(TurnRequest(speaker_id=held, user_text=text, controlled_character_id=held)))


def scene_told(teller: Teller, since: int = 0) -> str:
    """The scene card in the first request to the storyteller after `since`."""
    body = next(b for b in teller.sent[since:] if "# TURN DIRECTIVES" in b)
    return body[body.index("# THIS SCENE") : body.index("# TURN DIRECTIVES")]


def passages(session: StorySession) -> list[Node]:
    return [n for n in session.full_path() if n.kind == "assistant"]


@pytest.mark.parametrize("how", ["regenerate", "change", "edit", "other take"])
def test_a_scenes_condensed_part_goes_when_a_message_of_it_reads_otherwise(tmp_path, how):
    session, _teller = a_story(tmp_path, private_budget=2_600, scene_reads="manual")
    says(session, "Before the scene.")
    near = Teller()
    filler = "The rain went on against the shutters and nobody closed them. " * 12
    said = iter(range(1, 100))

    def answer(body: str) -> str:
        if "THE SUMMARY SO FAR" in body or "condense" in body[:400].lower():
            return "In short: " + " ".join(sorted({w for w in body.split() if w[:4] == "fact"}))
        return f"fact{next(said)}x happens. {filler}"

    near.answer = answer
    session.enter_private(keep="disk", provider=near, model="near")
    span = session.open_span
    for turn in range(8):
        says(session, f"Turn {turn}.")
    history = session.private_history(span)
    first = next(n for n in history if n.kind == "assistant" and n.meta.private_span)
    covered = session._condensed_ids(span, history)
    assert first.id in covered and first.id != span.scene_summary_through
    gone = first.content.split()[0]
    assert gone in span.scene_summary
    if how == "edit":
        session.edit_node(first.id, "Nothing at all happens here. " + filler)
    elif how == "change":
        list(session.revise_passage(first.id, "gentler"))
    else:
        list(session.regenerate(first.id))
    if how == "other take":
        # Condensed again from the new take; then the first one put back.
        says(session, "On we go.")
        gone = next(
            n
            for n in session.private_history(span)
            if n.meta.private_span and n.kind == "assistant"
        ).content.split()[0]
        assert gone in span.scene_summary
        list(session.switch_take(next(iter(passages(session)[1:])).id, -1) or ())
    assert gone not in " ".join(node.content for node in session.full_path())
    before = len(near.sent)
    says(session, "Later.")
    session.summarise_private()
    assert not any(gone in body for body in near.sent[before:])


class Small(Teller):
    """A model that refuses a request over `most` tokens, and says how long
    each it was sent was."""

    def __init__(self, most: int) -> None:
        super().__init__()
        self.most, self.sizes = most, []
        self.text = "Something happens here. " + "The rain went on against the shutters. " * 20

    def stream(self, request):
        body = "\n".join(part.text for message in request.messages for part in message.parts)
        self.sizes.append(fallback_counter(body))
        if self.sizes[-1] > self.most:
            raise ProviderError(f"HTTP 400: at most {self.most} tokens")
        yield from super().stream(request)


def a_long_scene(tmp_path, most: int = 4_000, turns: int = 30) -> tuple[StorySession, Small]:
    session, _teller = a_story(tmp_path, private_budget=3_000, scene_reads="manual")
    says(session, "Before the scene.")
    near = Small(most)
    session.enter_private(keep="disk", provider=near, model="near")
    for turn in range(turns):
        says(session, f"Turn {turn}.")
    assert session.open_span.scene_summary
    return session, near


def test_a_long_scene_goes_on_after_an_edit_in_its_condensed_part(tmp_path):
    session, near = a_long_scene(tmp_path)
    first = next(n for n in session.span_nodes(session.open_span) if n.kind == "assistant")
    session.edit_node(first.id, first.content.replace("Something", "Nothing"))
    for turn in ("After.", "And after that."):
        says(session, turn)
        assert session.full_path()[-1].kind == "assistant"
    assert session.summarise_private()
    assert max(near.sizes) <= near.most, "condensed again a part at a time"


def test_a_scene_condensed_by_an_earlier_version_keeps_what_was_written(tmp_path):
    session, near = a_long_scene(tmp_path)
    span = session.open_span
    span.scene_summary, span.scene_summary_of = "Written by an earlier version.", None
    session.save()
    bundle = load_story_bundle(session.story.id, root=tmp_path)
    again = StorySession(
        bundle, session.config, Teller(), root=tmp_path, estimator=session.estimator
    )
    again.private_provider = near
    span, sent = again.open_span, len(near.sent)
    assert again._condensed_ids(span, again.private_history(span))
    says(again, "Later.")
    assert "Written by an earlier version." in near.sent[sent]
    # And from then on an edit in it counts, as in any other.
    first = next(n for n in again.span_nodes(span) if n.kind == "assistant")
    again.edit_node(first.id, "Nothing happens at all.")
    assert not again._condensed_ids(span, again.private_history(span))


def test_a_condensing_that_fails_costs_no_turn(tmp_path):
    session, _teller = a_story(tmp_path, private_budget=3_000, scene_reads="manual")
    near = Teller()
    near.text = "It rains. " * 150

    def answer(body: str) -> str | None:
        if "THE SUMMARY SO FAR" in body:
            raise ProviderError("HTTP 500: try later")
        return None

    near.answer = answer
    session.enter_private(keep="disk", provider=near, model="near")
    for turn in range(8):
        says(session, f"Turn {turn}.")
        assert session.full_path()[-1].kind == "assistant", "every turn has its passage"
    notes = [note for node in session.full_path() for note in node.meta.notes]
    assert any("couldn't be condensed (HTTP 500: try later)" in note for note in notes)


def test_undo_on_an_opening_puts_the_starting_scene_back(tmp_path):
    session, teller = a_story(tmp_path)
    story, orla = session.story, session.cast[0]
    story.setup.opening_mode = "as_written"
    story.setup.opening_text = "Tobin Ash waits by the well as Orla comes up the lane."
    story.setup.starting_scene = SceneState(location="The village green", situation="Market day.")
    teller.scene = {"location": "The bottom of the well", "situation": "Orla is drowning."}
    list(session.begin(orla.id))
    assert story.scene.location == "The bottom of the well"
    assert session.undo_scene_update()
    assert (story.scene.location, story.scene.situation) == ("The village green", "Market day.")
    assert story.scene.present_character_ids == [orla.id] and not session.scene_changed_here()
    # Kept there: what is sent again from the start begins in it.
    says(session, "I wave.")
    teller.scene = {"location": "The mill, three days on", "situation": "It burns."}
    says(session, "I run.")
    teller.scene, sent = {}, len(teller.sent)
    list(session.regenerate(passages(session)[1].id))
    assert "Location: The village green" in scene_told(teller, sent)
    first = next(n for n in session.path() if n.kind == "user")
    session.delete_from(first.id, take_back=True)
    assert story.scene.location == "The village green"
    # The opening itself taken out, however its read left it.
    session.delete_from(session.path()[0].id)
    assert story.scene.location == "The village green"


@pytest.mark.parametrize("restarted", [False, True])
@pytest.mark.parametrize("move", ["demote", "promote"])
def test_who_is_moved_keeps_their_place_where_the_story_begins(tmp_path, move, restarted):
    session, teller = a_story(tmp_path)
    story, orla = session.story, session.cast[0]
    wenna = Character(name="Wenna Holt", summary="A miller.")
    story.setup.opening_text = "It is dawn at the mill."
    start = story.setup.starting_scene
    start.location, start.present_character_ids = "The mill", [orla.id]
    if move == "demote":
        session.cast.append(wenna)
        start.present_character_ids.append(wenna.id)
    else:
        session.supporting.append(wenna)
        start.present_others = [wenna.name]
    session.sync_unstarted_scene()
    if restarted:
        list(session.begin(orla.id))
    getattr(session, move)(wenna.id)
    if restarted:
        bundle = fresh_playthrough(session.bundle, "Again")
        session, teller = play_on(tmp_path, bundle)
    list(session.begin(session.cast[0].id))
    told = scene_told(teller)
    here = told[told.index("IN THE SCENE") :].split("\n\n")[0]
    assert "Wenna Holt" in here, told
    present = session.story.scene
    assert len(present.present_character_ids) + len(present.present_others) == 2


@pytest.mark.parametrize("again", ["take back", "regenerate", "branch"])
def test_a_story_that_opens_with_a_private_scene_steps_back_to_its_start(tmp_path, again):
    session, teller = a_story(tmp_path)
    session.set_scene(SceneState(location="The forge", present_character_ids=[session.cast[0].id]))
    session.enter_private(keep="disk", provider=Teller(), model="near")
    says(session, "Between us.")
    list(session.close_private(""))
    teller.scene = {"location": "The cellar", "situation": "They hide from the raid."}
    says(session, "I go down.")
    assert session.story.scene.location == "The cellar"
    first = next(n for n in session.path() if n.kind == "user")
    teller.scene, sent = {}, len(teller.sent)
    if again == "take back":
        session.delete_from(first.id, take_back=True)
        assert session.story.scene.location == "The forge"
        says(session, "I stay.")
    elif again == "regenerate":
        list(session.regenerate())
    else:
        list(session.rewrite_from(first.id, "I stay up here."))
    assert "Location: The forge" in scene_told(teller, sent)


@pytest.mark.parametrize("keep", ["disk", "memory"])
def test_and_so_does_one_an_earlier_version_saved(tmp_path, keep):
    session, teller = a_story(tmp_path)
    session.set_scene(SceneState(location="The forge", present_character_ids=[session.cast[0].id]))
    session.enter_private(keep=keep, provider=Teller(), model="near")
    says(session, "Between us.")
    list(session.close_private(""))
    teller.scene = {"location": "The cellar", "situation": "They hide from the raid."}
    says(session, "I go down.")
    first = next(n for n in session.path() if n.kind == "user")
    first.meta.scene = None  # as it was saved
    session.save()
    bundle = load_story_bundle(session.story.id, root=tmp_path)
    again = StorySession(bundle, session.config, teller, root=tmp_path, estimator=session.estimator)
    assert again.story.scene.location == "The cellar", "where it stands"
    since = len(teller.sent)
    list(again.regenerate())
    assert "The forge" in scene_told(teller, since) and "cellar" not in scene_told(teller, since)
    again.delete_from(first.id, take_back=True)
    assert again.story.scene.location == "The forge"


@pytest.mark.parametrize("keep", ["disk", "memory"])
def test_a_card_set_by_hand_before_that_message_stands(tmp_path, keep):
    """The scene reads off, the live card was the only place it was kept."""
    session, teller = a_story(tmp_path)
    session.config.scene_reads = "manual"
    session.set_scene(SceneState(location="The forge", present_character_ids=[session.cast[0].id]))
    session.enter_private(keep=keep, provider=Teller(), model="near")
    says(session, "Between us.")
    list(session.close_private(""))
    session.set_scene(SceneState(location="The harbour wall", situation="Night."))
    says(session, "I wait.")
    for node in session.path():
        node.meta.scene = None  # as it was saved
    session.save()
    bundle = load_story_bundle(session.story.id, root=tmp_path)
    again = StorySession(bundle, session.config, teller, root=tmp_path, estimator=session.estimator)
    assert again.story.scene.location == "The harbour wall"
    since = len(teller.sent)
    says(again, "And then?")
    assert "The harbour wall" in scene_told(teller, since)


def test_undo_review_leaves_a_scene_card_changed_since(tmp_path):
    session, teller = a_story(tmp_path)
    elena = Character(name="Elena Ruiz", summary="A doctor.")
    session.supporting.append(elena)
    orla = session.cast[0]
    session.set_scene(
        SceneState(
            location="The forge",
            present_character_ids=[orla.id],
            present_others=["Elena Ruiz"],
            tracked=True,
        )
    )
    says(session, "I wait.")

    def review(**change) -> None:
        said = SettingsChange(reason="x", current="", id="c", **change)
        assert session.apply_review([said]) == {"c": None}

    # Corrected by hand since: the correction stays, by the names put back.
    review(kind="character", target="Elena Ruiz", field="name", value="Ida Voss")
    card = session.story.scene.model_copy(deep=True)
    assert card.present_others == ["Ida Voss"]
    card.location = "The cellar under the forge"
    session.set_scene(card)
    assert session.undo_review()
    assert session.story.scene.location == "The cellar under the forge"
    assert session.story.scene.present_others == ["Elena Ruiz"]
    # Read from a passage since: whoever was moved is there as before.
    review(kind="character_move", target="Elena Ruiz", value="cast")
    assert elena.id in session.story.scene.present_character_ids
    teller.scene = {"situation": "They argue."}
    says(session, "I ask her.")
    assert session.undo_review()
    scene = session.story.scene
    assert scene.situation == "They argue." and scene.present_others == ["Elena Ruiz"]
    assert scene.present_character_ids == [orla.id]
    # A guard: with nothing changed since, everything is as it was.
    before = [
        scene.model_copy(deep=True),
        *(n.model_copy(deep=True).meta.scene for n in session.nodes),
    ]
    review(kind="character_move", target="Elena Ruiz", value="cast")
    assert session.undo_review()
    assert [session.story.scene, *(n.meta.scene for n in session.nodes)] == before


def test_undo_review_puts_the_picture_style_back(tmp_path):
    session, _teller = a_story(tmp_path)
    session.story.image_style = "charcoal on brown paper"
    change = SettingsChange(
        kind="story", field="picture_style", value="anime", reason="x", current="", id="c"
    )
    assert session.apply_review([change]) == {"c": None}
    assert session.story.picture_style and session.undo_review()
    assert not session.story.picture_style
    assert session.story.image_style == "charcoal on brown paper"


BELL = """---
title: The bell
start: Day 1, 08:00
---
# World
A quiet valley.
# Characters
## Orla Finch
- role: player

A smith.
# Timeline
## The bell rings
- when: day 1
- pacing: any
- must happen: yes

The bell in the tower rings and rings.
"""


def test_a_retake_of_a_corrected_passage_is_no_further_passage(tmp_path):
    bundle = bundle_from_scenario(parse_plot_markdown(BELL).scenario)
    bundle.story.held_character_id = bundle.cast[0].id
    session, teller = play_on(tmp_path, bundle, plot_model="plot")
    teller.answer = lambda body: "Orla sweeps." if "# TURN DIRECTIVES" in body else "{}"
    event = session.story.plot.events[0].id
    says(session, "I sweep.")
    session.set_clock(session.chronicle.minutes + 60)
    for _ in range(6):
        list(session.regenerate())
    status = session.chronicle.events[event]
    assert (status.state, status.unconfirmed_passages) == ("directed", 1)
    # A guard: passages after it count as ever.
    says(session, "I sweep on.")
    assert session.chronicle.events[event].unconfirmed_passages == 2


def test_a_ledger_paid_for_is_on_the_log_without_its_chapter(tmp_path):
    session, _teller = a_story(
        tmp_path, story_ledger=True, archive_chunk_turns=2, auto_archive=False
    )

    class Cut(Teller):
        def sibling(self):
            return side

        def stream(self, request):
            if request.model == "summariser":
                yield TextDelta(text="Half a chap")
                yield StreamCompleted(usage=Usage(), finish_reason="length", raw_usage={})
                return
            yield from super().stream(request)

    side = Teller()
    side.text = "## BONDS\n- Orla owes the miller."
    for turn in range(4):
        says(session, f"On, {turn}.")
    session.story.defaults.summarization_model = "summariser"
    session.provider = Cut()
    with pytest.raises(ProviderError, match="cut off"):
        session.archive(session.next_chunk(allow_partial=True))
    kinds = [entry["kind"] for entry in read_api_log(session.story.id, root=tmp_path)]
    assert kinds.count("ledger_request") == kinds.count("ledger_response") == 1
    assert not session.summaries


# --- files read in ------------------------------------------------------------------------


def test_a_lorebook_of_countless_entries_is_refused_in_words():
    entries = [{"keys": [], "content": "x"}] * 10_001
    said = r"10,001 entries, and SealedLore reads 10,000 at most"
    with pytest.raises(LorebookError, match=said):
        lorebook_of({"entries": entries}, "Tides.json")
    with pytest.raises(LorebookError, match=said):  # SillyTavern's own shape
        lorebook_of({"entries": {str(n): e for n, e in enumerate(entries)}}, "Tides.json")
    card = {"name": "Ann Vale", "description": "A clerk.", "character_book": {"entries": entries}}
    path_card = {"spec": "chara_card_v2", "spec_version": "2.0", "data": card}
    with pytest.raises(CardError, match=said):
        read_card(Path("ann.json"), json.dumps(path_card).encode())
    card["character_book"]["entries"] = entries[:-1]  # a guard: as many as that are read
    assert read_card(Path("ann.json"), json.dumps(path_card).encode()).name == "Ann Vale"


def ann(**changes) -> Character:
    fields = {
        "name": "Ann Vale",
        "summary": "A clerk.",
        "full_description": "She counts coins for the mill.",
        "personality": "Dry.",
        "voice_notes": "Low, in short sentences.",
        "gender": "female",
        "competence": {"tiers": {"accounts": "expert"}},
    }
    return Character(**{**fields, **changes})


def there_and_back(character: Character, change: Callable[[dict], None] | None = None):
    """`character` as a card, changed in another app, and read in again."""
    data = json_card(card_data(character)[1])
    if change is not None:
        change(data["data"])
        data["description"] = data["data"]["description"]
    card = read_card(Path("ann.json"), json.dumps(data).encode())
    return character_from_card(card, keep_placeholders), card


def test_a_card_comes_back_with_everything_it_said(tmp_path):
    was = ann()
    now, card = there_and_back(was)
    kept = ("summary", "full_description", "personality", "voice_notes", "gender", "competence")
    assert {name: getattr(now, name) for name in kept} == {
        name: getattr(was, name) for name in kept
    }
    assert tavern_cards.changed_elsewhere(card) == []


def test_a_card_rewritten_in_another_app_comes_back_as_it_was_rewritten():
    new = "She robbed the mill and fled north."

    def rewrite(data: dict) -> None:
        data["description"] = data["description"].replace(ann().full_description, new)

    now, card = there_and_back(ann(), rewrite)
    assert now.full_description == new
    assert tavern_cards.changed_elsewhere(card) == [tavern_cards.CHANGED_ELSEWHERE]
    # What still ends the description as it was written is still apart from it.
    assert now.voice_notes == "Low, in short sentences." and now.competence == ann().competence
    assert now.personality == "Dry." and now.gender == "female"

    # Rewritten whole, voice and skills with it: they aren't kept beside it.
    now, _card = there_and_back(ann(), lambda data: data.update(description=new))
    assert now.full_description == new and not now.voice_notes
    assert not now.competence.tiers
    # A summary taken from the description follows it; one of the author's stays.
    assert now.summary == "A clerk."
    taken = ann(summary="She counts coins for the mill.")
    assert there_and_back(taken, lambda data: data.update(description=new))[0].summary == new


# --- a character's part in one plot ---------------------------------------------------------


THE_ROAD = """---
title: The Road
---
# Characters
## The survivor
- role: player
- part: you

## Your partner
- role: supporting
- swap: ask
- part: your partner
- hidden: no

# World
A road.
"""


def test_whoever_filled_a_part_leaves_it_with_that_story():
    bundle = bundle_from_scenario(parse_plot_markdown(THE_ROAD).scenario)
    part = bundle.supporting.characters[0]
    assert part.player_fills
    swap_in(bundle, part.id, Character(name="Mira Kest", full_description="My own."))
    mira = bundle.supporting.characters[0]
    assert mira.name == "Mira Kest" and mira.player_fills, "a guard: a Restart asks again"
    kept = kept_from_story(mira, "The Road")
    assert (kept.player_fills, kept.part, kept.swappable) == (False, None, None)
    # One kept before says it still: its copy in the next story doesn't.
    marked = kept.model_copy(update={"player_fills": True, "part": "your partner"})
    copy = story_copy(marked, [marked], None)
    assert (copy.player_fills, copy.part, copy.swappable) == (False, None, None)
    other = StoryBundle(story=Story(title="Another"), cast=[Character(name="Ann Vale"), copy])
    assert not any(card.player_fills for card, _hidden in swappable(other))


# --- whose {{char}} an entry's is, in a plot file --------------------------------------------


MILL = "{{char}} owns the mill and owes {{user}} nine coins."


def as_played(document: PlotDocument) -> list[str]:
    """What the lore of `document` says in a story made from its plot file."""
    parsed = parse_plot_markdown(render_plot_markdown(document).text)
    assert not [p for p in parsed.problems if "placeholder" in p.describe()]
    bundle = bundle_from_scenario(parsed.scenario)
    names = names_for(bundle.story, [*bundle.cast, *bundle.supporting.characters])
    return [names.entry(entry).content for entry in bundle.lore]


def a_mill_plot() -> PlotDocument:
    document = PlotDocument(title="The mill debt")
    document.characters.append(
        CharacterDoc(name="Ann Vale", role="player", choose=True, present=True, description="A.")
    )
    document.opening.notes = "Ann comes to the mill."
    return document


def test_a_cards_lore_keeps_whose_it_is_in_a_plot_file():
    entry = {"keys": ["mill"], "content": MILL, "comment": "The mill", "enabled": True}
    book = {"name": "", "entries": [{**entry, "insertion_order": 1, "extensions": {}}]}
    mira = Character(
        name="Mira Kest",
        full_description="{{char}} counts coins.",
        tavern=TavernFields(character_book=book),
    )
    said = ["Mira Kest owns the mill and owes Ann Vale nine coins."]
    document = a_mill_plot()
    bring_in(document, collection_offers([mira]), with_lore=True)
    assert as_played(document) == said

    # From another story, where the entry says it is hers.
    story = Story(title="The mill")
    lore = LoreEntry(title="The mill", content=MILL, keywords=["mill"], of_character="c-mira")
    other = StoryBundle(
        story=story,
        cast=[Character(id="c-ann", name="Ann Vale"), Character(id="c-mira", name="Mira Kest")],
        lore=[lore],
    )
    other.story.held_character_id = "c-ann"
    document = a_mill_plot()
    bring_in(document, story_offers(other))
    assert as_played(document) == said
    # And that story as a plot file of its own.
    other.story.setup.opening_text = "Ann comes to the mill."
    assert as_played(document_from_story(other, whole=True)) == said
    assert other.lore[0].content == MILL, "a guard: the story's own entry is as it was"


def errors_of(document: PlotDocument) -> list[str]:
    parsed = parse_plot_markdown(render_plot_markdown(document).text)
    return [problem.describe() for problem in parsed.problems if problem.error]


@pytest.mark.parametrize("use", ["revealed", "a place"])
def test_an_entry_titled_after_its_owner_is_called_one_name_in_a_plot(use):
    ann = Character(id="c-ann", name="Ann Vale", is_player_available=True)
    mira = Character(id="c-mira", name="Mira Kest")
    ledger = LoreEntry(title="{{char}}'s ledger", content=MILL, of_character="c-mira")
    bundle = StoryBundle(story=Story(title="The mill"), cast=[ann, mira], lore=[ledger])
    bundle.story.held_character_id = "c-ann"
    bundle.story.setup.opening_text = "{{char}} opens the door."
    bundle.story.world_bible = "{{char}} runs the only mill."
    bundle.story.setup.placeholders.char_id = "c-mira"

    def saved(document: PlotDocument) -> StoryBundle:
        """As the plot editor saves it: a new story, the plot read back."""
        before = document_from_story(bundle, whole=True)
        assert errors_of(document) == []
        made = fresh_playthrough(bundle, title="The mill, again")
        apply_document(document, made, before=before)
        return made

    document = document_from_story(bundle, whole=True)
    entry = document.lore[0]
    assert entry.name == "Mira Kest's ledger"
    event = EventDoc(title="The ledger", trigger="Ann looks.", tell="It is there.")
    if use == "revealed":
        event.reveals = [entry.name]
    else:
        document.lore.remove(entry)
        document.places.append(entry)
        event.at = entry.name
    document.events.append(event)
    made = saved(document)
    assert made.lore[0].title == "{{char}}'s ledger", "a guard: untouched, it is as it was"
    assert errors_of(document_from_story(made, whole=True)) == []
    assert plot_changes(document_from_story(made), made, begun=False).plot is not None
    # Renamed since: the plot calls it what it is called now.
    next(c for c in made.cast if c.name == "Mira Kest").name = "Mira Voss"
    again = document_from_story(made, whole=True)
    assert errors_of(again) == []
    named = again.events[0].reveals if use == "revealed" else [again.events[0].at]
    assert named == ["Mira Voss's ledger"]
    # And the story's own {{char}}, which a plot file has no card for.
    assert again.world == "Mira Voss runs the only mill."
    assert again.opening.notes == "Mira Voss opens the door."


def test_a_place_renamed_on_the_lore_page_is_renamed_in_its_plot():
    parsed = parse_plot_markdown(
        "---\ntitle: The mill\n---\n# World\nA river.\n\n# Characters\n## Ann Vale\n- role: "
        "player\n\nA.\n\n# Places\n## The old mill\nIt leans.\n\n# Optional events\n"
        "## The wheel\n- at: The old mill\n- trigger: Ann looks.\n\nIt turns.\n"
    )
    bundle = bundle_from_scenario(parsed.scenario)
    bundle.lore[0].title = "The new mill"
    document = document_from_story(bundle, whole=True)
    assert errors_of(document) == []
    assert [place.name for place in document.places] == ["The new mill"]
    assert document.lore == [] and document.events[0].at == "The new mill"


def test_a_new_playthrough_keeps_the_storys_private_rules(tmp_path):
    story = Story(title="The mill")
    story.private_prompt.mode = "custom"
    story.private_prompt.custom = "My rules."
    story.private_prompt.notes = "Keep it slow."
    bundle = StoryBundle(story=story, cast=[Character(name="Ann Vale")])
    again = fresh_playthrough(bundle, "The mill").story.private_prompt
    assert again == story.private_prompt and again is not story.private_prompt
    # A guard: a file for other people says nothing of them.
    path = tmp_path / "mill.json"
    write_scenario(path, scenario_from_bundle(bundle))
    assert "My rules." not in path.read_text(encoding="utf-8")


def test_a_card_of_countless_like_lines_is_compared_at_once():
    pytest.importorskip("PySide6")
    from sealedlore.gui.card_changes import marked_both

    lines = "- a\n" * 8_000
    began = time.monotonic()
    marked_both(lines, "- b\n" + lines)
    assert time.monotonic() - began < 2


# --- the message deleted, and what is after it ------------------------------------------------


def test_deleting_counts_an_ended_scenes_messages_as_the_page_shows_them(tmp_path):
    session, teller = a_story(tmp_path)
    says(session, "Hello.")
    session.enter_private(keep="disk", provider=teller, model="near")
    says(session, "A word in private.")
    says(session, "Another.")
    scene = [node for node in session.full_path() if node.meta.private_span]
    for _notice in session.close_private("They talked."):
        pass
    assert len(scene) == 4 and len(session.path()) == 3
    deletion = session.deletion_for(scene[0].id)
    assert (deletion.on_path, deletion.other_branches) == (5, 0)
    deletion = session.deletion_for(scene[-1].id)
    assert (deletion.on_path, deletion.other_branches) == (2, 0)
