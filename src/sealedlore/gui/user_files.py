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

Every import and export of a file the author chooses goes through here:
`chosen_bytes` (one file read, for a reader that takes its bytes),
`read_each` (several), `where_to_save` (the Save dialog), `write_bytes` (one
file written whole) and `Folder` (files written into a folder, a free name
found for each). Windows 11 lab,
Nov 29 2026: an import or an export left on the window's thread froze it for
about 82 seconds on a share cut a moment before.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TypeVar

from PySide6.QtCore import QEventLoop, Qt, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox, QProgressDialog, QWidget

from sealedlore import threads
from sealedlore.gui import file_dialogs
from sealedlore.storage import disk
from sealedlore.storage.disk import Cancelled, Outside, ShareGone
from sealedlore.threads import BackgroundThread

__all__ = [
    "Cancelled",
    "Folder",
    "Outside",
    "ShareGone",
    "Waiting",
    "chosen_bytes",
    "off_the_window",
    "read_bytes",
    "read_each",
    "remote",
    "where_to_save",
    "write_bytes",
]

T = TypeVar("T")

# How long the work goes before the window says what it is waiting for.
SHOW_AFTER_MS = 400


def remote(path: str | Path) -> bool:
    return disk.remote(path)


class Waiting:
    """One progress dialog, with Cancel, for one or more pieces of work done
    off the window's thread in turn (`run`), so a folder written a file at a
    time shows one dialog, not one a file. Shown only once a piece has taken
    SHOW_AFTER_MS."""

    def __init__(self, words: str, parent: QWidget | None = None) -> None:
        self._parent = parent or QApplication.activeWindow()
        self._words = words
        self._progress: QProgressDialog | None = None

    def __enter__(self) -> Waiting:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def close(self) -> None:
        if self._progress is not None:
            self._progress.hide()
            self._progress.deleteLater()
            self._progress = None

    def _dialog(self) -> QProgressDialog:
        if self._progress is None:
            progress = QProgressDialog(self._words, "Cancel", 0, 0, self._parent)
            progress.setWindowModality(Qt.WindowModal)
            progress.setMinimumDuration(10**9)  # shown by its own timer, below, and no other
            progress.setMinimumWidth(420)
            self._progress = progress
        return self._progress

    def run(self, work: Callable[[threading.Event], T], words: str | None = None) -> T:
        """`work(cancel)` on a thread of its own, the window waiting meanwhile
        in a loop of its own; what `work` returned or raised; Cancelled when
        Cancel was pressed: `cancel` is set (a Python of storage/disk.py's is
        ended), the thread is let go of (`threads.let_go_of`: nothing it
        writes from then on is saved), and the window has its thread back."""
        cancel = threading.Event()
        done = threading.Event()
        outcome: dict[str, object] = {}
        # Under it: the thread's end, and its letting go, never cross (an
        # ident let go of once the thread has ended could be another's next).
        lock = threading.Lock()

        def body() -> None:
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

        progress = self._dialog()
        if words:
            progress.setLabelText(words)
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
        show = QTimer(progress)
        show.setSingleShot(True)
        show.timeout.connect(progress.show)
        BackgroundThread(target=body, name="user-file").start()
        if not done.wait(0.05):  # most are over at once: no loop, no dialog
            if not progress.isVisible():
                show.start(SHOW_AFTER_MS)
            poll.start()
            loop.exec()
            poll.stop()
        show.stop()
        show.deleteLater()
        poll.deleteLater()
        progress.canceled.disconnect(cancelled)
        if outcome.get("cancelled") and not done.is_set():
            raise Cancelled()
        if "error" in outcome:
            raise outcome["error"]  # type: ignore[misc]
        return outcome.get("value")  # type: ignore[return-value]


def off_the_window(
    words: str, work: Callable[[threading.Event], T], *, parent: QWidget | None = None
) -> T:
    """`work(cancel)` off the window's thread, with a progress dialog saying
    `words` and Cancel once it takes SHOW_AFTER_MS (`Waiting.run`)."""
    with Waiting(words, parent) as waiting:
        return waiting.run(work)


def read_bytes(
    path: str | Path,
    *,
    limit: int | None = None,
    parent: QWidget | None = None,
    within: str | Path | None = None,
) -> bytes:
    """The file's bytes (`limit`: refused past this many; `within`: on a
    share, refused (Outside) when a link leads it out of this folder). On a
    network share, off the window's thread (`off_the_window`): raises
    ShareGone when the share doesn't answer, Cancelled on Cancel, OSError
    otherwise."""
    if not disk.remote(path):
        return disk.read_bytes(path, limit=limit)
    name = Path(path).name
    return off_the_window(
        f"Reading {name} from the network share…",
        lambda cancel: disk.read_bytes(path, cancel=cancel, limit=limit, within=within),
        parent=parent,
    )


def chosen_bytes(
    path: str | Path, *, limit: int | None = None, parent: QWidget | None = None
) -> bytes | None:
    """A file chosen to be read in: None when it is on this computer's own
    disks (its reader reads it there, as ever), its bytes when it is on a
    network share, read once off the window's thread, for the reader to take
    in place of the file. Raises Cancelled, ShareGone, OSError."""
    if not disk.remote(path):
        return None
    return read_bytes(path, limit=limit, parent=parent)


def read_each(
    paths: Sequence[str | Path], *, limit: int | None = None, parent: QWidget | None = None
) -> list[bytes | OSError | None]:
    """`chosen_bytes` of several files, those on a share read off the
    window's thread under one progress dialog: for each, None (on this
    computer: read it there), its bytes, or why it couldn't be read. Once the
    share doesn't answer, the rest on a share are given up as it was, never
    waited for a file at a time. Raises Cancelled."""
    found: list[bytes | OSError | None] = [None] * len(paths)
    away = [index for index, path in enumerate(paths) if disk.remote(path)]
    if not away:
        return found
    with Waiting("Reading from the network share…", parent) as waiting:
        gone: OSError | None = None
        for index in away:
            path = paths[index]
            if gone is not None:
                found[index] = gone
                continue
            try:
                found[index] = waiting.run(
                    lambda cancel, path=path: disk.read_bytes(path, cancel=cancel, limit=limit),
                    f"Reading {Path(path).name} from the network share…",
                )
            except ShareGone as exc:
                found[index] = gone = exc
            except OSError as exc:
                found[index] = exc
    return found


def where_to_save(
    parent: QWidget | None,
    title: str,
    start: str,
    filters: str = "",
    *,
    endings: Sequence[str],
    ending: str | Callable[[str], str] | None = None,
) -> Path | None:
    """Where the author wants a file saved, None for nowhere. A name typed
    with none of `endings` gets `ending` (the first of them by default, or
    what it returns for the filter chosen) after the whole of it: "The well
    v1.2" is no name with the ending ".2". The dialog has asked about the name
    as it was typed, so a file already there under the one it becomes is asked
    about here: it was written over without a word."""
    chosen, picked = file_dialogs.save_file_name(parent, title, start, filters)
    if not chosen:
        return None
    path = Path(chosen)
    if path.name.casefold().endswith(tuple(end.casefold() for end in endings)):
        return path
    if callable(ending):
        ending = ending(picked)
    path = path.with_name(path.name + (ending or endings[0]))
    if not disk.remote(path):
        there = os.path.lexists(path)
    else:
        try:
            found = off_the_window(
                f"Looking for {path.name} on the network share…",
                lambda _cancel: disk.ask(path, disk.SHARE_SECONDS),
                parent=parent,
            )
        except Cancelled:
            return None
        if found is None:
            QMessageBox.warning(parent, title, f"Nothing was saved: {path.parent} isn't answering.")
            return None
        there = found[0] or found[2]
    if there:
        answer = QMessageBox.question(
            parent,
            title,
            f"{path.name} is already in that folder. Replace it?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return None
    return path


def write_bytes(
    path: str | Path,
    data: bytes | None = None,
    *,
    source: str | Path | None = None,
    parent: QWidget | None = None,
    here: Callable[[Path, bytes], None] | None = None,
) -> None:
    """`data` (or the file at `source`) swapped in at `path` whole; on a
    network share off the window's thread, as `read_bytes` reads. `here`:
    how a file on this computer's own disks is written (as it always was
    where it is called from), else `disk.write_bytes`."""
    if not disk.remote(path):
        if here is not None and source is None:
            here(Path(path), data or b"")
        else:
            disk.write_bytes(path, data, source=source)
        return
    name = Path(path).name
    off_the_window(
        f"Writing {name} to the network share…",
        lambda cancel: disk.write_bytes(path, data, source=source, cancel=cancel),
        parent=parent,
    )


class Folder:
    """Files written into a folder of the author's choosing, each under a
    name not taken there. On this computer's own disks, as ever: each name
    looked at, each file written by `here`. In a folder on a network share,
    nothing is looked at on the window's thread: its names are read once and
    each file written by storage/disk.py's Python, under one progress dialog
    with Cancel (`Waiting`). Raises Cancelled, ShareGone, OSError."""

    def __init__(
        self,
        folder: str | Path,
        *,
        parent: QWidget | None = None,
        here: Callable[[Path, bytes], None] | None = None,
    ) -> None:
        self.folder = Path(folder)
        self.remote = disk.remote(self.folder)
        self._here = here or (lambda path, data: path.write_bytes(data))
        self._taken: set[str] = set()
        self._names: set[str] | None = None
        self._waiting = (
            Waiting(f"Writing into {self.folder.name or self.folder} on the network share…", parent)
            if self.remote
            else None
        )

    def __enter__(self) -> Folder:
        return self

    def __exit__(self, *_exc: object) -> None:
        if self._waiting is not None:
            self._waiting.close()

    def _there(self, name: str) -> bool:
        if not self.remote:
            return (self.folder / name).exists()
        if self._names is None:
            assert self._waiting is not None
            names = self._waiting.run(lambda cancel: disk.names_in(self.folder, cancel=cancel))
            self._names = {found.casefold() for found in names}
        return name.casefold() in self._names

    def free(self, names: Callable[[int], str]) -> Path:
        """The first of names(0), names(1)… neither in the folder nor taken
        by this one already."""
        tried = 0
        while True:
            name = names(tried)
            if name.casefold() not in self._taken and not self._there(name):
                self._taken.add(name.casefold())
                return self.folder / name
            tried += 1

    def write(self, path: Path, data: bytes) -> None:
        """`data` whole at `path`, a name `free` gave."""
        if not self.remote:
            self._here(path, data)
            return
        assert self._waiting is not None
        self._waiting.run(
            lambda cancel: disk.write_bytes(path, data, cancel=cancel),
            f"Writing {path.name} to the network share…",
        )
