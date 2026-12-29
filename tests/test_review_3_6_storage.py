"""What the review of 3.6.0rc2 found in what is saved, read back, imported and
exported (Dec 2026): each test fails on the code before its fix, unless it
says it holds what a fix must leave as it was. Names are invented or
Doomsville's."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from sealedlore.engine.usage import usage_report
from sealedlore.storage import collection, disk
from sealedlore.storage.collection_backup import new_log_entries, open_backup, write_backup
from sealedlore.storage.paths import COLLECTION_ID, story_dir
from sealedlore.storage.picture_store import DiskPictures
from sealedlore.storage.repository import append_api_log, iter_api_log, read_api_log

# --- S5: a log line cut short inside a character ------------------------------------


def _torn_log(root: Path, story_id: str) -> None:
    """A log whose second line a full disk cut in the middle of an "é"."""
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
