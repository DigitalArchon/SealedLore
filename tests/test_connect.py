"""Stop ends a request that is still connecting (providers/connect.py), whichever
client makes it and whichever way the Stop reaches it. Loopback only."""

from __future__ import annotations

import socket
import ssl
import sys
import threading
import time
from collections.abc import Iterator

import httpx
import pytest

from sealedlore.models.config import EmbeddingProviderConfig
from sealedlore.providers.base import ProviderError, StreamCancelled
from sealedlore.providers.embeddings import OpenAICompatibleEmbeddings
from sealedlore.providers.http import get_within, make_client
from sealedlore.providers.media_http import MediaHttp
from tests.test_cancel import provider_at, request

# As long as a stand-in for something that never answers holds a request nobody ends.
STUCK = 6.0
# More than any Stop may take, on a busy machine too.
AT_ONCE = 2.5


@pytest.fixture
def lookup(monkeypatch) -> Iterator[threading.Event]:
    """A name whose lookup hangs until the event: then it is this computer's."""
    found = threading.Event()
    found.asked = threading.Event()  # set once a lookup of it has begun
    real = socket.getaddrinfo

    def getaddrinfo(host, *args, **kwargs):
        if host not in ("slow.example", b"slow.example"):
            return real(host, *args, **kwargs)
        found.asked.set()
        found.wait(STUCK)
        return real("127.0.0.1", *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    yield found
    found.set()


@pytest.fixture
def silent() -> Iterator[str]:
    """A server whose connections are never taken: its queue is full, and Linux drops
    what comes after, as a machine that is switched off answers nothing."""
    if sys.platform != "linux":
        pytest.skip("a full queue refuses a connection here")
    listener = socket.create_server(("127.0.0.1", 0), backlog=0)
    waiting = []
    for _ in range(4):
        sock = socket.socket()
        sock.setblocking(False)
        sock.connect_ex(listener.getsockname())
        waiting.append(sock)
    yield f"http://127.0.0.1:{listener.getsockname()[1]}"
    for sock in (*waiting, listener):
        sock.close()


def _stopped(ask, stop, begun: threading.Event | None = None) -> tuple[object, float]:
    """What `ask` raised, and how long after `stop` it did: pressed once what
    is to be stopped has `begun`. Pressed after 0.3 s whatever had, it came
    before a busy machine had made its client, and nothing was ever stopped."""
    raised: list[object] = []

    def run() -> None:
        try:
            ask()
        except Exception as exc:  # noqa: BLE001 - whatever it is, it is looked at
            raised.append(exc)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    if begun is not None:
        assert begun.wait(STUCK), "it never began"
    else:
        time.sleep(0.3)
    assert thread.is_alive(), f"it was to be connecting still: {raised}"
    began = time.monotonic()
    stop()
    thread.join(STUCK * 3)
    return raised[0], time.monotonic() - began


def _by_the_chats_client(url: str):
    provider = provider_at(url)
    return lambda: list(provider.stream(request())), provider.cancel


def _by_the_pictures_client(url: str):
    client = MediaHttp(url, "k", timeout_seconds=30)
    return lambda: client.request("GET", url + "/v1/x"), client.cancel


def _by_a_pictures_request_held_to_a_time(url: str):
    # Two watch the one request: its own Stop, and the time it has in all.
    client = MediaHttp(url, "k", timeout_seconds=30)
    return lambda: client.request("GET", url + "/v1/x", seconds=60), client.cancel


def _by_a_lists_fetch(url: str):
    pressed = threading.Event()
    client = make_client(url, timeout=30)
    return lambda: get_within(client, url, stopped=pressed.is_set), pressed.set


def _by_the_embeddings_client(url: str):
    pressed = threading.Event()
    client = OpenAICompatibleEmbeddings(
        EmbeddingProviderConfig(base_url=url, api_key="k", model="m")
    )
    return lambda: client.embed(["a door"], stopped=pressed.is_set), pressed.set


WAYS = (
    _by_the_chats_client,
    _by_the_pictures_client,
    _by_a_pictures_request_held_to_a_time,
    _by_a_lists_fetch,
    _by_the_embeddings_client,
)


@pytest.mark.parametrize("way", WAYS)
def test_a_stop_doesnt_wait_for_a_name_being_looked_up(way, lookup):
    raised, took = _stopped(*way("https://slow.example"), begun=lookup.asked)
    assert isinstance(raised, StreamCancelled) and took < AT_ONCE


@pytest.mark.parametrize("way", WAYS)
def test_a_stop_doesnt_wait_for_a_server_that_answers_nothing(way, silent):
    raised, took = _stopped(*way(silent))
    assert isinstance(raised, StreamCancelled) and took < AT_ONCE


def test_a_stop_pressed_before_it_connects_is_taken_as_it_does(lookup):
    """In the moment between a job's own look and its request."""
    provider = provider_at("https://slow.example")
    began = time.monotonic()
    provider.cancel()
    with pytest.raises(StreamCancelled):
        list(provider.stream(request()))
    assert time.monotonic() - began < AT_ONCE


def test_a_stop_reaches_a_proxy_that_answers_nothing(silent, monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", silent)
    raised, took = _stopped(*_by_the_chats_client("https://endpoint.example"))
    assert isinstance(raised, StreamCancelled) and took < AT_ONCE


def _listening() -> tuple[socket.socket, int]:
    listener = socket.create_server(("127.0.0.1", 0))
    listener.settimeout(STUCK)
    return listener, listener.getsockname()[1]


def _taken_and_read(listener: socket.socket):
    """What the one connection made to `listener` sends until it is closed, once it
    has been; raises what kept it from being. Taken as it comes, on a thread, which
    sets `read.begun` with the first of it."""
    came: list[object] = []
    begun = threading.Event()

    def take() -> None:
        try:
            taken, _ = listener.accept()
            with taken:
                taken.settimeout(STUCK)
                sent = b""
                while piece := taken.recv(65536):
                    sent += piece
                    begun.set()
            came.append(sent)
        except OSError as exc:
            came.append(exc)

    thread = threading.Thread(target=take, daemon=True)
    thread.start()

    def read() -> bytes:
        thread.join(STUCK * 3)
        assert came, "the connection was never closed"
        if isinstance(came[0], OSError):
            raise came[0]
        return came[0]

    read.begun = begun
    return read


def test_a_stop_doesnt_wait_for_tls_that_never_ends_and_its_connection_is_closed(monkeypatch):
    listener, port = _listening()
    read = _taken_and_read(listener)
    try:
        ask, stop = _by_the_chats_client(f"https://127.0.0.1:{port}")
        raised, took = _stopped(ask, stop, begun=read.begun)
        assert isinstance(raised, StreamCancelled) and took < AT_ONCE
        stopped = time.monotonic()
        assert read()  # its hello, then the end of it
        assert time.monotonic() - stopped < AT_ONCE
    finally:
        listener.close()


def test_a_connection_that_opens_after_the_stop_is_closed_with_nothing_sent(lookup):
    listener, port = _listening()
    read = _taken_and_read(listener)
    try:
        ask, stop = _by_the_chats_client(f"https://slow.example:{port}")
        _raised, took = _stopped(ask, stop, begun=lookup.asked)
        assert took < AT_ONCE
        opened = time.monotonic()
        lookup.set()
        assert read() == b""
        assert time.monotonic() - opened < AT_ONCE
    finally:
        listener.close()


def test_the_request_after_a_stopped_one_is_made(lookup):
    """On the same thread: what stood for the stopped one's connection is not the
    next one's."""
    provider = provider_at("https://slow.example")
    threading.Thread(target=lambda: lookup.asked.wait(STUCK) and provider.cancel()).start()
    with pytest.raises(StreamCancelled):
        list(provider.stream(request()))
    listener, port = _listening()

    def answer() -> None:
        taken, _ = listener.accept()
        with taken:
            taken.recv(65536)
            taken.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")

    threading.Thread(target=answer, daemon=True).start()
    try:
        client = MediaHttp(f"http://127.0.0.1:{port}", "k", timeout_seconds=30)
        assert client.request("GET", f"http://127.0.0.1:{port}/x").content == b"ok"
    finally:
        listener.close()


# --- what must stay as it was ---------------------------------------------------------


def test_a_connection_that_fails_says_what_it_said(monkeypatch):
    with socket.create_server(("127.0.0.1", 0)) as gone:
        port = gone.getsockname()[1]
    with (
        make_client("http://127.0.0.1", timeout=5) as client,
        pytest.raises(httpx.ConnectError, match="refused|10061"),
    ):
        client.get(f"http://127.0.0.1:{port}/")
    with pytest.raises(ProviderError) as said:
        list(provider_at(f"http://127.0.0.1:{port}").stream(request()))
    assert not isinstance(said.value, StreamCancelled)


def test_a_connect_timeout_is_still_one(silent):
    with (
        make_client(silent, timeout=0.3) as client,
        pytest.raises(httpx.ConnectTimeout),
    ):
        client.get(silent)


def test_a_server_whose_certificate_isnt_trusted_is_refused_as_before(tmp_path):
    listener, port = _listening()
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(_certificate(tmp_path))

    def serve() -> None:
        taken, _ = listener.accept()
        with taken:
            try:
                context.wrap_socket(taken, server_side=True)
            except (ssl.SSLError, OSError):
                pass  # refused, as it should be

    threading.Thread(target=serve, daemon=True).start()
    try:
        with (
            make_client("https://127.0.0.1", timeout=5) as client,
            pytest.raises(httpx.ConnectError, match="CERTIFICATE_VERIFY_FAILED"),
        ):
            client.get(f"https://127.0.0.1:{port}/")
    finally:
        listener.close()


def _certificate(folder):
    """One nobody signed, with its key, for this computer."""
    import datetime

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    path = folder / "cert.pem"
    path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        + cert.public_bytes(serialization.Encoding.PEM)
    )
    return path


def test_every_way_to_the_network_a_client_has_is_one_a_stop_can_end(monkeypatch):
    """httpx has no argument for it: it is given to the pools of the httpx in use,
    through a proxy or not, and to the one inside a sealed request's transport."""
    from sealedlore.providers.connect import StoppableBackend
    from sealedlore.providers.sealed_ehbp import _sealing_transport

    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    with make_client("https://endpoint.example") as client:
        proxied = [t for t in client._mounts.values() if t is not None]
        assert proxied
        for transport in (client._transport, *proxied):
            assert isinstance(transport._pool._network_backend, StoppableBackend)
    pytest.importorskip("ehbp")
    key = "11" * 32
    for route in (None, "http://127.0.0.1:9"):
        sealing = _sealing_transport(key, route)
        assert isinstance(sealing._inner._pool._network_backend, StoppableBackend)
