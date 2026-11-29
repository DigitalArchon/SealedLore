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
