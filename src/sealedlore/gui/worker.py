"""Generation on a worker thread.

All API work happens here and reaches the GUI only as signals; no widget is
ever touched off the GUI thread. The worker also owns the session while a
generation is in flight — the window disables the controls that would mutate
story state until `finished` arrives, so there is one writer at a time.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator

from PySide6.QtCore import QObject, Signal, Slot

from sealedlore import threads
from sealedlore.engine.session import PassageDone, SessionNotice
from sealedlore.providers.base import (
    ChatProvider,
    ReasoningDelta,
    StreamCancelled,
    StreamEvent,
    TextDelta,
    error_detail,
)

WorkerEvent = StreamEvent | SessionNotice | PassageDone


def as_job(work: Callable[[], object]) -> Callable[[], Iterator[WorkerEvent]]:
    """`work`, a job that streams nothing (a prompt written whole, an
    embedding), as `GenerationWorker` takes one: it runs on the worker's
    thread when the worker starts it, and yields no events. A decorator:
    `@as_job` over the function handed to the worker."""

    def job() -> Iterator[WorkerEvent]:
        work()
        yield from ()

    return job


class GenerationWorker(QObject):
    text_delta = Signal(str)
    reasoning_delta = Signal(str)
    # Archival and anything else the session does on the way to the response.
    notice = Signal(str)
    # A wait for a read after the passage, which Stop skips, and when it
    # began (`time.monotonic()`): emitted in place of `notice`, so the
    # window can count a long one up (SessionNotice.waiting_since).
    waiting = Signal(str, float)
    # The passage is in; the rest of the job is background reads.
    passage_done = Signal()
    failed = Signal(str)
    finished = Signal()

    def __init__(
        self,
        start: Callable[[], Iterator[WorkerEvent]],
        *,
        provider: ChatProvider | None = None,
    ) -> None:
        super().__init__()
        self._start = start
        # Stop cancels the provider's request at once (its cancel()) rather
        # than at the next chunk — which, from a stalled connection, a slow
        # first token or a job that doesn't stream, could be minutes away.
        self._provider = provider
        self._events: Iterator[WorkerEvent] | None = None
        self._stopping = False
        # The window is closing: this Stop ends the job, whatever a wait the
        # session would otherwise skip and go on from.
        self._for_good = False
        # Stop landed before the job began: nothing was sent, nothing was
        # written, and the window puts the turn back where it was typed.
        self.never_ran = False
        # Let go of (`let_go`): what it writes from then on is dropped. The
        # thread it runs on, by ident, once it has begun, and whether it has
        # ended, under the lock, so the ident is never let go of once it may
        # be another thread's.
        self._lock = threading.Lock()
        self._ident: int | None = None
        self._ended = False
        self._let_go = False

    @Slot()
    def run(self) -> None:
        with self._lock:
            self._ident = threading.get_ident()
            if self._let_go:
                threads.let_go_of(self._ident)
        try:
            if self._provider is not None:
                # A cancel left over from an earlier job mustn't stop this one;
                # one for this job may already have come, so check after.
                self._provider.reset_cancel()
                if self._stopping:
                    self.never_ran = True
                    return
            self._events = self._start()
            for event in self._events:
                if isinstance(event, TextDelta):
                    self.text_delta.emit(event.text)
                elif isinstance(event, ReasoningDelta):
                    self.reasoning_delta.emit(event.text)
                elif isinstance(event, SessionNotice):
                    if event.stop_taken and not self._for_good:
                        # The Stop skipped a wait and the session goes on from
                        # it (the characters' answers to the author's turn):
                        # used up there, it isn't this job's to end on. Not
                        # so the Stop of a window that is closing: taken for a
                        # skip, the passage and its reads were then asked for
                        # and paid, and the window stayed until they were in.
                        self._stopping = False
                    if event.waiting_since is not None:
                        self.waiting.emit(event.text, event.waiting_since)
                    else:
                        self.notice.emit(event.text)
                elif isinstance(event, PassageDone):
                    self.passage_done.emit()
                if self._stopping:
                    break
        except StreamCancelled:
            pass  # the author pressed Stop; the partial text is already kept
        except Exception as exc:  # surfaced in the UI rather than killing the thread
            self.failed.emit(error_detail(exc))
        finally:
            self._close()
            self.finished.emit()
            with self._lock:
                self._ended = True
                if self._let_go:
                    threads.forget_let_go(self._ident)

    @property
    def stopping(self) -> bool:
        """Whether Stop has been pressed for this job (a job that waits on
        something other than its stream polls this)."""
        return self._stopping

    @Slot()
    def stop(self, for_good: bool = False) -> None:
        """End the stream now. The partial text is kept (§8.1).

        Called on the GUI thread; the cancel only shuts the socket down, and
        the worker's own thread sees the stream end and cleans up.
        `for_good` is the closing window's: no wait takes it for a skip.
        """
        self._stopping = True
        if for_good:
            self._for_good = True
        if self._provider is not None:
            self._provider.cancel()

    def let_go(self) -> None:
        """A Stop or a Close it couldn't take in time (gui/workers.let_go): it
        is stopped, left to end on its own, and nothing it writes from now on
        reaches the disk (`threads.let_go_of`), its partial text included."""
        self.stop(for_good=True)
        with self._lock:
            if self._ended:
                return
            self._let_go = True
            threads.let_go_of(self._ident)

    def _close(self) -> None:
        # Closing the generator runs the session's finalizer, which writes the
        # partial text to a node and saves. Without this the node would only
        # appear whenever the generator happened to be collected.
        if self._events is not None:
            events, self._events = self._events, None
            close = getattr(events, "close", None)
            if close is not None:
                close()
