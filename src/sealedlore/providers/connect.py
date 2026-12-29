"""A connection a Stop can end while it is still being opened.

A Stop ends a request by shutting its socket down (`http.traced_socket`), and
there is none to shut down before the connection has opened: a name being
looked up (nothing can interrupt the system's own lookup), an address that
answers nothing (a VPN that is down, a machine switched off: some two
minutes on Linux), a server that never finishes TLS's handshake. Stop did
nothing until that failed by itself, and the job, and the window with it,
waited for it.

So each of those steps runs on a thread of its own (`StoppableBackend`, which
`http.make_client` gives every client it builds), and the request waits for
it no longer than until a Stop. Left behind, the step ends by itself, and a
connection that does open then is closed, with nothing sent on it. What
stands for it meanwhile, wherever the request's socket is kept for a Stop, is
an `Opening`, shut down as a socket is.

The request and its Stop meet through httpcore's trace, as they do for the
socket: httpcore says "….started" on the request's own thread just before it
has the backend open the connection, and `traced_socket` answers that with
the `Opening` the backend then takes.
"""

from __future__ import annotations

import socket
import threading
from collections.abc import Callable
from typing import Any

import httpcore
import httpx

from sealedlore.threads import BackgroundThread

# A connect timeout is for each address of a host, tried one after another, and
# nothing limits the lookup before them. However those go, a request nobody
# stops waits for this many addresses, and this long over, at most.
_ADDRESSES = 4
_LOOKUP_SECONDS = 30.0

_STARTED = (".connect_tcp.started", ".start_tls.started")
_ENDED = (
    ".connect_tcp.complete",
    ".connect_tcp.failed",
    ".start_tls.complete",
    ".start_tls.failed",
)

_here = threading.local()


class Opening:
    """A connection being opened, as whatever keeps a request's socket for a
    Stop keeps it: `shutdown` ends the wait for it, whether or not that has
    begun."""

    def __init__(self) -> None:
        self.stopped = False
        self._over = threading.Event()

    def shutdown(self, _how: int = socket.SHUT_RDWR) -> None:
        self.stopped = True
        self._over.set()

    def close(self) -> None:
        self.shutdown()

    def ended(self) -> None:
        self._over.set()

    def wait(self, seconds: float | None) -> None:
        self._over.wait(seconds)


def traced_opening(event_name: str, info: dict[str, Any]) -> Opening | None:
    """For `http.traced_socket`: what stands for the connection this trace
    event says is about to be opened, on the thread asking; the same one for
    everything that watches the request."""
    if event_name.endswith(_ENDED):
        _here.next = None
    if not event_name.endswith(_STARTED):
        return None
    held = getattr(_here, "next", None)
    if held is None or held[0] is not info:
        held = _here.next = (info, Opening())
    return held[1]


def _opened(
    step: Callable[[], httpcore.NetworkStream],
    seconds: float | None,
    let_go: Callable[[], None] = lambda: None,
) -> httpcore.NetworkStream:
    """What `step` opens, waited for until a Stop, or `seconds`: then
    `let_go`, and whatever it opens after that is closed."""
    held, _here.next = getattr(_here, "next", None), None
    opening = held[1] if held is not None else Opening()
    lock = threading.Lock()
    done: list[tuple[httpcore.NetworkStream | None, BaseException | None]] = []
    left = False

    def run() -> None:
        stream, failed = None, None
        try:
            stream = step()
        except BaseException as exc:  # noqa: BLE001 - raised where it is waited for
            failed = exc
        with lock:
            done.append((stream, failed))
            unwanted = left
        opening.ended()
        if unwanted and stream is not None:
            stream.close()

    if not opening.stopped:
        BackgroundThread(target=run, name="connect").start()
        opening.wait(seconds)
    with lock:
        left = opening.stopped or not done
        stream, failed = done[0] if done else (None, None)
    if left:
        let_go()
        if stream is not None:
            stream.close()
        if opening.stopped:
            raise httpcore.ConnectError("stopped while connecting")
        raise httpcore.ConnectTimeout("timed out while connecting")
    if failed is not None:
        raise failed
    assert stream is not None
    return _Stream(stream)


class _Stream(httpcore.NetworkStream):
    """An open connection, whose TLS, begun on it, a Stop can end too."""

    def __init__(self, stream: httpcore.NetworkStream) -> None:
        self._stream = stream

    def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        return self._stream.read(max_bytes, timeout)

    def write(self, buffer: bytes, timeout: float | None = None) -> None:
        self._stream.write(buffer, timeout)

    def close(self) -> None:
        self._stream.close()

    def get_extra_info(self, info: str) -> Any:
        return self._stream.get_extra_info(info)

    def start_tls(
        self, ssl_context: Any, server_hostname: str | None = None, timeout: float | None = None
    ) -> httpcore.NetworkStream:
        # The handshake takes the socket over (the one here is detached), so
        # another handle on the connection is what ends one let go of.
        sock = self._stream.get_extra_info("socket")
        try:
            handle = sock.dup()
        except (AttributeError, NotImplementedError, OSError):
            handle = None  # TLS inside TLS, or no socket: it ends at its timeout

        def let_go() -> None:
            try:
                if handle is not None:
                    handle.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass  # closed by the other end meanwhile

        try:
            return _opened(
                lambda: self._stream.start_tls(ssl_context, server_hostname, timeout),
                timeout,
                let_go,
            )
        finally:
            if handle is not None:
                handle.close()


class StoppableBackend(httpcore.SyncBackend):
    """httpcore's own way to the network, each connection opened on a thread
    of its own for as long as the request waits for it."""

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Any = None,
    ) -> httpcore.NetworkStream:
        connect = super().connect_tcp
        most = None if timeout is None else timeout * _ADDRESSES + _LOOKUP_SECONDS
        return _opened(lambda: connect(host, port, timeout, local_address, socket_options), most)


def make_stoppable(transport: httpx.BaseTransport | None) -> None:
    """Every connection `transport` opens from here on is one a Stop can end:
    httpx's own transports (through a proxy or not), whose pool opens them. httpx
    has no argument for it, so the pool is given it after
    (tests/test_connect.py holds this to the httpx and httpcore in use). Any
    other transport is left as it is."""
    pool = getattr(transport, "_pool", None)
    if pool is not None and hasattr(pool, "_network_backend"):
        pool._network_backend = StoppableBackend()
