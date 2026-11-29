"""Nothing waits without a limit, and quitting always ends the app.

The rule for every public DA app (Nov 2026): nothing that can wait goes on
the GUI thread without a short, fixed limit; every wait has one; a Stop or a
Close gives control back within seconds, letting go of what can't be ended,
whose results are then neither used nor saved; and quitting ends the
process, whatever is still at work. These are the engine's and the
storage's parts; tests/test_never_freeze_gui.py has the window's.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from sealedlore import threads
from sealedlore.threads import Stopped, thread_pool

SRC = Path(__file__).resolve().parents[1] / "src"


def _run_python(code: str, *, timeout: float = 60.0, env: dict | None = None) -> str:
    """`code` in a Python of its own, which must end by itself in `timeout`
    seconds; what it printed."""
    environment = {
        **os.environ,
        "PYTHONPATH": str(SRC),
        "QT_QPA_PLATFORM": "offscreen",
        **(env or {}),
    }
    try:
        done = subprocess.run(
            [sys.executable, "-c", textwrap.dedent(code)],
            capture_output=True,
            text=True,
            timeout=timeout,
            env=environment,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired as exc:
        raise AssertionError(f"the process didn't end within {timeout:g} s") from exc
    assert done.returncode == 0, done.stderr
    return done.stdout


# --- pools of daemon threads ------------------------------------------------------------


def test_a_pool_left_by_an_exception_waits_for_nothing():
    gate = threading.Event()
    began = time.monotonic()
    with pytest.raises(RuntimeError, match="given up"):
        with thread_pool(2) as pool:
            pool.submit(gate.wait, 30)
            raise RuntimeError("given up")
    assert time.monotonic() - began < 2
    gate.set()


def test_a_pools_threads_are_daemons_and_counted_until_the_last_ends():
    gate = threading.Event()
    seen: list[bool] = []
    before = threads.alive()
    with pytest.raises(RuntimeError):
        with thread_pool(1) as pool:
            pool.submit(lambda: seen.append(threading.current_thread().daemon) or gate.wait(30))
            deadline = time.monotonic() + 5
            while not seen and time.monotonic() < deadline:
                time.sleep(0.01)
            raise RuntimeError("left")
    assert seen == [True]
    assert threads.alive() == before + 1, "a pool let go of is counted while its thread works"
    gate.set()
    deadline = time.monotonic() + 5
    while threads.alive() > before and time.monotonic() < deadline:
        time.sleep(0.01)
    assert threads.alive() == before
    threads.resume_collector()


def test_a_stopped_map_gives_up_the_wait():
    gate = threading.Event()
    stop = threading.Event()
    threading.Timer(0.2, stop.set).start()
    began = time.monotonic()
    with pytest.raises(Stopped):
        with thread_pool(2) as pool:
            list(pool.map(lambda _: gate.wait(30), range(2), stopped=stop.is_set))
    assert time.monotonic() - began < 2
    gate.set()


def test_a_calls_own_timeout_is_its_failure_not_the_waits():
    """A socket's timeout is a TimeoutError, as a future's wait is: taken for
    the wait's, a stoppable map waited for good."""

    def times_out(_):
        raise TimeoutError("the socket's")

    with pytest.raises(TimeoutError, match="the socket's"):
        with thread_pool(1) as pool:
            list(pool.map(times_out, [1], stopped=lambda: False))


def test_a_process_ends_with_a_pools_thread_still_at_work():
    """A ThreadPoolExecutor's threads are joined as Python ends, however the
    pool was shut down: the window had gone, and the process stayed."""
    printed = _run_python(
        """
        import threading
        from sealedlore.threads import thread_pool

        forever = threading.Event()
        try:
            with thread_pool(2) as pool:
                pool.submit(forever.wait)
                raise RuntimeError("stopped")
        except RuntimeError:
            pass
        print("left")
        """,
        timeout=30,
    )
    assert printed.strip() == "left"
