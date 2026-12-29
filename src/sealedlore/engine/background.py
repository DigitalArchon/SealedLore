"""The calls background jobs make (chapters, merges, rebuilds, condensed cards):
each given a limit, and all of a job's stopped when the story is left.

A background job calls the model on `detached()` clients of its own, which no
Stop reaches. Each request had only its own timeouts (300 seconds between two
pieces of a stream, the reads after it), so an endpoint that stalled while
trickling, or a retry after a retry, kept the job out with no limit, its
slot taken until the story was closed: no chapter, merge or rebuild could
start again meanwhile. Now each call is cancelled once it has been out for
CALL_SECONDS (`complete_within`: its socket shut down, as Stop shuts a
turn's), which ends the job, and `stop` cancels every call of a job at once
(the story closed, the window quitting).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterable
from typing import Any, TypeVar

from sealedlore.providers.base import ChatRequest, ProviderError, StreamCancelled
from sealedlore.threads import BackgroundThread

# The longest one background call may be out. A chapter took 25-55 seconds
# on Sonnet 4.6 and a reasoning model's ledger up to two minutes (GLM 5.3,
# 101 seconds thinking): ten minutes is a call that is not coming back.
CALL_SECONDS = 10 * 60
# How often a wait looks whether Stop was pressed.
STOP_POLL_SECONDS = 0.1

T = TypeVar("T")


def fetched_within(fetch: Callable[[], T], seconds: float, stopped: Callable[[], bool]) -> T | None:
    """What `fetch()` brings, on a thread of its own, waited for `seconds` at
    most and no longer than a Stop: None when it failed, whatever with, or
    hadn't come by then (what it brings later is dropped). For what a job can
    do without, a list some endpoint publishes: the endpoint decides how long
    it takes and what shape it has, and neither may cost the job."""
    found: list[T] = []
    done = threading.Event()

    def run() -> None:
        try:
            found.append(fetch())
        except Exception:  # noqa: BLE001, S110 - the job goes on without it
            pass
        finally:
            done.set()

    BackgroundThread(target=run, name="fetch").start()
    until = time.monotonic() + seconds
    while not done.is_set() and not stopped():
        left = until - time.monotonic()
        if left <= 0:
            break
        done.wait(min(left, STOP_POLL_SECONDS))
    return found[0] if done.is_set() and found else None


def complete_within(client: Any, request: ChatRequest, seconds: float | None = None):
    """`client.complete(request)`, cancelled once it has been out `seconds`
    (CALL_SECONDS): a ProviderError saying so. A client without `cancel` (a
    test's stand-in) is only waited for."""
    seconds = CALL_SECONDS if seconds is None else seconds
    cancel = getattr(client, "cancel", None)
    if not callable(cancel):
        return client.complete(request)
    done = threading.Event()
    timed_out: list[bool] = []

    def watch() -> None:
        if not done.wait(seconds):
            timed_out.append(True)
            cancel()

    BackgroundThread(target=watch, name="call-limit").start()
    try:
        return client.complete(request)
    except StreamCancelled as exc:
        if timed_out:
            raise ProviderError(
                f"no reply within {seconds / 60:g} minutes: the call was stopped"
            ) from exc
        raise
    finally:
        done.set()


def stop(clients: Iterable[Any]) -> None:
    """Every call of a job's clients ended now, and any it would make after."""
    for client in list(clients):
        cancel = getattr(client, "cancel", None)
        if callable(cancel):
            try:
                cancel()
            except Exception:  # noqa: BLE001, S110 - stopping is best effort
                pass
