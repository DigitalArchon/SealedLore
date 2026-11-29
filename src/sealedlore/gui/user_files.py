"""Files of the author's own choosing, read and written without the window
waiting on a network share (storage/disk.py does the reading and writing).

A file on this computer's own disks is read and written where it always was.
One on a network share is read or written off the window's thread, by a
Python of its own that is ended if the share says nothing for
`disk.SHARE_SECONDS`, while the window waits in a loop of its own: anything
that takes longer than a moment says so, with Cancel, which gives the window
back at once (`off_the_window`). Before, Import… of a backup, Export story
backup, a picture or a card taken from a folder, and the plot editor's files
were read and written on the window's thread: a share that had gone froze it
for good.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

from PySide6.QtCore import QEventLoop, Qt, QTimer
from PySide6.QtWidgets import QApplication, QProgressDialog, QWidget

from sealedlore import threads
from sealedlore.storage import disk
from sealedlore.storage.disk import Cancelled, ShareGone
from sealedlore.threads import BackgroundThread

__all__ = ["Cancelled", "ShareGone", "off_the_window", "read_bytes", "remote", "write_bytes"]

T = TypeVar("T")

# How long the work goes before the window says what it is waiting for.
SHOW_AFTER_MS = 400


def remote(path: str | Path) -> bool:
    return disk.remote(path)


def off_the_window(
    words: str, work: Callable[[threading.Event], T], *, parent: QWidget | None = None
) -> T:
    """`work(cancel)` on a thread of its own, the window waiting meanwhile
    in a loop of its own, with a progress dialog saying `words` and Cancel
    once it takes SHOW_AFTER_MS. What `work` returned or raised; Cancelled
    when Cancel was pressed: `cancel` is set (a Python of storage/disk.py's
    is ended), the thread is let go of (`threads.let_go_of`: nothing it
    writes from then on is saved), and the window has its thread back."""
    parent = parent or QApplication.activeWindow()
    cancel = threading.Event()
    done = threading.Event()
    outcome: dict[str, object] = {}
    # Under it: the thread's end, and its letting go, never cross (an ident
    # let go of once the thread has ended could be another's next).
    lock = threading.Lock()

    def run() -> None:
        outcome["ident"] = threading.get_ident()
        try:
            outcome["value"] = work(cancel)
        except BaseException as exc:  # noqa: BLE001 - raised again on the window's thread
            outcome["error"] = exc
        finally:
            with lock:
                done.set()
                if outcome.get("cancelled"):
                    threads.forget_let_go(outcome["ident"])  # type: ignore[arg-type]

    progress = QProgressDialog(words, "Cancel", 0, 0, parent)
    progress.setWindowModality(Qt.WindowModal)
    progress.setMinimumDuration(10**9)  # shown by its own timer, below, and no other
    progress.setMinimumWidth(420)
    loop = QEventLoop()

    def cancelled() -> None:
        cancel.set()
        with lock:
            if not done.is_set():
                outcome["cancelled"] = True
                threads.let_go_of(outcome.get("ident"))  # type: ignore[arg-type]
        loop.quit()

    progress.canceled.connect(cancelled)
    poll = QTimer(progress)
    poll.setInterval(20)
    poll.timeout.connect(lambda: done.is_set() and loop.quit())
    BackgroundThread(target=run, name="user-file").start()
    if not done.wait(0.05):  # most are over at once: no loop, no dialog
        QTimer.singleShot(SHOW_AFTER_MS, progress, progress.show)
        poll.start()
        loop.exec()
        poll.stop()
    progress.canceled.disconnect(cancelled)
    progress.hide()
    progress.deleteLater()
    if outcome.get("cancelled") and not done.is_set():
        raise Cancelled()
    if "error" in outcome:
        raise outcome["error"]  # type: ignore[misc]
    return outcome.get("value")  # type: ignore[return-value]


def read_bytes(
    path: str | Path, *, limit: int | None = None, parent: QWidget | None = None
) -> bytes:
    """The file's bytes (`limit`: refused past this many). On a network
    share, off the window's thread (`off_the_window`): raises ShareGone when
    the share doesn't answer, Cancelled on Cancel, OSError otherwise."""
    if not disk.remote(path):
        return disk.read_bytes(path, limit=limit)
    name = Path(path).name
    return off_the_window(
        f"Reading {name} from the network share…",
        lambda cancel: disk.read_bytes(path, cancel=cancel, limit=limit),
        parent=parent,
    )


def write_bytes(
    path: str | Path,
    data: bytes | None = None,
    *,
    source: str | Path | None = None,
    parent: QWidget | None = None,
) -> None:
    """`data` (or the file at `source`) swapped in at `path` whole; on a
    network share off the window's thread, as `read_bytes` reads."""
    if not disk.remote(path):
        disk.write_bytes(path, data, source=source)
        return
    name = Path(path).name
    off_the_window(
        f"Writing {name} to the network share…",
        lambda cancel: disk.write_bytes(path, data, source=source, cancel=cancel),
        parent=parent,
    )
