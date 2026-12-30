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

What is made of a file once its bytes are here (`read_in`) goes off the
window's thread the same way, from this computer's own disks too: a clip in a
card, a backup or a scenario has its hidden data looked for all through it,
some tenths of a second a megabyte at worst, and the window stood still for
all of it.
"""

from __future__ import annotations

import functools
import os
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import ParamSpec, TypeVar

from PySide6.QtCore import QEventLoop, Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QMessageBox,
    QProgressDialog,
    QWidget,
)

from sealedlore import threads
from sealedlore.gui import file_dialogs
from sealedlore.gui.plain_text import short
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
    "read_in",
    "remote",
    "stops_on_cancel",
    "waiting",
    "where_to_save",
    "write_bytes",
]

T = TypeVar("T")
P = ParamSpec("P")

# How long the work goes before the window says what it is waiting for.
SHOW_AFTER_MS = 400

# How many `Waiting.run` are under way (on the window's thread, all of them).
_under_way = 0


def waiting() -> bool:
    """Whether the window is in the middle of something it waits for here,
    its dialog shown yet or not: nothing from outside (a phone) is begun
    then, as when a dialog is up."""
    return _under_way > 0


def stops_on_cancel(method: Callable[P, T]) -> Callable[P, T | None]:
    """A method of the window's that goes no further when Cancel is pressed
    on something it waits for (`Waiting.run`), and says nothing: the author
    knows."""

    @functools.wraps(method)
    def run(*args: P.args, **kwargs: P.kwargs) -> T | None:
        try:
            return method(*args, **kwargs)
        except Cancelled:
            return None

    return run


def remote(path: str | Path) -> bool:
    return disk.remote(path)


def _standing() -> QWidget | None:
    """The window a dialog belongs over when none is in front: the dialog
    that is up, else the app's own window."""
    return QApplication.activeModalWidget() or next(
        (
            window
            for window in QApplication.topLevelWidgets()
            if isinstance(window, QMainWindow) and window.isVisible()
        ),
        None,
    )


class Waiting:
    """One progress dialog, with Cancel, for one or more pieces of work done
    off the window's thread in turn (`run`), so a folder written a file at a
    time shows one dialog, not one a file. Shown only once the pieces
    together have taken SHOW_AFTER_MS."""

    def __init__(self, words: str, parent: QWidget | None = None) -> None:
        # With no window given, and none in front (none is, a moment after
        # the desktop's own file dialog has closed), over whichever stands:
        # with nothing under it the dialog held no window back, and a click
        # on the one behind began the same import again beside this one.
        front = QApplication.activeWindow()
        if front is not None and not front.isVisible():
            # The dialog of the wait before this one, hidden and about to go:
            # this one's would go with it, and the wait never end.
            front = None
        over = parent or front
        self._modality = Qt.WindowModal if over is not None else Qt.ApplicationModal
        self._parent = over or _standing()
        self._words = words
        self._progress: QProgressDialog | None = None
        self._began: float | None = None
        self._given_up = False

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
            progress.setWindowModality(self._modality)
            progress.setMinimumDuration(10**9)  # shown by `_wait`, below, and no other
            progress.setMinimumWidth(420)
            progress.canceled.connect(self._pressed)
            self._progress = progress
        return self._progress

    def _pressed(self) -> None:
        self._given_up = True

    def last_call(self) -> None:
        """The last moment a Cancel counts, just before what the pieces made
        is kept: one pressed by now raises Cancelled, and the dialog goes, so
        that none is offered where it would do nothing. (Pressed while the
        window's own thread wrote a file, it was only heard after the last
        piece: everyone chosen was deleted all the same.)"""
        if self._progress is not None and self._progress.isVisible():
            QApplication.processEvents()
        if self._given_up:
            raise Cancelled()
        self.close()

    def run(
        self,
        work: Callable[[threading.Event], T],
        words: str | None = None,
        *,
        lasting: bool = False,
    ) -> T:
        """`work(cancel)` on a thread of its own, the window waiting meanwhile
        in a loop of its own; what `work` returned or raised; Cancelled when
        Cancel was pressed: `cancel` is set (a Python of storage/disk.py's is
        ended), the thread is let go of (`threads.let_go_of`: nothing it
        writes from then on is saved), and the window has its thread back.

        `lasting`: what it does stays done (a file written). Where it had
        ended a moment before Cancel was pressed, it is given back, and it is
        the next piece that isn't begun: a backup written whole was said not
        to have been."""
        global _under_way
        if self._given_up:  # pressed as the piece before this one ended
            raise Cancelled()
        if self._began is None:
            self._began = time.monotonic()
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
        _under_way += 1
        try:
            BackgroundThread(target=body, name="user-file").start()
            self._wait(done, loop, progress)
            if not done.is_set() and not outcome.get("cancelled"):
                self._given_up = True
                cancelled()  # the app is ending: no loop waits any more
        finally:
            _under_way -= 1
            progress.canceled.disconnect(cancelled)
        if self._given_up and not (
            lasting and not outcome.get("cancelled") and "error" not in outcome
        ):
            # Whatever the thread has done since: let go of, it may have ended
            # by now with a complaint of its own (`threads.Stopped`), which no
            # caller expects, or with a value, which nobody wants any more.
            # (Or it had ended a moment before Cancel was pressed, and the
            # window had yet to look: the press did nothing at all.)
            raise Cancelled()
        if "error" in outcome:
            raise outcome["error"]  # type: ignore[misc]
        return outcome.get("value")  # type: ignore[return-value]

    def _wait(self, done: threading.Event, loop: QEventLoop, progress: QProgressDialog) -> None:
        """Until `done`, or `loop` is quit by Cancel."""
        over = done.wait(0.05)  # most are over at once: no loop, no dialog
        left = SHOW_AFTER_MS - int((time.monotonic() - self._began) * 1000)
        if over:
            if left <= 0:
                # One of many short pieces, long together: the dialog is up
                # all the same, and Cancel answers between them.
                progress.show()
                QApplication.processEvents()
            return
        poll = QTimer(progress)
        poll.setInterval(20)
        poll.timeout.connect(lambda: done.is_set() and loop.quit())
        poll.start()
        if not progress.isVisible() and left > 0:
            # Whatever is pressed before the dialog is up waits, as it did
            # while the window's own thread did the work: acted on, a second
            # click began the same import again beside this one.
            show = QTimer(progress)
            show.setSingleShot(True)
            show.timeout.connect(loop.quit)
            show.start(left)
            loop.exec(QEventLoop.ExcludeUserInputEvents)
            show.stop()
            show.deleteLater()
        if not done.is_set():
            progress.show()
            loop.exec()
        poll.stop()
        poll.deleteLater()


def off_the_window(
    words: str,
    work: Callable[[threading.Event], T],
    *,
    parent: QWidget | None = None,
    lasting: bool = False,
) -> T:
    """`work(cancel)` off the window's thread, with a progress dialog saying
    `words` and Cancel once it takes SHOW_AFTER_MS (`Waiting.run`, which
    says what `lasting` is)."""
    with Waiting(words, parent) as waiting:
        return waiting.run(work, lasting=lasting)


def read_in(
    path: str | Path,
    reader: Callable[[], T],
    *,
    parent: QWidget | None = None,
    waiting: Waiting | None = None,
) -> T:
    """What `reader` makes of a file the author chose (`path` names it; its
    bytes, or where it is on this computer's own disks, are the reader's
    affair), read and cleaned of its hidden data off the window's thread;
    under `waiting`'s dialog where it is one of several. Raises whatever
    `reader` raises, and Cancelled."""
    words = f"Reading {short(Path(path).name)}…"
    if waiting is not None:
        return waiting.run(lambda _cancel: reader(), words)
    return off_the_window(words, lambda _cancel: reader(), parent=parent)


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
        lasting=True,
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
        # Also for whoever makes what is written, off the window's thread.
        self.waiting = Waiting(
            f"Writing into {self.folder.name or self.folder}"
            + (" on the network share…" if self.remote else "…"),
            parent,
        )

    def __enter__(self) -> Folder:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.waiting.close()

    def _there(self, name: str) -> bool:
        if not self.remote:
            return (self.folder / name).exists()
        if self._names is None:
            names = self.waiting.run(lambda cancel: disk.names_in(self.folder, cancel=cancel))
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
        self.waiting.run(
            lambda cancel: disk.write_bytes(path, data, cancel=cancel),
            f"Writing {path.name} to the network share…",
            lasting=True,
        )
