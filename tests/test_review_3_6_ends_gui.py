"""What the window does as things end (the lab round of Dec 29 2026): a job that
ends behind the closing question, the app itself, a search, a download."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from sealedlore.gui import builtin_embeddings, main_window, window_phone  # noqa: E402
from sealedlore.gui.main_window import MainWindow  # noqa: E402
from sealedlore.providers import local_embeddings  # noqa: E402
from sealedlore.storage.paths import stories_dir  # noqa: E402
from sealedlore.storage.repository import (  # noqa: E402
    StoryBundle,
    load_story_bundle,
    save_story_bundle,
)
from tests.conftest import hold_replies  # noqa: E402
from tests.test_background_queue import (  # noqa: E402
    _end_unheard,
    _send,
    _window,
    wait_for,
)

QUEUED = "The turn that waits."


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _asked(app, window, monkeypatch, answer: str) -> list[str]:
    """The closing question answered once the reads have ended behind it, as
    its own event loop lets them."""
    asked: list[str] = []

    def exec_(box) -> int:
        asked.append(box.text())
        wait_for(app, lambda: not window._busy)
        for _ in range(20):  # a turn waiting goes a moment after the job is done with
            app.processEvents()
        next(b for b in box.buttons() if answer in b.text()).click()
        return 0

    monkeypatch.setattr(QMessageBox, "exec", exec_)
    return asked


def _with_a_turn_waiting(app, tmp_path, story, cast, *, unheard: bool):
    window = _window(tmp_path, story, cast, ["The yard is quiet.", "{}", "Up.", "{}"])
    window.show()
    reads = hold_replies(window._provider)
    _send(window, "I go up.")
    wait_for(app, lambda: window._background)
    _send(window, QUEUED)
    reads.set()
    if unheard:
        _end_unheard(window)
    return window, window._provider


@pytest.mark.parametrize("unheard", [False, True], ids=["running", "just ended"])
def test_a_turn_isnt_sent_behind_the_question_whether_to_lose_it(
    app,
    tmp_path,
    story,
    cast,
    monkeypatch,
    unheard,
):
    """The reads ended while the box was up, and the turn went: "Close and
    lose it" lost nothing, and it was paid for and saved."""
    window, provider = _with_a_turn_waiting(app, tmp_path, story, cast, unheard=unheard)
    asked = _asked(app, window, monkeypatch, "lose it")
    window.close()
    wait_for(app, lambda: not window.isVisible())
    for _ in range(20):
        app.processEvents()
    assert len(asked) == 1 and len(provider.requests) == 2
    saved = load_story_bundle(story.id, root=tmp_path)
    assert [node.content for node in saved.nodes] == ["I go up.", "The yard is quiet."]


@pytest.mark.parametrize("unheard", [False, True], ids=["running", "just ended"])
def test_a_turn_kept_at_the_question_goes_once_it_is_answered(
    app,
    tmp_path,
    story,
    cast,
    monkeypatch,
    unheard,
):
    window, provider = _with_a_turn_waiting(app, tmp_path, story, cast, unheard=unheard)
    asked = _asked(app, window, monkeypatch, "Keep playing")
    window.close()
    assert window.isVisible() and len(asked) == 1
    wait_for(app, lambda: not window._busy and len(window.session.path()) == 4)
    assert window.session.path()[2].content == QUEUED
    monkeypatch.undo()
    window.close()
    assert not window.isVisible()


def test_a_job_that_failed_as_the_window_closed_says_nothing_over_no_window(
    app,
    tmp_path,
    story,
    cast,
    monkeypatch,
):
    """Closed between its thread's end and the window hearing of it: the box
    stood over the closed window, and the app never ended."""
    window = _window(tmp_path, story, cast, ["The yard is quiet.", "{}"])
    window.show()
    reads = hold_replies(window._provider)
    _send(window, "I go up.")
    wait_for(app, lambda: window._background)
    window._failed = "the endpoint is down"
    said: list[tuple] = []
    monkeypatch.setattr(window, "_warn_plain", lambda *words: said.append(words))
    reads.set()
    _end_unheard(window)
    window.close()
    wait_for(app, lambda: not window.isVisible())
    for _ in range(20):
        app.processEvents()
    assert said == []


ENDS = """
import sys
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMessageBox
from sealedlore.gui import app, main_window, workers

closing, shown = main_window.MainWindow.closeEvent, main_window.MainWindow.show

def close_event(self, event):
    def late():  # what comes back as it closes: an attestation refused, say
        box = QMessageBox(QMessageBox.Warning, "Late", "Over no window", QMessageBox.Ok, self)
        QTimer.singleShot(200, box, box.accept)
        box.exec()
    QTimer.singleShot(0, self, late)
    # And what a thread hands on meanwhile: a video accepted, its record to keep.
    workers.post(self, print, "kept")
    closing(self, event)

def show(self):
    shown(self)
    QTimer.singleShot(100, self, self.close)

main_window.MainWindow.closeEvent, main_window.MainWindow.show = close_event, show
raise SystemExit(app.main(["sealedlore-gui", "--mock", "--data-dir", sys.argv[1]]))
"""


def test_the_app_ends_with_its_window_whatever_comes_after(tmp_path):
    """Qt takes back its last window's quit when another is shown: a box over
    the closed window, dismissed, left the process running with none and the
    data folder held, "SealedLore is already running" at the next start. What
    had come back by then is still taken in."""
    done = subprocess.run(
        [sys.executable, "-c", ENDS, str(tmp_path)],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
        capture_output=True,
        timeout=60,
        check=False,
    )
    # (By itself, or by `app._leave` where a thread was still at work.)
    assert done.returncode == 0, done.stderr.decode(errors="replace")[-2000:]
    assert b"kept" in done.stdout


def test_a_window_whose_job_never_got_a_thread_can_be_closed(
    app, tmp_path, story, cast, monkeypatch
):
    """No thread to be had: nothing of it ends, so nothing was heard, and the
    window said "Stopping…" for good."""
    monkeypatch.setattr(main_window, "LET_GO_MS", 100)
    monkeypatch.setattr(main_window.WorkerThread, "start", lambda _self: None)
    window = _window(tmp_path, story, cast, ["The yard is quiet.", "{}"])
    window.show()
    _send(window, "I go up.")
    window.close()
    assert window.isVisible() and window._close_when_idle
    wait_for(app, lambda: not window.isVisible())


def test_a_stories_folder_that_cant_be_read_ends_the_search(
    app, tmp_path, story, cast, monkeypatch
):
    """ "Searching…" stood for good: whatever ended the search, but finding
    nothing more, was never told."""
    from sealedlore.gui import stories

    save_story_bundle(StoryBundle(story=story, cast=cast), root=tmp_path)
    window = MainWindow(root=tmp_path, use_mock=True)
    window.show()

    def unreadable(*_args, **_how):
        yield from ()
        raise PermissionError(13, "Permission denied", str(stories_dir(tmp_path)))

    monkeypatch.setattr(stories, "search_stories", unreadable)
    window.stories.search.setText("harbour")
    wait_for(app, lambda: window.stories.search_note.text().startswith("No story"))
    window.close()


def test_the_embeddings_row_hears_a_download_begun_elsewhere_end(app, tmp_path, monkeypatch):
    monkeypatch.setattr(builtin_embeddings, "ELSEWHERE_MS", 20)
    key = str(local_embeddings.model_dir(tmp_path))
    local_embeddings._DOWNLOADING.add(key)
    try:
        row = builtin_embeddings.BuiltinModelRow(tmp_path)
        assert row.state.text().startswith("Downloading (begun")
        assert row.download_button.isHidden()
    finally:
        local_embeddings._DOWNLOADING.discard(key)
    wait_for(app, lambda: not row.download_button.isHidden())
    assert row.state.text().startswith("Not on this computer yet")
    assert not row._elsewhere.isActive()
    row.deleteLater()


def test_phone_access_with_no_room_for_its_files_says_so(app, tmp_path, monkeypatch):
    """The error left the click, with no sign in the status bar."""
    window = MainWindow(root=tmp_path, use_mock=True)
    monkeypatch.setattr(window_phone, "find_tor", lambda *_env: tmp_path / "tor")
    told: list[str] = []
    monkeypatch.setattr(QMessageBox, "information", lambda _p, _t, text: told.append(text))

    def full(_paths) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(window_phone, "make_folders", full)
    window.set_phone_access(True)
    assert told == ["What phone access needs couldn't be written (No space left on device)."]
    assert window.phone_step == "off" and not window.phone_action.isChecked()
    window.close()
