"""GUI entry point.

Sets the Wayland app ID via setDesktopFileName so window matching works under
Wayland as well as X11.
"""

from __future__ import annotations

import argparse
import atexit
import faulthandler
import os
import sys
import threading
from collections.abc import Mapping, Sequence
from pathlib import Path

from PySide6 import QtCore
from PySide6.QtCore import QCoreApplication, Qt, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from sealedlore import __version__, threads
from sealedlore.core_dumps import no_core_dumps
from sealedlore.gui import file_dialogs, plain_text, theme, x11_check
from sealedlore.gui.collector import install_collector_pause
from sealedlore.gui.fields import install_wheel_guard
from sealedlore.gui.main_window import MainWindow
from sealedlore.gui.text_size import load_stylesheet
from sealedlore.gui.workers import install as install_workers
from sealedlore.gui.workers import still_running
from sealedlore.storage import folder_lock
from sealedlore.storage.atomic import open_private
from sealedlore.storage.paths import ensure_data_home

CRASH_LOG = "crash.log"

__all__ = ["build_app", "load_stylesheet", "main"]

APP_ID = "sealedlore"

# Preference order; the first family actually installed wins. Noto Sans leads
# because that is what the app was designed against — leaving a family ahead of
# it that happens to be absent would change the look the day someone installs
# it. Nothing is vendored, so this falls back to whatever the system provides.
FONT_CANDIDATES = ("Noto Sans", "DejaVu Sans", "Liberation Sans", "Cantarell")


def pick_font(app: QApplication) -> None:
    from PySide6.QtGui import QFontDatabase

    families = set(QFontDatabase.families())
    for candidate in FONT_CANDIDATES:
        if candidate in families:
            font = app.font()
            font.setFamily(candidate)
            app.setFont(font)
            return


def in_firejail(env: Mapping[str, str]) -> bool:
    """Whether SealedLore runs inside firejail, which says so in `container`.

    There the desktop's own file dialog can't be used (Nov 8 2026, Ubuntu
    26.04 under firejail 0.9.72): the file-chooser portal refuses a
    sandboxed process ("Unable to open /proc/…/root"), Qt falls back to
    GTK's dialog, GTK loads its icons through glycin, which starts `bwrap`,
    and firejail forbids that: GTK aborts, and the whole app with it, at
    the first file dialog (Import…, every Export and Save as, a picture
    from disk). Qt's own dialogs need neither."""
    return env.get("container", "") == "firejail"


def own_dialogs_in_firejail(env: Mapping[str, str]) -> bool:
    """Qt's own file dialogs inside firejail (`in_firejail`); whether so."""
    sandboxed = in_firejail(env)
    if sandboxed:
        QCoreApplication.setAttribute(Qt.AA_DontUseNativeDialogs, True)
    return sandboxed


def build_app(argv: Sequence[str], env: Mapping[str, str] | None = None) -> QApplication:
    QCoreApplication.setApplicationName("SealedLore")
    QCoreApplication.setOrganizationName("SealedLore")
    # Drives the Wayland app_id and the X11 WM_CLASS.
    QApplication.setDesktopFileName(APP_ID)
    own_dialogs_in_firejail(os.environ if env is None else env)
    # Qt's settings (the folders a file dialog visits) in a folder of the run's own.
    file_dialogs.settings_aside()

    app = QApplication(list(argv))
    # Before any widget and before the stylesheet (fields.install_wheel_guard);
    # it also makes labels plain text, and tooltips are shown as given
    # (gui/plain_text.py).
    install_wheel_guard(app)
    plain_text.install()
    # Before any background thread (sealedlore.threads).
    install_collector_pause(app)
    # What fetches nobody waits for hand back, and when that stops (quitting).
    install_workers(app)
    # Qt's own palette is light: arrows and frames the stylesheet leaves to
    # the style came out black on the dark grounds (gui/theme.py).
    app.setPalette(theme.palette())
    app.setStyleSheet(load_stylesheet())
    pick_font(app)
    return app


# First thing at every entry point (sealedlore/core_dumps.py); a name here,
# so tests can stand in for it.
_no_core_dumps = no_core_dumps


def _log_crashes(root: Path | None) -> None:
    """A native crash (a segfault in Qt) leaves no Python traceback.
    faulthandler appends every thread's Python stack to crash.log in the
    data folder: file and function names only, nothing from a story. The
    file is the author's alone, like the rest of the folder."""
    try:
        folder = ensure_data_home(root)
        # Kept open for the life of the process, as faulthandler needs.
        fd = open_private(folder / CRASH_LOG, os.O_WRONLY | os.O_APPEND)
        log = os.fdopen(fd, "a", encoding="utf-8")
    except OSError:
        return
    faulthandler.enable(file=log, all_threads=True)


def _tell_unwritten(window: MainWindow) -> None:
    """What the author did that ended in an exception nobody caught still
    prints its traceback, and what the disk refused is said in the window too
    (window_saves.tell_unwritten), from the window's own thread."""
    printed = sys.excepthook

    def hook(kind, exc, trace) -> None:
        printed(kind, exc, trace)
        if threading.current_thread() is threading.main_thread():
            window.tell_unwritten(exc)

    sys.excepthook = hook


def main(argv: Sequence[str] | None = None) -> int:
    # Before anything else: whatever crashes from here on is dumped nowhere.
    _no_core_dumps()
    arguments = list(sys.argv if argv is None else argv)
    parser = argparse.ArgumentParser(prog="sealedlore-gui")
    parser.add_argument("--version", action="version", version=f"sealedlore {__version__}")
    parser.add_argument("--data-dir", type=Path, default=None)
    parser.add_argument(
        "--mock", action="store_true", help="use the scripted mock provider (no endpoint needed)"
    )
    parser.add_argument("--story", default=None, help="open this story id on start")
    options, qt_arguments = parser.parse_known_args(arguments[1:])
    # Before Qt starts: on X11 with a library of Qt's missing, say which
    # and how to install it, rather than Qt's abort naming only the first.
    problem = x11_check.check(os.environ, qt_arguments)
    if problem:
        print(problem, file=sys.stderr)
        return 1
    _log_crashes(options.data_dir)

    app = build_app([arguments[0], *qt_arguments])
    try:
        # Held for the life of the process (storage/folder_lock.py).
        folder_lock.hold(options.data_dir)
    except folder_lock.FolderInUse as exc:
        QMessageBox.warning(None, "SealedLore is already running", str(exc))
        return 1
    window = MainWindow(root=options.data_dir, use_mock=options.mock)
    # Ended with the window, whatever comes after it: Qt takes back the quit of
    # its last window's close when another is shown, and a box over the closed
    # window (an attestation refused as it closed) left the process running
    # with none, holding the data folder's lock. After what has come back
    # already is taken in: a video accepted, and paid for, as it closed has its
    # record still to be written.
    window.closed.connect(lambda: QTimer.singleShot(0, app, lambda: app.exit(0)))
    _tell_unwritten(window)
    if options.story:
        window.open_story(options.story)
    window.place_on_screen()
    window.show()
    return _leave(app.exec())


def _left_behind() -> bool:
    """Whether anything would keep the process from ending, or end it badly,
    once the window has closed: a thread that isn't a daemon (Python joins
    every one as the interpreter ends, with no limit, whoever made it: a
    library's pool, say), a job's QThread still running (one let go of by
    a Close or a Stop it couldn't take in time, gui/workers.py), which Qt
    treats as fatal when it is destroyed as Python goes, or one of the app's
    own daemon threads: one let go of by a Cancel (gui/user_files.py) may be
    in Qt's picture code, which was gone from under it as Python went, and
    the app crashed as it closed."""
    main = threading.main_thread()
    if any(
        thread.is_alive() and not thread.daemon and thread is not main
        for thread in threading.enumerate()
    ):
        return True
    return bool(still_running()) or threads.alive() > 0


def _nothing() -> None:
    """Unregistered in place of Qt's exit handler where PySide has none."""


def _leave(code: int) -> int:
    """Once the window has closed, the app ends, whatever is still at work.
    With nothing left behind (`_left_behind`) it ends as it always has.
    Otherwise the exit handlers run, what was printed is flushed, and the
    process ends here: what those threads were doing was for a window that is
    no longer there, and whatever they would still save has been let go of.
    Waiting for them, a window closed during a job left the process running
    with no window, holding the data folder's lock, so the next start said
    SealedLore was already running."""
    if not _left_behind():
        return code
    if still_running() or threads.alive() > 0:
        # Qt's own exit handler deletes what PySide holds, a thread still
        # running among it, which aborts, or what one is still using, which
        # crashes: the process ends without it.
        atexit.unregister(getattr(QtCore, "__moduleShutdown", _nothing))
    atexit._run_exitfuncs()
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except Exception:  # noqa: BLE001 - closed or gone: nothing to flush
            pass
    os._exit(code)


if __name__ == "__main__":
    raise SystemExit(main())
