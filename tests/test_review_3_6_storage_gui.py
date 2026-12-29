"""What the review of 3.6.0rc2 found in what is saved, read back, imported and
exported, the window's side (Dec 2026): each test fails on the code before
its fix, unless it says it holds what a fix must leave as it was. Every file
is made here."""

from __future__ import annotations

import json
import os
import zipfile
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from sealedlore.gui.main_window import MainWindow  # noqa: E402
from sealedlore.storage import collection  # noqa: E402
from sealedlore.storage.paths import COLLECTION_ID  # noqa: E402
from sealedlore.storage.repository import load_story_bundle, read_api_log  # noqa: E402


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, tmp_path: Path):
    window = MainWindow(root=tmp_path / "data", use_mock=True)
    yield window
    window.close()


@pytest.fixture
def said(monkeypatch) -> list[str]:
    """Every message box answered Ok, its words kept."""
    words: list[str] = []

    def exec_(box) -> int:
        words.append(f"{box.windowTitle()}: {box.text()} {box.informativeText()}")
        return QMessageBox.Ok

    monkeypatch.setattr(QMessageBox, "exec", exec_)
    return words


# --- S8: a characters backup whose log holds an id that isn't text ------------------


def test_characters_put_back_are_kept_whatever_their_log_holds(app, window, tmp_path, said):
    path = tmp_path / "theirs.sealedlore-characters.zip"
    log = [
        {"id": ["l1"], "kind": "image_response", "usage": {"cost": 0.25}},
        {"id": "l2", "kind": "image_response", "usage": {"cost": 0.5}},
    ]
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "manifest.json", json.dumps({"format": "sealedlore-characters", "version": 1})
        )
        marcus = collection.kept("Marcus").model_dump(mode="json")
        archive.writestr("characters.json", json.dumps([marcus]))
        archive.writestr("api_log.jsonl", "".join(json.dumps(entry) + "\n" for entry in log))
    window.restore_collection(path)
    app.processEvents()
    assert [c.name for c in load_story_bundle(COLLECTION_ID, window.root).cast] == ["Marcus"]
    assert [entry["id"] for entry in read_api_log(COLLECTION_ID, window.root)] == ["l2"]
    assert window.collection_shown()
    assert said == []
