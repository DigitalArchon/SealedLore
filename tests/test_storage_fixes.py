"""Untrusted files (backups, scenarios, cards, plot files, pictures and
videos) that could reach past what they should: each built here, small and
synthetic, against the reader that takes it in."""

from __future__ import annotations

import base64
import io
import json
import shutil
import struct
import time
import tracemalloc
import zipfile
from pathlib import Path

import pytest

from sealedlore.engine.plot_md import _comments, _strip_comments, parse_plot_markdown
from sealedlore.models.character import Character
from sealedlore.models.image import GeneratedImage, ImageRef
from sealedlore.models.scenario import Scenario
from sealedlore.models.story import Story
from sealedlore.models.tavern import CardAsset, TavernFields
from sealedlore.models.video import GeneratedVideo
from sealedlore.storage import collection, collection_backup, tavern_cards, tavern_lore
from sealedlore.storage.archive import (
    ArchiveError,
    archive_data,
    read_archive,
    restore_archive,
    write_archive,
)
from sealedlore.storage.card_files import greeting_pictures
from sealedlore.storage.collection_backup import (
    BACKUP_FORMAT,
    CHARACTERS,
    BackupError,
    new_log_entries,
    open_backup,
    restore,
)
from sealedlore.storage.image_meta import stripped_or_same
from sealedlore.storage.images import is_safe_relative, is_story_file
from sealedlore.storage.library import story_listings
from sealedlore.storage.paths import COLLECTION_ID, collection_dir, stories_dir, story_dir
from sealedlore.storage.picture_store import DiskPictures, MemoryPictures
from sealedlore.storage.repository import (
    StoryBundle,
    append_api_log,
    load_story_bundle,
    read_api_log,
    save_story_bundle,
)
from sealedlore.storage.scenario import ScenarioError, read_scenario
from sealedlore.storage.video_meta import strip_video_metadata
from tests.test_collection_backup import png


def backup_zip(path: Path, characters: list[dict], files: dict[str, bytes]) -> Path:
    """A backup of characters as anyone could make one."""
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("manifest.json", json.dumps({"format": BACKUP_FORMAT, "version": 1}))
        archive.writestr("characters.json", json.dumps(characters))
        for name, data in files.items():
            archive.writestr("files/" + name, data)
    return path


# --- a record names the store's own records or folders ---------------------------------


@pytest.mark.parametrize(
    "relative",
    [
        "images.json",
        "videos.json",
        "images/refs",
        "images/assets",
        "images/videos",
        "images/REFS",
        "images//refs",
        "images/./assets",
        "images/refs/",
    ],
)
def test_no_record_may_name_the_records_or_the_stores_folders(relative: str):
    assert not is_safe_relative(relative)


def test_a_backups_own_records_still_travel_with_it():
    assert is_story_file("images.json") and is_story_file("videos.json")
    assert is_story_file("images/refs/a.png") and not is_story_file("story.json")


def test_a_backup_naming_images_json_neither_overwrites_nor_deletes_the_records(tmp_path):
    bundle = collection.new_collection()
    bundle.cast.append(collection.kept("Jane"))
    save_story_bundle(bundle, root=tmp_path)
    store = DiskPictures(COLLECTION_ID, tmp_path)
    store.write("images/drawn.png", png(1))
    store.add_images(
        [GeneratedImage(file="images/drawn.png", prompt="Jane in winter", model="m", size="1k")]
    )
    records = collection_dir(tmp_path) / "images.json"
    before = records.read_bytes()

    mallory = Character(name="Mallory", reference_images=[ImageRef(file="images.json")])
    folder = Character(name="Folder", reference_images=[ImageRef(file="images/refs")])
    path = backup_zip(
        tmp_path / "evil.zip",
        [mallory.model_dump(mode="json"), folder.model_dump(mode="json")],
        {"images.json": b"not json at all", "images/refs": png(2)},
    )
    with open_backup(path) as backup:
        done = restore(backup, bundle, store, replace=False)
    assert done.missing == 2, "said as missing, never written"
    assert records.read_bytes() == before
    assert [image.prompt for image in store.images()] == ["Jane in winter"]
    assert not (collection_dir(tmp_path) / "images" / "refs").is_file()

    # Deleting the character hands its files to the store to remove: the
    # records stay.
    for file in collection.forget(bundle, next(c for c in bundle.cast if c.name == "Mallory")):
        store.remove(file)
    assert records.read_bytes() == before


def test_a_story_record_naming_images_json_never_removes_it(tmp_path):
    story = Story(title="Doomsville", background_image="images.json")
    save_story_bundle(StoryBundle(story=story), root=tmp_path)
    store = DiskPictures(story.id, tmp_path)
    store.write("images/real.png", png(3))
    store.add_images([GeneratedImage(file="images/real.png", prompt="p", model="m", size="1k")])
    store.put_video(
        GeneratedVideo(
            file="images.json",
            poster="videos.json",
            prompt="p",
            model="m",
            api="nanogpt",
            base_url="",
        )
    )
    records = story_dir(story.id, tmp_path) / "images.json"
    videos = story_dir(story.id, tmp_path) / "videos.json"
    store.remove_video(store.videos()[0].id)
    store.remove(story.background_image)
    assert records.is_file() and videos.is_file()
    assert [image.file for image in store.images()] == ["images/real.png"]
    with pytest.raises(ValueError):
        store.write("images.json", b"[]")


def test_a_memory_store_takes_no_record_as_a_picture():
    store = MemoryPictures(lambda kind, body: "", {"images/refs": png(4)})
    assert store.read("images/refs") is None
    with pytest.raises(ValueError):
        store.write("videos.json", b"[]")


def test_a_story_backup_still_brings_its_records_back(tmp_path):
    story = Story(title="Doomsville")
    bundle = StoryBundle(story=story)
    image = GeneratedImage(file="images/g.png", prompt="the farmhouse", model="m", size="1k")
    files = {
        "images/g.png": png(5),
        "images.json": json.dumps([image.model_dump(mode="json")]).encode(),
    }
    path = tmp_path / "backup.json"
    write_archive(path, bundle, [], files)
    read, log = read_archive(path)
    restored = restore_archive(read, log, root=tmp_path / "other")
    store = DiskPictures(restored.story.id, tmp_path / "other")
    assert [i.prompt for i in store.images()] == ["the farmhouse"]
    assert store.read("images/g.png") == png(5)


# --- a zip member larger than it says -----------------------------------------------------

MIB = 1024 * 1024


def lying_zip(members: dict[str, bytes], name: str, inflated: int, claimed: int = 1000) -> bytes:
    """A zip whose member `name` is `inflated` bytes of zeros and says it is
    `claimed`, in its central directory and its own header."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for member, data in members.items():
            archive.writestr(member, data)
        archive.writestr(name, bytes(inflated))
    raw = bytearray(buffer.getvalue())
    central = raw.rfind(b"PK\x01\x02")
    assert raw[central + 46 : central + 46 + len(name)] == name.encode()
    struct.pack_into("<I", raw, central + 24, claimed)
    local = struct.unpack_from("<I", raw, central + 42)[0]
    struct.pack_into("<I", raw, local + 22, claimed)
    return bytes(raw)


def peak_while(read) -> int:
    """The most memory Python held at once while `read` ran, in bytes."""
    tracemalloc.start()
    try:
        read()
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def test_a_charx_member_that_lies_about_its_size_is_damaged_and_never_inflated_whole(tmp_path):
    card = {
        "spec": "chara_card_v3",
        "data": {
            "name": "Jane",
            "description": "d",
            "assets": [{"type": "other", "name": "big", "uri": "embeded://big.bin", "ext": "bin"}],
        },
    }
    path = tmp_path / "jane.charx"
    path.write_bytes(lying_zip({"card.json": json.dumps(card).encode()}, "big.bin", 8 * MIB))
    found: list = []
    peak = peak_while(lambda: found.append(tavern_cards.read_card(path)))
    assert peak < 2 * MIB, "a piece at a time, never the member whole"
    assert all(file.data is None for file in found[0].files)
    with zipfile.ZipFile(path) as archive:
        with pytest.raises(tavern_cards.CardError, match="damaged"):
            tavern_cards._member(archive, "big.bin", "jane.charx")


def test_an_expression_pack_member_that_lies_is_left_out_unread(tmp_path):
    path = tmp_path / "pack.zip"
    path.write_bytes(lying_zip({"sad.png": png(6)}, "joy.png", 8 * MIB))
    result: list = []
    peak = peak_while(lambda: result.append(tavern_cards.expressions_from_zip(path)))
    assert peak < 2 * MIB
    found, notes = result[0]
    assert [name for name, _data in found] == ["sad"] and notes


def test_a_characters_backup_member_that_lies_is_missing_never_inflated(tmp_path):
    jane = Character(name="Jane", reference_images=[ImageRef(file="images/refs/a.png")])
    members = {
        "manifest.json": json.dumps({"format": BACKUP_FORMAT, "version": 1}).encode(),
        "characters.json": json.dumps([jane.model_dump(mode="json")]).encode(),
    }
    path = tmp_path / "lying.zip"
    path.write_bytes(lying_zip(members, "files/images/refs/a.png", 8 * MIB))
    read: list = []
    with open_backup(path) as backup:
        peak = peak_while(lambda: read.append(backup.read("images/refs/a.png")))
    assert read == [None] and peak < 2 * MIB

    path.write_bytes(lying_zip({"manifest.json": members["manifest.json"]}, CHARACTERS, 8 * MIB))
    with pytest.raises(BackupError, match="damaged"):
        with open_backup(path):
            pass


def test_a_backups_log_is_read_a_line_at_a_time_and_only_when_put_back(tmp_path, monkeypatch):
    lines = b"\n" * (4 * MIB) + b'{"id": "e1", "kind": "image_response"}\n'
    lines += b'{"id": "long", "text": "' + b"x" * (200 * 1024) + b'"}\n{"id": "e2"}\n'
    lines += b'{"id": "e3"}'  # a last line with no newline
    path = tmp_path / "log.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps({"format": BACKUP_FORMAT, "version": 1}))
        archive.writestr("characters.json", "[]")
        archive.writestr("api_log.jsonl", lines)
    del lines
    monkeypatch.setattr(collection_backup, "MAX_LOG_LINE", 64 * 1024, raising=False)

    def only_open():
        with open_backup(path) as backup:
            return backup.characters

    opened = peak_while(only_open)
    entries: list = []
    with open_backup(path) as backup:
        peak = peak_while(lambda: entries.extend(new_log_entries(backup, [{"id": "e2"}])))
    assert opened < MIB, "opening it reads no log"
    assert [entry["id"] for entry in entries] == ["e1", "e3"], "the long line passed over"
    assert peak < 2 * MIB, "four million newlines cost nothing"


# --- a story folder copied by hand ----------------------------------------------------------


def test_a_story_folder_copied_by_hand_is_a_story_of_its_own(tmp_path):
    original = StoryBundle(story=Story(title="Doomsville"))
    save_story_bundle(original, root=tmp_path)
    store = DiskPictures(original.story.id, tmp_path)
    store.write("images/refs/john.png", png(7))
    append_api_log(original.story.id, {"id": "a1", "kind": "turn_response"}, root=tmp_path)
    shutil.copytree(story_dir(original.story.id, tmp_path), stories_dir(tmp_path) / "mycopy")

    copy = load_story_bundle("mycopy", root=tmp_path)
    assert copy.story.id == "mycopy"
    assert any("copied or renamed" in notice for notice in copy.notices)
    copy.story.title = "Doomsville, played again"
    save_story_bundle(copy, root=tmp_path)
    append_api_log(copy.story.id, {"id": "a2", "kind": "turn_response"}, root=tmp_path)
    DiskPictures(copy.story.id, tmp_path).write("images/refs/jane.png", png(8))

    again = load_story_bundle(original.story.id, root=tmp_path)
    assert again.story.title == "Doomsville" and not again.notices
    assert [e["id"] for e in read_api_log(original.story.id, root=tmp_path)] == ["a1"]
    assert store.read("images/refs/jane.png") is None
    reopened = load_story_bundle("mycopy", root=tmp_path)
    assert reopened.story.title == "Doomsville, played again" and not reopened.notices
    assert [e["id"] for e in read_api_log("mycopy", root=tmp_path)] == ["a1", "a2"]
    listed = {listing.id: listing.title for listing in story_listings(tmp_path)}
    assert listed == {original.story.id: "Doomsville", "mycopy": "Doomsville, played again"}


# --- nested deeper than anything can be saved -----------------------------------------------


def nested(levels: int) -> str:
    return "[" * levels + "]" * levels


def deep_character(levels: int) -> str:
    return '{"name": "Mallory", "tavern": {"extensions": {"x": ' + nested(levels) + "}}}"


# Past MAX_NESTING (200), refused by our own check on every Python; and
# 1,000, where Python 3.11's json gives up first (3.12 reads it).
DEPTHS = pytest.mark.parametrize("levels", [300, 1000])


@DEPTHS
def test_a_backup_of_characters_nested_too_deep_is_refused_before_anything_is_put_back(
    tmp_path, levels
):
    path = tmp_path / "deep.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps({"format": BACKUP_FORMAT, "version": 1}))
        archive.writestr("characters.json", "[" + deep_character(levels) + "]")
    with pytest.raises(BackupError, match="nested far deeper"):
        with open_backup(path):
            pass


@DEPTHS
def test_a_story_backup_nested_too_deep_is_refused_and_writes_nothing(tmp_path, levels):
    data = archive_data(StoryBundle(story=Story(title="Doomsville")), [], {})
    text = json.dumps(data).replace('"cast": []', '"cast": [' + deep_character(levels) + "]")
    path = tmp_path / "deep.sealedlore-archive.json"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ArchiveError, match="nested far deeper"):
        read_archive(path)
    assert not stories_dir(tmp_path).exists()


@DEPTHS
def test_a_scenario_nested_too_deep_is_refused(tmp_path, levels):
    scenario = Scenario(title="Doomsville").model_dump()
    text = json.dumps(scenario).replace('"cast": []', '"cast": [' + deep_character(levels) + "]")
    path = tmp_path / "deep.sealedlore-scenario.json"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ScenarioError, match="nested far deeper"):
        read_scenario(path)


def test_a_card_as_deep_as_a_card_may_be_still_travels(tmp_path):
    """A card's own JSON is read to 100 levels: in a backup of characters,
    a story backup or a scenario it sits a few levels down, and still reads."""
    card = json.loads(deep_character(tavern_cards.MAX_NESTING - 3))
    character = Character.model_validate(card)
    store = DiskPictures(COLLECTION_ID, tmp_path)
    path = tmp_path / "all.zip"
    collection_backup.write_backup(path, [character], store)
    with open_backup(path) as backup:
        assert [c.name for c in backup.characters] == ["Mallory"]
    archive = tmp_path / "story.sealedlore-archive.json"
    write_archive(archive, StoryBundle(story=Story(title="Doomsville"), cast=[character]), [])
    assert read_archive(archive)[0].cast[0].name == "Mallory"


# --- a file that isn't text -----------------------------------------------------------------

NOT_TEXT = {
    "photo.jpg": b"\xff\xd8\xff\xe0" + bytes(50),
    "notes.docx": b"PK\x03\x04" + b"\xff" * 50,
    "latin1.json": '{"title": "caf\xe9"}'.encode("latin-1"),
    "deep.json": b"[" * 100_000 + b"]" * 100_000,
}


@pytest.mark.parametrize("name", sorted(NOT_TEXT))
def test_a_file_that_isnt_a_scenario_is_said_in_words(tmp_path, name):
    path = tmp_path / name
    path.write_bytes(NOT_TEXT[name])
    with pytest.raises(ScenarioError, match=name):
        read_scenario(path)
    with pytest.raises(ArchiveError, match=name):
        read_archive(path)


def test_importing_a_photo_says_why_nothing_happened(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    from sealedlore.gui.main_window import MainWindow

    path = tmp_path / "photo.jpg"
    path.write_bytes(NOT_TEXT["photo.jpg"])
    window = MainWindow(root=tmp_path / "data", use_mock=True)
    try:
        warned: list[str] = []
        monkeypatch.setattr(window, "_warn_plain", lambda title, text: warned.append(text))
        window._import_scenario(path)
        assert warned and "photo.jpg" in warned[0]
    finally:
        window.close()


# --- text built to be slow -------------------------------------------------------------------


def seconds(work) -> float:
    start = time.process_time()
    work()
    return time.process_time() - start


def test_a_greeting_of_one_unclosed_tag_is_read_in_one_pass():
    """64 KB of ` src="x"` after one `<img` took 20 seconds: every way of
    splitting its attributes was tried before it was found unclosed."""
    text = "<img" + ' src="x"' * 8000
    assert seconds(lambda: greeting_pictures(text, [])) < 2
    assert greeting_pictures(text, []).text == text, "no tag, so nothing taken out"


def test_a_tag_shows_its_first_quoted_src_as_it_did():
    snow = CardAsset(type="other", name="snow", ext="png", path="assets/snow.png", file="f")
    tag = """<img alt="{{raw::x}}" src="it's" SRC = 'embeded://assets/snow.png' src="b">"""
    found = greeting_pictures(f"Before {tag} after", [snow])
    assert found.pictures == [snow] and found.text == "Before  after"
    # No src it can read, and no tag: a macro in it still shows its picture.
    found = greeting_pictures('<img alt="{{raw::snow}}">', [snow])
    assert found.pictures == [snow] and found.text == '<img alt="">'


def test_a_plot_file_of_unclosed_comments_is_read_in_one_pass():
    """270 KB of unclosed `<!--` took 31 seconds: each looked for its end
    to the end of the file."""
    text = "# World\n" + "<!-- a\n" * 40_000
    assert seconds(lambda: parse_plot_markdown(text)) < 2
    long_paragraph = "# World\n" + "a farm\n" * 40_000
    assert seconds(lambda: parse_plot_markdown(long_paragraph)) < 2
    assert _strip_comments("a<!-- x\n-->b<!--->c<!-- d") == "a\nb<!--->c<!-- d"
    assert _comments("<!-- one --><!----><!-- two -->") == [" one ", "", " two "]


# --- a story backup of the wrong shapes -----------------------------------------------------


def story_backup(tmp_path: Path, change, files: dict[str, bytes] | None = None) -> Path:
    data = archive_data(StoryBundle(story=Story(title="Doomsville")), [], files or {})
    change(data)
    path = tmp_path / "shape.sealedlore-archive.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d.__setitem__("nodes", 5),
        lambda d: d.__setitem__("lore", {"a": 1}),
        lambda d: d.__setitem__("supporting", [1]),
        lambda d: d["files"].__setitem__("images.json", b64(b"not json")),
        lambda d: d["files"].__setitem__("images.json", b64(b'{"a": 1}')),
        lambda d: d["files"].__setitem__("videos.json", b64(b'[{"x": 1}]')),
        lambda d: d["files"].update({"images/a.png": b64(png(9)), "images/a.png/b.png": "eA=="}),
    ],
    ids=["nodes", "lore", "supporting", "images-text", "images-dict", "videos", "file-folder"],
)
def test_a_story_backup_of_the_wrong_shape_is_refused_before_anything_is_written(tmp_path, change):
    with pytest.raises(ArchiveError):
        read_archive(story_backup(tmp_path, change))
    assert not stories_dir(tmp_path).exists()


def test_a_name_no_file_system_takes_is_left_out(tmp_path):
    path = story_backup(tmp_path, lambda d: d["files"].__setitem__("images/a\x00b.png", "eA=="))
    bundle, log = read_archive(path)
    assert bundle.pending_files == {}
    restore_archive(bundle, log, root=tmp_path)


def test_a_story_backup_that_fails_part_way_leaves_nothing_behind(tmp_path, monkeypatch):
    from sealedlore.storage import repository

    path = story_backup(tmp_path, lambda d: None, {"images/refs/a.png": png(10)})
    bundle, log = read_archive(path)

    def full(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(repository, "write_story_file", full)
    with pytest.raises(ArchiveError, match="No space left"):
        restore_archive(bundle, log, root=tmp_path)
    assert list(stories_dir(tmp_path).iterdir()) == []


# --- smaller escapes ---------------------------------------------------------------------------


def mp4_box(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(payload), kind) + payload


MARK = b"MARKER-48.8566N"


def track(handler: bytes, entry: bytes, at: int = 0, size: int = 0) -> bytes:
    """A track of one sample, `size` bytes at `at` (none: nothing in it)."""
    hdlr = mp4_box(b"hdlr", bytes(8) + handler + bytes(12) + b"Handler " + MARK + b"\x00")
    tables = mp4_box(b"stsd", bytes(7) + b"\x01" + entry)
    if size:
        tables += mp4_box(b"stts", struct.pack(">4I", 0, 1, 1, 100))
        tables += mp4_box(b"stsc", struct.pack(">5I", 0, 1, 1, 1, 1))
        tables += mp4_box(b"stsz", struct.pack(">4I", 0, 0, 1, size))
        tables += mp4_box(b"stco", struct.pack(">3I", 0, 1, at))
    return mp4_box(b"trak", mp4_box(b"mdia", hdlr + mp4_box(b"minf", mp4_box(b"stbl", tables))))


def test_a_videos_padding_names_and_unknown_boxes_are_blanked_in_place():
    """The stripper blanked what it listed: a marker survived in top-level
    `free` and `skip` boxes, any box it hadn't listed, a handler's name and
    a video's compressor name (where ffmpeg writes its encoder's)."""
    avc1 = mp4_box(b"avc1", bytes(12) + b"FFMP" + bytes(26) + b"\x0f" + MARK + bytes(16) + bytes(4))
    sound = bytes(8) + bytes(20) + mp4_box(b"esds", b"\x03" * 40)  # its own layout: kept
    mp4a = mp4_box(b"mp4a", sound)
    sidx = mp4_box(b"sidx", bytes(4) + b"\x01" * 18 + b"\x00\x01" + b"\x01" * 12)
    before = (
        mp4_box(b"ftyp", b"isom\x00\x00\x02\x00isom")
        + mp4_box(b"free", MARK)
        + mp4_box(b"skip", MARK)
        + mp4_box(b"zzzz", MARK)
    )
    pictures = track(b"vide", avc1, len(before) + 8, 4)
    moov = mp4_box(b"moov", mp4_box(b"free", MARK) + pictures + track(b"soun", mp4a))
    video = before + mp4_box(b"mdat", b"\x00\x00\x00\x01") + moov + sidx
    stripped = strip_video_metadata(video)
    assert len(stripped) == len(video) and MARK not in stripped and b"FFMP" not in stripped
    assert sound in stripped and sidx in stripped, "what a player reads is kept"
    assert b"vide" in stripped and b"soun" in stripped, "a handler's type is kept"
    assert strip_video_metadata(stripped) == stripped


def test_ffmpegs_name_in_the_sound_is_blanked_and_nothing_round_it():
    """ffmpeg's own AAC encoder writes its name, "Lavc60.31.102", byte-aligned
    into a fill element of the first frame of sound, inside `mdat`, with no
    end mark (tests/data/tiny.mp4 has it there); it survived the stripper.
    Only the name with its whole version goes, as spaces: the frame's bytes
    round it, and anything that only begins like it, stay."""
    frame = b"\xde\x02\x00" + b"Lavc60.31.102" + b"\x00\x02\x34"
    near = b"Lavc\x9a" + b"Lavc60\x01" + b"Lavc60.31\x05" + b"Lavc.31.102\x00"
    ftyp = mp4_box(b"ftyp", b"isom\x00\x00\x02\x00isom")
    entry, size = mp4_box(b"mp4a", bytes(28)), len(frame + near)
    at = len(ftyp) + 8 + len(track(b"soun", entry, 1, size)) + 8
    moov = mp4_box(b"moov", track(b"soun", entry, at, size))
    video = ftyp + moov + mp4_box(b"mdat", frame + near)
    stripped = strip_video_metadata(video)
    assert len(stripped) == len(video) and b"Lavc60.31.102" not in stripped
    assert stripped.endswith(b"\xde\x02\x00" + b" " * 13 + b"\x00\x02\x34" + near)
    assert strip_video_metadata(stripped) == stripped


def test_ffmpegs_name_in_an_mpeg4_videos_setup_is_blanked_too():
    """ffmpeg's MPEG-4 Part 2 video encoder writes its name again as user data
    in the stream's setup, the `esds` inside the `mp4v` sample entry in
    `moov`; only the entry's compressor name was blanked. Spaces, as in the
    stream (a decoder skips user data; zeros could read as a start code)."""
    setup = b"\x00\x00\x01\xb0\x01\x00\x00\x01\xb2" + b"Lavc60.31.102" + b"\x00\x00\x01\xb5"
    esds = mp4_box(b"esds", bytes(4) + b"\x05" + bytes([len(setup)]) + setup)
    mp4v = mp4_box(b"mp4v", bytes(78) + esds)
    moov = mp4_box(b"moov", track(b"vide", mp4v))
    video = mp4_box(b"ftyp", b"isom\x00\x00\x02\x00isom") + moov + mp4_box(b"mdat", b"\x00")
    stripped = strip_video_metadata(video)
    assert len(stripped) == len(video) and b"Lavc" not in stripped
    assert setup.replace(b"Lavc60.31.102", b" " * 13) in stripped
    assert strip_video_metadata(stripped) == stripped


def test_a_video_of_boxes_nested_thousands_deep_is_stripped_without_recursing():
    inner = mp4_box(b"udta", b"made by someone")
    for _ in range(3000):
        inner = mp4_box(b"trak", inner)
    video = mp4_box(b"ftyp", b"isom\x00\x00\x02\x00isom") + mp4_box(b"moov", inner)
    stripped = stripped_or_same(video)
    assert len(stripped) == len(video) and b"made by someone" not in stripped


def test_a_cards_numbers_past_any_whole_number_are_read_as_none(tmp_path):
    """JSON's 1e999, Infinity and NaN in a card's dates or its lorebook's
    numbers raised OverflowError or ValueError from int()."""
    entry = '{"keys": ["barn"], "content": "The barn.", "insertion_order": 1e999, "id": NaN, '
    entry += '"extensions": {"probability": Infinity, "useProbability": true, "sticky": -Infinity}}'
    text = (
        '{"spec": "chara_card_v3", "spec_version": "3.0", "data": {"name": "Jane", '
        '"description": "A farmer.", "creation_date": 1e999, "modification_date": NaN, '
        f'"character_book": {{"entries": [{entry}]}}}}}}'
    )
    path = tmp_path / "jane.json"
    path.write_text(text, encoding="utf-8")
    card = tavern_cards.read_card(path)
    character, _notes = collection.kept_from_card(card, MemoryPictures(lambda kind, body: ""))
    assert character.tavern.creation_date is None and character.tavern.modification_date is None
    assert [e.content for e in tavern_lore.lore_from_book(character.tavern.character_book).entries]
    assert tavern_cards.scenario_from_card(card, player="Pat").scenario.cast
    # A book keyed by a number of thousands of digits: Python reads none.
    world = {"entries": {"9" * 5000: {"key": ["a"], "content": "c", "comment": "t"}}}
    assert tavern_lore.book_from_world(world)["entries"]


def flat_file(character_id: str) -> Character:
    """Someone whose card file is kept as 3.0.0b1 kept them, in one folder."""
    asset = CardAsset(type="other", name="a", ext="bin", file="images/assets/flat.bin")
    return Character(id=character_id, name="Mallory", tavern=TavernFields(assets=[asset]))


def test_a_backup_cant_bring_a_character_whose_id_isnt_a_plain_name(tmp_path):
    path = backup_zip(
        tmp_path / "evil.zip",
        [flat_file("../../x").model_dump(mode="json")],
        {"images/assets/flat.bin": b"hello"},
    )
    with pytest.raises(BackupError, match="damaged"):
        with open_backup(path):
            pass


def test_settling_card_files_passes_over_one_with_no_place_to_go(tmp_path):
    """Kept before this was refused, such a character made settle_files
    raise ValueError the first time Your characters opened, every run."""
    store = DiskPictures(COLLECTION_ID, tmp_path)
    store.write("images/assets/flat.bin", b"hello")
    mallory, jane = flat_file("../../x"), flat_file("jane")
    jane.tavern.assets[0].file = "images/assets/jane.bin"
    store.write("images/assets/jane.bin", b"hers")
    assert collection.settle_files([mallory, jane], store) == ["images/assets/jane.bin"]
    assert mallory.tavern.assets[0].file == "images/assets/flat.bin", "left where it is"
    assert store.read(jane.tavern.assets[0].file) == b"hers"
