"""The threads jobs run on: the garbage collector, the story they lend out,
and the fetches nobody waits for.

**The collector.** Python collects on whichever thread crosses its threshold,
and Qt objects it sweeps up off the GUI thread crash PySide
(sealedlore.threads). A QThread is no exception: Python runs on it before its
first slot and after its last, as Qt deletes what was queued for deletion on
it while it ends. So every QThread in the app is a `WorkerThread`, which holds
the collector's pause from `start()` until it has ended and been waited for,
on the GUI thread (tests/test_threads.py holds every QThread to it).
Meanwhile the GUI thread collects the young generations itself
(gui/collector.py), so a long job doesn't stop collection for the window.

**One writer.** A thread working on a story's session (writing an image
prompt from the story's cached prefix, under a dialog's `exec()`) must not
have the session changed under it, and the window's timers and job signals
still fire meanwhile: a rebuild or condensed cards adopted, a card's picture
taken onto it. `WorkerThread(session=)` lends the session for as long as the
thread lives; `lent(session)` says whether any thread has it, and
`lending().returned` is emitted on the GUI thread once the last has given it
back, after the event that did, so what waited for it can run then.

**Fetches nobody waits for** (a model listing, an attestation, a speed test,
a picture or video being made, a price) run on a counted daemon thread
(`run_detached`), never a QThread. Quitting waited up to 35 seconds for each
of them in turn on the GUI thread, most with no way to cancel, and one still
running when the application went was destroyed under it, which Qt treats as
fatal. A daemon thread is simply left: what it brings back is handed to the
GUI thread by `post`, through one relay that lives as long as the
application, and dropped if its owner has been deleted meanwhile or the app
has begun to quit (`close_gate`), so no thread touches a Qt object that may
be going. Cancel what can be cancelled; never wait for the rest.
"""

from __future__ import annotations

import threading
import time
import weakref
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QCoreApplication, QObject, Qt, QThread, QTimer, Signal, Slot
from shiboken6 import isValid

from sealedlore import threads
from sealedlore.providers.base import error_detail
from sealedlore.threads import BackgroundThread

# Every WorkerThread started, while its object lasts: what quitting looks at
# (`still_running`).
_started: weakref.WeakSet[QThread] = weakref.WeakSet()

# id(session) → [session, how many threads have it]. GUI thread only: lent in
# `start()`, given back as the thread is waited for.
_lent: dict[int, list[Any]] = {}


class Lending(QObject):
    """`returned(session)`: no thread has the session any more."""

    returned = Signal(object)
    _back = Signal(object)

    def __init__(self, parent: QObject | None) -> None:
        super().__init__(parent)
        # Queued: given back while a thread's `finished` is being delivered,
        # what waited runs after that, never inside it.
        self._back.connect(self.returned, Qt.QueuedConnection)


_lending: Lending | None = None


def lending() -> Lending:
    """The app's one, parented to the application."""
    global _lending
    if _lending is None or not isValid(_lending):
        _lending = Lending(QCoreApplication.instance())
    return _lending


def lent(session: object | None) -> bool:
    """Whether a thread is working on `session` now."""
    return session is not None and id(session) in _lent


def _lend(session: object) -> None:
    _lent.setdefault(id(session), [session, 0])[1] += 1


def _give_back(session: object) -> None:
    entry = _lent.get(id(session))
    if entry is None:
        return
    entry[1] -= 1
    if entry[1] > 0:
        return
    del _lent[id(session)]
    try:
        lending()._back.emit(session)
    except RuntimeError:  # the application is gone
        pass


class _Life:
    """A thread's hold on the collector, and on its session, given back once."""

    def __init__(self, session: object | None) -> None:
        self._session = session
        self.over = False

    def end(self) -> None:
        if self.over:
            return
        self.over = True
        try:
            self.give_back()
        finally:
            threads.release()

    def give_back(self) -> None:
        """The session, given back (once): the thread no longer has it."""
        session, self._session = self._session, None
        if session is not None:
            _give_back(session)


def _end(thread: QThread | None, life: _Life) -> None:
    if life.over:
        return
    if thread is not None and isValid(thread):
        # `finished` is emitted just before the thread exits; what Qt deletes
        # as it exits runs on it still. (Deleted already, it has ended:
        # ~QThread waits for a thread that is finishing.)
        thread.wait()
    life.end()


class _Ender(QObject):
    """Gives a thread's hold back on the GUI thread once it has finished, if
    the thread object hasn't (`WorkerThread._ended`). A QObject of the
    application's, not the thread's: a thread object deleted before its
    queued `finished` came (its parent deleted at once) takes its own slot
    with it, and the collector stayed paused for good."""

    def __init__(self, thread: QThread, life: _Life) -> None:
        super().__init__(QCoreApplication.instance())
        self._thread = weakref.ref(thread)
        self._life = life

    @Slot()
    def ended(self) -> None:
        _end(self._thread(), self._life)
        self.deleteLater()


class WorkerThread(QThread):
    """A QThread for a job (see the module's note). `session`: the story's
    session the job works on, lent while the thread lives."""

    def __init__(self, parent: QObject | None = None, *, session: object | None = None) -> None:
        super().__init__(parent)
        self._session = session
        self._life: _Life | None = None
        # Connected before anyone else's, so given back before their own
        # `finished` handlers run (the window's finish takes up what waited
        # for the story); queued, so on the GUI thread.
        self.finished.connect(self._ended, Qt.QueuedConnection)

    @Slot()
    def _ended(self) -> None:
        if self._life is not None:
            _end(self, self._life)

    def start(self, priority: QThread.Priority = QThread.Priority.InheritPriority) -> None:
        life = self._life
        if life is not None and not life.over:
            return  # running already: QThread.start does nothing then either
        life = _Life(self._session)
        # Before the thread exists: nothing of it runs unpaused, and nothing
        # changes its story under it.
        threads.hold()
        if self._session is not None:
            _lend(self._session)
        self._life = life
        self.finished.connect(_Ender(self, life).ended, Qt.QueuedConnection)
        _started.add(self)
        super().start(priority)


def _give_back_now(thread: WorkerThread) -> None:
    life = thread._life
    if life is not None:
        life.give_back()


# --- jobs let go of ----------------------------------------------------------------------

# How long a Stop or a Close waits for a job to end before letting it go
# (`let_go`): a job whose wait no Stop reaches (a disk or share that has
# gone, a library call) gave the window back only when it ended, if ever.
LET_GO_MS = 3000

# What keeps each job let go of, until its thread has ended.
_kept: set[_Keeper] = set()


class _Keeper(QObject):
    """A job's thread and worker, let go of: kept from being destroyed while
    the thread runs (Qt aborts), and deleted once it has ended. The
    application's, so it lives on the GUI thread."""

    def __init__(self, thread: QThread, worker: QObject | None) -> None:
        super().__init__(QCoreApplication.instance())
        self.thread_ = thread
        self.worker = worker
        thread.finished.connect(self.ended, Qt.QueuedConnection)

    @Slot()
    def ended(self) -> None:
        thread, worker = self.thread_, self.worker
        self.thread_ = self.worker = None
        _kept.discard(self)
        if thread is not None and isValid(thread):
            thread.wait()  # finished is emitted just before it exits
            thread.deleteLater()
        if worker is not None and isValid(worker):
            worker.deleteLater()
        self.deleteLater()


def let_go(thread: QThread, worker: QObject | None) -> None:
    """A job a Stop or a Close couldn't end in LET_GO_MS, let go of: it is
    stopped, nothing it writes from now on reaches the disk (the worker's
    `let_go`), its story is given back to the window (`WorkerThread`), and its
    thread is kept until it ends, whoever owned it (a dialog going now), so
    it is never destroyed running; the process ends without waiting for it
    (`app._leave`)."""
    let_worker_go = getattr(worker, "let_go", None)
    if callable(let_worker_go):
        let_worker_go()
    if not isValid(thread):
        return
    if isinstance(thread, WorkerThread):
        _give_back_now(thread)
    thread.setParent(None)
    keeper = _Keeper(thread, worker)
    _kept.add(keeper)
    if not thread.isRunning():
        # It ended meanwhile, its finished perhaps before the keeper heard.
        QTimer.singleShot(0, keeper, keeper.ended)


def stop_then_let_go(
    owner: QObject,
    thread: QThread | None,
    worker: QObject | None,
    finished: Callable[[], object],
    then: Callable[[], object],
) -> None:
    """For a dialog closing with its job out, its worker stopped: should the
    job still run after LET_GO_MS, its `finished` handler is let go of with it
    (`let_go`) and `then` closes the dialog. A job that ends first closes it
    through `finished`, as before."""
    if thread is None:
        return

    def check() -> None:
        if not isValid(thread) or not thread.isRunning():
            return
        try:
            thread.finished.disconnect(finished)
        except (RuntimeError, TypeError):
            pass  # disconnected already
        let_go(thread, worker)
        then()

    QTimer.singleShot(LET_GO_MS, owner, check)


def still_running() -> list[QThread]:
    """The job threads that haven't ended: as the app ends, one is what
    `app._leave` ends the process under rather than have it destroyed
    running."""
    return [thread for thread in list(_started) if isValid(thread) and thread.isRunning()]


# --- fetches nobody waits for ---------------------------------------------------------------

# Held while a thread hands something on, and by `close_gate`: once the gate
# is closed, nothing is handed on any more.
_gate = threading.Lock()
_closed = False


class _Relay(QObject):
    arrived = Signal(object, object, object)  # owner, callback, args

    def __init__(self, parent: QObject | None) -> None:
        super().__init__(parent)
        self.arrived.connect(self._call, Qt.QueuedConnection)

    @Slot(object, object, object)
    def _call(self, owner: QObject, callback: Callable[..., object], args: tuple) -> None:
        if isValid(owner):
            callback(*args)


_relay: _Relay | None = None


def install(app: QCoreApplication) -> None:
    """Once, as the application is made (`app.build_app`, the tests'
    conftest): the relay, and the gate closed as the app begins to quit."""
    global _relay, _closed
    if _relay is None or not isValid(_relay):
        _relay = _Relay(app)
        app.aboutToQuit.connect(close_gate)
    with _gate:
        _closed = False


def close_gate() -> None:
    """As the app quits: nothing more is handed to the GUI thread, and the
    threads still going (daemons, left to the process's end) no longer wake
    the collector."""
    global _closed
    with _gate:
        _closed = True
    threads.stop_waking()


def post(owner: QObject, callback: Callable[..., object], *args: object) -> bool:
    """From any thread: `callback(*args)` on the GUI thread, if `owner` (a
    QObject of the GUI thread's) is still there then. False when dropped
    already (the app is quitting)."""
    with _gate:
        relay = _relay
        if _closed or relay is None:
            return False
        try:
            relay.arrived.emit(owner, callback, args)
        except RuntimeError:  # the application is gone
            return False
    return True


# A fetch nobody waits for (a listing) out longer than this is given up on:
# the catalog stops saying it is loading, another may begin, and what the
# one given up brings back is dropped. It used to hold the catalog loading
# until it came back, if ever: no Refresh began another.
FETCH_GIVE_UP_SECONDS = 120.0


class Fetching:
    """A fetch under way: when it began, and whether it is given up on."""

    def __init__(self) -> None:
        self.began = time.monotonic()

    @property
    def given_up(self) -> bool:
        return time.monotonic() - self.began > FETCH_GIVE_UP_SECONDS


def run_detached(
    owner: QObject,
    job: Callable[[], Any],
    done: Callable[[Any, str | None], object],
    *,
    name: str = "detached",
) -> BackgroundThread:
    """On the GUI thread: `job()` on a counted daemon thread, then
    `done(result, error)` on the GUI thread as `post` says, `error` the
    failure in words or None."""
    if _relay is None or not isValid(_relay):
        install(QCoreApplication.instance())

    def run() -> None:
        try:
            result, error = job(), None
        except Exception as exc:  # noqa: BLE001 - said by whoever waits for it
            result, error = None, error_detail(exc)
        post(owner, done, result, error)

    thread = BackgroundThread(target=run, name=name)
    thread.start()
    return thread
