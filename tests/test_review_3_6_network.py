"""What the review of 3.6.0rc2 found in the network code (Dec 2026), a test or
more a fault: each fails on 676fa5c but where it says it is a guard. Every
server is a stand-in on this computer, or a transport made here."""

from __future__ import annotations

import base64
import errno
import http.server
import json
import socket
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import httpx
import pytest

from sealedlore import threads
from sealedlore.engine import session as session_module
from sealedlore.engine import session_reasoning
from sealedlore.engine import usage as usage_module
from sealedlore.engine.images import ImageRequest, PicturesMissing, run_image_request
from sealedlore.engine.prompt import ContentPart, PromptMessage
from sealedlore.engine.session import StorySession
from sealedlore.engine.tokens import TokenEstimator, fallback_counter
from sealedlore.engine.videos import VideoRequest, submit_video
from sealedlore.ids import utc_now_iso
from sealedlore.models.character import Character
from sealedlore.models.config import (
    Config,
    ModelReasoning,
    ProviderConfig,
    chutes_tee,
    endpoint_service,
    host_of,
    media_api,
    on_nanogpt,
    sealed_service,
)
from sealedlore.models.node import Usage
from sealedlore.models.private import Attestation
from sealedlore.providers import http as http_module
from sealedlore.providers import images as images_module
from sealedlore.providers import make_chat_provider
from sealedlore.providers import streaming as streaming_module
from sealedlore.providers import tee as tee_module
from sealedlore.providers import videos as videos_module
from sealedlore.providers import wavespeed as wavespeed_module
from sealedlore.providers.anthropic import AnthropicProvider
from sealedlore.providers.base import ChatRequest, ProviderError, StreamCancelled
from sealedlore.providers.chutes_catalog import fetch_chutes_models
from sealedlore.providers.chutes_provider import ChutesE2EEProvider
from sealedlore.providers.decisions import DecisionsClient
from sealedlore.providers.endpoints import EndpointsProvider
from sealedlore.providers.http import make_client
from sealedlore.providers.mock import MockChatProvider
from sealedlore.providers.model_hosts import parse_model_hosts
from sealedlore.providers.openai_compat import OpenAICompatibleProvider
from sealedlore.providers.private_catalog import fetch_private_ids
from sealedlore.providers.reasoning_defaults import fetch_reasoning_defaults
from sealedlore.providers.tee import (
    REATTEST_SECONDS,
    TIMED_OUT,
    TeeClient,
    TeeRefused,
    unreached,
)
from sealedlore.providers.tinfoil_direct import Listing
from sealedlore.storage import picture_store
from sealedlore.storage.picture_store import DiskPictures, MemoryPictures
from sealedlore.storage.repository import (
    StoryBundle,
    load_story_bundle,
    read_api_log,
    save_story_bundle,
)
from tests import test_chutes_provider as chutes_tests
from tests import test_private_mode as private_tests
from tests import test_tee as tee_tests
from tests.test_chat import chat_session, say
from tests.test_looks import pick_reply, with_pictures
from tests.test_private import _long_scene, build, enter, play
from tests.test_private import turn as private_turn
from tests.test_private_mode import fake, setup  # noqa: F401 - fixtures
from tests.test_reasoning import turn
from tests.test_tinfoil_direct import direct  # noqa: F401 - a fixture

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


class Server:
    """A loopback server: `get(path)` and `post(path, body)` give (status, body)."""

    def __init__(self, get: Callable | None = None, post: Callable | None = None) -> None:
        self.asked: list[str] = []
        self.sent: list[dict] = []
        server = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def answer(self, reply: tuple[int, bytes], kind: str) -> None:
                status, body = reply
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", kind)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    pass  # the client let go

            def do_GET(self) -> None:
                server.asked.append(self.path)
                self.answer(get(self.path) if get else (404, b"{}"), "application/json")

            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers.get("content-length", 0)))
                server.sent.append(json.loads(body))
                self.answer(post(self.path, body) if post else (404, b"{}"), "text/event-stream")

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self._server.server_port}/v1"
        threading.Thread(target=self._server.serve_forever, args=(0.02,), daemon=True).start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


SSE = (
    b'data: {"id":"r","choices":[{"delta":{"content":"The door gives."}}]}\n\n'
    b'data: {"id":"r","choices":[{"delta":{},"finish_reason":"stop"}],'
    b'"usage":{"prompt_tokens":10,"completion_tokens":4}}\n\n'
    b"data: [DONE]\n\n"
)


def storyteller(servers: list, listing: bytes = b'{"data":[{"id":"m"}]}') -> Server:
    """An endpoint that lists the model "m" and writes a passage with it."""
    servers.append(Server(get=lambda _path: (200, listing), post=lambda _path, _body: (200, SSE)))
    return servers[-1]


def playing(
    tmp_path: Path, story, cast, provider=None, *addresses: str, known: bool = False
) -> StorySession:
    """A story on the first address, every other in Settings beside it.
    `known`: what "m" does about reasoning is in the config already, as last
    week's session left it, and its price isn't (few endpoints list one)."""
    config = Config(
        providers=[
            ProviderConfig(name=f"E{n}", base_url=address, model="" if n else "m")
            for n, address in enumerate(addresses or ["http://127.0.0.1:9/v1"])
        ],
        active_provider_name="E0",
        scene_reads="manual",
    )
    if known:
        config.model_reasoning["m"] = ModelReasoning(
            fetched_at=utc_now_iso(), defaults_checked=True
        )
    story.defaults.main_model = "m"
    bundle = StoryBundle(story=story, cast=cast)
    save_story_bundle(bundle, root=tmp_path)
    return StorySession(
        bundle,
        config,
        provider or EndpointsProvider(config),
        root=tmp_path,
        estimator=TokenEstimator(counter=fallback_counter),
        learn_corrections=False,
    )


def passages(session: StorySession) -> list[str]:
    return [n.content for n in session.full_path() if n.kind == "assistant"]


# --- N1: whatever an endpoint answers for its models list -----------------------------

# Bodies no list of models should be, and entries no model's should be.
SHAPES = [
    b'{"object":"list","data":null}',
    b'{"data":7}',
    b'{"data":true}',
    b'{"data":"models"}',
    b'{"data":{"a":1}}',
    b"null",
    b"7",
    b'"models"',
    b"[null, 7, [[]]]",
    b'{"data":[null, 7, "m", {"id":5}, {"id":"m","pricing":7}]}',
    b'{"data":[{"id":"m","type":"chat","pricing":{"prompt":1' + b"0" * 400 + b',"completion":1,'
    b'"inputTokenPricePer1M":1' + b"0" * 400 + b',"outputTokenPricePer1M":1}}]}',
    b'{"data":[{"id":"m","type":"chat","pricing":{"prompt":1e999,"completion":NaN,'
    b'"inputTokenPricePer1M":1e999,"outputTokenPricePer1M":1e999}}]}',
    b'{"data":[{"id":"m","chute_id":"11111111-2222-3333-4444-555555555555",'
    b'"input_modalities":7,"output_modalities":["text"],"providers":7,"pricing":[],'
    b'"supported_features":[[1]],"context_length":true}],"providers":7}',
]


@pytest.mark.parametrize("known", [False, True], ids=["before the turn", "after the passage"])
@pytest.mark.parametrize("body", SHAPES, ids=lambda body: body.decode()[:50])
def test_whatever_a_models_list_is_the_turn_goes_and_the_passage_is_kept(
    tmp_path: Path, story, cast, servers, body: bytes, known: bool
):
    """One endpoint in Settings, beside the storyteller's, answering
    `{"data": null}`: every turn failed before it was sent, or, with the
    model's facts known, the passage was paid for, shown and lost."""
    main = storyteller(servers)
    odd = storyteller(servers, body)
    session = playing(tmp_path, story, cast, None, main.url, odd.url, known=known)
    list(session.send(turn()))
    assert len(main.sent) == 1 and odd.asked, "asked, and the turn went"
    assert passages(session) == ["The door gives."]
    saved = load_story_bundle(story.id, root=tmp_path)
    assert [n.content for n in saved.nodes if n.kind == "assistant"] == ["The door gives."]


def answering(body: bytes) -> httpx.Client:
    return httpx.Client(
        transport=httpx.MockTransport(lambda _request: httpx.Response(200, content=body))
    )


@pytest.mark.parametrize("body", SHAPES, ids=lambda body: body.decode()[:50])
def test_no_reader_of_a_list_raises_anything_but_a_provider_error(body: bytes):
    """Every list the app reads, whoever sends it: read, or refused in words."""
    settings = ProviderConfig(name="E", base_url="https://api.example.com/v1", model="m")
    anthropic = ProviderConfig(name="A", base_url="https://api.anthropic.com", model="m")
    client = answering(body)
    readers: dict[str, Callable] = {
        "the models": OpenAICompatibleProvider(settings, client=client).fetch_model_prices,
        "Anthropic's": AnthropicProvider(anthropic, client=client).fetch_model_prices,
        "Chutes'": lambda: fetch_chutes_models(client),
        "Tinfoil's": Listing("https://inference.tinfoil.sh/v1", client=client).fetch,
        "the private models'": lambda: fetch_private_ids(
            "https://nano-gpt.com/api/v1", client=client
        ),
        "a model's hosts": lambda: _hosts(body),
    }
    for api in ("nanogpt", "openrouter", "wavespeed"):
        readers[f"{api}'s pictures"] = lambda api=api: images_module.list_image_models(
            "https://media.example.com/v1", api=api, client=client, wanted="m"
        )
        readers[f"{api}'s videos"] = lambda api=api: videos_module.list_video_models(
            "https://media.example.com/v1", api=api, client=client
        )
    for whose, read in readers.items():
        try:
            read()
        except ProviderError:
            pass
        except Exception as exc:  # noqa: BLE001 - what the test is for
            pytest.fail(f"{whose}: {type(exc).__name__}: {exc}")


def _hosts(body: bytes) -> None:
    data = json.loads(body)
    if isinstance(data, dict):
        parse_model_hosts("m", data)


def test_a_list_that_isnt_one_never_says_a_model_was_retired(direct):  # noqa: F811
    """Tinfoil's `{"data": null}` read as a list with no model in it, and
    every model as retired: the turn was refused, saying to choose another."""
    provider, _fake = direct
    model = sorted(provider.listing.known())[0]
    for body in (b'{"data":null}', b'{"data":[]}', b"null"):
        provider.listing = Listing("https://inference.tinfoil.sh/v1", client=answering(body))
        provider.check_offered(model)  # raises ModelRetired when it says so
        assert provider.still_offered(model) is None, "not known, which isn't no"


@pytest.mark.parametrize("answer", [None, 7, [], "x"])
def test_an_odd_answer_to_the_private_check_is_said_in_words(answer, setup):  # noqa: F811
    provider = setup[0]
    provider._preflight_client = answering(json.dumps(answer).encode())
    with pytest.raises(ProviderError, match="didn't say where to send it"):
        list(provider.stream(private_tests.request()))


@pytest.mark.parametrize("nonces", [7, [[1]], [{"a": 1}], "abc", None])
def test_odd_nonces_from_chutes_are_said_in_words(nonces):
    chutes = chutes_tests.FakeChutes()
    answer = chutes.handler

    def handler(request: httpx.Request) -> httpx.Response:
        reply = answer(request)
        if "/e2e/instances/" not in request.url.path or reply.status_code != 200:
            return reply
        data = json.loads(reply.content)
        for instance in data["instances"]:
            instance["nonces"] = nonces
        return httpx.Response(200, json=data)

    chutes.handler = handler
    with pytest.raises(ProviderError):
        list(chutes_tests.provider(chutes).stream(chutes_tests.ask(chutes_tests.MODEL)))


# --- N2: a passage is kept first, and Stop reaches the lists ---------------------------


class Priced(MockChatProvider):
    """Lists "m" with its price, once `ready` is set."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, usage=Usage(prompt_tokens=1000, completion_tokens=100), **kwargs)
        self.ready = threading.Event()
        self.asked = threading.Event()
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def fetch_model_prices(self) -> dict:
        self.asked.set()
        self.ready.wait(20)
        pricing = {"prompt": 3, "completion": 15, "unit": "per_million_tokens"}
        return {"m": {"id": "m", "pricing": pricing}}


@pytest.fixture
def priced() -> Iterator[Priced]:
    provider = Priced(["The door gives.", " And swings wide."])
    yield provider
    provider.ready.set()
    wait_for(lambda: threads.alive() == 0)


COST = pytest.approx((1000 * 3 + 100 * 15) / 1_000_000)


def test_a_passage_is_on_the_disk_before_its_price_is_asked_for(
    tmp_path: Path, story, cast, priced: Priced
):
    """The price was read before the passage was put in the story: while it
    was, a window closed let the job go, and what it had shown was lost."""
    session = playing(tmp_path, story, cast, priced, known=True)
    thread, raised = on_a_thread(lambda: list(session.send(turn())))
    assert priced.asked.wait(10)
    saved = load_story_bundle(story.id, root=tmp_path)
    assert [n.content for n in saved.nodes if n.kind == "assistant"] == ["The door gives."]
    priced.ready.set()
    thread.join(10)
    assert not raised and not thread.is_alive()
    # Priced once the price was in, and that is saved too.
    assert session.last_result.usage.cost == COST
    saved = load_story_bundle(story.id, root=tmp_path)
    usage = next(n for n in saved.nodes if n.kind == "assistant").meta.usage
    assert usage.cost == COST and usage.cost_estimated


def test_a_continuation_is_on_the_disk_before_its_price_is_asked_for(
    tmp_path: Path, story, cast, priced: Priced
):
    session = playing(tmp_path, story, cast, priced, known=True)
    priced.usage = Usage(prompt_tokens=50, completion_tokens=5, cost=0.25, cost_reported=True)
    list(session.send(turn()))  # its cost stated: no price asked for
    assert not priced.asked.is_set()
    priced.usage = Usage(prompt_tokens=1000, completion_tokens=100)
    thread, raised = on_a_thread(lambda: list(session.continue_passage()))
    assert priced.asked.wait(10)
    saved = load_story_bundle(story.id, root=tmp_path)
    kept = next(n for n in saved.nodes if n.kind == "assistant")
    assert kept.content.endswith("And swings wide.")
    priced.ready.set()
    thread.join(10)
    assert not raised and not thread.is_alive()
    usage = next(n for n in session.nodes if n.kind == "assistant").meta.usage
    assert (usage.prompt_tokens, usage.completion_tokens) == (1050, 105), "counted once"
    assert usage.cost == pytest.approx(0.25 + 0.0045)


def test_an_answer_is_on_the_disk_before_its_price_is_asked_for(
    tmp_path: Path, story, cast, priced: Priced
):
    session = playing(tmp_path, story, cast, priced, known=True)
    thread, raised = on_a_thread(lambda: list(session.ask("Who holds the door?")))
    assert priced.asked.wait(10)
    saved = load_story_bundle(story.id, root=tmp_path)
    assert [a.answer for a in saved.asides] == ["The door gives."]
    priced.ready.set()
    thread.join(10)
    assert not raised and not thread.is_alive()
    saved = load_story_bundle(story.id, root=tmp_path)
    assert saved.asides[0].usage.cost == COST


@pytest.mark.parametrize("drip", [None, 0.2], ids=["silent", "dripping"])
@pytest.mark.parametrize("known", [False, True], ids=["before the turn", "after the passage"])
def test_stop_reaches_the_lists(tmp_path: Path, story, cast, servers, drip, known: bool):
    """Stop waited for an endpoint that never answered its models list, 30
    seconds, or as long as it cared to drip one out."""
    main = storyteller(servers)
    servers.append(Raw(drip))
    session = playing(tmp_path, story, cast, None, main.url, servers[-1].url, known=known)
    thread, raised = on_a_thread(lambda: list(session.send(turn())))
    wait_for(lambda: servers[-1].asked)
    pressed = time.monotonic()
    session.provider.cancel()
    thread.join(20)
    assert time.monotonic() - pressed < 3, "a Stop gives control back at once"
    if known:
        assert not raised and passages(session) == ["The door gives."], "paid for, and kept"
    else:
        assert [type(exc) for exc in raised] == [StreamCancelled] and not main.sent


def test_a_silent_list_holds_a_turn_so_long_and_only_once(
    tmp_path: Path, story, cast, servers, monkeypatch
):
    """Nobody waits for the lists past a limit, and a list that failed isn't
    waited for again by the next model to need it."""
    monkeypatch.setattr(session_reasoning, "LISTING_WAIT_SECONDS", 0.5)
    monkeypatch.setattr(http_module, "LISTING_SECONDS", 1.0)
    main = storyteller(servers)
    servers.append(Raw())
    session = playing(tmp_path, story, cast, None, servers[-1].url)
    session.config.providers[0].base_url = servers[-1].url
    session.provider = Lists(main.url, servers[-1].url)
    began = time.monotonic()
    list(session.send(turn()))
    assert time.monotonic() - began < 3
    assert passages(session) == ["The door gives."]
    wait_for(lambda: threads.alive() == 0)
    began = time.monotonic()
    assert session.reasoning_facts("another") is None and session.price_for("a third") is None
    assert time.monotonic() - began < 0.3, "it failed a moment ago"
    assert servers[-1].asked == 1


class Lists(OpenAICompatibleProvider):
    """Writes at one address and lists its models at another."""

    def __init__(self, writes: str, lists: str) -> None:
        super().__init__(ProviderConfig(name="E0", base_url=writes, model="m"))
        self._lists = OpenAICompatibleProvider(ProviderConfig(name="E0", base_url=lists, model="m"))

    def fetch_model_prices(self) -> dict:
        return self._lists.fetch_model_prices()


def test_a_list_that_failed_is_read_again_later(tmp_path: Path, story, cast, monkeypatch):
    answers: list = [ProviderError("down"), {"m": {"pricing": {"prompt": "1", "completion": "2"}}}]

    class Comes(MockChatProvider):
        def fetch_model_prices(self) -> dict:
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

    session = playing(tmp_path, story, cast, Comes(["Yes."]))
    assert session.price_for("m") is None
    assert session.price_for("m") is None and len(answers) == 1, "not a moment later"
    monkeypatch.setattr(session_reasoning, "LISTING_RETRY_SECONDS", 0.0)
    session.price_for("m")  # nobody waits for this one
    wait_for(lambda: threads.alive() == 0)
    assert session.price_for("m").prompt == 1_000_000


def test_the_window_never_waits_for_the_lists(
    tmp_path: Path, story, cast, priced: Priced, monkeypatch
):
    """A card condensed or a chapter rebuilt in the background has its request
    made, and its reply priced, on the window's thread: that read the lists
    there, and froze it for as long as an endpoint took to answer."""
    session = playing(tmp_path, story, cast, priced)
    monkeypatch.setattr(threads, "_window", threading.get_ident())
    monkeypatch.setattr(session_reasoning, "WINDOW_WAIT_SECONDS", 0.3)
    began = time.monotonic()
    assert session.reasoning_facts("m") is None and session.price_for("m") is None
    assert time.monotonic() - began < 2
    priced.ready.set()
    wait_for(lambda: threads.alive() == 0)
    assert session.price_for("m") is not None, "and has them once they are in"


def test_the_review_goes_without_a_list_that_never_comes(
    tmp_path: Path, story, cast, priced: Priced, monkeypatch
):
    monkeypatch.setattr(session_module, "LISTING_WAIT_SECONDS", 0.3)
    session = playing(tmp_path, story, cast, priced)
    began = time.monotonic()
    assert session.endpoint_models() is None
    assert time.monotonic() - began < 3

    class Odd(MockChatProvider):
        def fetch_model_prices(self) -> dict:
            raise TypeError("'NoneType' object is not iterable")

    session.provider = Odd(["Yes."])
    assert session.endpoint_models() is None


# --- the same in the lists read elsewhere ------------------------------------------------


@pytest.mark.parametrize("drip", [None, 0.02], ids=["silent", "dripping"])
def test_a_list_is_held_to_a_limit_in_all(servers, drip):
    """A read's timeout is for one piece of a reply: one dripped out was read
    for as long as it lasted."""
    from sealedlore.providers.http import get_within

    servers.append(Raw(drip))
    with make_client(servers[-1].url, timeout=30) as client:
        began = time.monotonic()
        with pytest.raises(httpx.TimeoutException, match="within 0.5 seconds"):
            get_within(client, servers[-1].url, seconds=0.5)
        assert time.monotonic() - began < 3
        stop = threading.Event()
        threading.Timer(0.3, stop.set).start()
        began = time.monotonic()
        with pytest.raises(StreamCancelled):
            get_within(client, servers[-1].url, stopped=stop.is_set)
        assert time.monotonic() - began < 3
        with pytest.raises(StreamCancelled):
            get_within(client, servers[-1].url, stopped=stop.is_set)
        assert servers[-1].asked == 2, "stopped before it began: nothing asked"


def test_every_list_read_is_held_to_it(servers, monkeypatch):
    monkeypatch.setattr(http_module, "LISTING_SECONDS", 0.2)
    from sealedlore.providers import chutes_catalog, model_hosts, private_catalog

    servers.append(Raw(0.02))
    url = servers[-1].url
    monkeypatch.setattr(chutes_catalog, "MODELS_URL", url)
    settings = ProviderConfig(name="E", base_url=url, model="m")
    readers: list[Callable] = [
        OpenAICompatibleProvider(settings).fetch_model_prices,
        AnthropicProvider(settings).fetch_model_prices,
        lambda: fetch_reasoning_defaults(url),
        lambda: model_hosts.fetch_model_hosts(url, "m"),
        lambda: fetch_chutes_models(make_client(url, timeout=30)),
        lambda: private_catalog.fetch_private_ids(url),
        *(
            lambda api=api: images_module.list_image_models(url, api=api, wanted="m")
            for api in ("nanogpt", "openrouter", "comfyui", "a1111")
        ),
        *(
            lambda api=api: videos_module.list_video_models(url, api=api)
            for api in ("nanogpt", "openrouter")
        ),
    ]
    for read in readers:
        began = time.monotonic()
        try:
            read()
        except ProviderError:
            pass
        assert time.monotonic() - began < 3, read


def test_stop_reaches_tinfoils_list_and_one_that_failed_isnt_asked_each_time(
    direct,  # noqa: F811
    servers,
    monkeypatch,
):
    provider, _attested = direct
    servers.append(Raw())
    provider.listing = Listing(servers[-1].url)
    request = private_tests.request("glm-5-3")
    thread, raised = on_a_thread(lambda: list(provider.stream(request)))
    wait_for(lambda: servers[-1].asked)
    pressed = time.monotonic()
    provider.cancel()
    thread.join(20)
    assert time.monotonic() - pressed < 3
    assert [type(exc) for exc in raised] == [StreamCancelled]
    provider.reset_cancel()

    clock = [100.0]
    asked: list[str] = []

    def down(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        return httpx.Response(503)

    provider.listing = Listing(
        "https://inference.tinfoil.sh/v1",
        client=httpx.Client(transport=httpx.MockTransport(down)),
        clock=lambda: clock[0],
    )
    assert provider.still_offered("glm-5-3") is None
    assert provider.still_offered("glm-5-3") is None
    assert len(asked) == 1, "it failed a moment ago"
    clock[0] += 3600
    assert provider.still_offered("glm-5-3") is None and len(asked) == 2


def test_stop_reaches_the_private_models_list(setup, servers):  # noqa: F811
    """Asked when nano-gpt refuses a request, to say whether the model was
    retired."""
    provider = setup[0]
    servers.append(Raw())
    refused = httpx.Client(transport=httpx.MockTransport(lambda _r: httpx.Response(400)))
    provider._preflight_client = Two(refused, make_client(servers[-1].url, timeout=30), servers)
    thread, raised = on_a_thread(lambda: list(provider.stream(private_tests.request())))
    wait_for(lambda: servers[-1].asked)
    pressed = time.monotonic()
    provider.cancel()
    thread.join(20)
    assert time.monotonic() - pressed < 3
    assert [type(exc) for exc in raised] == [StreamCancelled]


class Two:
    """A client whose posts go to one place and gets to another."""

    def __init__(self, posts: httpx.Client, gets: httpx.Client, servers: list) -> None:
        self._posts, self._gets, self._url = posts, gets, servers[-1].url

    def post(self, *args, **kwargs) -> httpx.Response:
        return self._posts.post(*args, **kwargs)

    def get(self, _url: str, **kwargs) -> httpx.Response:
        return self._gets.get(self._url, **kwargs)


@pytest.mark.parametrize("drip", [None, 0.02], ids=["silent", "dripping"])
def test_stop_reaches_jevs_answer_before_a_turn(servers, drip):
    """Jev chooses the lore before the turn is sent: a Stop meanwhile waited
    for its answer, and one dripped out had no limit."""
    servers.append(Raw(drip))
    stop = threading.Event()
    client = DecisionsClient(servers[-1].url, "k")
    thread, raised = on_a_thread(
        lambda: client.decide("jev", "state", {"a": "?"}, stopped=stop.is_set)
    )
    wait_for(lambda: servers[-1].asked)
    pressed = time.monotonic()
    stop.set()
    thread.join(20)
    assert time.monotonic() - pressed < 3
    assert [type(exc) for exc in raised] == [StreamCancelled]
    if drip:
        client = DecisionsClient(servers[-1].url, "k", timeout_seconds=0.3)
        began = time.monotonic()
        with pytest.raises(ProviderError):
            client.decide("jev", "state", {"a": "?"})
        assert time.monotonic() - began < 3


@pytest.mark.parametrize(
    "cost", ["1" + "0" * 400, "1e999", "NaN", "-1", "true"], ids=lambda cost: cost[:5]
)
def test_an_odd_charge_never_loses_what_was_paid_for(cost: str):
    """A video accepted, or a picture made, whose charge no number holds: the
    error came after it was paid for, and its job was never known of."""
    video = videos_module.VideoClient(
        "https://nano-gpt.com/api/v1",
        "k",
        api="nanogpt",
        client=answering(b'{"runId":"job-1","cost":' + cost.encode() + b"}"),
    )
    job = video.submit({"model": "v", "prompt": "a door"})
    assert (job.id, job.charged) == ("job-1", None)
    picture = images_module.ImageClient(
        "https://nano-gpt.com/api/v1",
        "k",
        api="nanogpt",
        client=answering(b'{"data":[{"b64_json":"AAAA"}],"cost":' + cost.encode() + b"}"),
    )
    reply = picture.generate({"model": "p", "prompt": "a door"})
    assert len(reply.images) == 1 and reply.cost is None


# --- N4: nothing goes to a TEE model due to be attested again ----------------------------


class Doubtful(TeeClient):
    """An enclave that attests, each time it is asked (`attested`), until
    `refuses`; and every reply of whose model fails its check."""

    def __init__(self, model: str) -> None:
        super().__init__("https://nano-gpt.com/api/v1", "k", model, client=answering(b"{}"))
        self.attested = 0
        self.refuses = False
        self.mark = "failed"

    def _attest(self) -> Attestation:
        self.attested += 1
        if self.refuses:
            raise TeeRefused("the quote isn't for our nonce")
        return Attestation(verified=True, level="full", signing_address="0xab")

    def check_reply(self, *_args, **_kwargs) -> str:
        return self.mark


def watched(session: StorySession, provider: MockChatProvider, model: str) -> tuple:
    """`session` with a Doubtful enclave attested, and what each request found
    as it reached `provider`: (whether the model was due to be attested)."""
    tee = Doubtful(model)
    tee.attest()
    session.private_tee = tee
    due: list[bool] = []
    real = provider.stream

    def stream(request):
        due.append(tee.due())
        return real(request)

    provider.stream = stream
    return tee, due


def test_the_looks_wait_for_a_model_whose_passage_failed_its_check(tmp_path: Path):
    """The passage failed its check, and the looks' request went to the same
    model a moment later with the scene's own words, before it was attested
    again."""
    session, _main, held = build(tmp_path)
    character = next(c for c in session.cast if c.id == held)
    with_pictures(character)
    private = enter(session)
    tee, due = watched(session, private, "local/model")
    private.responses = ["She laughs.", pick_reply(**{character.name: "L2"})]
    play(session, private_turn(held, "I tell her."))
    assert due == [False, False] and tee.attested == 2, "attested again between the two"
    assert session.full_path()[-1].meta.looks, "and the looks chosen"
    # Refused then, the looks don't go: the passage stays, and says so.
    tee.refuses = True
    private.responses = ["She laughs again.", pick_reply(**{character.name: "L1"})]
    session.private_tee.attested_at = session.private_tee._clock()
    list(session.send(private_turn(held, "And more.")))
    assert len(due) == 3 and session.full_path()[-1].content == "She laughs again."


def test_a_turn_waits_for_a_model_whose_condensing_failed_its_check(tmp_path: Path):
    session, _main, private, held = _long_scene(tmp_path, keep="disk")
    tee, due = watched(session, private, "local/model")
    for i in range(5):
        play(session, private_turn(held, f"Private turn {i}: " + ("more " * 60)))
    span = session.open_span
    assert span.scene_summary, "condensed on the way"
    assert not any(due) and tee.attested == len(due), "attested anew before each request"
    # And ending it, where the scene is condensed further for the summary.
    session.config.private_budget = 100_000
    for i in range(3):
        play(session, private_turn(held, f"One more {i}: " + ("more " * 60)))
    session.config.private_budget = 900
    through = span.scene_summary_through
    session.summarise_private()
    assert span.scene_summary_through != through, "condensed first"
    assert not any(due) and tee.attested == len(due)


def test_a_chats_background_chapter_never_goes_to_a_model_due_to_be_attested(tmp_path: Path):
    """The author's own requests attest a TEE chat's model first; a chapter
    written in the background went to it whatever its last reply had shown."""
    session, _provider = chat_session(tmp_path, ["unused"])
    config = session.config
    config.providers = [ProviderConfig(name="N", base_url="https://nano-gpt.com/api/v1")]
    config.active_provider_name = "N"
    config.archive_chunk_turns = 2
    session.story.defaults.main_model = "TEE/x"
    model = MockChatProvider([f"Reply {i}." for i in range(9)])
    session.provider = EndpointsProvider(config, make=lambda _settings: model)
    tee, due = watched(session, model, "TEE/x")
    tee.mark = "verified"
    for i in range(6):
        say(session, f"Question {i}")
    assert session.can_archive_in_background()
    # One already on its way when a reply fails its check goes no further.
    session.story.defaults.context_token_budget = 60
    tee.doubt()
    sent = len(due)
    with pytest.raises(ProviderError, match="attested again before anything more"):
        session.provider.detached().complete(ChatRequest(model="TEE/x", messages=[]))
    assert not session.prepare_archival(force=True), "and none is begun"
    assert len(due) == sent and tee.attested == 1, "nor does it attest: the next turn does"
    session.story.defaults.context_token_budget = 60_000
    say(session, "Another.")
    assert tee.attested == 2 and not any(due)
    session.story.defaults.context_token_budget = 60
    assert session.prepare_archival(force=True)
    wait_for(lambda: session._archive_job.done.is_set())
    assert len(due) > sent + 1 and not any(due)
    session.close()


def test_a_pictures_style_is_asked_of_an_attested_model_only(tmp_path: Path):
    session, provider = chat_session(tmp_path, ["Oil on canvas."])
    session.story.defaults.main_model = "TEE/x"
    tee, due = watched(session, provider, "TEE/x")
    tee.doubt()
    assert session.describe_picture_style(b"\x89PNG", "image/png") == "Oil on canvas"
    assert due == [False] and tee.attested == 2
    session.cast.extend(
        Character(id=f"p{i}", name=f"Tutor {i}", description="In grey.") for i in range(9)
    )
    provider.responses = ["[]"]
    session.write_card_prompts(session.cast)
    assert len(due) > 2 and not any(due), "each batch of cards too"


# --- N3: a reply is "verified" only with its receipt read --------------------------------

# How the keys that sign receipts come to be known: the gateway's own report, a
# quote that binds them, or published beside a key the quote binds.
KEYS_KNOWN = [{"aci": "bound"}, {"tied": "statement"}, {"tied": "e2ee"}]


def reply_mark(body: bytes = tee_tests.STREAM, **server) -> str:
    """The mark a reply gets, as the session gives it: "unchecked" when its
    check couldn't be made."""
    client = tee_tests.receipt_client(**server)
    try:
        return client.check_reply(
            "req_9",
            sent_at=tee_tests.SENT,
            receipt_id="rcpt-1",
            body_hash=tee_tests.streamed(body),
        )
    except ProviderError:
        return "unchecked"


@pytest.mark.parametrize("known", KEYS_KNOWN, ids=["report", "statement", "published"])
def test_leaving_a_replys_receipt_out_never_reads_better_than_sending_it(known: dict):
    """The receipt is what dates a reply and says that the model's machine was
    verified. An earlier reply handed back, or one whose machine wasn't
    verified, failed with its receipt and was "verified" with it cut."""
    assert reply_mark(**known) == "verified"
    for bad in ({"served_at": tee_tests.SERVED - 86_400}, {"upstream": "failed"}):
        assert reply_mark(**known, **bad) == "failed"
        assert reply_mark(**known, **bad, with_receipt=False) == "unchecked"
    assert reply_mark(**known, with_receipt=False) == "unchecked"
    # What the record itself shows false still fails, receipt or none.
    assert reply_mark(b"other bytes", **known, with_receipt=False) == "failed"


def test_a_receipt_no_attested_key_can_be_held_to_is_no_receipt():
    for unread in ({"tied": "none"}, {"tied": "statement", "not_after": None}):
        assert reply_mark(**unread) == "unchecked"
        assert reply_mark(**unread, with_receipt=False) == "unchecked"


def test_a_rebuilt_reply_needs_its_receipt_too():
    client = tee_tests.receipt_client(model="TEE/gemma-4-31b-it", with_receipt=False)
    with pytest.raises(ProviderError, match="no receipt"):
        client.check_reply("req_9", sent_at=tee_tests.SENT, body_hash=tee_tests.streamed())


# --- N8: a streamed reply is read so far and no further ----------------------------------

MEGABYTE = 1024 * 1024
SAID = ChatRequest(model="m", messages=[PromptMessage(role="user", parts=(ContentPart("Hello"),))])


def endless_from(kind: str, most: int, piece: bytes, first: bytes = b"") -> tuple:
    """A client of `kind`, its endpoint sending `first` and then `piece` for as
    long as it is read (to `most` pieces), and how many were taken."""
    taken = [0]

    def body() -> Iterator[bytes]:
        yield first
        while taken[0] < most:
            taken[0] += 1
            yield piece

    made = AnthropicProvider if kind == "anthropic" else OpenAICompatibleProvider
    provider = made(
        ProviderConfig(name="x", base_url="https://x.test/v1", api_key="k", model="m"),
        client=httpx.Client(
            transport=httpx.MockTransport(lambda _request: httpx.Response(200, content=body()))
        ),
    )
    return provider, taken


def sse(event: dict) -> bytes:
    return b"data: " + json.dumps(event).encode() + b"\n\n"


def openai_piece(field: str) -> bytes:
    return sse({"id": "r", "choices": [{"delta": {field: "a" * MEGABYTE}}]})


def claude_piece(kind: str, field: str, text: str) -> bytes:
    return sse({"type": "content_block_delta", "delta": {"type": kind, field: text}})


@pytest.mark.parametrize(
    ("kind", "first", "piece"),
    [
        ("openai", b"", openai_piece("content")),
        ("openai", b"", openai_piece("reasoning")),
        ("anthropic", b"", claude_piece("text_delta", "text", "a" * MEGABYTE)),
        ("anthropic", b"", claude_piece("thinking_delta", "thinking", "a" * MEGABYTE)),
        # Text kept back until the end, as perhaps a proxy's error.
        (
            "anthropic",
            claude_piece("text_delta", "text", "\u26a0\ufe0f Backend Error"),
            claude_piece("text_delta", "text", "a" * MEGABYTE),
        ),
    ],
    ids=["text", "reasoning", "claude's text", "claude's thinking", "kept back"],
)
def test_a_reply_that_never_ends_is_stopped_at_a_limit(kind, first, piece):
    """A line was held to a limit and the reply to none: it filled the memory,
    and a call made in the background has nobody watching to stop it."""
    provider, taken = endless_from(kind, 80, piece, first)
    with pytest.raises(ProviderError, match="more than 32 MB in one reply") as said:
        provider.complete(SAID)
    assert "no model writes that much" in str(said.value)
    assert taken[0] <= 34, "nothing more was read"


@pytest.mark.parametrize("kind", ["openai", "anthropic"])
def test_a_stream_of_nothing_but_keep_alives_ends_too(kind):
    provider, taken = endless_from(kind, 400, b": " + b"." * MEGABYTE + b"\n")
    with pytest.raises(ProviderError, match="more than 256 MB in one reply"):
        provider.complete(SAID)
    assert taken[0] < 300


def test_a_sealed_reply_is_held_to_it_too(monkeypatch):
    chutes = chutes_tests.FakeChutes()
    chutes.reply = json.loads(json.dumps(chutes_tests.REPLY))
    chutes.reply["choices"][0]["message"]["content"] = "a" * 2_000
    text, _done = chutes_tests.provider(chutes).complete(chutes_tests.ask())
    assert text == "a" * 2_000
    monkeypatch.setattr(streaming_module, "REPLY_MAX_CHARS", 1_000, raising=False)
    with pytest.raises(ProviderError, match="in one reply"):
        chutes_tests.provider(chutes).complete(chutes_tests.ask())


# --- N7: a picture made and paid for is fetched, or can be ------------------------------

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)
LINKS = "https://pictures.example/"


class Service:
    """A picture service: what it answers a request with, and its links, each
    of which fails as often as `drops` says, then answers with `status`."""

    def __init__(self, answer: dict, *, drops: dict[str, int] | int = 0, status: int = 200) -> None:
        self.answer = answer
        self.drops = drops
        self.status = status
        self.paid = 0
        self.asked: list[str] = []

    def client(self, base_url: str = "https://nano-gpt.com/api/v1") -> images_module.ImageClient:
        transport = httpx.MockTransport(self.handle)
        return images_module.ImageClient(base_url, "k", client=httpx.Client(transport=transport))

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            self.paid += 1
            return httpx.Response(200, json=self.answer)
        url = str(request.url)
        self.asked.append(url)
        left = self.drops if isinstance(self.drops, int) else self.drops.get(url, 0)
        if left:
            if not isinstance(self.drops, int):
                self.drops[url] = left - 1
            raise httpx.ReadError("connection reset")
        if "/predictions/" in url:
            done = {"id": "p1", "status": "completed", "outputs": [LINKS + "1.png"]}
            return httpx.Response(self.status, json={"data": done})
        return httpx.Response(self.status, content=PNG)


@pytest.fixture
def pictures(tmp_path: Path, monkeypatch) -> MemoryPictures:
    monkeypatch.setattr(images_module, "POLL_SECONDS", 0.0)
    monkeypatch.setattr(images_module, "AGAIN_SECONDS", 0.0, raising=False)
    monkeypatch.setattr(images_module, "PATIENCE_SECONDS", 0.05, raising=False)
    logged: list[dict] = []

    def log(kind: str, body: dict) -> str:
        logged.append({"id": str(len(logged)), "kind": kind, **body})
        return logged[-1]["id"]

    store = MemoryPictures(log)
    store.logged = logged
    return store


def drawing(n: int = 1, **changes) -> ImageRequest:
    return ImageRequest(
        **{
            "story_id": "s1",
            "model": "m",
            "prompt": "A mill.",
            "size": "1024x1024",
            "n": n,
            "references": (),
            "anchor_node_id": None,
            "listed_price": 0.05,
            **changes,
        }
    )


def charged(store) -> float:
    """What the story's pictures cost, as its total counts them."""
    entries = [e for e in store.logged if e["kind"] in usage_module.KIND_LABELS]
    return round(sum(e["usage"].get("cost") or 0.0 for e in entries), 4)


def test_a_dropped_download_is_tried_again(pictures):
    service = Service(
        {"cost": 0.04, "data": [{"url": LINKS + "a.png"}]}, drops={LINKS + "a.png": 1}
    )
    (record,) = run_image_request(service.client(), drawing(), store=pictures)
    assert pictures.read(record.file) and record.cost == 0.04
    assert service.paid == 1 and len(service.asked) == 2


def test_a_picture_that_cant_be_fetched_costs_neither_the_others_nor_its_charge(pictures):
    """One of two came as a link whose download failed: the other was thrown
    away with it, the charge wasn't counted, and Retry paid for both again."""
    service = Service(
        {
            "cost": 0.08,
            "data": [{"url": LINKS + "a.png"}, {"b64_json": base64.b64encode(PNG).decode()}],
        },
        drops=10_000,
    )
    with pytest.raises(PicturesMissing, match="couldn't fetch the picture") as missing:
        run_image_request(service.client(), drawing(n=2), store=pictures)
    (record,) = missing.value.records
    assert pictures.read(record.file) and record.cost == 0.04
    assert charged(pictures) == 0.08
    assert LINKS + "a.png" in str(pictures.logged[-1]["uncollected"])
    # Asked again: the one that is left is fetched, nothing drawn or charged.
    service.drops = 0
    (other,) = run_image_request(service.client(), missing.value.request, store=pictures)
    assert pictures.read(other.file) and other.cost == 0.04
    assert other.request_log_ref == record.request_log_ref
    assert service.paid == 1 and charged(pictures) == 0.08


def test_a_link_that_is_gone_isnt_asked_for_again(pictures):
    service = Service({"cost": 0.04, "data": [{"url": LINKS + "a.png"}]}, status=403)
    with pytest.raises(PicturesMissing, match="HTTP 403") as missing:
        run_image_request(service.client(), drawing(), store=pictures)
    assert len(service.asked) == 1 and charged(pictures) == 0.04
    assert missing.value.request.made is None, "only another picture can be asked for"


def test_a_charge_with_no_picture_is_counted(pictures):
    service = Service({"cost": 0.04, "data": []})
    with pytest.raises(ProviderError, match="held no pictures"):
        run_image_request(service.client(), drawing(), store=pictures)
    assert charged(pictures) == 0.04
    nothing = Service({"data": []})
    with pytest.raises(ProviderError, match="held no pictures"):
        run_image_request(nothing.client(), drawing(), store=pictures)
    assert charged(pictures) == 0.04


WAVESPEED = "https://api.wavespeed.ai/api/v3"
STATUS = WAVESPEED + "/predictions/p1/result"


def test_a_dropped_status_question_is_asked_again(pictures):
    service = Service({"data": {"id": "p1", "status": "created"}}, drops={STATUS: 1})
    (record,) = run_image_request(service.client(WAVESPEED), drawing(), store=pictures)
    assert pictures.read(record.file) and service.paid == 1
    assert service.asked == [STATUS, STATUS, LINKS + "1.png"]


def test_wavespeeds_id_is_kept_with_a_failure_and_asked_for_again(pictures):
    service = Service({"data": {"id": "p1", "status": "created"}}, drops=10_000)
    with pytest.raises(PicturesMissing, match="connection reset") as missing:
        run_image_request(service.client(WAVESPEED), drawing(), store=pictures)
    assert charged(pictures) == 0, "nothing said it was made yet"
    assert "p1" in str(pictures.logged[-1]["uncollected"])
    # Another service can't be asked for it: it is kept.
    with pytest.raises(PicturesMissing, match="only WaveSpeed") as elsewhere:
        run_image_request(service.client(), missing.value.request, store=pictures)
    service.drops = 0
    kept = elsewhere.value.request
    (record,) = run_image_request(service.client(WAVESPEED), kept, store=pictures)
    assert pictures.read(record.file) and record.cost == 0.05
    assert service.paid == 1 and charged(pictures) == 0.05


def test_a_stop_ends_the_tries_at_once(pictures, monkeypatch):
    monkeypatch.setattr(images_module, "AGAIN_SECONDS", 30.0, raising=False)
    monkeypatch.setattr(images_module, "PATIENCE_SECONDS", 300.0, raising=False)
    service = Service({"cost": 0.04, "data": [{"url": LINKS + "a.png"}]}, drops=10_000)
    client = service.client()
    thread, raised = on_a_thread(lambda: run_image_request(client, drawing(), store=pictures))
    wait_for(lambda: service.asked)
    client.cancel()
    thread.join(5)
    assert not thread.is_alive() and charged(pictures) == 0.04
    assert isinstance(raised[0], PicturesMissing) and "stopped" in str(raised[0])


class FillingDisk:
    """A story's folder on a disk that fills up as soon as the service has
    been paid."""

    def __init__(self, tmp_path: Path, story, monkeypatch) -> None:
        save_story_bundle(StoryBundle(story=story), root=tmp_path)
        self.full = False
        self.store = DiskPictures(story.id, tmp_path)
        self.wrote, self.logged = picture_store.write_story_file, picture_store.append_api_log
        monkeypatch.setattr(picture_store, "write_story_file", self.or_full(self.wrote))
        monkeypatch.setattr(picture_store, "append_api_log", self.or_full(self.logged))

    def or_full(self, write: Callable) -> Callable:
        def tried(*args, **kwargs):
            if self.full:
                raise OSError(errno.ENOSPC, "No space left on device")
            return write(*args, **kwargs)

        return tried

    def filling(self, handle: Callable) -> httpx.Client:
        def handled(request: httpx.Request) -> httpx.Response:
            self.full = True
            return handle(request)

        return httpx.Client(transport=httpx.MockTransport(handled))


def test_a_picture_the_disk_has_no_room_for_waits_for_it(tmp_path, story, monkeypatch):
    """It was dropped, its bytes in hand, and Retry paid for another."""
    disk = FillingDisk(tmp_path, story, monkeypatch)
    both = [{"b64_json": base64.b64encode(PNG).decode()}] * 2
    service = Service({"cost": 0.08, "data": both})
    client = images_module.ImageClient(
        "https://nano-gpt.com/api/v1", "k", client=disk.filling(service.handle)
    )
    records = run_image_request(client, drawing(2, story_id=story.id), store=disk.store)
    assert len(records) == 2 and disk.store.read(records[0].file) is None
    with pytest.raises(OSError, match="No space left"):
        disk.store.add_images(records)
    disk.full = False
    disk.store.add_images(records)
    assert all(disk.store.read(record.file) for record in records)
    assert [image.id for image in disk.store.images()] == [record.id for record in records]
    log = read_api_log(story.id, tmp_path)
    assert [entry["kind"] for entry in log] == ["image_request", "image_response"]
    assert log[1]["usage"]["cost"] == 0.08


def test_with_no_room_to_begin_with_nothing_is_paid_for(tmp_path, story, monkeypatch):
    """A guard: the request's own log line still says so before it is sent."""
    disk = FillingDisk(tmp_path, story, monkeypatch)
    service = Service({"data": []})
    disk.full = True
    with pytest.raises(OSError, match="No space left"):
        run_image_request(service.client(), drawing(story_id=story.id), store=disk.store)
    assert service.paid == 0


def test_a_video_accepted_as_the_disk_fills_is_still_known_by_its_id(tmp_path, story, monkeypatch):
    """Its record is all that can ask for it, and the log's line came first."""
    disk = FillingDisk(tmp_path, story, monkeypatch)
    accepted = httpx.Response(202, json={"id": "vid_1", "status": "pending", "cost": 0.9})
    client = videos_module.VideoClient(
        "https://nano-gpt.com/api/v1", "k", client=disk.filling(lambda _request: accepted)
    )
    model = videos_module.VideoModelInfo(id="seedance", name="Seedance", api="nanogpt")
    request = VideoRequest(
        story_id=story.id, model=model, prompt="A mill.", settings={}, anchor_node_id=None
    )
    record = submit_video(client, request, disk.store)
    assert record.job_id == "vid_1"
    disk.full = False
    disk.store.put_video(record)
    kinds = [entry["kind"] for entry in read_api_log(story.id, tmp_path)]
    assert kinds == ["video_request", "video_accepted"]


@pytest.mark.parametrize(
    "listed", [images_module.list_image_models, videos_module.list_video_models]
)
def test_wavespeeds_list_is_held_to_a_limit_in_all(servers, monkeypatch, listed):
    """It goes by the pictures' own client, whose limit is for each read."""
    monkeypatch.setattr(wavespeed_module, "LISTING_SECONDS", 1.0, raising=False)
    servers.append(Raw(drip=0.05))
    began = time.monotonic()
    try:
        assert listed(servers[-1].url, api="wavespeed", api_key="k") == []
    except (ProviderError, httpx.HTTPError):
        pass  # said, or no models: over, either way
    assert time.monotonic() - began < 5


# --- N10: a host is judged as the request reaches it -------------------------------------

DOTS = ["\u3002", "\uff0e", "\uff61"]  # the full stops Chinese and Japanese keyboards type


@pytest.mark.parametrize("dot", DOTS)
def test_a_host_typed_with_another_full_stop_is_the_host_it_reaches(dot: str):
    """httpx turns it into the real host on the way, and nothing here did: the
    ordinary client was made, and the key and the text went to Tinfoil's or
    Chutes' own host unsealed."""

    def at(host: str) -> str:
        return f"https://{host.replace('.', dot)}/v1"

    assert sealed_service(at("inference.tinfoil.sh")) == "tinfoil"
    assert chutes_tee("Qwen/Q-TEE", at("llm.chutes.ai"))
    assert on_nanogpt(at("nano-gpt.com")) and media_api(at("openrouter.ai")) == "openrouter"
    assert endpoint_service(at("api.kitani.ai")) == "kitani"
    sent: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, text="data: [DONE]\n\n")

    for host, model in (("inference.tinfoil.sh", "gpt-oss-120b"), ("llm.chutes.ai", "Q-TEE")):
        config = ProviderConfig(name="x", base_url=at(host), api_key="k", model=model)
        assert type(make_chat_provider(config)) is not OpenAICompatibleProvider
        plain = OpenAICompatibleProvider(
            config, client=httpx.Client(transport=httpx.MockTransport(answer))
        )
        with pytest.raises(ProviderError):
            plain.complete(ChatRequest(model=model, messages=[]))
    assert not sent
    # And Tinfoil's own client holds the connection to the name it reaches.
    tinfoil = make_chat_provider(ProviderConfig(name="x", base_url=at("inference.tinfoil.sh")))
    assert tinfoil.host == "inference.tinfoil.sh"


@pytest.mark.parametrize(
    "host",
    ["inference\u3002tinfoil.sh", "TINFOIL\uff0eSH", "\u212aitani.ai", "m\xfcnchen.example", "a.b"],
)
def test_a_host_is_read_as_httpx_reads_it(host: str):
    assert host_of(f"https://{host}/v1") == httpx.URL(f"https://{host}/v1").raw_host.decode()


def test_a_host_no_request_can_reach_is_refused_as_it_is_typed():
    """Full-width letters, a zero-width space: the request failed in httpx's
    own words, long after the address was saved."""
    for host in ("\uff49nference.tinfoil.sh", "tin\u200bfoil.sh", "a\u3002\u3002b"):
        with pytest.raises(ValueError, match="its host has a character in it"):
            ProviderConfig(name="x", base_url=f"https://{host}/v1")
    # A name of its own beyond ASCII is an address like any other.
    ProviderConfig(name="x", base_url="https://m\xfcnchen.example/v1")
