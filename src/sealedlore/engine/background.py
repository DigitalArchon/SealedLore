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
from collections.abc import Iterable
from typing import Any

from sealedlore.providers.base import ChatRequest, ProviderError, StreamCancelled
from sealedlore.threads import BackgroundThread

# The longest one background call may be out. A chapter took 25-55 seconds
# on Sonnet 4.6 and a reasoning model's ledger up to two minutes (GLM 5.3,
# 101 seconds thinking): ten minutes is a call that is not coming back.
CALL_SECONDS = 10 * 60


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
