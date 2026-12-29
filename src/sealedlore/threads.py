"""Plain Python threads beside the window, and the garbage collector.

Python's collector runs on whichever thread crosses its threshold. Qt
objects it sweeps up off the GUI thread are handed back by PySide for
deletion there, which called a null pointer: a segfault every time in the
full test run once several plain threads ran at once (the speed test's,
gui/speed_test.py). So every plain thread the app starts goes through this module
(`BackgroundThread`, `thread_pool`, `holding`), which counts them; while
any is alive the collector is paused, and once the last ends the GUI is
woken to collect on its own thread and switch it back on. Every QThread is
counted too (`gui/workers.WorkerThread` holds it from start until it has
ended), and while paused the GUI thread collects the young generations
itself (`collect_young`, on a timer in gui/collector.py).

No Qt here: the engine starts most of these threads. The GUI installs the
wake-up (`pause_collector_while_busy`, from `gui/collector.py`); with none
installed (the CLI, a headless test) threads are only counted and the
collector is never touched, since nothing Qt can be swept up.
"""

from __future__ import annotations

import gc
import queue
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping
from concurrent.futures import Future, wait
from contextlib import contextmanager
from typing import Any

_lock = threading.Lock()
_alive = 0
# Set by the GUI: called, from whichever thread ended last, when none is
# alive any more. It must only post to the GUI thread (never collect).
_wake: Callable[[], None] | None = None
# Whether it was this module that switched the collector off.
_paused = False
# The GUI is quitting (`stop_waking`): the collector is left as it is.
_quitting = False
# The window's own thread, once a GUI has installed its wake-up.
_window: int | None = None


def pause_collector_while_busy(wake: Callable[[], None] | None) -> None:
    """From the GUI, once: pause the collector while any thread counted
    here is alive, and call `wake` (from the thread that ended last) to
    have the GUI thread call `resume_collector`. None stops pausing."""
    global _wake, _quitting, _window
    with _lock:
        _wake = wake
        _quitting = False
        _window = threading.get_ident() if wake is not None else None


def on_window_thread() -> bool:
    """Whether the caller is on the window's own thread, where nothing may
    be waited for long. Never with no GUI (the CLI)."""
    return _window == threading.get_ident()


def stop_waking() -> None:
    """As the GUI quits (gui/workers.close_gate): the threads still going,
    left to the process's end, no longer wake it, and the collector stays as
    it is, paused if it is: switched on from one of them, it would collect
    there while Qt's objects are deleted. Python collects once more itself as
    the process ends. Once this returns, no thread is calling the wake-up."""
    global _wake, _quitting
    with _lock:
        _wake = None
        _quitting = True


def alive() -> int:
    """How many counted threads (and holds) are alive now."""
    with _lock:
        return _alive


def _began() -> None:
    global _alive, _paused
    with _lock:
        _alive += 1
        if _wake is not None and not _paused and gc.isenabled():
            # Switching it off is a flag, safe from any thread. Nothing is
            # collected here: this may be the worker's thread.
            gc.disable()
            _paused = True


def _ended() -> None:
    global _alive, _paused
    with _lock:
        _alive -= 1
        if _alive or not _paused:
            return
        if _wake is None:
            if not _quitting:
                # The GUI stopped pausing meanwhile: nobody would wake it.
                _paused = False
                gc.enable()
            return
        # Under the lock, so `stop_waking` is a barrier: the wake-up only
        # posts to the GUI thread, and never comes back here.
        try:
            _wake()
        except Exception:  # noqa: BLE001 - the GUI is gone (a closing app)
            pass


def resume_collector() -> bool:
    """On the GUI thread: if nothing counted is alive and the collector was
    paused here, collect now, on this thread, and switch it back on.
    Whether it did.

    The young generations only: that is what the pause held back, and it
    resets the counts, so the collector doesn't start again on the next
    thread that allocates. A full collection also walks every long-lived
    object (0.2 s at the end of the test run, after every burst of threads,
    which is a hitch a turn on the GUI thread); the collector's own
    schedule does that, as it always has."""
    global _paused
    with _lock:
        if _alive or not _paused:
            return False
    # Still off for every other thread while this one collects.
    gc.collect(1)
    with _lock:
        if _alive or not _paused:
            return False  # a thread began meanwhile: its end wakes us again
        _paused = False
        gc.enable()
    return True


def collect_young() -> bool:
    """On the GUI thread, while the collector is paused: the young
    generations collected, once as many objects have piled up as would have
    started a collection with it on. Whether it collected.

    Every job's thread pauses it now, and a picture can take twenty minutes:
    without this the window's own garbage waited all that time. The oldest
    generation waits for the pause to end, under the collector's own
    schedule (`resume_collector`)."""
    with _lock:
        if not _paused:
            return False
    young, older, _ = gc.get_count()
    first, second, _ = gc.get_threshold()
    if first <= 0 or young <= first:
        return False
    gc.collect(1 if older >= second else 0)
    return True


# The threads let go of (`let_go_of`), by ident: whatever they still write
# is dropped (storage/atomic.py asks `let_go_here`).
_let_go: set[int] = set()


def let_go_of(ident: int | None) -> None:
    """The thread `ident` is let go of: a job a Stop or a Close couldn't end
    in time, left to finish (or to the process's end) on its own. Nothing it
    writes from now on reaches the disk, so nothing it brings back is saved."""
    if ident is not None:
        with _lock:
            _let_go.add(ident)


def let_go_here() -> bool:
    """Whether the thread asking has been let go of."""
    return threading.get_ident() in _let_go


def forget_let_go(ident: int | None) -> None:
    """The thread `ident` has ended: its ident may be another's next."""
    with _lock:
        _let_go.discard(ident)


class BackgroundThread(threading.Thread):
    """A `threading.Thread` that is counted while it lives (see the module's
    note). Built and used exactly as one."""

    def __init__(
        self,
        target: Callable[..., object] | None = None,
        name: str | None = None,
        args: Iterable[Any] = (),
        kwargs: Mapping[str, Any] | None = None,
        *,
        daemon: bool | None = True,
    ) -> None:
        super().__init__(target=target, name=name, args=args, kwargs=kwargs, daemon=daemon)
        self._counted = False

    def start(self) -> None:
        _began()
        self._counted = True
        try:
            super().start()
        except BaseException:
            self._counted = False
            _ended()
            raise

    def run(self) -> None:
        try:
            super().run()
        finally:
            if self._counted:
                self._counted = False
                _ended()


def hold() -> None:
    """Counted as one thread until `release`: for threads something else
    starts and ends (a pool's, a QThread's run of them)."""
    _began()


def release() -> None:
    _ended()


@contextmanager
def holding() -> Iterator[None]:
    """`hold` for as long as the block runs."""
    hold()
    try:
        yield
    finally:
        release()


class Stopped(Exception):
    """A pool's `map` gave up waiting: its `stopped` said so."""


# How often a `map` told how to know it is stopped looks.
STOP_POLL_SECONDS = 0.1


class Pool:
    """A pool of worker threads, as `ThreadPoolExecutor` is for what the app
    asks of one (`submit`, `map`, `shutdown`), whose threads are daemons.

    A `ThreadPoolExecutor`'s threads are not, and Python joins each of them,
    and every task still queued, as the interpreter ends, whoever made the
    pool and however it was shut down: a window closed during an attestation
    (Tinfoil's, Chutes', a speed test's) left the process behind it, waiting
    with no limit on a fetch nobody wanted any more and still holding the
    data folder's lock, so the next start said SealedLore was already
    running. These are left to the process's end instead, as every other
    plain thread of the app's is.

    Counted as one thread (`hold`) from the pool's making until it has been
    shut down and the last of its threads has ended, however long after that
    is: a pool let go of (`shutdown(wait=False)`) keeps the collector paused
    while its threads still run."""

    def __init__(self, max_workers: int) -> None:
        self._most = max(1, max_workers)
        self._queue: queue.SimpleQueue = queue.SimpleQueue()
        self._lock = threading.Lock()
        self._workers: list[threading.Thread] = []
        self._live = 0
        self._shut = False
        hold()
        self._held = True

    def submit(self, fn: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Future:
        future: Future = Future()
        with self._lock:
            if self._shut:
                raise RuntimeError("cannot schedule new futures after shutdown")
            self._queue.put((future, fn, args, kwargs))
            if len(self._workers) < self._most:
                worker = threading.Thread(target=self._work, name="pool", daemon=True)
                self._workers.append(worker)
                self._live += 1
                worker.start()
        return future

    def map(
        self,
        fn: Callable[..., Any],
        *iterables: Iterable[Any],
        stopped: Callable[[], bool] | None = None,
    ) -> Iterator[Any]:
        """As `Executor.map`: every call submitted at once, the results in
        order, the first failure raised where it comes. `stopped`, asked
        every STOP_POLL_SECONDS while a result is waited for, raises
        `Stopped` when it says so; the calls not begun are cancelled."""
        futures = [self.submit(fn, *args) for args in zip(*iterables, strict=False)]

        def results() -> Iterator[Any]:
            try:
                for future in futures:
                    if stopped is not None:
                        # Not result(timeout): the call's own TimeoutError
                        # (a socket's) would read as the wait's.
                        while not wait([future], STOP_POLL_SECONDS).done:
                            if stopped():
                                raise Stopped()
                    yield future.result()
            finally:
                for future in futures:
                    future.cancel()

        return results()

    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
        """No more work; `cancel_futures`, nor what is queued and not begun.
        `wait`: until every thread has ended. Without it, a thread still at
        work is left to finish (or to the process's end)."""
        with self._lock:
            if not self._shut:
                self._shut = True
                if cancel_futures:
                    while True:
                        try:
                            item = self._queue.get_nowait()
                        except queue.Empty:
                            break
                        if item is not None:
                            item[0].cancel()
                for _ in self._workers:
                    self._queue.put(None)
            workers = list(self._workers)
            idle = self._live == 0
        if idle:
            self._let_go()
        if wait:
            for worker in workers:
                worker.join()

    def _work(self) -> None:
        try:
            while True:
                item = self._queue.get()
                if item is None:
                    return
                future, fn, args, kwargs = item
                del item
                if not future.set_running_or_notify_cancel():
                    continue
                try:
                    result = fn(*args, **kwargs)
                except BaseException as exc:  # noqa: BLE001 - handed to whoever waits
                    future.set_exception(exc)
                else:
                    future.set_result(result)
                del future, fn, args, kwargs
        finally:
            with self._lock:
                self._live -= 1
                last = self._shut and self._live == 0
            if last:
                self._let_go()

    def _let_go(self) -> None:
        with self._lock:
            if not self._held:
                return
            self._held = False
        release()


@contextmanager
def thread_pool(max_workers: int) -> Iterator[Pool]:
    """A `Pool` of daemon threads, counted as one thread. Left normally, the
    block waits for the pool's work to end; left by an exception (a Stop, a
    deadline), it waits for nothing: what hasn't begun is cancelled, and what
    has is left to end on its own, its result unused."""
    pool = Pool(max_workers)
    try:
        yield pool
    except BaseException:
        pool.shutdown(wait=False, cancel_futures=True)
        raise
    pool.shutdown(wait=True)
