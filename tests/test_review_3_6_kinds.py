"""What a review by kind of fault found (Dec 30 2026), below the window: each
fails on 80d55912 but where it says it is a guard."""

from __future__ import annotations

import builtins
import copy
import dataclasses
import errno
import json
import os
import random
import re
import struct
import subprocess
import sys
import threading
import time
import tracemalloc
import zipfile
import zlib
from pathlib import Path

import httpx
import pytest

import sealedlore.engine.session as session_module
from sealedlore.engine.characters import ITEMS_READ_MOST, parse_suggestions
from sealedlore.engine.plot_file import check_plot_document
from sealedlore.engine.reactions import (
    apply_views,
    content_sha,
    paragraphs,
    passage_views,
    seen_part,
)
from sealedlore.models.character import Character
from sealedlore.models.config import ProviderConfig
from sealedlore.models.image import GeneratedImage, ImageRef
from sealedlore.models.plot_file import FactDoc, PlotDocument
from sealedlore.models.scene import SceneState
from sealedlore.models.story import Story
from sealedlore.phone import api as phone_api
from sealedlore.providers.base import ProviderError, StreamCancelled
from sealedlore.providers.local_images import dimensions
from sealedlore.providers.private_mode import PrivateModeProvider
from sealedlore.providers.tee import TeeClient
from sealedlore.storage import atomic, collection, collection_backup, folder_lock, tavern_cards
from sealedlore.storage import scenario as scenario_module
from sealedlore.storage.image_meta import PNG_SIGNATURE, pixels_claimed
from sealedlore.storage.images import add_generated_images, clean_story_images, readable_images
from sealedlore.storage.paths import COLLECTION_ID, collection_dir, story_dir
from sealedlore.storage.picture_store import DiskPictures, MemoryPictures
from sealedlore.storage.repository import StoryBundle, load_story_bundle, save_story_bundle
from sealedlore.storage.scenario import leave_out_uncleaned
from sealedlore.storage.tavern_cards import CardError, read_card
from tests.test_passage_views import BOTH, moved, passage, view_calls
from tests.test_phone_api import CHANGES, NO_SCENE, answer, make
from tests.test_private import MARKER, build, enter, play, turn
from tests.test_reactions import a_cast
from tests.test_review_3_6_kinds_fixfiles import _backed_up, _characters
from tests.test_review_3_6_kinds_fixout import _jobs, _step_script
from tests.test_saving import _saved_twice, _turn_saved, bundle_of, chain
from tests.test_tee import CHECKED, SENT, UP_TO_DATE, receipt_server, streamed

# --- a memory-only scene never reaches the disk, whoever saves beside it -------------------


def on_disk(root: Path, story_id: str) -> str:
    """Every file of the story's folder, as text."""
    folder = root / "stories" / story_id
    return "".join(
        path.read_text(encoding="utf-8", errors="replace")
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    )


def test_what_a_save_took_of_the_story_holds_nothing_a_memory_scene_adds_after(tmp_path: Path):
    """A save looks at the story, then writes it. A memory-only scene's first
    turn, attached in between, was written with the rest: with no message of
    the scene yet, the save had been handed the story's own lists."""
    session, _main, held = build(tmp_path)
    play(session, turn(held, "I walk down the street."))
    enter(session, "memory")
    taken = session.bundle_to_save()  # the save's look at the story
    play(session, turn(held, f"I whisper {MARKER} to her."))  # the scene's first turn
    session.open_span.scene_summary = f"She was told {MARKER}."  # and its condensed part
    save_story_bundle(taken, root=tmp_path)  # ... and the save's writing of it
    assert MARKER not in on_disk(tmp_path, session.story.id)
    session.discard_private()


def test_a_save_beside_the_first_turn_of_a_memory_scene_writes_none_of_it(
    tmp_path: Path, monkeypatch
):
    """The same with two threads, as Ctrl+S did it while a job played the
    turn: the scene's words went to nodes.json, and the job's own save moved
    them to nodes.json.bak, where they stayed after the scene was discarded."""
    session, _main, held = build(tmp_path)
    play(session, turn(held, "I walk down the street."))
    private = enter(session, "memory")
    saving, attached, release = (threading.Event() for _ in range(3))
    real_save = session_module.save_story_bundle
    window_thread = threading.get_ident()

    def held_save(bundle, root=None):
        if threading.get_ident() == window_thread and not saving.is_set():
            saving.set()  # the save has what it will write ...
            assert attached.wait(20)  # ... and the turn is attached before it writes
        return real_save(bundle, root=root)

    monkeypatch.setattr(session_module, "save_story_bundle", held_save)
    real_attach = session._attach

    def attach(node, *, parent):
        real_attach(node, parent=parent)
        attached.set()

    monkeypatch.setattr(session, "_attach", attach)
    real_stream = private.stream

    def gated(request):
        assert release.wait(20)  # the reply waits until the disk has been looked at
        yield from real_stream(request)

    monkeypatch.setattr(private, "stream", gated)

    def job() -> None:
        assert saving.wait(20)
        play(session, turn(held, f"I whisper {MARKER} to her."))

    worker = threading.Thread(target=job)
    worker.start()
    try:
        session.save()
        assert MARKER not in on_disk(tmp_path, session.story.id)
    finally:
        release.set()
        worker.join(30)
    assert not worker.is_alive()
    assert MARKER not in on_disk(tmp_path, session.story.id)
    session.discard_private()
    assert MARKER not in on_disk(tmp_path, session.story.id)


def test_a_story_with_no_scene_open_is_saved_from_its_own_lists(tmp_path: Path):
    """A guard: nothing is copied for a story that has no memory-only scene
    open, the case of nearly every save."""
    session, _main, held = build(tmp_path)
    play(session, turn(held, "I walk down the street."))
    assert session.bundle_to_save() is session.bundle
    enter(session, "memory")
    play(session, turn(held, f"I whisper {MARKER} to her."))
    session.discard_private()
    assert session.bundle_to_save() is session.bundle


# --- Your characters, with the settings file beside them gone ------------------------------


@pytest.mark.parametrize("left", ["missing", "null"])
def test_your_characters_are_read_when_only_their_story_json_is_gone(tmp_path: Path, left: str):
    """characters/story.json holds a title and no character. Gone (a folder
    restored without it, a sync tool) while cast.json was whole, the page
    opened empty without a word, and the next character kept was saved over
    every other."""
    root = tmp_path / "data"
    bundle = collection.load_collection(root)
    bundle.cast += [collection.kept("Marcus Hale"), collection.kept("Jane Moss")]
    save_story_bundle(bundle, root=root)
    add_generated_images(
        COLLECTION_ID,
        [GeneratedImage(id="drawn-1", file="images/a.png", prompt="p", model="m", size="1x1")],
        root,
    )
    story_json = collection_dir(root) / "story.json"
    if left == "missing":
        story_json.unlink()
    else:
        story_json.write_text("null", encoding="utf-8")

    again = collection.load_collection(root)
    assert [c.name for c in again.cast] == ["Marcus Hale", "Jane Moss"]
    assert again.notices == [collection.STORY_MADE_AGAIN]
    # A picture drawn before is on its card already: it isn't put there again.
    assert again.story.card_pictures_taken == ["drawn-1"]
    again.cast.append(collection.kept("Newcomer"))
    save_story_bundle(again, root=root)
    kept = json.loads((collection_dir(root) / "cast.json").read_text(encoding="utf-8"))
    assert [c["name"] for c in kept] == ["Marcus Hale", "Jane Moss", "Newcomer"]


def test_a_folder_with_no_characters_is_still_nothing_kept_yet(tmp_path: Path):
    """A guard: before the first character is kept nothing is read or written."""
    root = tmp_path / "data"
    assert collection.load_collection(root).cast == []
    assert not collection_dir(root).exists()


# --- JSON from outside that is nothing but millions of empty lists --------------------------


def old_nests_deeper(data, limit=atomic.MAX_NESTING) -> bool:
    """`nests_deeper` as it was, to hold the new one to."""
    stack = [(data, 1)]
    while stack:
        item, depth = stack.pop()
        if depth > limit:
            return True
        if isinstance(item, dict):
            children = item.values()
        elif isinstance(item, list):
            children = item
        else:
            continue
        stack.extend((child, depth + 1) for child in children if isinstance(child, dict | list))
    return False


def old_whole_characters(value):
    """`whole_characters` as it was."""
    if isinstance(value, str):
        return atomic._whole(value)
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            lone = [k for k in item if isinstance(k, str) and atomic._LONE_SURROGATE.search(k)]
            for key in lone:
                item[atomic._whole(key)] = item.pop(key)
            pairs = list(item.items())
        elif isinstance(item, list):
            pairs = list(enumerate(item))
        else:
            continue
        for key, child in pairs:
            if isinstance(child, str):
                if atomic._LONE_SURROGATE.search(child):
                    item[key] = atomic._whole(child)
            elif isinstance(child, dict | list):
                stack.append(child)
    return value


def some_json(rng: random.Random, depth: int):
    """Anything json.loads can make, lone surrogates among its strings."""
    kind = rng.randrange(9 if depth else 6)
    if kind == 0:
        return rng.choice([None, True, False])
    if kind == 1:
        return rng.randrange(-5, 5)
    if kind == 2:
        return rng.random()
    if kind <= 5:
        return "".join(rng.choice(["a", "é", "\ud83d", "\ude00", "😀", "\udfff"]) for _ in range(3))
    if kind <= 7:
        return [some_json(rng, depth - 1) for _ in range(rng.randrange(4))]
    return {some_json(rng, 0).__str__()[:3] + str(i): some_json(rng, depth - 1) for i in range(3)}


def test_the_walks_over_json_from_outside_say_what_they_always_said():
    """A guard: both walks were rewritten to copy nothing; on a few thousand
    values of every shape they answer as the old ones did."""
    rng = random.Random(3)
    for _round in range(3000):
        value = some_json(rng, rng.randrange(6))
        for limit in (1, 2, 3, 5):
            assert atomic.nests_deeper(value, limit) == old_nests_deeper(value, limit)
        assert atomic.whole_characters(copy.deepcopy(value)) == old_whole_characters(
            copy.deepcopy(value)
        )
    chain: list = []
    for _level in range(250):
        chain = [chain, 1, "a"]
    assert atomic.nests_deeper(chain) and not atomic.nests_deeper(chain, 251)
    assert atomic.nests_deeper({"a": {"b": [1]}}, 2) and not atomic.nests_deeper({"a": {"b": 1}}, 2)
    assert not atomic.nests_deeper("text") and not atomic.nests_deeper([], 1)


def test_json_that_is_millions_of_empty_lists_is_refused_before_it_is_read(tmp_path: Path):
    """Every limit on a file from outside was on its bytes. A card, zip or
    picture of 20 KB unpacked to JSON of nothing but empty lists, which took
    over a gigabyte and held the window for ten seconds as it was read, to be
    refused only then."""
    bomb = "[" + "[]," * (atomic.CONTAINERS_MOST + 1) + "[]]"
    for text in (bomb, bomb.encode("utf-8")):
        with pytest.raises(atomic.TooManyItems) as refused:
            atomic.outside_json(text)
        assert isinstance(refused.value, json.JSONDecodeError)
    # As a character card (a CHARX's card.json): refused as any file that is no card.
    charx = tmp_path / "x.charx"
    with zipfile.ZipFile(charx, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("card.json", bomb)
    assert charx.stat().st_size < 100_000
    with pytest.raises(CardError):
        read_card(charx)
    # A guard: what a real file holds is read as ever, brackets in its text too.
    real = {"entries": [{"keys": ["{{char}}", "[tag]"], "n": i} for i in range(5000)]}
    assert atomic.outside_json(json.dumps(real)) == real


# --- who saw which part of a passage is asked once ------------------------------------------


@pytest.mark.parametrize(
    ("reply", "asked"),
    [
        ("not json at all", 2),
        ("{}", 2),
        ('{"Somebody Else": [1]}', 2),
        ('{"Maela Orr": "the first"}', 2),
        ('{"error": "no passage given"}', 2),
    ],
)
def test_a_passage_whose_views_cant_be_read_is_not_asked_about_again(
    tmp_path: Path, reply: str, asked: int
):
    """With characters on their own model, a passage that moves for one is
    read once for who saw which part. When the reply couldn't be read, or left
    someone out, nothing was kept for them, and the passage was asked about
    again at every round for as long as it was among the newest twelve: up to
    two dozen calls a turn, with nothing said. (A reply that says it for
    nobody asked about is asked for once more, and then no more.)"""
    session, node = moved(tmp_path)
    session.provider.responses = [reply]
    for _round in range(4):
        list(session.mark_views(session.path()))
    assert len(view_calls(session)) == asked
    # It counts whole for her, as before, and that is on the disk.
    assert seen_part(node, session.cast[1]) is None
    kept = load_story_bundle(session.story.id, root=tmp_path).nodes[-1]
    assert kept.meta.seen_parts_of == content_sha(node.content)
    # Changed, it is another passage: asked about again.
    node.content += "\n\nA third paragraph."
    list(session.mark_views(session.path()))
    assert len(view_calls(session)) == asked + 1


def test_a_reply_cut_short_is_not_used_and_asked_for_once_more(tmp_path: Path, monkeypatch):
    session, node = moved(tmp_path)
    real = session.provider.complete

    def cut_short(request):
        text, completed = real(request)
        return text, dataclasses.replace(completed, finish_reason="length")

    monkeypatch.setattr(session.provider, "complete", cut_short)
    for _round in range(4):
        list(session.mark_views(session.path()))
    assert len(view_calls(session)) == 2
    # '{"Maela Orr": [1]}' came, cut short: none of it stands.
    assert seen_part(node, session.cast[1]) is None


def test_one_reply_that_cant_be_read_doesnt_decide_who_saw_what_for_good(tmp_path: Path):
    """What a reader of that fix found: one reply that wasn't JSON, or ran
    out of room, now stamped everyone asked about as there for all of the
    passage for as long as its text stood, where the next round used to ask
    again and usually got an answer. The passages this read is for are the
    ones where someone was elsewhere for a part."""
    session, node = moved(tmp_path)
    session.provider.responses = ["I can't tell from this.", '{"Maela Orr": [1]}']
    said = [getattr(n, "text", "") for n in session.mark_views(session.path())]
    assert any("once more" in text and "counts whole" in text for text in said)
    assert seen_part(node, session.cast[1]) is None  # whole, until it is read
    assert node.meta.seen_parts_of is None
    list(session.mark_views(session.path()))
    assert seen_part(node, session.cast[1]) == paragraphs(node.content)[0]
    list(session.mark_views(session.path()))
    assert len(view_calls(session)) == 2


@pytest.mark.parametrize("reply", ['{"Maela Orr": ["1"]}', '{"Maela Orr": [1.0]}'])
def test_a_number_in_the_wrong_dress_is_still_the_paragraph_it_names(tmp_path: Path, reply: str):
    """And a model that answers with "1" or 1.0 has answered: read as
    anything but whole numbers, its answer counted for nothing and she was
    given the whole passage at every later round."""
    session, node = moved(tmp_path)
    session.provider.responses = [reply]
    for _round in range(3):
        list(session.mark_views(session.path()))
    assert len(view_calls(session)) == 1
    assert seen_part(node, session.cast[1]) == paragraphs(node.content)[0]
    # A guard: what is no paragraph's number is no answer.
    other = passage()
    for bad in ('{"Maela Orr": [true]}', '{"Maela Orr": [1.5]}', '{"Maela Orr": ["one"]}'):
        assert not apply_views(bad, other, [session.cast[1]])


def test_someone_the_reply_leaves_out_keeps_the_others_parts():
    """Two asked about, one named: hers are kept, his count whole, and neither
    is asked about again."""
    node = passage(scene=SceneState(location="The road", present_character_ids=[]))
    serrik, maela = a_cast()[0], a_cast()[1]
    assert [len(ask) for *_, ask in passage_views([node], [serrik, maela], start=BOTH)] == [2]
    assert apply_views('{"Maela Orr": [1]}', node, [serrik, maela])
    assert seen_part(node, maela) == "In the undercroft Serrik and Maela argue over the map."
    assert seen_part(node, serrik) is None
    assert passage_views([node], [serrik, maela], start=BOTH) == []


def test_a_view_of_every_paragraph_is_the_passage_as_written():
    """A guard: all of a passage is the passage, not its paragraphs put
    together again."""
    node = passage("First.\n\n\nSecond.   ")
    assert apply_views('{"Maela Orr": [1, 2]}', node, [a_cast()[1]])
    assert seen_part(node, a_cast()[1]) is None
    assert apply_views('{"Maela Orr": [2]}', node, [a_cast()[1]])
    assert seen_part(node, a_cast()[1]) == "Second."


# --- a TEE reply checked while its model is attested again ----------------------------------


def tee_client(handler) -> TeeClient:
    return TeeClient(
        "https://nano-gpt.com/api/v1",
        "k",
        "TEE/glm-5.3-flash",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        intel=lambda raw, session: UP_TO_DATE,
        nvidia=lambda answer, nonce, session: 8,
        wall=lambda: CHECKED,
    )


def checked(client: TeeClient) -> str:
    return client.check_reply("req_9", sent_at=SENT, receipt_id="rcpt-1", body_hash=streamed())


def test_a_reply_checked_while_its_model_is_attested_again_isnt_called_failed():
    """One client, two threads: a background reply (a chapter of a TEE chat)
    was being checked while the next turn attested the model again, which
    emptied the attested keys as it began. The check found its signer among
    no keys: "failed", of an honest reply, said to the author and logged."""
    real = receipt_server(aci="bound")._transport.handler
    in_lookup, attesting, check_done = (threading.Event() for _ in range(3))
    racing = threading.Event()

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if racing.is_set() and "/tee/signature/" in url:
            in_lookup.set()  # the check's lookup is out ...
            assert attesting.wait(20)  # ... while the attestation begins
        if racing.is_set() and "/tee/attestation" in url and not attesting.is_set():
            attesting.set()  # the attestation's first request is out ...
            assert check_done.wait(20)  # ... and takes as long as the check does
        return real(request)

    client = tee_client(handler)
    client.attest()
    assert checked(client) == "verified"
    racing.set()
    marks: list[str] = []

    def check() -> None:
        try:
            marks.append(checked(client))
        except Exception as exc:  # noqa: BLE001 - whatever it raised is the test's answer
            marks.append(f"raised {type(exc).__name__}")
        finally:
            check_done.set()

    beside = threading.Thread(target=check)
    beside.start()
    assert in_lookup.wait(20)
    assert client.attest().verified
    beside.join(20)
    assert marks == ["verified"]
    assert checked(client) == "verified"


def test_a_replys_check_isnt_given_the_time_or_the_stop_of_an_attestation_beside_it():
    """Begun a moment later, the check was given the attestation's deadline
    and its Stop, and was given up with it: "not verified"."""
    client = tee_client(receipt_server(aci="bound")._transport.handler)
    client.attest()
    client._deadline = time.monotonic() - 1  # another thread's attestation, out of time ...
    client.stopped = lambda: True  # ... and stopped
    try:
        assert checked(client) == "verified"
    finally:
        client._deadline, client.stopped = None, None


def test_an_attestation_that_fails_still_leaves_nothing_to_check_against():
    """A guard: what a refused attestation found is never what replies are
    held to, and neither is what stood before it."""
    real = receipt_server(aci="bound")._transport.handler
    refuse = threading.Event()

    def handler(request: httpx.Request) -> httpx.Response:
        if refuse.is_set() and "/tee/attestation" in str(request.url):
            return httpx.Response(500, json={"error": {"message": "no"}})
        return real(request)

    client = tee_client(handler)
    client.attest()
    assert client.signers
    refuse.set()
    with pytest.raises(ProviderError):
        client.attest()
    assert not client.signers and client.keyset is None and client.signing_address is None
    with pytest.raises(ProviderError, match="signs no replies"):
        checked(client)


def test_an_attestation_the_author_stopped_leaves_what_stood():
    """A Stop says nothing of the enclave: the replies sent before it are
    still held to what they were sent under."""
    client = tee_client(receipt_server(aci="bound")._transport.handler)
    client.attest()
    stood = client.signers
    client.stopped = lambda: True
    with pytest.raises(StreamCancelled):
        client.attest()
    client.stopped = None
    assert client.signers == stood and stood
    assert checked(client) == "verified"


# --- a story from before pictures were cleaned, with one the disk won't give ---------------


def test_one_picture_that_cant_be_read_doesnt_keep_an_old_story_shut(tmp_path: Path, monkeypatch):
    """Pictures of a story saved before they were cleaned are cleaned once as
    it opens. One file the disk refused raised out of that, and the story
    could not be opened at all."""
    session, _main, _held = build(tmp_path)
    folder = tmp_path / "stories" / session.story.id / "images"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "locked.png").write_bytes(b"not read")
    real = Path.read_bytes

    def refused(path: Path) -> bytes:
        if path.name == "locked.png":
            raise PermissionError(13, "Permission denied", str(path))
        return real(path)

    monkeypatch.setattr(Path, "read_bytes", refused)
    assert clean_story_images(session.story.id, tmp_path) == ["images/locked.png"]


# --- four small ones the fixers found beside their own -------------------------------------


def test_a_stop_before_a_sealed_clients_second_line_exists_reaches_it():
    """A private scene's own client is a sealed one used directly: its second
    line, made after a Stop was pressed, started unstopped (as every client's
    did), and the read on it went out."""
    provider = PrivateModeProvider(
        ProviderConfig(name="nano", base_url="https://nano-gpt.com/api/v1", api_key="sk-test")
    )
    provider.cancel()
    assert provider.sibling()._cancelled
    provider.reset_cancel()
    assert not provider.sibling()._cancelled
    provider.close()


def test_a_size_of_a_local_picture_server_that_is_no_number_is_no_size():
    """ "²" is a digit to `str.isdigit` and not to `int`: a size written with
    it raised out of the request for a picture."""
    square = dimensions("1k", "sd_xl_base")
    assert dimensions("²x²", "sd_xl_base") == square
    assert dimensions("9" * 5000 + "x64", "sd_xl_base") == square
    assert dimensions("1024x768", "sd_xl_base") == (1024, 768)


def test_a_scan_naming_tens_of_thousands_is_read_only_so_far():
    letters = "abcdefghijklmnopqrstuvwxyz"
    names = [
        f"Q{letters[i // 676]}{letters[i // 26 % 26]}{letters[i % 26]}rell" for i in range(5000)
    ]
    reply = json.dumps([{"name": name, "description": "x"} for name in names])
    assert len(parse_suggestions(reply, known=set())) == ITEMS_READ_MOST


def test_a_facts_value_with_a_long_gap_in_it_is_checked_at_once():
    """A dash between spaces was looked for from every space of a run: a
    value of forty thousand of them held the plot editor's check for seconds."""
    document = PlotDocument(
        title="A plot", facts=[FactDoc(name="door", initial="shut", values=[" " * 40000 + "x"])]
    )
    began = time.process_time()
    check_plot_document(document)
    assert time.process_time() - began < 2
    # A guard: what breaks a value still does.
    broken = PlotDocument(facts=[FactDoc(name="door", initial="shut - or not")])
    assert any("can't be a value" in p.message for p in check_plot_document(broken)[1])


# --- what a reader of the fixes found: the phones' page behind a private scene's end --------


WITH_TEXT = [change for change in CHANGES if change[0] != "/api/stop"]


@pytest.mark.parametrize(("path", "body"), WITH_TEXT)
def test_what_a_page_sends_for_a_scene_that_has_ended_is_refused(path, body):
    """The page lets go of a private scene's text when it hears the scene has
    ended. One that hadn't heard (its tab asleep, its stream gone) still
    showed that text, and its Send was taken as an ordinary turn: the scene's
    words to the story's own model, and into nodes.json. The page says which
    scene it takes to be open, and the desktop refuses when that isn't so."""
    api, backend = make()
    scene: list[str | None] = [None]  # which scene is open on the desktop
    backend.state = lambda: {"busy": False, "scene": scene[0]}
    status, said = answer(api, "POST", path, {**body, "story": "shared", "scene": "span-1"})
    assert (status, said.get("error")) == (409, phone_api.ANOTHER_SCENE)
    assert said["another_story"] is True  # the page catches up by it, and lets go of the text
    assert backend.calls == []
    # The other way round too: a scene begun that the page hasn't heard of.
    scene[0] = "span-2"
    status, _ = answer(api, "POST", path, {**body, "story": "shared", "scene": None})
    assert status == 409 and backend.calls == []
    # A guard: as the page shows it, it goes.
    status, _ = answer(api, "POST", path, {**body, "story": "shared", "scene": "span-2"})
    assert status in (200, 202) and len(backend.calls) == 1


@pytest.mark.parametrize(("path", "body"), WITH_TEXT)
def test_a_page_that_names_no_scene_is_asked_to_reload(path, body):
    """What a reader of that fix found: the scene was checked only for a page
    that named one. A page loaded before the update names the story and no
    scene, so its Send after a scene's end was still taken as an ordinary
    turn: the fault left open for exactly the pages that can't have the
    page's half of the fix. It is asked to reload, as one that names no
    story is."""
    api, backend = make()
    status, said = answer(api, "POST", path, {**body, "story": "shared"}, scene=NO_SCENE)
    assert (status, said.get("error")) == (409, phone_api.OLD_PAGE)
    assert backend.calls == []


def test_a_stop_is_taken_whatever_scene_the_page_shows():
    """And a Stop carries no text: held to the scene, a page behind on it was
    refused without a word while the job ran on, and was paid for."""
    api, backend = make()
    backend.state = lambda: {"busy": True, "scene": "span-2"}
    for scene in ("span-1", None, NO_SCENE):
        status, _ = answer(api, "POST", "/api/stop", {"story": "shared"}, scene=scene)
        assert status in (200, 202)
    assert len(backend.calls) == 3
    # A guard: it is still held to the story.
    status, said = answer(api, "POST", "/api/stop", {"story": "another"})
    assert (status, said.get("error")) == (409, phone_api.ANOTHER_STORY)


def test_the_page_names_the_scene_and_lets_go_of_what_another_storys_model_offered():
    """Read from the page: what it sends names the scene it shows; another
    story opened drops the suggestions and the turn that came back (a private
    model's suggestions stood over the next story's box); and a state fetched
    before a newer one came by the stream is not taken after it."""
    script = (Path(phone_api.__file__).parent / "static" / "app.js").read_text(encoding="utf-8")
    act = script[script.index("async function act(") : script.index("function messageOf(")]
    assert "S.state.scene" in act and "{ story, scene }" in act
    take = script[script.index("function takeState(") : script.index("function leftScene(")]
    assert "leftStory(before, state)" in take and "dropOffers()" in take
    offers = script[script.index("function dropOffers(") :][:400]
    assert "S.suggestions = null" in offers and "S.returned = null" in offers
    refresh = script[
        script.index("async function refreshAll(") : script.index("function takeState(")
    ]
    assert "if (S.heard === heard) takeState(answer.data);" in refresh


def test_the_page_keeps_no_returned_turn_of_a_scene_it_knows_has_ended():
    """What a reader of that fix found, read from the page: a turn written in
    a scene that comes back by the stream after the page has heard of the
    scene's end (by a route's answer, which runs ahead of the stream) went
    into the box, and Send took it to the story's own model. The desktop
    says which scene it comes back in (tests/test_review_3_5_phone.py), and
    the page keeps none of a scene it doesn't show as open. And a turn held
    back that goes with the story left is said, where it went without a word."""
    script = (Path(phone_api.__file__).parent / "static" / "app.js").read_text(encoding="utf-8")
    events = script[script.index('case "queued_returned"') : script.index('case "revoked"')]
    assert "data.scene" in events and "S.state.scene" in events
    assert events.index("break;") < events.index("S.returned = {")
    offers = script[script.index("function dropOffers(") : script.index("function leftScene(")]
    assert "const held = Boolean(S.returned);" in offers and "if (held) toast(" in offers


# --- what a reader of the fixes found: the release's other files ----------------------------


@pytest.mark.skipif(sys.platform == "win32", reason="the workflow's shell is the Linux runner's")
def test_the_release_holds_every_file_it_attaches_to_what_the_build_job_uploaded(tmp_path: Path):
    """The release job held the AppImage to the build job's own checksum, and
    took the update information, the checksum file and whatever lay in tor's
    folder from the same artifact as they came: an updater follows the first
    to the file it fetches, and the last is attached by whatever is there."""
    build, release = _jobs()
    assert "      files: ${{ steps.files.outputs.files }}\n" in build
    summed = build.index("      - name: What is uploaded, by its checksums\n")
    assert summed < build.index("actions/upload-artifact@")
    check = "Everything with it is what the build job uploaded"
    checked = release.index(f"      - name: {check}\n")
    assert checked < release.index("actions/attest@") < release.index("gh release create")

    name = "SealedLore-9.9.9-x86_64.AppImage"
    dist = tmp_path / "dist"
    (dist / "tor").mkdir(parents=True)
    for file, holds in ((name, b"the app"), (f"{name}.sha256", b"sum"), (f"{name}.zsync", b"z")):
        (dist / file).write_bytes(holds)
    (dist / "tor" / "tor_1.deb").write_bytes(b"tor")

    def run(script: str, flags: str = "-euo pipefail", **env: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["bash", *flags.split(), "-c", script],
            cwd=tmp_path,
            env={"PATH": os.environ["PATH"], **env},
            capture_output=True,
            text=True,
            timeout=60,
        )

    told = tmp_path / "output"
    summing = _step_script(build, "What is uploaded, by its checksums")
    assert run(summing, GITHUB_OUTPUT=str(told)).returncode == 0
    uploaded = told.read_text(encoding="utf-8").strip().removeprefix("files=")
    assert re.fullmatch(r"[0-9a-f]{64}", uploaded)
    script = _step_script(release, check)
    assert run(script, UPLOADED=uploaded).returncode == 0
    # A tag with none of tor's files (every tag but the one tor falls back
    # on, and a run by hand) has no such folder: the step passed only in the
    # shell GitHub gives a step by default (`bash -e`), and failed without a
    # word in one with pipefail. Both, and the same sum either way.
    bare = tmp_path / "bare"
    (bare / "dist").mkdir(parents=True)
    (bare / "dist" / name).write_bytes(b"the app")
    sums = []
    for flags in ("-e", "-eo pipefail", "-euo pipefail"):
        told.unlink()
        ran = subprocess.run(
            ["bash", *flags.split(), "-c", summing],
            cwd=bare,
            env={"PATH": os.environ["PATH"], "GITHUB_OUTPUT": str(told)},
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert (ran.returncode, ran.stderr) == (0, ""), flags
        sums.append(told.read_text(encoding="utf-8").strip().removeprefix("files="))
    assert len(set(sums)) == 1 and re.fullmatch(r"[0-9a-f]{64}", sums[0])
    ran = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", script],
        cwd=bare,
        env={"PATH": os.environ["PATH"], "UPLOADED": sums[0]},
        capture_output=True,
        timeout=60,
    )
    assert ran.returncode == 0
    assert run(script, UPLOADED=uploaded).returncode == 0
    assert run(script, UPLOADED="").returncode == 1  # no sum from the build job: no release
    (dist / f"{name}.zsync").write_bytes(b"points somewhere else")
    changed = run(script, UPLOADED=uploaded)
    assert changed.returncode == 1 and "nothing is attested or released" in changed.stderr
    (dist / f"{name}.zsync").write_bytes(b"z")
    assert run(script, UPLOADED=uploaded).returncode == 0
    (dist / "tor" / "another.deb").write_bytes(b"put there by another job of the run")
    assert run(script, UPLOADED=uploaded).returncode == 1


# --- what a reader of the fixes found: a picture of too many pixels, by the command line ----


def a_png(width: int, height: int) -> bytes:
    """A whole PNG of one colour, as small as it can be written."""

    def chunk(kind: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
        )

    rows = zlib.compress((b"\0" + bytes(3 * width)) * height, 9)
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return PNG_SIGNATURE + chunk(b"IHDR", header) + chunk(b"IDAT", rows) + chunk(b"IEND", b"")


def test_a_pictures_pixels_are_read_from_its_header_alone():
    assert pixels_claimed(a_png(40, 30)) == 1200
    assert pixels_claimed(PNG_SIGNATURE + bytes(4) + b"IHDR" + struct.pack(">II", 60000, 60000))
    frame = b"\xff\xc0" + struct.pack(
        ">HBHH", 17, 8, 300, 200
    )  # a JPEG's frame: 200 wide, 300 high
    jpeg = b"\xff\xd8" + b"\xff\xe0" + struct.pack(">H", 4) + b"JF" + frame
    assert pixels_claimed(jpeg) == 60000
    lossless = (
        b"RIFF" + bytes(4) + b"WEBPVP8L" + bytes(4) + b"\x2f" + struct.pack("<I", 99 | 49 << 14)
    )
    assert pixels_claimed(lossless + bytes(8)) == 100 * 50
    # As short as a lossless picture of one colour is, whatever its size.
    assert len(lossless) == 25 and pixels_claimed(lossless) == 100 * 50
    extended = b"RIFF" + bytes(4) + b"WEBPVP8X" + bytes(8) + (399).to_bytes(3, "little")
    assert pixels_claimed(extended + (299).to_bytes(3, "little")) == 400 * 300
    for nothing in (
        b"",
        b"GIF89a" + bytes(20),
        b"\xff\xd8\xff",
        PNG_SIGNATURE,
        b"RIFF" + bytes(30),
    ):
        assert pixels_claimed(nothing) == 0


def test_the_command_lines_import_leaves_out_a_picture_of_too_many_pixels(monkeypatch):
    """A picture claiming 64 million pixels is 249 KB as a file and most of a
    second to decode each time its message is built. The window's imports
    were given a limit; the command line's, moved onto a path of their own
    the same night, kept such a picture as it came, with nothing said."""
    monkeypatch.setattr(scenario_module, "PIXELS_MOST", 1000)
    story = Story(title="Theirs")
    owner = Character(
        name="Ann Marsh",
        reference_images=[
            ImageRef(id="r1", file="images/refs/big.png"),
            ImageRef(id="r2", file="images/refs/small.png"),
        ],
    )
    bundle = StoryBundle(story=story, cast=[owner])
    bundle.pending_files = {
        "images/refs/big.png": a_png(40, 30),
        "images/refs/small.png": a_png(20, 20),
    }
    said = leave_out_uncleaned(bundle)
    assert list(bundle.pending_files) == ["images/refs/small.png"]
    assert [ref.id for ref in owner.reference_images] == ["r2"]
    assert len(said) == 2 and "images/refs/big.png" in said[0] and "pixels" in said[0]


# --- what readers of the fixes found: a card just under the limit ---------------------------


def test_a_card_is_held_to_far_fewer_lists_and_objects_than_a_whole_backup():
    """Four million was refused, and a card of 11 KB just under it still took
    a gigabyte and five seconds: the limit was a whole backup's, and the card
    reader went through what it had read a third time with a walk of its own
    that made a list of everything."""
    assert atomic.CONTAINERS_USUAL * 4 <= atomic.CONTAINERS_MOST
    card = "[" + "[]," * atomic.CONTAINERS_USUAL + "[]]"
    with pytest.raises(atomic.TooManyItems):
        atomic.outside_json(card)
    # A guard: a whole backup's own reader takes as many, and more.
    assert len(atomic.loads(card)) == atomic.CONTAINERS_USUAL + 1


def test_the_card_readers_walk_is_the_one_everything_from_outside_gets():
    """A guard: what a card's JSON comes out as, and how deep it may nest."""
    data = {"name": "Elena \ud83d", "data": {"tags": ["a\udc00", 1, None], "deep\ud800": {"x": []}}}
    assert tavern_cards._mended(copy.deepcopy(data), "x.json") == {
        "name": "Elena \ufffd",
        "data": {"tags": ["a\ufffd", 1, None], "deep\ufffd": {"x": []}},
    }
    nested: list = []
    for _level in range(tavern_cards.MAX_NESTING - 1):
        nested = [nested]
    assert tavern_cards._mended(nested, "x.json") is nested
    with pytest.raises(CardError, match="nested"):
        tavern_cards._mended([nested], "x.json")


def test_a_line_of_a_backups_log_is_read_as_anything_from_outside_is(tmp_path: Path):
    """The log of a backup of Your characters was read a line at a time with
    a bare parse: a zip of 12 KB whose lines were millions of empty lists
    took 250 MB a line as the backup was put back."""
    backup = tmp_path / "theirs.sealedlore-characters.zip"
    # An object, as a record of the log is: a list would be left out either way.
    bomb = '{"id": "bomb", "x": [' + "[]," * (collection_backup.LOG_LINE_ITEMS + 5) + "[]]}"
    real = {"kind": "image_response", "id": "kept"}
    with zipfile.ZipFile(backup, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(collection_backup.LOG, f"{bomb}\n{json.dumps(real)}\n")
    with zipfile.ZipFile(backup) as archive:
        assert list(collection_backup._log(archive)) == [real]


def test_a_backups_log_is_held_to_what_a_whole_backup_may_hold(tmp_path: Path):
    """A reader of that fix: a line was bounded, and the log wasn't. 850
    lines of a hundred thousand lists each, a zip of 252 KB, held the window
    for six seconds and went into Your characters' own log. Past what a
    whole backup may hold, the rest of the log is left unread."""
    backup = tmp_path / "theirs.sealedlore-characters.zip"
    line = '{"id": "line", "x": [' + "[]," * (collection_backup.LOG_LINE_ITEMS - 10) + "[]]}"
    lines = atomic.CONTAINERS_MOST // collection_backup.LOG_LINE_ITEMS + 5
    first, last = {"kind": "image_response", "id": "first"}, {"kind": "image_response", "id": "z"}
    log = "\n".join([json.dumps(first), *([line] * lines), json.dumps(last)]) + "\n"
    with zipfile.ZipFile(backup, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(collection_backup.LOG, log)
    began = time.process_time()
    with zipfile.ZipFile(backup) as archive:
        read = list(collection_backup._log(archive))
    assert read[0] == first and last not in read
    assert len(read) < lines
    assert time.process_time() - began < 10


# --- what readers of the fixes found: pictures the disk refused, and a list half readable ----


def test_a_picture_the_disk_refused_is_cleaned_at_the_next_open(tmp_path: Path, monkeypatch):
    """The once-a-story cleaning counted a picture the disk wouldn't give
    just then with those nothing can clean, and was marked done: never tried
    again, the picture went into a story backup with its hidden data."""
    session, _main, _held = build(tmp_path)
    session.story.images_cleaned = False
    folder = tmp_path / "stories" / session.story.id / "images"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "held.png").write_bytes(a_png(4, 4))
    real = Path.read_bytes
    refusing = [True]

    def read(path: Path) -> bytes:
        if refusing[0] and path.name == "held.png":
            raise PermissionError(13, "Permission denied", str(path))
        return real(path)

    monkeypatch.setattr(Path, "read_bytes", read)
    unread: list[str] = []
    assert clean_story_images(session.story.id, tmp_path, unread=unread) == []
    assert unread == ["images/held.png"]
    session.clean_stored_images()
    assert session.story.images_cleaned is False
    assert any("tried again" in notice for notice in session.bundle.notices)
    refusing[0] = False
    session.clean_stored_images()
    assert session.story.images_cleaned is True


def test_your_characters_with_their_own_file_damaged_are_refused_before_anything_is_written(
    tmp_path: Path,
):
    """A guard on the fix for a lost story.json: it wrote the new one before
    it knew the characters could be read, into a folder then said to be
    unchanged."""
    root = tmp_path / "data"
    bundle = collection.load_collection(root)
    bundle.cast.append(collection.kept("Marcus Hale"))
    save_story_bundle(bundle, root=root)
    folder = collection_dir(root)
    (folder / "story.json").unlink()
    (folder / "cast.json").write_text('{"not": "the characters"}', encoding="utf-8")
    with pytest.raises(ValueError, match="cast.json"):
        collection.load_collection(root)
    assert not (folder / "story.json").exists()


def test_a_half_readable_list_of_drawn_pictures_counts_for_what_can_be_read(tmp_path: Path):
    """With images.json partly readable, its readable records were taken for
    none: put back from a backup, each was in the new list twice under one
    id; and a story.json made again marked none of them as on its card."""
    root = tmp_path / "data"
    bundle = collection.load_collection(root)
    bundle.cast.append(collection.kept("Marcus Hale"))
    save_story_bundle(bundle, root=root)
    drawn = [
        GeneratedImage(id=f"img{n}", file=f"images/d{n}.png", prompt="p", model="m", size="1x1")
        for n in (1, 2)
    ]
    add_generated_images(COLLECTION_ID, drawn, root)
    folder = collection_dir(root)
    records = json.loads((folder / "images.json").read_text(encoding="utf-8"))
    (folder / "images.json").write_text(
        json.dumps([records[0], {"id": "bad"}, records[1]]), encoding="utf-8"
    )
    assert [image.id for image in readable_images(COLLECTION_ID, root)] == ["img1", "img2"]
    assert [image.id for image in DiskPictures(COLLECTION_ID, root).readable_images()] == [
        "img1",
        "img2",
    ]
    (folder / "story.json").unlink()
    assert collection.load_collection(root).story.card_pictures_taken == ["img1", "img2"]


def test_characters_put_back_beside_a_half_readable_list_have_each_picture_once(tmp_path: Path):
    path = _backed_up(tmp_path)  # Marcus with img1 and img2, Jane with img3
    first = _characters(tmp_path / "here")
    with collection_backup.open_backup(path) as backup:
        collection_backup.restore(backup, first.bundle, first.pictures, replace=False)
    first.save()
    first.close(wait_seconds=1)
    folder = story_dir(COLLECTION_ID, tmp_path / "here")
    records = json.loads((folder / "images.json").read_text(encoding="utf-8"))
    damaged = [records[0], {"id": "bad"}, *records[1:]]
    (folder / "images.json").write_text(json.dumps(damaged), encoding="utf-8")
    here = _characters(tmp_path / "here")
    with collection_backup.open_backup(path) as backup:
        collection_backup.restore(backup, here.bundle, here.pictures, replace=True)
    # Each once: taken for none, all three were added to a list begun again
    # with all three in it.
    assert sorted(image.id for image in here.pictures.readable_images()) == [
        "img1",
        "img2",
        "img3",
    ]
    here.close(wait_seconds=1)


# --- what a reader of the fixes found: one file takes the whole Stories list ----------------


@pytest.mark.parametrize("file", ["story.json", "nodes.json"])
def test_one_story_nested_too_deep_doesnt_take_the_stories_list(tmp_path: Path, file: str):
    """A story.json or nodes.json nested deeper than Python reads raised out
    of the whole list: no story was listed, the others' included."""
    from sealedlore.storage.library import NESTED_TOO_DEEP, story_listings
    from sealedlore.storage.paths import stories_dir

    for name in ("good", "deep"):
        folder = stories_dir(tmp_path) / name
        folder.mkdir(parents=True)
        (folder / "story.json").write_text(json.dumps({"title": name.title()}), encoding="utf-8")
        (folder / "nodes.json").write_text("[]", encoding="utf-8")
    levels = 200_000
    nested = "[" * levels + "]" * levels
    deep = stories_dir(tmp_path) / "deep"
    (deep / file).write_text(
        '{"title": "Deep", "x": ' + nested + "}" if file == "story.json" else nested,
        encoding="utf-8",
    )
    listed = {listing.id: listing for listing in story_listings(tmp_path)}
    assert listed["good"].title == "Good" and listed["good"].error is None
    assert listed["deep"].error == NESTED_TOO_DEEP


def test_one_story_nested_too_deep_doesnt_stop_a_cards_delete_question(tmp_path: Path):
    """The same from the question that deleting one of Your characters asks
    (which stories link to them): it raised, and the card couldn't be deleted."""
    from sealedlore.storage.paths import stories_dir
    from sealedlore.storage.repository import stories_linking, stories_with_prompt_edits

    linked = [{"name": "Elena Ruiz", "linked": {"card_id": "card-1"}}]
    for name in ("good", "deep"):
        folder = stories_dir(tmp_path) / name
        folder.mkdir(parents=True)
        (folder / "story.json").write_text(json.dumps({"title": name.title()}), encoding="utf-8")
        (folder / "cast.json").write_text(json.dumps(linked), encoding="utf-8")
    levels = 200_000
    (stories_dir(tmp_path) / "deep" / "story.json").write_text(
        "[" * levels + "]" * levels, encoding="utf-8"
    )
    # (The story whose own file can't be read still links by its cards, and
    # is named by its folder.)
    assert stories_linking({"card-1"}, tmp_path) == ["deep", "Good"]
    assert stories_with_prompt_edits(tmp_path) == []


# --- a duration that is no whole number, on the other video services -------------------------


@pytest.mark.parametrize("api", ["openrouter", "openai"])
def test_a_duration_that_is_no_whole_number_goes_as_it_is_listed_there_too(api: str):
    """A fixer made WaveSpeed's duration safe and saw the same in the request
    for OpenRouter and any OpenAI-compatible video service: a duration listed
    as "5.0", chosen, raised as the request was built, and nothing was sent."""
    from sealedlore.providers.videos import (
        FrameInputs,
        VideoModelInfo,
        VideoParam,
        build_video_payload,
    )

    options = (("5", "5 seconds"), ("5.0", "5.0 seconds"), ("\u00b2", "\u00b2"))
    duration = VideoParam("duration", "Duration", "select", options, default="5")
    model = VideoModelInfo(id="odd-video", name="Odd", api=api, params=(duration,))

    def sent(chosen: str):  # noqa: ANN202
        return build_video_payload(model, "p", model.clean({"duration": chosen}), FrameInputs())

    # As the number it is (a reader of this fix: it went as the text "5.0").
    assert sent("5.0")["duration"] == 5.0 and type(sent("5.0")["duration"]) is float
    assert sent("\u00b2")["duration"] == "\u00b2"
    assert sent("5")["duration"] == 5 and type(sent("5")["duration"]) is int


# --- what a reader of the fixes found: a backup's picture left out, still named --------------


def test_a_backups_picture_that_is_left_out_is_named_by_no_card_and_no_record(tmp_path: Path):
    """A picture of a characters backup that the cleaner leaves out (nothing
    can clean it, or it has more pixels than are read) wasn't written, and
    its record stayed on the character, and in the list of drawn pictures,
    naming a file that wasn't there."""
    path = _backed_up(tmp_path)
    new = _characters(tmp_path / "new")
    with collection_backup.open_backup(path) as backup:
        done = collection_backup.restore(
            backup, new.bundle, new.pictures, replace=False, clean=lambda data: b""
        )
    assert done.missing == 6  # three on their cards, the same three as drawn
    assert {c.name: c.reference_images for c in new.cast} == {"Marcus Hale": [], "Jane Moss": []}
    assert new.pictures.images() == [] and new.pictures.all_files() == {}
    new.close(wait_seconds=1)


def test_a_backups_picture_left_out_never_shows_anothers_of_the_same_name():
    """Where a file of that name was here already (a backup may be anyone's,
    and can name any), it was another character's picture that showed."""

    class Held:  # what `_Files` asks of a backup
        def __init__(self, files: dict[str, bytes]) -> None:
            self.files = files

        def read(self, name: str) -> bytes | None:
            return self.files.get(name)

    def marcus() -> Character:
        return Character(
            id="m", name="Marcus Hale", reference_images=[ImageRef(id="r1", file="images/a.png")]
        )

    elenas = a_png(5, 5)
    store = MemoryPictures(lambda kind, body: "id")
    store.write("images/a.png", elenas)
    left_out = collection_backup._Files(
        Held({"images/a.png": a_png(9, 9)}), store, lambda data: b""
    )
    card = marcus()
    assert left_out.put_for(card) == 1 and card.reference_images == []
    assert store.read("images/a.png") == elenas
    # A guard: a backup that holds no such file, put back where the file
    # still is, names it rightly; where it isn't, the record goes.
    card = marcus()
    assert collection_backup._Files(Held({}), store, None).put_for(card) == 1
    assert [ref.file for ref in card.reference_images] == ["images/a.png"]
    card = marcus()
    empty = MemoryPictures(lambda kind, body: "id")
    assert collection_backup._Files(Held({}), empty, None).put_for(card) == 1
    assert card.reference_images == []


# --- what a reader of the fixes found: a list cut short kept none of its whole records -------


def test_a_list_of_pictures_cut_short_keeps_the_records_before_the_cut(tmp_path: Path):
    """images.json or videos.json that can't be read is set aside and begun
    again with what of it can be read. Of a list cut short, the likeliest
    damage, that was nothing, though every record but the last was whole:
    pictures that are paid for, and a video still being made, whose job was
    then named nowhere but in the file set aside."""
    from sealedlore.models.video import GeneratedVideo
    from sealedlore.storage.paths import story_dir

    store = DiskPictures("story-1", tmp_path)
    folder = story_dir("story-1", tmp_path)
    folder.mkdir(parents=True)
    store.add_images(
        [
            GeneratedImage(id=f"img{n}", file=f"images/{n}.png", prompt="p", model="m", size="1k")
            for n in (1, 2, 3)
        ]
    )
    store.put_video(
        GeneratedVideo(
            id="vid1",
            prompt="p",
            model="m",
            api="nanogpt",
            base_url="https://video.example/api/v1",
            job_id="j",
        )
    )
    for name in ("images.json", "videos.json"):
        whole = (folder / name).read_bytes()
        cut = whole[: whole.rindex(b'"id"') + 9] if name == "images.json" else whole + b'{"id": "v'
        (folder / name).write_bytes(cut)
    store.mend_lists()
    assert [image.id for image in store.images()] == ["img1", "img2"]
    assert [(video.id, video.job_id) for video in store.videos()] == [("vid1", "j")]
    said = " ".join(store.take_notices())
    assert "the 2 records of it that could be read" in said and "the one record" in said
    # A guard: what isn't a list at its start, or holds something else, keeps nothing.
    for junk in (b'{"id": "img1"}', b'x[{"id": "img1"}', b"[[], 5", b""):
        (folder / "images.json").write_bytes(junk)
        assert store.readable_images() == [], junk


# --- what a reader of the fixes found: a nodes.json that wasn't read, by what is remembered --


def _folder_as_bytes(directory: Path) -> dict[str, bytes]:
    return {
        path.relative_to(directory).as_posix(): path.read_bytes()
        for path in sorted(directory.rglob("*"))
        if path.is_file()
    }


def _refusing_to_open(monkeypatch, path: Path, error: int = errno.EACCES):
    """`open` of `path` for reading refused, as a disk or another program
    refuses it; what puts it right again."""
    real, refused = builtins.open, [True]

    def opening(file, mode="r", *args, **kwargs):
        named = isinstance(file, (str, os.PathLike)) and os.fspath(file) == str(path)
        if refused[0] and named and "r" in mode:
            raise OSError(error, os.strerror(error), str(path))
        return real(file, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", opening)
    return lambda: refused.__setitem__(0, False)


def test_a_nodes_json_refused_for_a_moment_is_never_written_over_once_it_opens(
    tmp_path: Path, monkeypatch
):
    """A nodes.json the disk won't open is never written over. That went by
    whether the file opened at the save: one that couldn't be opened, or
    moved, for a moment as the story opened (another program had it) opened
    again by the save, was taken for the story's own, and the newest
    messages were in no file. It goes by what was read: the story remembers
    that it never read the file."""
    bundle, directory = _saved_twice(tmp_path)
    newest = (directory / "nodes.json").read_bytes()
    let_go = _refusing_to_open(monkeypatch, directory / "nodes.json")
    loaded = load_story_bundle(bundle.story.id, root=tmp_path)
    assert loaded.unread == {"nodes.json"}
    assert any("nothing is saved over it" in notice for notice in loaded.notices)
    let_go()  # and by the save it opens as if nothing had been

    _turn_saved(loaded, tmp_path, 1)

    assert (directory / "nodes.json.unopened").read_bytes() == newest
    assert loaded.unread == set()
    again = load_story_bundle(bundle.story.id, root=tmp_path)
    assert [n.content for n in again.nodes][-1] == "later 1" and not again.unread
    # Once, not at every save after.
    _turn_saved(again, tmp_path, 2)
    assert not (directory / "nodes.json.unopened-2").exists()


def test_a_nodes_json_that_cant_be_moved_fails_the_save_and_is_left(tmp_path: Path, monkeypatch):
    bundle, directory = _saved_twice(tmp_path)
    newest = (directory / "nodes.json").read_bytes()
    let_go = _refusing_to_open(monkeypatch, directory / "nodes.json")
    loaded = load_story_bundle(bundle.story.id, root=tmp_path)
    let_go()
    real = os.rename

    def held(source, target, *args, **kwargs):
        if os.fspath(source) == str(directory / "nodes.json"):
            raise PermissionError(errno.EACCES, "held by another program", str(source))
        return real(source, target, *args, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr(os, "rename", held)
        with pytest.raises(OSError, match="held by another program"):
            _turn_saved(loaded, tmp_path, 1)
    assert (directory / "nodes.json").read_bytes() == newest
    assert loaded.unread == {"nodes.json"}  # tried again with the next save
    save_story_bundle(loaded, root=tmp_path)
    assert (directory / "nodes.json.unopened").read_bytes() == newest


def test_a_story_that_is_only_read_keeps_its_nodes_json_where_it_is(tmp_path: Path, monkeypatch):
    """Moved aside as the story was read, one read that failed (for a copy
    made of the story, the plot editor's look) set a good file aside for
    good: the story then opened a save behind, "nodes.json is missing", and
    nothing looked at the file that held its newest messages."""
    bundle, directory = _saved_twice(tmp_path)
    lock = folder_lock.hold(tmp_path)
    try:
        before = _folder_as_bytes(directory)
        let_go = _refusing_to_open(monkeypatch, directory / "nodes.json")
        load_story_bundle(bundle.story.id, root=tmp_path)  # read, and nothing saved
        let_go()
        assert _folder_as_bytes(directory) == before
        later = load_story_bundle(bundle.story.id, root=tmp_path)
        assert len(later.nodes) == 4 and later.notices == [] and not later.unread
    finally:
        lock.release()


def test_a_save_with_no_file_handle_to_be_had_moves_nothing_away(tmp_path: Path, monkeypatch):
    """Any error opening nodes.json at a save was taken for "this file can't
    be opened": a save with no file handle to be had moved the story's own
    nodes.json away and then failed, and a story saved once opened with no
    messages at all."""
    bundle = bundle_of(chain(3))
    save_story_bundle(bundle, root=tmp_path)  # saved once: no backup
    directory = story_dir(bundle.story.id, tmp_path)
    loaded = load_story_bundle(bundle.story.id, root=tmp_path)
    _refusing_to_open(monkeypatch, directory / "nodes.json", errno.EMFILE)
    loaded.nodes[-1].content = "changed"
    try:
        save_story_bundle(loaded, root=tmp_path)
    except OSError:
        pass  # it may fail: there is no handle to be had
    assert (directory / "nodes.json").is_file()
    assert not (directory / "nodes.json.unopened").exists()


def test_the_copy_a_session_saves_settles_the_unread_file_for_the_session(
    tmp_path: Path, monkeypatch
):
    """A session saves a copy of its story (what a memory-only scene leaves
    out): the copy and the story share what wasn't read, so the file is
    moved once and the next save moves nothing."""
    bundle, directory = _saved_twice(tmp_path)
    let_go = _refusing_to_open(monkeypatch, directory / "nodes.json")
    loaded = load_story_bundle(bundle.story.id, root=tmp_path)
    let_go()
    save_story_bundle(loaded.model_copy(update={"nodes": list(loaded.nodes)}), root=tmp_path)
    assert (directory / "nodes.json.unopened").exists() and loaded.unread == set()
    save_story_bundle(loaded.model_copy(update={"nodes": list(loaded.nodes)}), root=tmp_path)
    assert not (directory / "nodes.json.unopened-2").exists()


# --- what a reader of the fixes found: scans of every story, and the list against opening ----


def test_one_storys_odd_file_stops_no_scan_of_every_story(tmp_path: Path):
    """Two scans of every story still stopped at one story's file: a card's
    link whose id is a list (the question a card's Delete asks), and prompt
    edits that are a list or text ("Copy from another story")."""
    from sealedlore.storage.paths import stories_dir
    from sealedlore.storage.repository import stories_linking, stories_with_prompt_edits

    def folder(name: str, story: dict, cast: list) -> None:
        made = stories_dir(tmp_path) / name
        made.mkdir(parents=True)
        (made / "story.json").write_text(json.dumps(story), encoding="utf-8")
        (made / "cast.json").write_text(json.dumps(cast), encoding="utf-8")

    edit = {"key": "storyteller.rules", "text": "Keep it short.", "default_sha": "x"}
    folder(
        "good",
        {"title": "Good", "prompt_edits": {"storyteller.rules": edit}},
        [{"name": "Elena Ruiz", "linked": {"card_id": "card-1"}}],
    )
    folder(
        "odd",
        {"title": "Odd", "prompt_edits": ["a list"]},
        [
            {"name": "Marcus Hale", "linked": {"card_id": ["card-1"]}},
            {"name": "Jane Moss", "linked": {"card_id": {"id": "card-1"}}},
        ],
    )
    folder("words", {"title": "Words", "prompt_edits": "text"}, [])
    assert stories_linking({"card-1"}, tmp_path) == ["Good"]
    assert [found[0] for found in stories_with_prompt_edits(tmp_path)] == ["good"]
    # And a story whose own file can't be read still links by its cards.
    (stories_dir(tmp_path) / "good" / "story.json").write_text("{cut", encoding="utf-8")
    assert stories_linking({"card-1"}, tmp_path) == ["good"]


def test_your_characters_nested_too_deep_are_refused_in_words(tmp_path: Path):
    """story.json gone and cast.json nested deeper than Python reads raised a
    RecursionError past the page, which takes what a folder says it can't
    read."""
    folder = collection_dir(tmp_path)
    folder.mkdir(parents=True)
    levels = 200_000
    (folder / "cast.json").write_text("[" * levels + "]" * levels, encoding="utf-8")
    with pytest.raises(ValueError, match="cast.json can't be read"):
        collection.load_collection(tmp_path)
    assert sorted(path.name for path in folder.iterdir()) == ["cast.json"]


def test_the_list_says_what_opening_says_of_an_emptied_nodes_json(tmp_path: Path):
    """nodes.json holding no messages, the story at one, and a backup that
    can't be read: opening refuses, and the Stories list showed "0 messages"
    with no word."""
    from sealedlore.storage.library import story_listings

    bundle, directory = _saved_twice(tmp_path)
    (directory / "nodes.json").write_text("[]", encoding="utf-8")
    (directory / "nodes.json.bak").write_text('[{"id": "cut', encoding="utf-8")
    with pytest.raises(ValueError):
        load_story_bundle(bundle.story.id, root=tmp_path)
    [listing] = story_listings(tmp_path)
    assert listing.error and "backup can't be read" in listing.error


# --- what a reader of the fixes found: a reply of bracketed prose, by the square of its length


def test_a_reply_of_bracketed_prose_is_given_up_in_time():
    """The last repair of a reply that isn't JSON tries every opener, and
    json says where each failed by counting from the start of the text:
    prose of 2 MB with a bracketed aside every few words (an endpoint's, no
    model's) took 28 s on the job's thread, where Stop can't reach."""
    from sealedlore.engine import jsonreply

    aside = "[see {the} notes] "
    reply = aside * (2_000_000 // len(aside))
    began = time.process_time()
    with pytest.raises(ValueError):
        jsonreply.extract_json(reply, dict, "scene")
    assert time.process_time() - began < 12  # about 2 s here; 28 s before
    # A guard: a reply a model could write, asides and all, is read as ever.
    real = aside * 2_000 + 'So: {"location": "The yard", "arrived": ["Elena Ruiz"]} [done]'
    assert jsonreply.extract_json(real, dict, "scene") == {
        "location": "The yard",
        "arrived": ["Elena Ruiz"],
    }


# --- what a reader of the fixes found: a held-back title written with a placeholder ----------


def test_a_suggestion_naming_held_back_lore_by_its_filled_title_is_told_to_no_model(
    tmp_path: Path, story, cast
):
    """Lore held back until the author names it is named to no model, the
    list of what was suggested already included. Whether an entry is held
    back goes by its title with the names in; what names it was compared
    with the title as written, so an entry titled "{{user}}'s debt" kept no
    suggestion about it back."""
    from sealedlore.engine.session import StorySession
    from sealedlore.engine.tokens import TokenEstimator, fallback_counter
    from sealedlore.models.lore import LoreEntry
    from sealedlore.models.story_suggestion import StorySuggestion
    from sealedlore.providers.mock import MockChatProvider
    from tests.test_session import make_config
    from tests.test_session import turn as plain_turn

    session = StorySession(
        StoryBundle(story=story, cast=cast),
        make_config(),
        MockChatProvider(),
        root=tmp_path,
        estimator=TokenEstimator(counter=fallback_counter),
        learn_corrections=False,
    )
    list(session.send(plain_turn()))
    name = session.placeholder_names().user
    assert name
    debt = LoreEntry(title="{{user}}'s debt", content="Owed to the Camp.", until_mentioned=True)
    session.bundle.lore.append(debt)
    assert debt.id in session.held_back_ids()
    session.story.story_suggestions += [
        StorySuggestion(kind="lore_new", title=f"{name}'s debt to the Camp", content="Forty."),
        StorySuggestion(kind="lore_new", title="The mill race", content="Fast."),
    ]
    request = session.story_suggestion_request("They walked on.")
    sent = "\n".join(part.text for message in request.messages for part in message.parts)
    assert "The mill race" in sent  # a guard: what names nothing hidden is told
    assert "debt to the Camp" not in sent


# --- what a reader of the video stripper's rework found --------------------------------------


def test_a_clip_whose_tracks_cant_be_followed_still_loses_its_other_hidden_data():
    """A clip with a track that is neither pictures nor sound, whose samples
    can't be found for certain, was refused whole: kept as it came, with
    where it was shot and when, where the version before tracks were looked
    at blanked those; and on its way in with a backup, a scenario or a card
    nobody was told. Everything but those tracks is blanked, and the answer
    says which it is (`TracksKept`)."""
    from sealedlore.storage.image_meta import stripped_or_same
    from sealedlore.storage.video_meta import TracksKept, strip_video_metadata
    from tests.test_review_3_6_kinds_fixfiles import (
        GPS_TEXT,
        MDAT_AT,
        _camera_clip,
        _mp4_box,
        kept_but_for_its_tracks,
    )

    where = b"+52.5200+013.4050/"
    shot = _mp4_box(b"udta", _mp4_box(b"\xa9xyz", b"\x00\x12\x15\xc7" + where))
    video = _camera_clip(subtitles_at=MDAT_AT + 4) + shot  # its subtitles point into a picture
    kept = kept_but_for_its_tracks(video)  # not a sample touched, every track still there
    assert where in video and where not in kept
    assert GPS_TEXT in kept  # the track that couldn't be followed, as it came
    assert stripped_or_same(video) == kept
    with pytest.raises(TracksKept) as again:
        strip_video_metadata(kept)
    assert again.value.cleaned == kept  # and cleaned again, it is the same
    # A guard: a clip whose tracks can be followed is cleaned of them too.
    whole = strip_video_metadata(_camera_clip() + shot)
    assert where not in whole and GPS_TEXT not in whole


def test_a_file_of_more_boxes_than_any_video_is_refused_before_it_is_walked():
    """A file of nothing but one-byte `mdat` boxes was walked a box at a
    time and its boxes listed: 32 MB took six seconds and half a gigabyte,
    a card of 64 KB that held one the same."""
    from sealedlore.storage.image_meta import MetadataError
    from sealedlore.storage.video_meta import _TOP_BOXES_MOST, strip_video_metadata
    from tests.test_review_3_6_kinds_fixfiles import _camera_clip, _mp4_box

    video = _camera_clip() + _mp4_box(b"mdat", b"x") * (_TOP_BOXES_MOST + 10)
    tracemalloc.start()
    began = time.process_time()
    try:
        with pytest.raises(MetadataError, match="more boxes than any video"):
            strip_video_metadata(video)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert time.process_time() - began < 5
    assert peak < 1.5 * len(video)  # the copy worked on, and no list of its boxes
    # A guard: as many boxes as a long clip in fragments has are walked as ever.
    assert strip_video_metadata(_camera_clip() + _mp4_box(b"free", b"x") * 5000)
