"""What a review of every file the app reads found, when the file is damaged or
someone else's (Dec 30 2026): each test fails on 80d55912 but where it says it
is a guard. Every file is made here."""

from __future__ import annotations

import builtins
import errno
import hashlib
import io
import json
import os
import struct
import zipfile
import zlib
from pathlib import Path

import pytest

from sealedlore.engine.session import StorySession
from sealedlore.engine.tokens import TokenEstimator, fallback_counter
from sealedlore.models.character import Character
from sealedlore.models.config import Config
from sealedlore.models.embedding import EmbeddingCacheEntry
from sealedlore.models.image import GeneratedImage, ImageRef
from sealedlore.models.lore import LoreEntry
from sealedlore.models.video import GeneratedVideo
from sealedlore.providers.mock import MockChatProvider
from sealedlore.storage import collection, collection_backup, folder_lock, tavern_cards
from sealedlore.storage import template_pictures as kept_pictures
from sealedlore.storage.image_meta import MetadataError, stripped_or_same
from sealedlore.storage.library import story_listings
from sealedlore.storage.paths import COLLECTION_ID, story_dir
from sealedlore.storage.picture_store import DiskPictures
from sealedlore.storage.repository import load_story_bundle, save_story_bundle
from sealedlore.storage.video_meta import TracksKept, strip_video_metadata
from sealedlore.storage.video_tables import boxes as _boxes
from tests.test_images import PNG
from tests.test_saving import _saved_twice, _turn_saved, bundle_of, chain


def kept_but_for_its_tracks(video: bytes) -> bytes:
    """What a clip comes back as when its tracks that are neither pictures
    nor sound can't be followed: `TracksKept`, with not a sample of any
    track touched and every track still there. (Its other hidden data is
    blanked all the same: tests/test_review_3_6_kinds.py.)"""
    with pytest.raises(TracksKept) as refused:
        strip_video_metadata(video)
    kept = refused.value.cleaned
    assert stripped_or_same(video) == kept and len(kept) == len(video)
    assert _samples(kept) == _samples(video)
    assert kept.count(b"trak") == video.count(b"trak")
    return kept


def _samples(data: bytes) -> list[bytes]:
    held = bytearray(data)
    return [
        bytes(held[at:stop])
        for kind, _box, at, stop in _boxes(held, 0, len(held))
        if kind == b"mdat"
    ]


# --- 4: a picture or video paid for, beside a list of them that can't be read -----------


def _story(tmp_path: Path) -> tuple[DiskPictures, Path]:
    bundle = bundle_of(chain(2))
    save_story_bundle(bundle, root=tmp_path)
    return DiskPictures(bundle.story.id, tmp_path), story_dir(bundle.story.id, tmp_path)


def _picture(name: str = "new") -> GeneratedImage:
    return GeneratedImage(
        id=name, file=f"images/{name}.png", prompt="The lane.", model="m", size="1k"
    )


CUT_OFF = b'[\n  {\n    "id": "old",\n    "file": "images/o'
DAMAGED = [CUT_OFF, b"", b"null", b"7", b'"the lane"', b"{}", b"\xff\xfe[]", b'[{"id": 4}]']


@pytest.mark.parametrize("damage", DAMAGED)
def test_a_picture_paid_for_is_recorded_though_images_json_cant_be_read(tmp_path, damage):
    """A picture came back, drawn and paid for, to a story whose images.json a
    disk fault had cut short: adding its record read the file first, that
    raised where nothing caught it, and the picture was in no list. The file
    is set aside as it is and a new list begun."""
    store, folder = _story(tmp_path)
    (folder / "images.json").write_bytes(damage)
    store.keep("images/new.png", PNG)

    store.add_images([_picture()])

    assert [image.id for image in store.images()] == ["new"]
    assert (folder / "images.json.broken").read_bytes() == damage
    said = store.take_notices()
    assert len(said) == 1 and "images.json.broken" in said[0]
    assert "\n" not in said[0] and "pydantic" not in said[0]
    assert store.take_notices() == [], "said once"


def test_the_records_that_can_be_read_are_kept_when_one_cant(tmp_path):
    """One record of the wrong shape (a hand edit) no longer costs the list
    every other picture: what can be read goes into the new list."""
    store, folder = _story(tmp_path)
    store.add_images([_picture("first"), _picture("second")])
    records = json.loads((folder / "images.json").read_text(encoding="utf-8"))
    records.insert(1, {"id": "torn", "file": 12})
    damaged = json.dumps(records).encode("utf-8")
    (folder / "images.json").write_bytes(damaged)
    with pytest.raises(ValueError, match=r"images\.json can't be read \(record 2, "):
        store.images()

    store.add_images([_picture()])

    assert [image.id for image in store.images()] == ["first", "second", "new"]
    assert (folder / "images.json.broken").read_bytes() == damaged
    assert "the 2 records of it that could be read" in store.take_notices()[0]


def test_a_video_accepted_keeps_its_record_though_videos_json_cant_be_read(tmp_path):
    """A video is paid for when the service accepts it, and its record is
    what lets it be asked about again: beside a videos.json that couldn't be
    read it was never written, and the video was never fetched."""
    store, folder = _story(tmp_path)
    (folder / "videos.json").write_bytes(CUT_OFF)
    pending = GeneratedVideo(
        id="clip",
        status="pending",
        prompt="The lane.",
        model="vid-1",
        api="nanogpt",
        base_url="https://nano-gpt.com/api/v1",
        job_id="job-1",
        charged=1.5,
    )

    store.put_video(pending)

    assert [(video.id, video.status, video.job_id) for video in store.videos()] == [
        ("clip", "pending", "job-1")
    ]
    assert (folder / "videos.json.broken").read_bytes() == CUT_OFF
    assert "videos.json.broken" in store.take_notices()[0]
    store.put_video(pending.model_copy(update={"status": "done", "file": "images/videos/c.mp4"}))
    assert [video.status for video in store.videos()] == ["done"]
    assert store.take_notices() == [] and not (folder / "videos.json.broken-2").exists()


def test_a_second_damaged_list_never_goes_over_the_first_one_kept(tmp_path):
    store, folder = _story(tmp_path)
    (folder / "images.json").write_bytes(CUT_OFF)
    store.add_images([_picture("one")])
    (folder / "images.json").write_bytes(b"[{torn")
    store.add_images([_picture("two")])
    assert (folder / "images.json.broken").read_bytes() == CUT_OFF
    assert (folder / "images.json.broken-2").read_bytes() == b"[{torn"
    assert [image.id for image in store.images()] == ["two"]


def test_a_list_the_disk_wont_open_is_left_as_it_is(tmp_path):
    """A guard: a file that couldn't be opened wasn't read, so it is never
    set aside or written over; the caller is told it is the disk's doing and
    tries again."""
    store, folder = _story(tmp_path)
    (folder / "images.json").mkdir()
    (folder / "images.json" / "kept.txt").write_text("mine", encoding="utf-8")
    with pytest.raises(OSError):
        store.add_images([_picture()])
    assert (folder / "images.json" / "kept.txt").read_text(encoding="utf-8") == "mine"
    assert not (folder / "images.json.broken").exists()


# --- 5: nodes.json that can't be opened, beside a backup that can ------------------------


@pytest.fixture
def ours(tmp_path):
    """The data folder held as the running app holds it."""
    lock = folder_lock.hold(tmp_path)
    yield tmp_path
    lock.release()


def _contents(bundle) -> list[str]:
    return [node.content for node in bundle.nodes]


def test_a_folder_where_nodes_json_belongs_opens_the_story_from_its_backup(ours):
    """Only a nodes.json that was read and found damaged fell back on its
    backup. One the disk wouldn't open kept the story shut, with the backup,
    which is there for exactly that, whole beside it."""
    bundle, directory = _saved_twice(ours)
    (directory / "nodes.json").unlink()
    (directory / "nodes.json").mkdir()
    (directory / "nodes.json" / "kept.txt").write_text("mine", encoding="utf-8")

    loaded = load_story_bundle(bundle.story.id, root=ours)

    assert _contents(loaded) == ["message 0", "message 1", "message 2"]
    assert any("nodes.json couldn't be opened" in notice for notice in loaded.notices)
    # It wasn't read: left as it is until what was read is saved, then moved
    # beside itself, never copied or written over (a reader of this fix:
    # left in place, the next save replaced it; a reader of the next: moved
    # as the story was read, a story only read lost its file's place).
    assert (directory / "nodes.json" / "kept.txt").read_text(encoding="utf-8") == "mine"
    assert not (directory / "nodes.json.unopened").exists()
    assert not (directory / "nodes.json.broken").exists()
    _turn_saved(loaded, ours, 1)  # and the story can be saved again
    moved = directory / "nodes.json.unopened"
    assert (moved / "kept.txt").read_text(encoding="utf-8") == "mine"
    backup = json.loads((directory / "nodes.json.bak").read_text(encoding="utf-8"))
    assert len(backup) == 3


def test_a_nodes_json_the_disk_refuses_never_takes_its_backups_place(ours, monkeypatch):
    """Opened from the backup beside a nodes.json that can't be opened, the
    first save must not keep that file as the backup before it has replaced
    it: cut short there, no copy could be read."""
    bundle, directory = _saved_twice(ours)
    primary, real = str(directory / "nodes.json"), builtins.open

    def refusing(file, mode="r", *args, **kwargs):
        if isinstance(file, (str, os.PathLike)) and os.fspath(file) == primary and "r" in mode:
            raise PermissionError(errno.EACCES, "Permission denied", primary)
        return real(file, mode, *args, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr(builtins, "open", refusing)
        loaded = load_story_bundle(bundle.story.id, root=ours)
        assert _contents(loaded) == ["message 0", "message 1", "message 2"]
        assert any("isn't allowed to open it" in notice for notice in loaded.notices)
        _turn_saved(loaded, ours, 1)
    # The file that couldn't be opened holds a message its backup doesn't:
    # it is kept as it was, under another name, whatever is saved after.
    kept = json.loads((directory / "nodes.json.unopened").read_bytes())
    assert [node["content"] for node in kept][-1] == "message 3" and len(kept) == 4
    backup = json.loads((directory / "nodes.json.bak").read_text(encoding="utf-8"))
    assert [node["content"] for node in backup] == ["message 0", "message 1", "message 2"]
    again = load_story_bundle(bundle.story.id, root=ours)
    assert _contents(again) == ["message 0", "message 1", "message 2", "later 1"]


def test_nodes_json_unopened_and_no_backup_says_which_file(ours):
    bundle = bundle_of(chain(2))
    save_story_bundle(bundle, root=ours)
    directory = story_dir(bundle.story.id, ours)
    (directory / "nodes.json").unlink()
    (directory / "nodes.json").mkdir()
    with pytest.raises(
        ValueError, match=r"^nodes\.json can't be read: .+\.\nNothing in the folder"
    ):
        load_story_bundle(bundle.story.id, root=ours)


# --- 6: nodes.json that is JSON, and not the story's messages ----------------------------


@pytest.mark.parametrize("held", [b"{}", b"[]", b"null", b"7", b'"the lane"', b'{"a": 1}'])
def test_a_nodes_json_that_isnt_the_storys_messages_opens_from_its_backup(ours, held):
    """`{}` and `[]` were read as a story with no messages though its backup
    was whole: it opened at its start, and the first turn's save put the
    empty file in the backup's place, so every message was in no file.
    `null` and a number were a TypeError nothing caught."""
    bundle, directory = _saved_twice(ours)
    (directory / "nodes.json").write_bytes(held)

    loaded = load_story_bundle(bundle.story.id, root=ours)

    assert _contents(loaded) == ["message 0", "message 1", "message 2"]
    assert any("backup" in notice for notice in loaded.notices)
    assert (directory / "nodes.json.broken").read_bytes() == held
    assert loaded.story.active_leaf_id == loaded.nodes[-1].id
    for number in (1, 2):
        _turn_saved(loaded, ours, number)
    again = load_story_bundle(bundle.story.id, root=ours)
    assert _contents(again) == ["message 0", "message 1", "message 2", "later 1", "later 2"]
    backup = json.loads((directory / "nodes.json.bak").read_text(encoding="utf-8"))
    assert len(backup) == 4


def test_a_story_whose_every_message_was_deleted_stays_empty(ours):
    """A guard: an empty nodes.json is the story when the story names no
    message it was at, whatever its backup still holds."""
    bundle, directory = _saved_twice(ours)
    bundle.nodes.clear()
    bundle.story.active_leaf_id = None
    save_story_bundle(bundle, root=ours)
    assert len(json.loads((directory / "nodes.json.bak").read_text(encoding="utf-8"))) == 4

    loaded = load_story_bundle(bundle.story.id, root=ours)

    assert loaded.nodes == [] and loaded.notices == []
    assert not (directory / "nodes.json.broken").exists()


def test_an_empty_nodes_json_beside_a_backup_that_cant_be_read_is_refused(ours):
    """The story says it was at a message, its nodes.json holds none, and
    its backup can't be read: opened empty (as this test once held), the
    next save put that emptiness in the backup's place, and what of it could
    still be read by hand was gone. Refused, with nothing changed."""
    bundle, directory = _saved_twice(ours)
    (directory / "nodes.json").write_bytes(b"[]")
    (directory / "nodes.json.bak").write_bytes(b"[{torn")
    with pytest.raises(ValueError, match=r"nodes\.json.*backup"):
        load_story_bundle(bundle.story.id, root=ours)
    assert (directory / "nodes.json").read_bytes() == b"[]"
    assert (directory / "nodes.json.bak").read_bytes() == b"[{torn"


# --- 7 and 8: a damaged file of the story is named, and a cache never keeps it shut ------


def _whole_story(root: Path):
    """A story with something in every file."""
    bundle = bundle_of(chain(4))
    bundle.cast.append(Character(name="Marcus Hale"))
    bundle.lore.append(LoreEntry(title="Hellsville", content="A walled town."))
    bundle.embeddings.append(
        EmbeddingCacheEntry(content_hash="h", model="m", dimensions=2, vector=(0.5, 0.25))
    )
    save_story_bundle(bundle, root=root)
    return bundle, story_dir(bundle.story.id, root)


WORK_FILES = [
    "cast.json",
    "lore.json",
    "summaries.json",
    "asides.json",
    "reviews.json",
    "memories.json",
    "supporting.json",
    "story.json",
]


@pytest.mark.parametrize("name", WORK_FILES)
@pytest.mark.parametrize("held", [b"null", b"7", b'"the lane"', b"", b'[{"id": 4', b"[4]"])
def test_a_damaged_file_of_the_story_is_refused_by_its_name(ours, name, held):
    """`null` or a number in a list file was a TypeError nothing caught: the
    story didn't open and nothing was said. Anything else was said in the
    parser's words ("Expecting value: line 1 column 1 (char 0)", or four
    lines ending in a link), which named no file."""
    bundle, directory = _whole_story(ours)
    if name == "story.json" and held == b"null":
        pytest.skip("read as no story.json at all, as Your characters' folder needs it")
    before = {path.name: path.read_bytes() for path in directory.iterdir() if path.is_file()}
    (directory / name).write_bytes(held)
    before[name] = held

    with pytest.raises(ValueError) as refused:
        load_story_bundle(bundle.story.id, root=ours)

    said = str(refused.value)
    assert said.startswith(f"{name} can't be read: ")
    assert "pydantic" not in said and "validation error" not in said
    assert said.count("\n") == 1 and "Nothing in the folder was changed" in said
    after = {path.name: path.read_bytes() for path in directory.iterdir() if path.is_file()}
    assert after == before, "nothing set aside, nothing written"


def test_a_file_of_the_story_the_disk_refuses_is_named_too(ours):
    bundle, directory = _whole_story(ours)
    (directory / "lore.json").unlink()
    (directory / "lore.json").mkdir()
    with pytest.raises(ValueError, match=r"^lore\.json can't be read: .+\.\nNothing"):
        load_story_bundle(bundle.story.id, root=ours)
    assert (directory / "nodes.json").is_file(), "the messages are left alone for it"


@pytest.mark.parametrize("held", [b"null", b"7", b"", b'[{"content_hash": "h", "vec', b"[4]"])
def test_the_lores_vectors_never_keep_a_story_shut(ours, held):
    """embeddings.json is a cache, made again as the lore is used: cut short,
    it kept the whole story from opening."""
    bundle, directory = _whole_story(ours)
    (directory / "embeddings.json").write_bytes(held)

    loaded = load_story_bundle(bundle.story.id, root=ours)

    assert loaded.embeddings == [] and len(loaded.nodes) == 4
    assert any("embeddings.json" in notice and "made again" in notice for notice in loaded.notices)
    _turn_saved(loaded, ours, 1)
    assert (directory / "embeddings.json").read_bytes() == held, "left until there are new ones"
    loaded.embeddings.append(
        EmbeddingCacheEntry(content_hash="h2", model="m", dimensions=1, vector=(1.0,))
    )
    _turn_saved(loaded, ours, 2)
    again = load_story_bundle(bundle.story.id, root=ours)
    assert [entry.content_hash for entry in again.embeddings] == ["h2"] and again.notices == []
    again.embeddings.clear()
    _turn_saved(again, ours, 3)
    assert load_story_bundle(bundle.story.id, root=ours).embeddings == []


def test_vectors_that_cant_be_written_over_never_keep_the_story_from_saving(ours):
    bundle, directory = _whole_story(ours)
    (directory / "embeddings.json").unlink()
    (directory / "embeddings.json").mkdir()
    loaded = load_story_bundle(bundle.story.id, root=ours)
    assert loaded.embeddings == [] and loaded.notices
    loaded.embeddings.append(
        EmbeddingCacheEntry(content_hash="h2", model="m", dimensions=1, vector=(1.0,))
    )
    _turn_saved(loaded, ours, 1)
    assert _contents(load_story_bundle(bundle.story.id, root=ours))[-1] == "later 1"


def test_your_characters_say_which_file_when_one_holds_null(ours):
    """`null` in characters/cast.json: the page didn't open, and said nothing."""
    session_bundle = collection.new_collection()
    session_bundle.cast.append(collection.kept("Marcus Hale"))
    save_story_bundle(session_bundle, root=ours)
    cast = story_dir(COLLECTION_ID, ours) / "cast.json"
    cast.write_bytes(b"null")
    with pytest.raises(ValueError, match=r"^cast\.json can't be read: it holds nothing"):
        collection.load_collection(ours)
    assert cast.read_bytes() == b"null"


@pytest.mark.parametrize("held", [b"[{torn", b"{}", b"[]", b"7", None])
def test_the_stories_list_reads_a_storys_messages_as_opening_it_would(tmp_path, held):
    """A story whose nodes.json was damaged beside a whole backup was listed
    greyed, as one that can't be read, though it opens."""
    bundle, directory = _saved_twice(tmp_path)
    if held is None:
        (directory / "nodes.json").unlink()
    else:
        (directory / "nodes.json").write_bytes(held)
    (listing,) = story_listings(tmp_path)
    assert listing.error is None and listing.messages == 3
    assert listing.played == "2026-11-12T10:02:00Z"
    assert len(load_story_bundle(bundle.story.id, root=tmp_path).nodes) == 3


def test_a_story_with_no_messages_anywhere_is_listed_as_it_opens(tmp_path):
    """A guard: no backup, so a damaged nodes.json can't be read by either."""
    bundle = bundle_of(chain(2))
    save_story_bundle(bundle, root=tmp_path)
    (story_dir(bundle.story.id, tmp_path) / "nodes.json").write_bytes(b"[{torn")
    (listing,) = story_listings(tmp_path)
    assert listing.error
    with pytest.raises(ValueError, match=r"^nodes\.json can't be read"):
        load_story_bundle(bundle.story.id, root=tmp_path)


# --- 7: three more files that raised what nothing catches --------------------------------


def _zip_of_a_newer_version() -> bytes:
    """A backup of characters whose directory says it needs zip 9.3."""
    held = io.BytesIO()
    with zipfile.ZipFile(held, "w") as archive:
        archive.writestr("manifest.json", json.dumps({"format": "sealedlore-characters"}))
    data = bytearray(held.getvalue())
    struct.pack_into("<H", data, data.find(b"PK\x01\x02") + 6, 93)
    return bytes(data)


def test_a_zip_of_a_version_python_doesnt_read_is_no_backup_and_says_so():
    """zipfile raises NotImplementedError for it as the zip is opened, which
    nothing caught: File → Import… of such a .zip did nothing at all."""
    data = _zip_of_a_newer_version()
    assert collection_backup.is_backup(Path("theirs.zip"), data) is False
    with pytest.raises(collection_backup.BackupError, match="isn't a backup of characters"):
        with collection_backup.open_backup(Path("theirs.zip"), data):
            pass


def _png_chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def test_a_card_whose_text_isnt_ascii_is_refused_in_words():
    """A PNG card damaged on the way, one byte of its text no longer ASCII:
    base64 says so with a bare ValueError, and every importer catches
    CardError only."""
    png = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
        + _png_chunk(b"tEXt", b"chara\0eyJzcGVjIjoi\xe9Y2hhcmE=")
        + _png_chunk(b"IDAT", zlib.compress(b"\0\0\0\0"))
        + _png_chunk(b"IEND", b"")
    )
    with pytest.raises(tavern_cards.CardError, match="card data can't be read"):
        tavern_cards.read_card(Path("marcus.png"), png)
    with pytest.raises(tavern_cards.CardError, match="card data can't be read"):
        tavern_cards.tavern_from_file(io.BytesIO(png), "marcus.png")


def _kept_for_doomsville(root: Path) -> tuple[Path, dict]:
    john = Character(
        id="c1",
        name="John",
        reference_images=[ImageRef(id="r1", file="images/refs/r1.png", look="coat")],
        sheet_looks=["coat"],
    )
    kept_pictures.keep_pictures("Doomsville", "My Doomsville", [john], lambda _file: PNG, root)
    path = next((root / "templates").iterdir()) / "pictures.json"
    return path, json.loads(path.read_text(encoding="utf-8"))


WRONG_SHAPES = {
    "a card that is a number": lambda kept: kept["cards"].__setitem__("John", 5),
    "a card that is a list": lambda kept: kept["cards"].__setitem__("John", []),
    "a card with no pictures": lambda kept: kept["cards"]["John"].pop("pictures"),
    "pictures null": lambda kept: kept["cards"]["John"].__setitem__("pictures", None),
    "pictures a number": lambda kept: kept["cards"]["John"].__setitem__("pictures", 3),
    "a picture that is a number": lambda kept: kept["cards"]["John"]["pictures"].append(4),
    "sheet rows a number": lambda kept: kept["cards"]["John"].__setitem__("sheet_looks", 7),
    "cards a list": lambda kept: kept.__setitem__("cards", ["John"]),
}


@pytest.mark.parametrize("shape", list(WRONG_SHAPES))
def test_pictures_kept_for_a_template_read_as_nothing_kept_where_they_cant_be_read(tmp_path, shape):
    """templates/<name>/pictures.json with a card of the wrong shape raised
    as the Start dialog and the cast board counted its pictures: no story
    from that template could be started, and the board didn't refresh."""
    path, kept = _kept_for_doomsville(tmp_path)
    WRONG_SHAPES[shape](kept)
    path.write_text(json.dumps(kept), encoding="utf-8")

    read = kept_pictures.read_kept("Doomsville", tmp_path)

    assert read is not None
    whole = shape in ("a picture that is a number", "sheet rows a number")
    assert read.count == (1 if whole else 0)
    john = Character(id="n1", name="John")
    written: dict[str, bytes] = {}
    added = kept_pictures.apply_kept(
        read, [john], lambda _file: None, written.__setitem__, tmp_path
    )
    assert added == len(written) == len(john.reference_images) == read.count
    no_rows = ("a card that is", "sheet rows a number", "cards a list")
    assert john.sheet_looks == ([] if shape.startswith(no_rows) else ["coat"])


# --- 3: a backup of Your characters put back, then a picture drawn ------------------------


def _characters(root: Path) -> StorySession:
    """Your characters in `root`, as the window keeps them."""
    session = StorySession(
        collection.load_collection(root),
        Config(),
        MockChatProvider(["x"]),
        root=root,
        estimator=TokenEstimator(counter=fallback_counter),
        learn_corrections=False,
    )
    session._save_config = lambda: None
    return session


def _drawn(session: StorySession, card: Character, number: int) -> list[str]:
    """A portrait drawn for `card` lands, as the window files one."""
    session.pictures.write(f"images/drawn{number}.png", PNG + bytes([number]))
    session.pictures.add_images(
        [
            GeneratedImage(
                id=f"img{number}",
                file=f"images/drawn{number}.png",
                prompt=f"portrait {number}",
                model="m",
                size="1k",
                card_id=card.id,
                card_first=True,
            )
        ]
    )
    names = session.take_card_pictures()
    session.save()
    return names


def _on_cards(session: StorySession) -> dict[str, list[str]]:
    return {c.name: [ref.drawn_as or "file" for ref in c.reference_images] for c in session.cast}


def _backed_up(tmp_path: Path) -> Path:
    """Marcus with two drawn portraits and Jane with one, in a backup."""
    old = _characters(tmp_path / "old")
    marcus, jane = collection.kept("Marcus Hale"), collection.kept("Jane Moss")
    old.bundle.cast += [marcus, jane]
    old.save()
    _drawn(old, marcus, 1), _drawn(old, marcus, 2), _drawn(old, jane, 3)
    assert _on_cards(old) == {"Marcus Hale": ["img2", "img1"], "Jane Moss": ["img3"]}
    path = tmp_path / "mine.sealedlore-characters.zip"
    collection_backup.write_backup(path, old.cast, old.pictures, images=old.pictures.images())
    old.close(wait_seconds=1)
    return path


def test_characters_put_back_elsewhere_get_no_drawn_picture_a_second_time(tmp_path):
    """Which drawn pictures are on their cards already is kept with the
    folder, and a backup doesn't carry it: put back on another computer,
    the first picture drawn there put every drawn picture of every
    character on its card again."""
    path = _backed_up(tmp_path)
    new = _characters(tmp_path / "new")
    with collection_backup.open_backup(path) as backup:
        collection_backup.restore(backup, new.bundle, new.pictures, replace=False)
    new.save()
    assert _on_cards(new) == {"Marcus Hale": ["img2", "img1"], "Jane Moss": ["img3"]}

    jane = next(c for c in new.cast if c.name == "Jane Moss")
    assert _drawn(new, jane, 9) == ["Jane Moss"]

    assert _on_cards(new) == {"Marcus Hale": ["img2", "img1"], "Jane Moss": ["img9", "img3"]}
    reopened = _characters(tmp_path / "new")
    assert reopened.take_card_pictures() == [], "and it is saved with them"
    new.close(wait_seconds=1)
    reopened.close(wait_seconds=1)


def test_a_backups_drawn_pictures_never_land_on_a_character_the_author_kept(tmp_path):
    """Keep mine: the character here stays as the author has them, a
    portrait taken off since included."""
    path = _backed_up(tmp_path)
    here = _characters(tmp_path / "here")
    with collection_backup.open_backup(path) as backup:
        marcus = next(c for c in backup.characters if c.name == "Marcus Hale").model_copy(deep=True)
    marcus.reference_images.clear()  # theirs here, with no picture on the card
    here.bundle.cast.append(marcus)
    here.save()

    with collection_backup.open_backup(path) as backup:
        done = collection_backup.restore(backup, here.bundle, here.pictures, replace=False)
    here.save()
    assert done.kept == ["Marcus Hale"] and done.added == ["Jane Moss"]
    jane = next(c for c in here.cast if c.name == "Jane Moss")
    _drawn(here, jane, 9)

    assert _on_cards(here) == {"Marcus Hale": [], "Jane Moss": ["img9", "img3"]}
    here.close(wait_seconds=1)


def test_a_backup_is_put_back_though_the_list_of_drawn_pictures_here_cant_be_read(tmp_path):
    """A damaged images.json in Your characters' folder raised out of the
    restore, after the characters were in memory and their files written."""
    path = _backed_up(tmp_path)
    here = _characters(tmp_path / "here")
    here.save()
    folder = story_dir(COLLECTION_ID, tmp_path / "here")
    (folder / "images.json").write_bytes(CUT_OFF)
    with collection_backup.open_backup(path) as backup:
        done = collection_backup.restore(backup, here.bundle, here.pictures, replace=False)
    assert sorted(done.added) == ["Jane Moss", "Marcus Hale"]
    assert sorted(image.id for image in here.pictures.images()) == ["img1", "img2", "img3"]
    assert (folder / "images.json.broken").read_bytes() == CUT_OFF
    assert here.pictures.take_notices()
    here.close(wait_seconds=1)


# --- 1: what File → Import… reads of any zip to tell what it is ----------------------------


def _backup_with(manifest: bytes, characters: bytes = b"[]") -> bytes:
    held = io.BytesIO()
    with zipfile.ZipFile(held, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", manifest)
        archive.writestr("characters.json", characters)
    return held.getvalue()


def test_a_manifest_larger_than_any_real_one_is_never_read(monkeypatch):
    """File → Import… asks of any .zip whether it is a backup of characters,
    on the window's thread, by reading its manifest.json: up to 64 MB of it.
    A zip of 20 KB whose manifest was megabytes of empty lists held the
    window for ten seconds and took over a gigabyte to be told it was none."""
    read: list[str] = []
    real = collection_backup.read_member

    def reading(archive, info, limit):
        read.append(info.filename)
        return real(archive, info, limit)

    monkeypatch.setattr(collection_backup, "read_member", reading)
    padded = json.dumps({"format": "sealedlore-characters", "version": 1, "x": "[]," * 20_000})
    data = _backup_with(padded.encode("utf-8"))
    assert len(data) < 20_000

    assert collection_backup.is_backup(Path("theirs.zip"), data) is False
    with pytest.raises(collection_backup.BackupError, match="isn't a backup of characters"):
        with collection_backup.open_backup(Path("theirs.zip"), data):
            pass
    assert read == [], "refused by the size it claims, before anything is inflated or parsed"


def test_a_backups_own_manifest_is_far_inside_the_limit(tmp_path):
    """A guard: what this version writes, and a manifest a later one adds to."""
    session = _characters(tmp_path / "old")
    session.bundle.cast.append(collection.kept("Marcus Hale"))
    path = tmp_path / "mine.sealedlore-characters.zip"
    collection_backup.write_backup(path, session.cast, session.pictures)
    with zipfile.ZipFile(path) as archive:
        assert (
            archive.getinfo("manifest.json").file_size * 20 < collection_backup.MAX_MANIFEST_BYTES
        )
    assert collection_backup.is_backup(path)
    session.close(wait_seconds=1)


def test_a_backups_characters_of_millions_of_empty_lists_are_refused_unparsed(monkeypatch):
    """The members read once a zip is known to be a backup had the same
    limit on bytes alone: read with the bound every other JSON from outside
    has, on how many lists and objects it holds."""
    parsed: list[int] = []
    real = json.loads
    monkeypatch.setattr(
        json, "loads", lambda data, **how: (parsed.append(len(data)), real(data))[1]
    )
    manifest = json.dumps({"format": "sealedlore-characters", "version": 1}).encode("utf-8")
    bomb = b"[" + b"[]," * 4_100_000 + b"[]]"
    data = _backup_with(manifest, bomb)
    with pytest.raises(collection_backup.BackupError, match="holds far more lists"):
        with collection_backup.open_backup(Path("theirs.zip"), data):
            pass
    assert all(size < 1_000_000 for size in parsed), "the characters were never parsed"


# --- 11: a video's tracks that are neither pictures nor sound ----------------------------


def _mp4_box(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body) + 8) + kind + body


FRAME = b"\x00\x00\x00\x0e\x65the-picture"
SOUND = b"\x21\x10the-sound!"
GPS_TEXT = b"\x00\x24HOME 52.5200N 13.4050E SUBTITLE-GPS"
GPS_DATA = b"GPS5\x6c\x04\x00\x01TELEMETRY-GPS-MARK"
REEL = b"\x00\x00\x00\x00REEL"
ALIAS = b"Macintosh HD:Users:john:Movies:first-cut.mov"
MDAT_AT = 32 + 8  # after ftyp, and mdat's own header


def _mp4_track(
    number: int,
    handler: bytes,
    entry: bytes,
    samples: list[tuple[int, bytes]],
    *,
    refers: bytes = b"",
    reference: bytes | None = None,
) -> bytes:
    """A track whose sample table says where its samples stand: each
    (offset in the file, the sample) a chunk of one."""
    tkhd = _mp4_box(b"tkhd", bytes(12) + struct.pack(">I", number) + bytes(68))
    hdlr = _mp4_box(b"hdlr", bytes(8) + handler + bytes(12) + b"Handler\0")
    count = struct.pack(">I", len(samples))
    stsd = _mp4_box(b"stsd", bytes(4) + struct.pack(">I", 1) + entry)
    stsc = _mp4_box(b"stsc", bytes(4) + struct.pack(">IIII", 1, 1, 1, 1))
    stsz = _mp4_box(
        b"stsz", bytes(8) + count + b"".join(struct.pack(">I", len(s)) for _at, s in samples)
    )
    stco = _mp4_box(
        b"stco", bytes(4) + count + b"".join(struct.pack(">I", at) for at, _s in samples)
    )
    stts = _mp4_box(b"stts", bytes(4) + struct.pack(">II", 1, len(samples)) + struct.pack(">I", 9))
    stbl = _mp4_box(b"stbl", stsd + stts + stsc + stsz + stco)
    here = _mp4_box(b"url ", b"\x00\x00\x00\x01") if reference is None else reference
    dref = _mp4_box(b"dref", bytes(4) + struct.pack(">I", 1) + here)
    minf = _mp4_box(b"minf", _mp4_box(b"nmhd", bytes(4)) + _mp4_box(b"dinf", dref) + stbl)
    tref = _mp4_box(b"tref", refers) if refers else b""
    return _mp4_box(
        b"trak", tkhd + tref + _mp4_box(b"mdia", _mp4_box(b"mdhd", bytes(24)) + hdlr + minf)
    )


def _camera_clip(*, subtitles_at: int | None = None, reference: bytes | None = None) -> bytes:
    """A clip as a camera writes one: pictures and sound, and beside them a
    subtitle track and a metadata track of where it was shot, and a timecode
    track naming its reel, which the pictures' track refers to."""
    parts = [FRAME, GPS_TEXT, SOUND, GPS_DATA, FRAME, REEL, SOUND]
    at = [MDAT_AT + sum(len(part) for part in parts[:index]) for index in range(len(parts))]
    video_entry = _mp4_box(b"avc1", bytes(78) + _mp4_box(b"avcC", b"\x01\x02\x03\x04"))
    tracks = [
        _mp4_track(
            1,
            b"vide",
            video_entry,
            [(at[0], FRAME), (at[4], FRAME)],
            refers=_mp4_box(b"tmcd", struct.pack(">I", 5))
            + _mp4_box(b"sync", struct.pack(">I", 2)),
            reference=reference,
        ),
        _mp4_track(2, b"soun", _mp4_box(b"mp4a", bytes(28)), [(at[2], SOUND), (at[6], SOUND)]),
        _mp4_track(
            3,
            b"sbtl",
            _mp4_box(b"tx3g", bytes(38)),
            [(at[1] if subtitles_at is None else subtitles_at, GPS_TEXT)],
        ),
        _mp4_track(4, b"meta", _mp4_box(b"gpmd", bytes(8)), [(at[3], GPS_DATA)]),
        _mp4_track(
            5,
            b"tmcd",
            _mp4_box(b"tmcd", bytes(26) + _mp4_box(b"name", b"REEL-A7")),
            [(at[5], REEL)],
        ),
    ]
    ftyp = _mp4_box(b"ftyp", b"isom\x00\x00\x02\x00isomiso2avc1mp41")
    assert len(ftyp) + 8 == MDAT_AT
    moov = _mp4_box(b"moov", _mp4_box(b"mvhd", bytes(100)) + b"".join(tracks))
    return ftyp + _mp4_box(b"mdat", b"".join(parts)) + moov


def test_a_videos_tracks_of_where_it_was_shot_are_blanked_and_the_video_untouched():
    """The stripper kept every track whole: a drone's GPS written as
    subtitles, an action camera's telemetry in a "metadata" track, a
    timecode track's reel name all stayed in a clip called clean."""
    video = _camera_clip()
    assert video.count(GPS_TEXT) == video.count(GPS_DATA) == 1

    stripped = strip_video_metadata(video)

    assert len(stripped) == len(video), "nothing moves"
    for hidden in (b"SUBTITLE-GPS", b"TELEMETRY-GPS-MARK", b"REEL-A7", b"sbtl", b"gpmd", b"tx3g"):
        assert hidden not in stripped
    # What plays is where it was, to the byte: both tracks' samples, and the
    # tables that say where they are.
    for kept in (FRAME, SOUND):
        first = video.index(kept)
        second = video.index(kept, first + 1)
        assert stripped[first : first + len(kept)] == stripped[second : second + len(kept)] == kept
    for table in (b"stco", b"stsz", b"stsc"):
        at = video.index(table)
        assert stripped[at : at + 24] == video[at : at + 24]
    # The pictures' track no longer refers to the timecode track that went,
    # and still to its sound.
    assert struct.pack(">I", 12) + b"tmcd" + struct.pack(">I", 5) not in stripped
    assert _mp4_box(b"sync", struct.pack(">I", 2)) in stripped
    assert stripped.count(b"trak") == 2
    assert strip_video_metadata(stripped) == stripped


def test_a_real_clip_with_subtitles_and_a_timecode_track_loses_them_alone():
    """tests/data/tiny_tracks.mp4: ffmpeg's, a second of a test pattern and
    a tone, with a subtitle track and a timecode track. Stripped, ffmpeg
    finds two streams where there were four, and decodes the pictures and
    the sound to the same bytes as from the file itself (checked by hand, as
    for tiny.mp4)."""
    video = (Path(__file__).parent / "data" / "tiny_tracks.mp4").read_bytes()
    assert video.count(b"SUBTITLE-GPS-MARK") == 2 and b"tmcd" in video and b"tx3g" in video
    stripped = strip_video_metadata(video)
    assert len(stripped) == len(video)
    for hidden in (b"SUBTITLE-GPS-MARK", b"tmcd", b"tx3g", b"test title", b"Lavf", b"x264"):
        assert hidden not in stripped
    assert (
        hashlib.sha256(stripped).hexdigest()
        == "b8d5ed6c157200e86596e4326774cbb684127eb1aad5680b1e633bb44b391ab0"
    )
    assert strip_video_metadata(stripped) == stripped


def test_an_alias_to_the_file_a_clip_was_made_from_is_blanked():
    """QuickTime keeps, in a track's data reference, an alias to the file
    the clip was made from: its path, with the user's name. For samples that
    are in the clip itself (the reference says so) a player has no use for it."""
    alias = _mp4_box(b"alis", b"\x00\x00\x00\x01" + ALIAS)
    video = _camera_clip(reference=alias)
    assert ALIAS in video
    stripped = strip_video_metadata(video)
    assert len(stripped) == len(video) and ALIAS not in stripped and b"john" not in stripped
    assert _mp4_box(b"alis", b"\x00\x00\x00\x01" + bytes(len(ALIAS))) in stripped
    assert strip_video_metadata(stripped) == stripped


def test_a_clip_whose_pictures_are_in_another_file_is_never_called_clean():
    """A reference to another file for the samples: the path can't be
    blanked without losing them, so the clip can't be cleaned, and says so
    (it was given back as clean, the path in it)."""
    video = _camera_clip(reference=_mp4_box(b"alis", b"\x00\x00\x00\x00" + ALIAS))
    with pytest.raises(MetadataError, match="another file"):
        strip_video_metadata(video)
    assert stripped_or_same(video) == video


@pytest.mark.parametrize("where", ["the pictures", "the movie header", "past the end"])
def test_a_track_that_claims_the_videos_own_samples_blanks_nothing(where):
    """A file made to do harm: its subtitle track says its samples are the
    video's, or the movie header. Nothing is zeroed that can't be shown to
    be that track's alone: the file is refused whole, as it came."""
    clean = _camera_clip()
    aim = {
        "the pictures": MDAT_AT + 4,
        "the movie header": clean.index(b"moov") + 40,
        "past the end": len(clean) - 8,
    }[where]
    video = _camera_clip(subtitles_at=aim)
    kept_but_for_its_tracks(video)


def test_a_clip_in_fragments_with_such_a_track_is_refused_not_half_blanked():
    video = _camera_clip() + _mp4_box(b"moof", _mp4_box(b"mfhd", bytes(8)))
    with pytest.raises(MetadataError, match="fragments"):
        strip_video_metadata(video)
