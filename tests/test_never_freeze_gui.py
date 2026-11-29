"""Nothing waits without a limit, and quitting always ends the app: the
window's part (tests/test_never_freeze.py has the engine's and storage's)."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from tests.test_never_freeze import _run_python  # noqa: E402

# --- quitting ends the process ----------------------------------------------------------


def test_the_app_ends_with_a_thread_python_would_join_still_at_work(tmp_path):
    """Python joins every thread that isn't a daemon as it ends (a library's
    pool, say): the window had closed and the process stayed, holding the
    data folder's lock. `_leave` ends it once the exit handlers have run."""
    printed = _run_python(
        """
        import atexit, threading
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication
        from sealedlore.gui import app as gui_app

        forever = threading.Event()
        threading.Thread(target=forever.wait, daemon=False).start()
        atexit.register(lambda: print("exit handlers ran", flush=True))
        qt = QApplication([])
        QTimer.singleShot(0, qt.quit)
        raise SystemExit(gui_app._leave(qt.exec()))
        """,
        env={"HOME": str(tmp_path)},
    )
    assert "exit handlers ran" in printed


def test_the_app_ends_with_a_jobs_thread_still_running(tmp_path):
    """A job's QThread let go of (a Close it couldn't take in time) is
    destroyed running as Python ends, which Qt treats as fatal: the process
    ends before that."""
    printed = _run_python(
        """
        import atexit, threading
        from PySide6.QtCore import QObject, QTimer, Signal, Slot
        from PySide6.QtWidgets import QApplication
        from sealedlore.gui import app as gui_app
        from sealedlore.gui.workers import WorkerThread

        forever = threading.Event()

        class Job(QObject):
            @Slot()
            def run(self):
                forever.wait()

        atexit.register(lambda: print("exit handlers ran", flush=True))
        qt = QApplication([])
        thread = WorkerThread()
        job = Job()
        job.moveToThread(thread)
        thread.started.connect(job.run)
        thread.start()
        QTimer.singleShot(200, qt.quit)
        raise SystemExit(gui_app._leave(qt.exec()))
        """,
        env={"HOME": str(tmp_path)},
    )
    assert "exit handlers ran" in printed


def test_with_nothing_left_behind_the_app_ends_as_it_always_has():
    from sealedlore.gui import app as gui_app

    assert gui_app._leave(3) == 3


# --- a Stop or a Close gives the window back in seconds -----------------------------------

import threading  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QProgressDialog, QPushButton  # noqa: E402


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


@pytest.fixture
def quick_let_go(monkeypatch):
    from sealedlore.gui import main_window, modal_job, workers

    monkeypatch.setattr(workers, "LET_GO_MS", 300)
    monkeypatch.setattr(modal_job, "LET_GO_MS", 300)
    monkeypatch.setattr(main_window, "LET_GO_MS", 300)


def _window(tmp_path: Path):
    from sealedlore.gui.main_window import MainWindow
    from sealedlore.models.story import Story
    from sealedlore.storage.repository import StoryBundle, save_story_bundle

    story = Story(title="Hellsville")
    save_story_bundle(StoryBundle(story=story), root=tmp_path / "data")
    window = MainWindow(root=tmp_path / "data", use_mock=True)
    window.open_story(story.id)
    return window


def _press_stop(app) -> None:
    progress = next(w for w in app.topLevelWidgets() if isinstance(w, QProgressDialog))
    button = next(b for b in progress.findChildren(QPushButton) if b.text() == "Stop")
    button.click()


def _settle(app, condition, seconds: float = 10.0) -> None:
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)


def test_a_job_that_cant_take_its_stop_is_let_go_of_and_saves_nothing(
    app, tmp_path: Path, quick_let_go
):
    """The dialog said "Stopping…" with no button for as long as the job
    took: for good, if it waited on something no Stop reaches."""
    from sealedlore.gui import workers
    from sealedlore.gui.modal_job import run_with_progress
    from sealedlore.gui.worker import as_job
    from sealedlore.storage.atomic import atomic_write_json

    window = _window(tmp_path)
    stuck = threading.Event()
    late = tmp_path / "late.json"

    @as_job
    def job():
        stuck.wait(30)  # nothing a Stop reaches
        atomic_write_json(late, {"late": True})

    result: dict = {}
    QTimer.singleShot(200, window, lambda: _press_stop(app))
    began = time.monotonic()
    run_with_progress(window, window.session, "Working…", job, result, title="A job")
    assert time.monotonic() - began < 3
    assert result.get("stopped") and result.get("let_go")
    assert not workers.lent(window.session), "the story is the window's again"
    assert workers.still_running(), "kept, never destroyed running"
    stuck.set()
    _settle(app, lambda: not workers.still_running())
    assert not workers.still_running()
    assert not late.exists(), "what it wrote once let go of was dropped"
    window.close()


def test_a_dialogs_job_that_cant_take_its_cancel_is_let_go_of(app, tmp_path: Path, quick_let_go):
    """Cancel closed the dialog only once its thread had ended."""
    from PySide6.QtWidgets import QDialog

    from sealedlore.gui import workers
    from sealedlore.gui.worker import GenerationWorker, as_job
    from sealedlore.gui.workers import WorkerThread, stop_then_let_go

    window = _window(tmp_path)
    stuck = threading.Event()

    class Dialog(QDialog):
        def __init__(self) -> None:
            super().__init__(window)
            self.finished_by_job = False
            self.closed = False

            @as_job
            def job():
                stuck.wait(30)

            self._worker = GenerationWorker(job)
            self._thread = WorkerThread(self, session=window.session)
            self._worker.moveToThread(self._thread)
            self._thread.started.connect(self._worker.run)
            self._worker.finished.connect(self._thread.quit)
            self._thread.finished.connect(self._on_written)
            self._thread.start()

        def _on_written(self) -> None:
            self.finished_by_job = True

        def reject(self) -> None:
            self._worker.stop()
            stop_then_let_go(self, self._thread, self._worker, self._on_written, self._gone)

        def _gone(self) -> None:
            self.closed = True
            super().reject()

    dialog = Dialog()
    dialog.show()
    dialog.reject()
    _settle(app, lambda: dialog.closed, 5)
    assert dialog.closed and not dialog.finished_by_job
    dialog.deleteLater()
    _settle(app, lambda: False, 0.2)  # the dialog deleted: its thread isn't
    assert workers.still_running()
    stuck.set()
    _settle(app, lambda: not workers.still_running())
    assert not workers.still_running()
    window.close()


def test_closing_during_a_job_that_cant_take_its_stop_closes_in_seconds(
    app, tmp_path: Path, quick_let_go
):
    """Close said "closes when the current response ends", and nothing ended
    a job stuck where no Stop reaches."""
    from sealedlore.gui import workers
    from sealedlore.gui.worker import as_job

    window = _window(tmp_path)
    window.show()
    stuck = threading.Event()
    nodes = next((tmp_path / "data").rglob("story.json"))
    saved_before = nodes.read_bytes()

    began_job = threading.Event()

    @as_job
    def job():
        began_job.set()
        stuck.wait(30)
        window.session.save()  # once let go of: dropped

    window._start(job, streaming=False)
    assert began_job.wait(5)
    began = time.monotonic()
    window.close()
    _settle(app, lambda: not window.isVisible(), 5)
    assert not window.isVisible() and time.monotonic() - began < 3
    assert workers.still_running(), "left to the process's end (app._leave)"
    stuck.set()
    _settle(app, lambda: not workers.still_running())
    assert nodes.read_bytes() == saved_before, "the story stands as last saved"
