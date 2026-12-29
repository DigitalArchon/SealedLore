"""What a review by kind of fault found (Dec 30 2026), below the window: each
fails on 80d55912 but where it says it is a guard."""

from __future__ import annotations

import copy
import dataclasses
import json
import random
import threading
import zipfile
from pathlib import Path

import pytest

import sealedlore.engine.session as session_module
from sealedlore.engine.reactions import apply_views, content_sha, passage_views, seen_part
from sealedlore.models.image import GeneratedImage
from sealedlore.models.scene import SceneState
from sealedlore.storage import atomic, collection
from sealedlore.storage.images import add_generated_images
from sealedlore.storage.paths import COLLECTION_ID, collection_dir
from sealedlore.storage.repository import load_story_bundle, save_story_bundle
from sealedlore.storage.tavern_cards import CardError, read_card
from tests.test_passage_views import BOTH, moved, passage, view_calls
from tests.test_private import MARKER, build, enter, play, turn
from tests.test_reactions import a_cast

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
    "reply", ["not json at all", "{}", '{"Somebody Else": [1]}', '{"Maela Orr": "the first"}']
)
def test_a_passage_whose_views_cant_be_read_is_not_asked_about_again(tmp_path: Path, reply: str):
    """With characters on their own model, a passage that moves for one is
    read once for who saw which part. When the reply couldn't be read, or left
    someone out, nothing was kept for them, and the passage was asked about
    again at every round for as long as it was among the newest twelve: up to
    two dozen calls a turn, with nothing said."""
    session, node = moved(tmp_path)
    session.provider.responses = [reply]
    for _round in range(4):
        list(session.mark_views(session.path()))
    assert len(view_calls(session)) == 1
    # It counts whole for her, as before, and that is on the disk.
    assert seen_part(node, session.cast[1]) is None
    kept = load_story_bundle(session.story.id, root=tmp_path).nodes[-1]
    assert kept.meta.seen_parts_of == content_sha(node.content)
    # Changed, it is another passage: asked about again.
    node.content += "\n\nA third paragraph."
    list(session.mark_views(session.path()))
    assert len(view_calls(session)) == 2


def test_a_reply_cut_short_is_not_used_and_not_asked_for_again(tmp_path: Path, monkeypatch):
    session, node = moved(tmp_path)
    real = session.provider.complete

    def cut_short(request):
        text, completed = real(request)
        return text, dataclasses.replace(completed, finish_reason="length")

    monkeypatch.setattr(session.provider, "complete", cut_short)
    for _round in range(3):
        list(session.mark_views(session.path()))
    assert len(view_calls(session)) == 1
    # '{"Maela Orr": [1]}' came, cut short: none of it stands.
    assert seen_part(node, session.cast[1]) is None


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
