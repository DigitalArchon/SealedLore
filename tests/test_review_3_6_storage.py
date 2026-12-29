"""What the review of 3.6.0rc2 found in what is saved, read back, imported and
exported (Dec 2026): each test fails on the code before its fix, unless it
says it holds what a fix must leave as it was. Names are invented or
Doomsville's."""

from __future__ import annotations

import errno
import json
import ntpath
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from sealedlore import tree
from sealedlore.engine.branches import branches
from sealedlore.engine.session import StorySession, TurnRequest
from sealedlore.engine.usage import usage_report
from sealedlore.models import node as node_model
from sealedlore.models.config import Config, ProviderConfig, SavedPrompt
from sealedlore.models.node import DIRECTOR_SPEAKER_ID, Node, Usage
from sealedlore.models.story import OpeningPicture, Story
from sealedlore.providers import base
from sealedlore.providers.mock import MockChatProvider
from sealedlore.storage import atomic, collection, disk, keychain, repository
from sealedlore.storage.archive import archive_data, read_archive
from sealedlore.storage.collection_backup import new_log_entries, open_backup, write_backup
from sealedlore.storage.paths import COLLECTION_ID, story_dir
from sealedlore.storage.picture_store import DiskPictures
from sealedlore.storage.repository import (
    StoryBundle,
    append_api_log,
    copy_story,
    iter_api_log,
    load_config,
    load_config_or_recover,
    load_story_bundle,
    read_api_log,
    save_config,
    save_new_story,
    save_story_bundle,
)
from tests.conftest import make_exchange

# --- S5: a log line cut short inside a character ------------------------------------


def _torn_log(root: Path, story_id: str) -> None:
    """A log whose second line a full disk cut in the middle of an "é"."""
    story_dir(story_id, root).mkdir(parents=True)
    append_api_log(
        story_id, {"id": "l1", "kind": "image_response", "usage": {"cost": 0.25}}, root=root
    )
    line = json.dumps({"id": "l2", "kind": "image_request", "prompt": "café"}, ensure_ascii=False)
    raw = line.encode()
    with (story_dir(story_id, root) / "api_log.jsonl").open("ab") as handle:
        handle.write(raw[: raw.index("é".encode()) + 1])
    append_api_log(
        story_id, {"id": "l3", "kind": "image_response", "usage": {"cost": 0.5}}, root=root
    )


def test_a_log_line_cut_inside_a_character_costs_that_line_alone(tmp_path):
    _torn_log(tmp_path, "farm")
    assert [entry["id"] for entry in read_api_log("farm", tmp_path)] == ["l1", "l3"]
    assert [entry["id"] for entry in iter_api_log("farm", tmp_path)] == ["l1", "l3"]
    assert usage_report(read_api_log("farm", tmp_path)).total.cost == 0.75


def test_a_log_reads_past_a_line_python_cant_and_one_that_is_no_entry(tmp_path):
    folder = story_dir("farm", tmp_path)
    folder.mkdir(parents=True)
    (folder / "api_log.jsonl").write_text(
        '{"id": "n", "count": 1' + "0" * 5000 + "}\n"
        "null\n5\n"
        '{"id": "l1", "kind": "image_response", "usage": {"cost": 0.25}}\n',
        encoding="utf-8",
    )
    assert usage_report(read_api_log("farm", tmp_path)).total.cost == 0.25


# --- S8: a characters backup whose log holds an id that isn't text ------------------


def test_a_backups_log_entries_with_odd_ids_are_left_out(tmp_path):
    store = DiskPictures(COLLECTION_ID, tmp_path)
    path = tmp_path / "theirs.sealedlore-characters.zip"
    log = [
        {"id": ["l1"], "kind": "image_response"},
        {"id": {"a": 1}, "kind": "image_response"},
        {"id": 7, "kind": "image_response"},
        {"kind": "image_response"},
        {"id": "l2", "kind": "image_response"},
        {"id": "l3", "kind": "image_response"},
    ]
    write_backup(path, [collection.kept("Marcus")], store, images=[], log=log)
    here = [{"id": "l2"}, {"id": ["l9"]}, {"id": None}]
    with open_backup(path) as backup:
        assert [entry["id"] for entry in new_log_entries(backup, here)] == ["l3"]


# --- S6: the app dying while it writes to a network share ---------------------------

# An app that ends without a word after the third piece it hands its share's
# Python: `how` is the way it was writing.
_DYING = """
import os, sys, threading
from sealedlore.storage import disk
target, how = sys.argv[1], sys.argv[2]
disk.remote = lambda *_a, **_k: True
started = disk.subprocess.Popen
class Dying:
    def __init__(self, pipe):
        self.pipe, self.left = pipe, 3
    def write(self, data):
        self.pipe.write(data)
        self.pipe.flush()
        self.left -= 1
        if not self.left:
            os._exit(9)
    def __getattr__(self, name):
        return getattr(self.pipe, name)
class Popen(started):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.stdin = Dying(self.stdin)
disk.subprocess.Popen = Popen
piece = b"x" * 65536
if how == "bytes":
    disk.write_bytes(target, piece * 8)
elif how == "source":
    with open(target + ".from", "wb") as handle:
        handle.write(piece * 8)
    disk.write_bytes(target, source=target + ".from")
else:
    with disk.writing(target) as handle:
        for _ in range(8):
            handle.write(piece)
"""


@pytest.mark.parametrize("how", ["bytes", "source", "stream"])
def test_an_export_the_app_dies_in_leaves_the_good_file_on_the_share(tmp_path, how):
    """The pipe a killed app leaves behind closes just as a finished one
    does: the share's Python took it for the end, and swapped the half that
    had come in over the good file."""
    target = tmp_path / "farm.sealedlore-story.json"
    target.write_bytes(b"GOOD")
    source = str(Path(disk.__file__).parents[2])
    died = subprocess.run(
        [sys.executable, "-c", f"import sys; sys.path.insert(0, {source!r})\n{_DYING}"]
        + [str(target), how],
        timeout=60,
    )
    assert died.returncode == 9
    # The share's Python goes on by itself: until its temp file has gone too.
    until = time.monotonic() + 20
    while time.monotonic() < until and [p for p in tmp_path.iterdir() if p.suffix == ".tmp"]:
        time.sleep(0.02)
    time.sleep(0.2)
    assert target.read_bytes() == b"GOOD"
    assert not [p for p in tmp_path.iterdir() if p.suffix == ".tmp"]


@pytest.mark.parametrize("size", [0, 1, 65535, 65536, 65537, 200_000])
def test_a_file_written_to_a_share_is_all_there(tmp_path, monkeypatch, size):
    """Held as it was: every way of writing one, whatever its length."""
    monkeypatch.setattr(disk, "remote", lambda *_a, **_k: True)
    data = bytes(range(256)) * (size // 256) + bytes(size % 256)
    disk.write_bytes(tmp_path / "whole", data)
    (tmp_path / "here").write_bytes(data)
    disk.write_bytes(tmp_path / "copied", source=tmp_path / "here")
    with disk.writing(tmp_path / "streamed") as handle:
        for start in range(0, size, 777):
            handle.write(data[start : start + 777])
            handle.write(b"")
    for name in ("whole", "copied", "streamed"):
        assert (tmp_path / name).read_bytes() == data, name


def test_a_file_that_cant_be_read_to_its_end_isnt_put_on_the_share_half(tmp_path, monkeypatch):
    """The end of what could be read of it was taken for its end as well."""
    monkeypatch.setattr(disk, "remote", lambda *_a, **_k: True)
    target = tmp_path / "video.mp4"
    target.write_bytes(b"GOOD")
    source = tmp_path / "here.mp4"
    source.write_bytes(b"x" * 300_000)

    class Failing:
        def __init__(self, handle):
            self.handle, self.reads = handle, 0

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            self.handle.close()

        def read(self, count):
            self.reads += 1
            if self.reads > 2:
                raise OSError(5, "Input/output error")
            return self.handle.read(count)

    monkeypatch.setattr(disk, "open", lambda *a: Failing(open(*a)), raising=False)
    with pytest.raises(OSError, match="Input/output error"):
        disk.write_bytes(target, source=source)
    assert target.read_bytes() == b"GOOD"


# --- S7: keys moved between the keychain and config.json ----------------------------

KEY = "sk-farm-0001"
WITH_PASSWORD = "https://farm:barn-door@models.example.org/v1"


def _full(monkeypatch) -> None:
    def no_room(*_args, **_kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(atomic.tempfile, "mkstemp", no_room)


def _started_again(root: Path) -> Config:
    keychain.forget()  # another process: it knows nothing of this one's
    return load_config(root)


def _with_keys(root: Path, address: str = WITH_PASSWORD) -> Config:
    config = Config(providers=[ProviderConfig(name="farm", base_url=address, api_key=KEY)])
    save_config(config, root)
    return config


def test_keys_moved_to_the_file_leave_the_keychain_only_once_the_file_has_them(
    tmp_path, monkeypatch, memory_keychain
):
    config = _with_keys(tmp_path)
    assert KEY in memory_keychain.store.values()
    config.key_storage = "file"
    with monkeypatch.context() as full:
        _full(full)
        with pytest.raises(OSError):
            save_config(config, tmp_path)
    after = _started_again(tmp_path)
    assert (after.providers[0].api_key, after.providers[0].base_url) == (KEY, WITH_PASSWORD)
    # Room again: the file has them now, and nothing is left behind.
    keychain.forget()
    config = load_config(tmp_path)
    config.key_storage = "file"
    save_config(config, tmp_path)
    assert memory_keychain.store == {}
    after = _started_again(tmp_path)
    assert (after.providers[0].api_key, after.providers[0].base_url) == (KEY, WITH_PASSWORD)


def test_the_save_after_a_failed_one_still_empties_the_keychain(
    tmp_path, monkeypatch, memory_keychain
):
    """Held as it was: what a failed save was to take out is taken out by the
    one that works."""
    config = _with_keys(tmp_path)
    config.key_storage = "file"
    with monkeypatch.context() as full:
        _full(full)
        with pytest.raises(OSError):
            save_config(config, tmp_path)
    save_config(config, tmp_path)
    assert memory_keychain.store == {}
    assert _started_again(tmp_path).providers[0].api_key == KEY


def test_a_key_changed_with_its_address_stays_with_it_when_the_save_fails(tmp_path, monkeypatch):
    """The file on disk still names the old address: the new key under its
    slot would have gone there with the next start."""
    config = _with_keys(tmp_path)
    config.providers[0].base_url = "https://farm:hayloft@other.example.net/v1"
    config.providers[0].api_key = "sk-other-0002"
    config.providers[0].key_saved_for = "https://other.example.net"
    with monkeypatch.context() as full:
        _full(full)
        with pytest.raises(OSError):
            save_config(config, tmp_path)
    after = _started_again(tmp_path)
    assert (after.providers[0].api_key, after.providers[0].base_url) == (KEY, WITH_PASSWORD)
    keychain.forget()
    save_config(config, tmp_path)
    after = _started_again(tmp_path)
    assert after.providers[0].api_key == "sk-other-0002"
    assert after.providers[0].base_url == "https://farm:hayloft@other.example.net/v1"


def test_a_key_is_in_the_file_or_the_keychain_at_every_step_of_a_save(tmp_path, monkeypatch):
    """Whichever step a crash stops at."""
    seen: list[bool] = []

    def look() -> None:
        in_keychain = KEY in keychain._keyring().store.values()
        in_file = KEY in (tmp_path / "config.json").read_text(encoding="utf-8")
        seen.append(in_keychain or in_file)

    config = _with_keys(tmp_path, "https://models.example.org/v1")
    for name in ("_set", "_delete"):
        real = getattr(keychain, name)
        monkeypatch.setattr(keychain, name, lambda *a, real=real: (look(), real(*a), look())[1])
    replaced = atomic.replace
    monkeypatch.setattr(atomic, "replace", lambda *a: (look(), replaced(*a), look())[1])
    for storage in ("file", "keychain", "file"):
        config.key_storage = storage
        save_config(config, tmp_path)
    assert len(seen) >= 10 and all(seen)


# --- S9: a link to a network share --------------------------------------------------

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="Linux's mount table")


def _mounted(*points: tuple[str, str]) -> str:
    return "".join(
        f"{number} 1 0:{number} / {point} rw - {kind} source rw\n"
        for number, (point, kind) in enumerate([("/", "ext4"), *points], start=20)
    )


@posix_only
def test_a_link_to_a_share_is_on_the_share(tmp_path, monkeypatch):
    """~/NAS, a link to where the share is mounted, was taken for a folder on
    this computer: read and written on the window's thread."""
    share, home = tmp_path / "mnt" / "nas", tmp_path / "home"
    (share / "stories").mkdir(parents=True)
    home.mkdir()
    (home / "NAS").symlink_to(share)
    (home / "Stories").symlink_to("NAS/stories")  # a link to one through a link
    (home / "own").mkdir()
    (home / "Mine").symlink_to("own")
    (home / "loop").symlink_to("loop")
    mounts = _mounted((str(share), "cifs"))
    asked: list[str] = []
    read = os.readlink
    looked = [os.stat, os.lstat, os.scandir, os.listdir, os.access]

    def refuse(*_args, **_kwargs):
        raise AssertionError("nothing is looked at but links")

    def follow(path):
        asked.append(str(path))
        return read(path)

    monkeypatch.setattr(disk._leads_away, "__defaults__", (follow, os.path))
    with monkeypatch.context() as only_links:
        for look in looked:
            only_links.setattr(os, look.__name__, refuse)
        for inside in (
            "NAS/farm.json",
            "Stories/farm.json",
            "NAS",
            "Mine/../NAS/x",
            "Stories/../x",
        ):
            assert disk.remote(home / inside, mounts), inside
        for outside in ("own/farm.json", "Mine/farm.json", "none/farm.json", "loop/x", ""):
            assert not disk.remote(home / outside, mounts), outside
    assert not [path for path in asked if path.startswith(str(share))], "the share is never asked"


def test_a_link_to_a_share_on_windows_is_on_the_share():
    links = {
        "C:\\Users\\ann\\NAS": "\\\\?\\UNC\\nas\\share",
        "C:\\Users\\ann\\Mapped": "\\\\?\\Z:\\stories",
        "C:\\Users\\ann\\Mine": "\\\\?\\C:\\Users\\ann\\own",
        "C:\\Users\\ann\\Near": "..\\ann\\Mapped",
    }

    def readlink(path: str) -> str:
        if path not in links:
            raise OSError(4390, "The file or directory is not a reparse point")
        return links[path]

    def away(path: str) -> bool:
        return disk._remote_on_windows(path) or path.upper().startswith(("Z:", "\\\\?\\Z:"))

    def leads_away(path: str) -> bool:
        return disk._leads_away(path, away, readlink, ntpath)

    for inside in ("NAS\\farm.json", "Mapped\\farm.json", "Near\\farm.json", "NAS"):
        assert leads_away("C:\\Users\\ann\\" + inside), inside
    for outside in ("own\\farm.json", "Mine\\farm.json", "farm.json"):
        assert not leads_away("C:\\Users\\ann\\" + outside), outside


@posix_only
def test_a_file_on_a_share_is_read_only_from_the_folder_it_is_said_to_be_in(tmp_path, monkeypatch):
    monkeypatch.setattr(disk, "remote", lambda *_a, **_k: True)
    plots = tmp_path / "plots"
    (plots / "pictures").mkdir(parents=True)
    (plots / "pictures" / "ann.png").write_bytes(b"ann")
    (tmp_path / "private.png").write_bytes(b"private")
    (plots / "pictures" / "out.png").symlink_to(tmp_path / "private.png")
    (plots / "pictures" / "same.png").symlink_to("ann.png")
    for name in ("ann.png", "same.png"):
        assert disk.read_bytes(plots / "pictures" / name, within=plots) == b"ann"
    with pytest.raises(disk.Outside):
        disk.read_bytes(plots / "pictures" / "out.png", within=plots)


# --- S11: a story file whose messages don't hold together ----------------------------


def _doomsville(count: int = 4) -> StoryBundle:
    nodes = make_exchange(count)
    story = Story(title="Doomsville", active_leaf_id=nodes[-1].id)
    return StoryBundle(story=story, nodes=nodes)


def _shown(bundle: StoryBundle) -> set[str]:
    """Every message some branch shows, whichever is read."""
    seen: set[str] = set()
    for node in bundle.nodes:
        seen.update(n.id for n in tree.path_to(bundle.nodes, node.id))
        tree.sibling_position(bundle.nodes, node.id)
    read = [node.id for node in tree.path_to(bundle.nodes, bundle.story.active_leaf_id)]
    for branch in branches(bundle.nodes, read):
        tree.path_to(bundle.nodes, branch.end_id)
    return seen


def _circle(nodes: list[dict]) -> None:
    nodes[0]["parent_id"] = nodes[3]["id"]


def _others_child(nodes: list[dict]) -> None:
    nodes[0]["children"] = [nodes[3]["id"], nodes[3]["id"]]


@pytest.mark.parametrize(
    ("change", "cut"),
    [
        (lambda nodes: nodes[2].__setitem__("parent_id", "nobody"), 1),
        (lambda nodes: nodes[2].__setitem__("parent_id", nodes[2]["id"]), 1),
        (_circle, 1),
        (_others_child, 0),
        (lambda nodes: nodes[4].__setitem__("children", []), 0),
    ],
    ids=["no parent", "its own parent", "a circle", "another's child", "a child not listed"],
)
def test_a_story_whose_messages_dont_hold_together_shows_them_all(tmp_path, change, cut):
    """Read as they stood, not one message of the story could be shown."""
    bundle = _doomsville()
    data = archive_data(bundle, [], {})
    change(data["nodes"])
    backup = tmp_path / "doomsville.sealedlore-archive.json"
    backup.write_text(json.dumps(data), encoding="utf-8")
    read, _log = read_archive(backup)
    assert _shown(read) == {node.id for node in bundle.nodes}
    assert len(read.notices) == cut
    # And one already in the data folder.
    save_story_bundle(bundle, root=tmp_path / "data")
    path = story_dir(bundle.story.id, tmp_path / "data") / "nodes.json"
    path.write_text(json.dumps(data["nodes"]), encoding="utf-8")
    loaded = load_story_bundle(bundle.story.id, tmp_path / "data")
    assert _shown(loaded) == {node.id for node in bundle.nodes}
    assert loaded.story.active_leaf_id == bundle.nodes[-1].id
    assert len(loaded.notices) == cut
    assert not cut or "isn't in its file" in loaded.notices[0]


def test_a_whole_story_is_read_as_it_was_written(tmp_path):
    """Holds what must not change: nothing to mend, nothing said."""
    bundle = _doomsville()
    fork = Node(
        kind="assistant",
        speaker_id="__narrator__",
        content="Another take.",
        parent_id=bundle.nodes[2].id,
    )
    bundle.nodes[2].children.append(fork.id)
    bundle.nodes[2].children.append("a message of a scene kept in memory")
    bundle.nodes.append(fork)
    before = [node.model_dump() for node in bundle.nodes]
    assert tree.mend(bundle.nodes) == 0
    assert [node.model_dump() for node in bundle.nodes] == before


def test_mending_a_very_long_file_takes_no_time():
    nodes = [
        Node(kind="user", speaker_id="john", content="", parent_id="nobody") for _ in range(20_000)
    ]
    for before, node in zip(nodes[10_000:], nodes[10_001:], strict=False):
        node.parent_id = before.id
    nodes[10_000].parent_id = nodes[-1].id
    started = time.monotonic()
    assert tree.mend(nodes) == 10_001
    assert time.monotonic() - started < 2


def test_a_saved_number_no_call_can_have_is_read_as_none(tmp_path):
    bundle = _doomsville()
    data = archive_data(bundle, [], {})
    usage = data["nodes"][1]["meta"]["usage"]
    usage |= {"prompt_tokens": 10, "cache_read_tokens": 10**400, "cost": float("inf")}
    data["nodes"][3]["meta"]["usage"] |= {"prompt_tokens": -5, "completion_tokens": 7, "cost": 0.5}
    backup = tmp_path / "doomsville.sealedlore-archive.json"
    backup.write_text(json.dumps(data), encoding="utf-8")
    nodes = read_archive(backup)[0].nodes
    assert nodes[1].meta.usage == Usage(prompt_tokens=10)
    assert nodes[3].meta.usage == Usage(completion_tokens=7, cost=0.5)
    assert (node_model.TOKENS_MOST, node_model.COST_MOST) == (base.TOKENS_MOST, base.COST_MOST)


# --- S10: a copy of a story that a full disk stops ------------------------------------


@pytest.mark.parametrize("stopped_at", ["a picture", "the log", "the story"])
def test_a_copy_that_cant_be_finished_leaves_nothing_behind(tmp_path, monkeypatch, stopped_at):
    from sealedlore.storage import repository

    bundle = _doomsville()
    save_story_bundle(bundle, root=tmp_path)
    folder = story_dir(bundle.story.id, tmp_path)
    (folder / "images" / "refs").mkdir(parents=True)
    for name in "abc":
        (folder / "images" / "refs" / f"{name}.png").write_bytes(name.encode() * 100)
    append_api_log(bundle.story.id, {"id": "l1", "kind": "response"}, root=tmp_path)
    tried: list[str] = []

    def full(*args, **_kwargs):
        tried.append(str(args[0]))
        raise OSError(errno.ENOSPC, "No space left on device")

    if stopped_at == "a picture":
        real = shutil.copy2

        def copy2(source, target, **kwargs):
            return real(source, target) if str(source).endswith("a.png") else full(source)

        monkeypatch.setattr(shutil, "copy2", copy2)
    elif stopped_at == "the log":
        monkeypatch.setattr(repository, "append_jsonl_file", full)
    else:
        monkeypatch.setattr(repository, "write_record", full)
    with pytest.raises(OSError, match="No space left") as raised:
        copy_story(bundle.story.id, title="Doomsville (copy)", root=tmp_path)
    assert raised.value.errno == errno.ENOSPC
    assert len(tried) == 1, "stopped at the first, not tried for every picture"
    assert [entry.name for entry in folder.parent.iterdir()] == [bundle.story.id]
    monkeypatch.undo()
    copied = copy_story(bundle.story.id, title="Doomsville (copy)", root=tmp_path)
    copies = story_dir(copied.story.id, tmp_path) / "images" / "refs"
    assert sorted(path.name for path in copies.iterdir()) == ["a.png", "b.png", "c.png"]


def test_a_new_story_is_saved_whole_or_not_at_all(tmp_path, monkeypatch):
    bundle = _doomsville()
    folder = story_dir(bundle.story.id, tmp_path)
    with monkeypatch.context() as patched:
        patched.setattr(repository, "write_record", lambda *_a: _full_disk())
        with pytest.raises(OSError):
            repository.save_new_story(bundle, root=tmp_path)
    assert not folder.exists()
    repository.save_new_story(bundle, root=tmp_path)
    with monkeypatch.context() as patched:
        patched.setattr(repository, "write_record", lambda *_a: _full_disk())
        with pytest.raises(OSError):
            repository.save_new_story(bundle, root=tmp_path)
    assert load_story_bundle(bundle.story.id, tmp_path).nodes, "one there before is never removed"


def _full_disk() -> None:
    raise OSError(errno.ENOSPC, "No space left on device")


def test_why_something_wasnt_saved_is_said_in_words(tmp_path):
    say = atomic.save_problem
    assert say(OSError(errno.ENOSPC, "No space left on device")) == "the disk is full"
    assert "only be read" in say(OSError(errno.EROFS, "Read-only file system"))
    assert "isn't allowed" in say(PermissionError(errno.EACCES, "Permission denied"))
    assert say(shutil.Error([("a.png", "b.png", "No space left on device")])) == (
        "No space left on device"
    )
    assert say(OSError("odd")) == "odd"


# --- S2: a config.json that is there and can't be opened --------------------------------


def _out_of_reach(monkeypatch, path: Path) -> None:
    """The file is there, and opening it is refused (another account's, held
    by another program), whichever way it is read."""
    read, opened = Path.read_bytes, atomic.__dict__.get("open", open)

    def read_bytes(self):
        if self == path:
            raise PermissionError(errno.EACCES, "Permission denied", str(self))
        return read(self)

    def open_(file, *args, **kwargs):
        if Path(file) == path:
            raise PermissionError(errno.EACCES, "Permission denied", str(file))
        return opened(file, *args, **kwargs)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    monkeypatch.setattr(atomic, "open", open_, raising=False)


ADDRESS = "https://models.example.org/v1"


def _with_settings(root: Path) -> bytes:
    """Settings of the author's, their key in the keychain; the file's bytes."""
    config = Config(providers=[ProviderConfig(name="farm", base_url=ADDRESS, api_key=KEY)])
    config.chat_prompts = [SavedPrompt(name="Plain", text="Be brief.")]
    config.phone.shared_stories = ["story-1"]
    save_config(config, root)
    return (root / "config.json").read_bytes()


def test_settings_that_cant_be_opened_are_never_saved_over(tmp_path, monkeypatch, memory_keychain):
    theirs = _with_settings(tmp_path)
    keys = dict(memory_keychain.store)
    keychain.forget()
    with monkeypatch.context() as patched:
        _out_of_reach(patched, tmp_path / "config.json")
        config, notice = load_config_or_recover(tmp_path)
    assert config.providers == []
    assert notice and "couldn't be opened" in notice and "isn't allowed to open it" in notice
    # What the window does after nearly everything, and as it closes.
    config.text_scale = 1.5
    assert save_config(config, tmp_path)
    assert (tmp_path / "config.json").read_bytes() == theirs
    assert memory_keychain.store == keys
    # Opened at the next start, everything is as it was.
    keychain.forget()
    config, notice = load_config_or_recover(tmp_path)
    assert notice is None and config.providers[0].api_key == KEY
    assert config.chat_prompts[0].name == "Plain" and config.phone.shared_stories == ["story-1"]
    config.text_scale = 1.25
    save_config(config, tmp_path)
    assert load_config(tmp_path).text_scale == 1.25


def test_settings_that_couldnt_be_opened_are_kept_when_the_author_replaces_them(
    tmp_path, monkeypatch, memory_keychain
):
    theirs = _with_settings(tmp_path)
    keys = dict(memory_keychain.store)
    (tmp_path / "config.json.broken").write_text("an earlier copy", encoding="utf-8")
    with monkeypatch.context() as patched:
        _out_of_reach(patched, tmp_path / "config.json")
        config, _notice = load_config_or_recover(tmp_path)
        aside = repository.save_over_unread(tmp_path)
    assert aside == tmp_path / "config.json.broken-2" and aside.read_bytes() == theirs
    assert repository.config_unread(tmp_path) is None
    config.text_scale = 1.5
    save_config(config, tmp_path)
    assert load_config(tmp_path).text_scale == 1.5
    assert memory_keychain.store == keys, "the old settings still name them"
    assert (tmp_path / "config.json.broken").read_text(encoding="utf-8") == "an earlier copy"


@pytest.mark.parametrize("what", ["not JSON", "a value it can't use"])
def test_a_damaged_config_is_copied_before_it_is_saved_over(tmp_path, monkeypatch, what):
    """The disk full at the start: the copy that couldn't be written then is
    written before the first save, or nothing is saved."""
    _with_settings(tmp_path)
    path = tmp_path / "config.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["recall_k"] = 9_999
    path.write_text("{torn" if what == "not JSON" else json.dumps(data), encoding="utf-8")
    theirs = path.read_bytes()
    with monkeypatch.context() as full:
        full.setattr(repository, "open_private", lambda *_a: _full_disk())
        config, notice = load_config_or_recover(tmp_path)
        assert notice and "is kept as" not in notice
        with pytest.raises(OSError):
            save_config(config, tmp_path)
        assert path.read_bytes() == theirs
    save_config(config, tmp_path)
    assert (tmp_path / "config.json.broken").read_bytes() == theirs
    assert json.loads(path.read_text(encoding="utf-8"))["recall_k"] == Config().recall_k
    save_config(config, tmp_path)
    assert not (tmp_path / "config.json.broken-2").exists()


def test_half_a_copy_of_a_damaged_config_isnt_left_as_one(tmp_path, monkeypatch):
    """The disk fills as the copy is written: the start goes on, and no part
    of a copy is there to be taken for the file."""
    path = tmp_path / "config.json"
    path.write_text("{torn", encoding="utf-8")
    with monkeypatch.context() as full:
        full.setattr(
            repository.os,
            "fdopen",
            lambda fd, *a, real=os.fdopen: _FullAfter(real(fd, *a)),
        )
        _config, notice = load_config_or_recover(tmp_path)
    assert notice and path.read_text(encoding="utf-8") == "{torn"
    assert not list(tmp_path.glob("config.json.broken*"))


class _FullAfter:
    """A file the disk has room for one byte of."""

    def __init__(self, handle) -> None:
        self.handle = handle

    def __enter__(self):
        return self

    def __exit__(self, *_exc) -> None:
        self.handle.close()

    def write(self, data: bytes) -> int:
        self.handle.write(data[:1])
        self.handle.flush()
        raise OSError(errno.ENOSPC, "No space left on device")


def test_settings_are_saved_though_a_models_listing_cant_be(tmp_path, monkeypatch):
    """The listing is a day's cache in a file of its own."""
    config = Config(image_models=[{"id": "hidream"}], text_scale=1.5)
    write = repository.atomic_write_json

    def full(path, *args, **kwargs):
        if path.name == "image_models.json":
            _full_disk()
        return write(path, *args, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr(repository, "atomic_write_json", full)
        assert save_config(config, tmp_path)
    assert load_config(tmp_path).text_scale == 1.5
    save_config(config, tmp_path)
    assert load_config(tmp_path).image_models == [{"id": "hidream"}]


@pytest.mark.parametrize("what", ["out of reach", "damaged"])
def test_configure_leaves_settings_it_cant_read_and_says_so(tmp_path, monkeypatch, what):
    from sealedlore import cli

    monkeypatch.setattr(cli, "no_core_dumps", lambda: None)
    theirs = _with_settings(tmp_path)
    path = tmp_path / "config.json"
    if what == "damaged":
        theirs = theirs[:-20]
        path.write_bytes(theirs)
    command = ["--data-dir", str(tmp_path), "configure", "--api-key", "sk-new-0003"]
    with monkeypatch.context() as patched:
        if what == "out of reach":
            _out_of_reach(patched, path)
        with pytest.raises(SystemExit) as stopped:
            cli.main(command)
    assert "can't be read" in str(stopped.value) and "Nothing was changed" in str(stopped.value)
    assert path.read_bytes() == theirs


# --- S1, S3: a story on a disk with no room ------------------------------------------------


@pytest.fixture
def full(monkeypatch):
    """Turns the disk full, and back: no file can be written, nor the log
    added to."""

    class Full:
        now = False

    made, appended = atomic.tempfile.mkstemp, atomic.append_jsonl

    def refuse() -> None:
        if Full.now:
            _no_room()

    monkeypatch.setattr(atomic.tempfile, "mkstemp", lambda *a, **k: (refuse(), made(*a, **k))[1])
    monkeypatch.setattr(repository, "append_jsonl", lambda *a, **k: (refuse(), appended(*a, **k)))
    return Full


def _no_room() -> None:
    raise OSError(errno.ENOSPC, "No space left on device")


def _farm_session(root: Path, told: list | None = None, *replies: str) -> StorySession:
    bundle = StoryBundle(story=Story(title="Doomsville"), nodes=make_exchange(2))
    bundle.story.active_leaf_id = "a1"
    save_story_bundle(bundle, root=root)
    return StorySession.load(
        bundle.story.id,
        config=Config(),
        provider=MockChatProvider(list(replies) or ["Snow falls."]),
        root=root,
        learn_corrections=False,
        on_saving=None if told is None else lambda _s, what, exc: told.append((what, exc)),
    )


def test_a_save_that_fails_is_told_to_the_window_and_raised_to_the_command_line(tmp_path, full):
    told: list = []
    watched, alone = _farm_session(tmp_path, told), _farm_session(tmp_path)
    full.now = True
    watched.story.title = "Doomsville in winter"
    assert watched.save() is False
    assert isinstance(watched.unsaved, OSError)
    assert [what for what, _exc in told] == ["story"] and told[0][1] is watched.unsaved
    alone.story.title = "Hellsville"
    with pytest.raises(OSError):
        alone.save()
    full.now = False
    assert watched.save() is True and watched.unsaved is None
    assert told[1:] == [("story", None)]
    assert load_story_bundle(watched.story.id, tmp_path).story.title == "Doomsville in winter"
    assert watched.save() and len(told) == 2, "said once, not with every save"


def test_a_turn_played_on_a_full_disk_is_whole_and_so_is_its_log(tmp_path, full):
    """The author's turn is saved before it is sent, the request logged as it
    goes and the reply as it comes: any one of them failing ended the turn."""
    told: list = []
    session = _farm_session(tmp_path, told, "She opens the door.")
    full.now = True
    list(session.send(TurnRequest(speaker_id=DIRECTOR_SPEAKER_ID, user_text="I knock.")))
    assert session.nodes[-1].content == "She opens the door."
    assert len(load_story_bundle(session.story.id, tmp_path).nodes) == 4
    assert read_api_log(session.story.id, tmp_path) == []
    full.now = False
    # A call logged once there is room comes after those that waited.
    session._log("aside_request", {"payload": {"model": "m"}})
    kinds = [entry["kind"] for entry in read_api_log(session.story.id, tmp_path)]
    assert kinds[:2] == ["request", "response"] and kinds[-1] == "aside_request"
    assert session.save()
    saved = load_story_bundle(session.story.id, tmp_path)
    assert [node.content for node in saved.nodes[-2:]] == ["I knock.", "She opens the door."]
    assert len(read_api_log(session.story.id, tmp_path)) == len(kinds)


def test_a_new_story_that_couldnt_be_written_can_be_written_again(tmp_path, full):
    """Whole: its pictures too, which had been let go of, and what else its
    folder is to hold or none of it."""
    bundle = StoryBundle(story=Story(title="Doomsville"))
    bundle.pending_files = {"images/refs/john.png": b"\x89PNG"}
    with pytest.raises(OSError):
        save_new_story(bundle, tmp_path, also=_no_room)
    assert not story_dir(bundle.story.id, tmp_path).exists()
    save_new_story(bundle, tmp_path)
    kept = story_dir(bundle.story.id, tmp_path) / "images" / "refs" / "john.png"
    assert kept.read_bytes() == b"\x89PNG" and bundle.pending_files == {}


def test_opening_pictures_a_full_disk_refuses_are_put_there_later_and_once(tmp_path, monkeypatch):
    session = _farm_session(tmp_path, [])
    for name in ("one", "two"):
        session.pictures.write(f"images/refs/{name}.png", b"\x89PNG\r\n\x1a\n" + bytes(16))
        session.story.setup.opening_pictures.append(OpeningPicture(file=f"images/refs/{name}.png"))
    session.nodes[:] = [session.nodes[1].model_copy(update={"id": "o", "parent_id": None})]
    session.story.active_leaf_id = "o"
    folder = story_dir(session.story.id, tmp_path) / "images"
    was = {path.name for path in folder.iterdir()}
    with monkeypatch.context() as patched:
        patched.setattr(DiskPictures, "add_images", lambda *_a: _no_room())
        with pytest.raises(OSError):
            session.show_opening_pictures()
    assert {path.name for path in folder.iterdir()} == was, "no copies left behind"
    assert session.show_opening_pictures()
    assert len(session.pictures.images()) == 2
    assert not session.show_opening_pictures()


def test_a_command_the_disk_refuses_says_so(tmp_path, monkeypatch, full, capsys):
    from sealedlore import cli

    monkeypatch.setattr(cli, "no_core_dumps", lambda: None)
    full.now = True
    command = ["--data-dir", str(tmp_path), "configure", "--api-key", "sk-new-0004"]
    assert cli.main(command) == 1
    assert "couldn't be saved (the disk is full)" in capsys.readouterr().err
