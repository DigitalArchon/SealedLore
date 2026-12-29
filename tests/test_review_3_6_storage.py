"""What the review of 3.6.0rc2 found in what is saved, read back, imported and
exported (Dec 2026): each test fails on the code before its fix, unless it
says it holds what a fix must leave as it was. Names are invented or
Doomsville's."""

from __future__ import annotations

import json
from pathlib import Path

from sealedlore.engine.usage import usage_report
from sealedlore.storage import collection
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
