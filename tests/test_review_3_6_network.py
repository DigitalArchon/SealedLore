"""What the review of 3.6.0rc2 found in the network code (Dec 2026), a test or
more a fault: each fails on 676fa5c but where it says it is a guard. Every
server is a stand-in on this computer, or a transport made here."""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from sealedlore import threads
from sealedlore.models.config import ProviderConfig
from sealedlore.providers import tee as tee_module
from sealedlore.providers.base import ProviderError, StreamCancelled
from sealedlore.providers.chutes_provider import ChutesE2EEProvider
from sealedlore.providers.http import make_client
from sealedlore.providers.tee import (
    REATTEST_SECONDS,
    TIMED_OUT,
    TeeClient,
    TeeRefused,
    unreached,
)
from tests.test_private import build, enter

# --- servers on this computer ---------------------------------------------------------


class Raw:
    """A loopback server that takes a request and then says nothing, or, with
    `drip`, begins an answer and sends it a byte at a time, a byte every
    `drip` seconds, for as long as anyone reads it. `first` answers a request
    whole ((status, body)), or gives None for one to be treated so."""

    def __init__(
        self, drip: float | None = None, first: Callable[[bytes], tuple | None] | None = None
    ) -> None:
        self._listening = socket.socket()
        self._listening.bind(("127.0.0.1", 0))
        self._listening.listen(16)
        self._over = threading.Event()
        # Requests left without a whole answer.
        self.asked = 0
        self._drip = drip
        self._first = first or (lambda _request: None)
        self.url = f"http://127.0.0.1:{self._listening.getsockname()[1]}/v1"
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                came, _ = self._listening.accept()
            except OSError:
                return
            threading.Thread(target=self._answer, args=(came,), daemon=True).start()

    def _answer(self, came: socket.socket) -> None:
        with came:
            try:
                while request := came.recv(65536):
                    whole = self._first(request)
                    if whole is None:
                        break
                    status, body = whole
                    came.sendall(
                        f"HTTP/1.1 {status} .\r\nContent-Type: application/json\r\n"
                        f"Content-Length: {len(body)}\r\n\r\n".encode()
                        + body
                    )
                else:
                    return
                self.asked += 1
                if self._drip is None:
                    self._over.wait(60)
                    return
                came.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 100000\r\n\r\n")
                while not self._over.wait(self._drip):
                    came.sendall(b" ")
            except OSError:
                pass  # the client let go

    def close(self) -> None:
        self._over.set()
        self._listening.close()


@pytest.fixture
def servers() -> Iterator[list]:
    """What a test made, closed after it; and no thread of the app's left."""
    made: list = []
    yield made
    for server in made:
        server.close()
    wait_for(lambda: threads.alive() == 0)


def wait_for(condition: Callable[[], object], seconds: float = 10.0) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "it never came"
        time.sleep(0.01)


def on_a_thread(work: Callable[[], object]) -> tuple[threading.Thread, list]:
    """`work()` on a thread, and what it raised."""
    raised: list = []

    def run() -> None:
        try:
            work()
        except BaseException as exc:  # noqa: BLE001 - handed to the test
            raised.append(exc)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, raised


# --- N5 and N6: a Stop during a TEE model's check, on a connection already used --------


def test_a_stop_reaches_a_replys_record_asked_for_a_second_time(servers):
    """The record isn't ready at first: asked for again, on the connection
    kept from the first asking, it was out of Stop's reach for 30 seconds."""
    asked: list[bytes] = []

    def first(request: bytes) -> tuple | None:
        asked.append(request)
        return (404, b"{}") if len(asked) == 1 else None

    servers.append(Raw(first=first))
    tee = TeeClient(servers[-1].url, "k", "TEE/m")
    tee._base = tee.base_url
    tee.signers = frozenset({"0x1"})
    stop = threading.Event()
    thread, raised = on_a_thread(lambda: tee.check("r", receipt_id="r", stop=stop))
    wait_for(lambda: servers[-1].asked)
    pressed = time.monotonic()
    stop.set()
    thread.join(20)
    assert time.monotonic() - pressed < 3
    assert [type(exc) for exc in raised] == [StreamCancelled]
    tee.close()


@pytest.mark.parametrize("wait", [0.0, 0.05, 0.12])
def test_a_stop_while_a_tee_model_is_attested_again_is_a_stop(tmp_path: Path, servers, wait: float):
    """Pressed while the enclave was being attested again, Stop left the scene
    saying it was "still being attested" (its request on a kept connection), or
    that the attestation couldn't be done: "stopped"."""

    def first(request: bytes) -> tuple | None:
        # What nano-gpt says of a model only Chutes serves; then nothing.
        return (400, b"{}") if b"report=aci" in request else None

    servers.append(Raw(first=first))
    session, _main, _held = build(tmp_path)
    enter(session)
    clock = [1000.0]
    tee = TeeClient(servers[-1].url, "k", "TEE/x", clock=lambda: clock[0])
    tee.attested_at = clock[0]
    session.private_tee = tee
    clock[0] += REATTEST_SECONDS
    thread, raised = on_a_thread(lambda: session._attest_again(tee))
    wait_for(lambda: servers[-1].asked)
    time.sleep(wait)
    session.private_provider.cancel()
    thread.join(5)
    assert [type(exc) for exc in raised] == [StreamCancelled]
    wait_for(lambda: not session.tee_attesting, 3)
    assert session.tee_block is None and session.take_reattestation() is None
    assert tee.due(), "and the next request attests it"
    tee.close()


def test_an_attestation_stopped_by_whatever_that_raised_is_a_stop(tmp_path: Path):
    """The Stop shuts the attestation's request down, and what that reads as is
    chance: a broken connection, half an answer that is no JSON."""

    class Broken:
        model, attested_at, stopped = "TEE/x", None, None

        def due(self) -> bool:
            return True

        def attest(self):
            session.private_provider.cancel()
            raise ValueError("half an answer")

    session, _main, _held = build(tmp_path)
    enter(session)
    session.private_tee = tee = Broken()
    with pytest.raises(StreamCancelled):
        session._attest_again(tee)
    assert session.tee_block is None and session.take_reattestation() is None


# --- N9: an attestation's time holds however an answer is sent -------------------------

DRIP = 0.05


def drips(servers: list) -> str:
    servers.append(Raw(DRIP))
    return servers[-1].url


def seconds(work: Callable[[], object]) -> tuple[float, BaseException | None]:
    """How long `work` took, and what it raised."""
    began = time.monotonic()
    try:
        work()
    except Exception as exc:  # noqa: BLE001 - looked at by the test
        return time.monotonic() - began, exc
    return time.monotonic() - began, None


def test_an_attestation_whose_answer_drips_is_over_at_its_limit(servers, monkeypatch):
    """The limit was each read's, so an answer sent a little at a time kept the
    window "checking…" for as long as it lasted."""
    monkeypatch.setattr(tee_module, "ATTEMPT_SECONDS", 1.0)
    tee = TeeClient(drips(servers), "k", "TEE/x")
    took, exc = seconds(tee.attest)
    assert took < 4
    assert isinstance(exc, TeeRefused) and unreached(exc) == TIMED_OUT, exc
    assert tee.due()
    tee.close()


@pytest.mark.parametrize("whose", ["Intel", "NVIDIA", "NVIDIA's keys"])
def test_intels_and_nvidias_answers_are_held_to_it_too(servers, monkeypatch, whose: str):
    """Their fetches cut short by the limit read as a service out of reach,
    which makes an attestation partial: out of time, it isn't one at all."""
    url = drips(servers)
    monkeypatch.setattr(tee_module, "ATTEMPT_SECONDS", 0.6)

    def fetches(*args, **_kwargs):
        args[-1].get(url, timeout=30)

    if whose == "NVIDIA's keys":
        monkeypatch.setattr(TeeClient, "_nras_answer", lambda self, payload: {})
    monkeypatch.setattr(tee_module, "NRAS_URL", url)
    tee = TeeClient(url, "k", "TEE/x", intel=fetches, nvidia=fetches)
    check = tee_module._Checks("")
    gpus = {"evidence_list": ["evidence"]}

    def attesting() -> None:
        if whose == "Intel":
            tee._check_quote(b"", check)
        else:
            tee._check_gpus(gpus, "n", check, "")

    with tee.attempt(time.monotonic() + 0.6):
        took, exc = seconds(attesting)
    assert took < 4
    assert isinstance(exc, ProviderError) and check.shortfalls == []
    # And a Stop reaches them.
    stop = threading.Event()
    tee.stopped = stop.is_set
    with tee.attempt(time.monotonic() + 60):
        threading.Timer(0.3, stop.set).start()
        took, exc = seconds(attesting)
    assert took < 3 and isinstance(exc, StreamCancelled)
    tee.close()


def test_a_replys_record_that_drips_is_given_up(servers, monkeypatch):
    """Looked up after each reply, on the reply's own thread."""
    monkeypatch.setattr(tee_module, "TIMEOUT_SECONDS", 0.6)
    monkeypatch.setattr(tee_module, "SESSION_RECORDS", drips(servers) + "/")
    tee = TeeClient(servers[-1].url, "k", "TEE/m")
    tee._base = tee.base_url
    tee.signers = frozenset({"0x1"})
    took, exc = seconds(lambda: tee.check("r", receipt_id="r"))
    assert took < 4 and isinstance(exc, ProviderError)
    session = "a" * 64
    receipt = {"event_log": [{"type": "upstream.verified", "session_id": session}]}
    took, _exc = seconds(lambda: tee.served_by(receipt))
    assert took < 4
    monkeypatch.setattr(tee_module, "TIMEOUT_SECONDS", 60.0)
    stop = threading.Event()
    threading.Timer(0.3, stop.set).start()
    began = time.monotonic()
    assert "stopped" in tee.served_by(receipt, stop=stop).note
    assert time.monotonic() - began < 3
    tee.close()


def test_a_record_asked_for_after_a_stop_is_waited_for_a_moment(servers):
    servers.append(Raw())
    tee = TeeClient(servers[-1].url, "k", "TEE/m")
    tee._base = tee.base_url
    tee.signers = frozenset({"0x1"})
    stop = threading.Event()
    stop.set()
    took, exc = seconds(lambda: tee.check("r", receipt_id="r", stop=stop))
    assert took < 8 and isinstance(exc, ProviderError)
    tee.close()


def test_what_chutes_answers_is_held_to_its_limit(servers):
    """Its lists, its instances and their evidence: each request's timeout was
    each read's alone."""
    chutes = ChutesE2EEProvider(
        ProviderConfig(name="Chutes", base_url="https://llm.chutes.ai/v1", api_key="k")
    )
    url = drips(servers)
    with make_client(url) as client:
        took, exc = seconds(lambda: chutes._request(client, "GET", url, timeout=0.6))
    assert took < 4 and isinstance(exc, ProviderError)
    # A Stop still reaches it.
    with make_client(url) as client:
        threading.Timer(0.3, chutes.cancel).start()
        took, exc = seconds(lambda: chutes._request(client, "GET", url, timeout=60))
    assert took < 3 and isinstance(exc, StreamCancelled)
    chutes.close()
