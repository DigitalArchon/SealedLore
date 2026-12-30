"""Tinfoil's own API, end-to-end encrypted, with no relay in between.

Preliminary: built and tested offline against captures of Tinfoil's public
listing and attestation, then run with the author's account (Nov 15 2026:
every chat model and effort sealed and answered, the prompt cache read, the
app's cost estimate equal to Tinfoil's own, a story turn and a private scene;
Dec 21 2026: Tinfoil's V3 attestation and post-quantum sealing).

The same router as NanoGPT's `private/` models (providers/private_mode.py),
reached directly: `https://inference.tinfoil.sh/v1`. What differs from the
relay (design: SealedLoreDocs design/e2ee-providers.md §1):

- **Attestation is Tinfoil's V3 format** (`v3_verify`), which its routers
  alone accept from Jan 16 2027. The document is fetched from the endpoint's
  own host (`/.well-known/tinfoil-attestation`, bound to a fresh nonce), with
  the app's own client and no key, and verified on this computer by tinfoil
  0.16.1 in a process of its own (providers/tinfoil_v3.py), pinned to the
  router's repository. The document carries its own collateral (AMD's or
  Intel's certificates, the release's Sigstore record): nothing else is
  fetched, from GitHub, AMD, Intel or Tinfoil's ATC. tinfoil 0.16.1 sits in a
  folder of its own (`verifier_folder`: the AppImage's, or a source install's
  in the data folder, made by tools/install_tinfoil_v3.py); without it
  nothing is sent, and nothing falls back to the older attestation.
- **Only the endpoint's own host.** The document comes from the host the key
  and the requests go to, and binds that host's TLS key. Live (Dec 21 2026),
  inference.tinfoil.sh answered at one address with one TLS key on every
  connection, its document binding that key; ATC's discovery
  (`atc.tinfoil.sh/router-attestation`) named it or router-0.tinfoil.sh, a
  router of its own with another key. Discovery would add a host to contact
  and a host to send the key to, for nothing this needs: should the endpoint
  ever answer with another key, the pin refuses, nothing is sent, and the
  enclave is attested again.
- **The TLS key is pinned** (`TlsPin`): the router terminates TLS inside the
  enclave, and the attestation binds its key. As the handshake with the host
  completes, before a byte of the request leaves, the certificate's key must
  be the attested one, behind a proxy's tunnel too; and no request's headers
  go out on a connection whose key wasn't checked. A mismatch sends nothing
  and attests again next time. Each request has a pin of its own, in its own
  trace (`_request_trace`): what one handshake found is never another's.
- **Sealed post-quantum** where the document offers it: to its `hpke-pq` key
  (ML-KEM-768 with X25519) by EHBP, else to its X25519 `hpke` key
  (`tinfoil_v3.sealing_key`); the record and each reply say which.
- **Freshness**: an attestation is reused no longer than the document's own
  deadline, nor `MAX_AGE_SECONDS` (sealed_ehbp.py).
- **Requests**: `POST {base}/chat/completions`, sealed by EHBP, with the key
  and nothing else of ours in the clear; no preflight, no relay's headers. A
  reply counts only as a 2xx EHBP opened, a stream only with its finish
  reason and `[DONE]`.
- **The listing** (`GET {base}/models`) is the one unsealed request to the
  host but the document, and goes without the key. Its chat models only,
  their prices per million tokens (a reply's cost is estimated from them:
  Tinfoil reports none in a stream), context windows and reasoning efforts.
  `reasoning_effort` is sent only as one the model lists (anything else is a
  400). A model gone from it is `ModelRetired`.

What isn't proved here: that the router hands a request only to attested
model enclaves (that is its published code, whose build the attestation
checks, not something this app checks), and what Tinfoil's servers see: the
account, the model, timing, sizes and cost, never the text.
"""

from __future__ import annotations

import hashlib
import os
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from sealedlore.models.config import ProviderConfig, host_of, require_https, shown
from sealedlore.models.generation import EFFORT_SCALE
from sealedlore.models.private import Attestation
from sealedlore.no_telemetry import child_environment
from sealedlore.providers import tinfoil_v3
from sealedlore.providers.base import (
    ChatRequest,
    ProviderError,
    StreamCancelled,
    StreamEvent,
    stated_cost,
    stated_count,
    stated_list,
)
from sealedlore.providers.http import get_within, make_client, reply_json
from sealedlore.providers.privacy import TINFOIL
from sealedlore.providers.sealed_ehbp import (
    CACHE_SECRET_FIELD,
    Enclave,
    ModelRetired,
    SealedEhbpProvider,
    SealingTransport,
    Verified,
    _sealing_transport,
    origin_of,
)
from sealedlore.providers.wire import to_wire_messages
from sealedlore.storage.paths import data_home

SERVICE_NAME = "Tinfoil"
# Where tinfoil 0.16.1 is, when the environment names it: the AppImage's
# AppRun does, to its own folder.
FOLDER_VARIABLE = "SEALEDLORE_TINFOIL_V3"
# A source install's, in the data folder (tools/install_tinfoil_v3.py).
FOLDER_NAME = "tinfoil-v3"
# Each step of the document's fetch (the whole of it: tinfoil_v3.FETCH_SECONDS).
DOCUMENT_TIMEOUT_SECONDS = 30.0
LISTING_TIMEOUT_SECONDS = 30.0
# The listing is read again after this long (a model retired meanwhile).
LISTING_MAX_AGE_SECONDS = 10 * 60
# And one that couldn't be read isn't asked for again by each request for this
# long: every one would wait out the listing's time limit first.
LISTING_RETRY_SECONDS = 5 * 60
# The fields a request may carry, the router's for a direct client: NanoGPT's
# list (private_mode.ALLOWED_FIELDS) less `chat_template_kwargs`, which is the
# relay's own per-family shaping. The cache secret is added after.
DIRECT_FIELDS = frozenset(
    {
        "frequency_penalty",
        "logit_bias",
        "max_tokens",
        "messages",
        "model",
        "presence_penalty",
        "reasoning_effort",
        "response_format",
        "seed",
        "stop",
        "stream",
        "stream_options",
        "temperature",
        "top_p",
        "user",
    }
)
PIN_MISMATCH = (
    "Tinfoil's TLS key isn't the attested one: nothing was sent. The enclave is "
    "attested again before the next try."
)
NOT_PINNED = (
    "the connection to Tinfoil wasn't checked against the attested TLS key, so nothing was sent"
)


# --- the attestation -------------------------------------------------------------------


def verifier_folder() -> Path:
    """Where tinfoil 0.16.1 is: the folder the environment names (the
    AppImage's AppRun names its own), else a source install's, in the data
    folder, where tools/install_tinfoil_v3.py puts it."""
    named = os.environ.get(FOLDER_VARIABLE, "").strip()
    return Path(named) if named else data_home() / FOLDER_NAME


def not_installed(folder: Path, problem: str) -> str:
    return (
        f"Tinfoil's attestation can't be checked: its V3 verifier (tinfoil "
        f"{tinfoil_v3.TINFOIL_VERSION}) isn't installed ({problem}). From source, run "
        "`python tools/install_tinfoil_v3.py` in SealedLore's folder with the Python that "
        "runs it; the AppImage carries its own. Nothing was sent, and nothing falls back to "
        "the older attestation."
    )


def _runner_environment() -> dict[str, str]:
    """The verifier's process gets nothing of the app's environment but what
    Windows needs to start a Python at all (as storage/disk.py's children),
    with telemetry's off switches beside it (no_telemetry; {} stays {})."""
    if sys.platform != "win32":
        return {}
    kept = {name: os.environ[name] for name in ("SYSTEMROOT", "SystemRoot") if name in os.environ}
    return child_environment(kept)


@contextmanager
def reads_within(response: httpx.Response, deadline: float) -> Iterator[None]:
    """While in it, each read of `response`'s connection waits no longer than
    the time left before `deadline` (a time.monotonic instant): the client's
    own read timeout is a whole step's (DOCUMENT_TIMEOUT_SECONDS), so a
    server that leaves a read hanging, or holds the end of the stream back,
    would keep the fetch past it. Through the connection's network stream
    (httpcore's `network_stream` extension, whose `read` takes the timeout
    for each read); put back as it was after, for a client used again.
    Without one (a stand-in transport), the reads are the transport's."""
    stream = response.extensions.get("network_stream")
    read = getattr(stream, "read", None)
    if read is None:
        yield
        return

    def within(max_bytes: int, timeout: float | None = None) -> bytes:
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("the deadline passed")
        return read(max_bytes, timeout=left if timeout is None else min(timeout, left))

    stream.read = within
    try:
        yield
    finally:
        del stream.read


def fetch_document(url: str, *, client: httpx.Client | None = None) -> bytes:
    """The V3 document at `url`, fetched without the key through the app's
    own client: https only (the address and any redirect, which isn't
    followed), gzip or deflate at most, each step DOCUMENT_TIMEOUT_SECONDS,
    the body, its end included, within tinfoil_v3.MAX_DOCUMENT_BYTES and
    FETCH_SECONDS: no read waits past the deadline (`reads_within`),
    whatever the server does."""
    try:
        require_https(url)
    except ValueError as exc:
        raise ProviderError(f"{exc}; nothing was sent") from exc
    own = client is None
    if client is None:
        client = make_client(
            url, follow_redirects=False, timeout=httpx.Timeout(DOCUMENT_TIMEOUT_SECONDS)
        )
    deadline = time.monotonic() + tinfoil_v3.FETCH_SECONDS
    try:
        with client.stream("GET", url, headers=tinfoil_v3.FETCH_HEADERS) as response:
            if response.status_code != 200:
                raise ProviderError(
                    f"Tinfoil's attestation document answered HTTP {response.status_code}; "
                    "nothing was sent",
                    status_code=response.status_code,
                )
            with reads_within(response, deadline):
                return tinfoil_v3.read_capped(response.iter_bytes(), deadline=deadline)
    except httpx.HTTPError as exc:
        raise ProviderError(
            f"Tinfoil's attestation document couldn't be fetched: {exc}; nothing was sent"
        ) from exc
    except tinfoil_v3.V3Error as exc:
        raise ProviderError(f"{exc}; nothing was sent") from exc
    finally:
        if own:
            client.close()


def v3_verify(
    host: str,
    origin: str,
    cache_secret: str = "",
    *,
    folder: Path | None = None,
    client: httpx.Client | None = None,
    verify: Callable[..., tinfoil_v3.Facts] = tinfoil_v3.verify,
) -> Verified:
    """Attest Tinfoil's router at `host` from its own V3 document (network;
    a worker thread, within the attempt's ATTEMPT_SECONDS): fetched from
    `origin` (the endpoint's scheme, host and port) for a fresh nonce,
    verified by tinfoil 0.16.1 in a process of its own, the key to seal to
    chosen (post-quantum where offered). The cache secret is the Enclave's
    and isn't the attestation's: nothing is sent with it here."""
    folder = folder if folder is not None else verifier_folder()
    try:
        # Looked into first: from Python 3.14 a file that can't be read is, to
        # `folder_problem`, one that isn't there.
        for part in (folder, folder / "tinfoil", folder / "tinfoil" / "verifier"):
            if os.path.lexists(part):
                os.listdir(part)
        problem = tinfoil_v3.folder_problem(folder)
    except (FileNotFoundError, NotADirectoryError) as exc:
        problem = str(exc)
    except OSError as exc:
        # On Windows, one installed from an administrator's window by a tool of
        # before 3.6.0 can't be read by the app (tools/install_tinfoil_v3.py).
        raise ProviderError(
            f"Tinfoil's V3 verifier in {folder} can't be read ({exc.strerror or exc}); nothing "
            "was sent. In SealedLore's folder, run `python tools/install_tinfoil_v3.py` again"
            + (
                " from a PowerShell window opened as administrator"
                if sys.platform == "win32"
                else ""
            )
        ) from exc
    if problem:
        raise ProviderError(not_installed(folder, problem))
    nonce = tinfoil_v3.new_nonce()
    document = fetch_document(tinfoil_v3.document_url(origin, nonce), client=client)
    try:
        facts = verify(document, nonce, folder, environment=_runner_environment())
        key, suite = tinfoil_v3.sealing_key(facts)
    except tinfoil_v3.NotInstalled as exc:
        raise ProviderError(not_installed(folder, str(exc))) from exc
    except tinfoil_v3.Rejected as exc:
        raise ProviderError(f"Tinfoil's attestation was refused ({exc}); nothing was sent") from exc
    except tinfoil_v3.V3Error as exc:
        raise ProviderError(
            f"Tinfoil's attestation couldn't be checked: its verifier {exc}; nothing was sent"
        ) from exc
    return Verified(
        hpke_public_key=key,
        enclave=host,
        tls_public_key=facts.tls_public_key_fp,
        sealing=suite,
        expires_at=facts.freshness_expires_at,
        attestation=v3_record(host, facts, suite, key),
    )


def measurement_words(facts: tinfoil_v3.Facts) -> str:
    """The registers the hardware measured, each as its name and value."""
    return ", ".join(f"{name} {value}" for name, value in sorted(facts.measurement.items()))


def v3_record(host: str, facts: tinfoil_v3.Facts, suite: str, key: str) -> Attestation:
    """What a V3 attestation proved, as the window shows and a story keeps it."""
    release = facts.code_tag or f"release {facts.code_digest[:12]}"
    expires = facts.freshness_expires_at.strftime("%Y-%m-%d %H:%M UTC")
    detail = (
        f"{host} runs {tinfoil_v3.ROUTER_REPO} {release} (digest {facts.code_digest[:12]}…), "
        f"measured by {facts.hardware}; Tinfoil's V3 attestation, checked on this computer "
        f"by tinfoil {tinfoil_v3.TINFOIL_VERSION}, holds until {expires}; sealed with "
        f"{tinfoil_v3.SUITE_WORDS[suite]}"
    )
    return Attestation(
        verified=True,
        encrypted=True,
        attested="router",
        service=TINFOIL,
        enclave=host,
        hardware=facts.hardware,
        measurement=measurement_words(facts),
        release_digest=facts.code_digest,
        release_tag=facts.code_tag,
        hpke_key_sha256=hashlib.sha256(key.encode()).hexdigest(),
        sealing=suite,
        detail=detail,
    )


# --- the TLS pin -----------------------------------------------------------------------


class TlsPinMismatch(ProviderError):
    """The host's TLS key isn't the attested one, or wasn't checked."""


def spki_sha256(certificate_der: bytes) -> str:
    """The sha256 of a certificate's key (its SubjectPublicKeyInfo, DER), in
    hex: what Tinfoil's attestation binds, as its SDK compares it."""
    from cryptography import x509
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    certificate = x509.load_der_x509_certificate(certificate_der)
    key = certificate.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    return hashlib.sha256(key).hexdigest()


class TlsPin:
    """For httpcore's `trace` extension: the TLS key of `host` must be
    `expected`, checked as each handshake with it completes, before anything
    is written on the connection; and no request's headers go out until one
    was (a CONNECT to a proxy excepted: it carries none of ours). Behind a
    proxy the handshake with the host is the one inside the tunnel; the
    proxy's own (an https proxy) is told apart by the name it was made for."""

    def __init__(self, host: str, expected: str) -> None:
        self.host = host.lower().rstrip(".")
        self.expected = expected.lower()
        self.checked = False
        self._making: str | None = None

    def __call__(self, event_name: str, info: dict[str, Any]) -> None:
        if event_name.endswith(".start_tls.started"):
            self._making = str(info.get("server_hostname") or "").lower().rstrip(".")
        elif event_name.endswith(".start_tls.complete"):
            name, self._making = self._making, None
            if name and name != self.host:
                return  # a proxy's own TLS: the host's is made inside it
            self._check(info.get("return_value"))
        elif event_name.endswith(".send_request_headers.started"):
            request = info.get("request")
            if getattr(request, "method", b"") == b"CONNECT":
                return
            if not self.checked:
                raise TlsPinMismatch(NOT_PINNED)

    def _check(self, stream: Any) -> None:
        extra = getattr(stream, "get_extra_info", None)
        ssl_object = extra("ssl_object") if callable(extra) else None
        try:
            certificate = ssl_object.getpeercert(True) if ssl_object is not None else None
            found = spki_sha256(certificate) if certificate else ""
        except Exception:  # noqa: BLE001 - anything unreadable is a mismatch
            found = ""
        if found != self.expected:
            close = getattr(stream, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:  # noqa: BLE001 - going anyway
                    pass
            raise TlsPinMismatch(PIN_MISMATCH)
        self.checked = True


# --- the listing -----------------------------------------------------------------------


def listing_entries(data: Any) -> dict[str, dict[str, Any]]:
    """Tinfoil's `/v1/models` as the app's listing entries (engine/catalog.py,
    engine/pricing.py, engine/reasoning.py read them): its chat models only,
    each with its prices per million tokens, context window and the efforts
    it takes (`reasoning_efforts`, Tinfoil's `supported_efforts`)."""
    items = data.get("data") if isinstance(data, dict) else None
    entries: dict[str, dict[str, Any]] = {}
    for item in stated_list(items):
        if not isinstance(item, dict) or item.get("type") != "chat":
            continue
        model_id = item.get("id")
        if not isinstance(model_id, str) or not model_id.strip():
            continue
        efforts = [e for e in stated_list(item.get("supported_efforts")) if e in EFFORT_SCALE]
        entry: dict[str, Any] = {
            "id": model_id,
            "name": item.get("name") if isinstance(item.get("name"), str) else model_id,
            "description": item.get("description")
            if isinstance(item.get("description"), str)
            else "",
            "owned_by": "Tinfoil",
            "reasoning_efforts": efforts,
            "capabilities": {
                "reasoning": item.get("reasoning") is True,
                "vision": item.get("multimodal") is True,
            },
        }
        # A whole number above zero that a count can be, or not stated.
        context = item.get("context_window")
        if isinstance(context, int) and stated_count(context):
            entry["context_length"] = context
        pricing = item.get("pricing")
        if isinstance(pricing, dict):
            prompt = stated_cost(pricing.get("inputTokenPricePer1M"))
            completion = stated_cost(pricing.get("outputTokenPricePer1M"))
            if prompt is not None and completion is not None:
                prices: dict[str, Any] = {
                    "prompt": prompt,
                    "completion": completion,
                    "unit": "per_million_tokens",
                }
                cached = stated_cost(pricing.get("cachedInputTokenPricePer1M"))
                if cached is not None:
                    prices["input_cache_read"] = cached
                entry["pricing"] = prices
        entries[model_id] = entry
    return entries


class Listing:
    """Tinfoil's listing, fetched without the key and kept a while; shared
    by a provider and its siblings."""

    def __init__(
        self,
        base_url: str,
        *,
        client: httpx.Client | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.url = base_url.rstrip("/") + "/models"
        self._client = client
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: dict[str, dict[str, Any]] | None = None
        self._at = 0.0
        self._failed_at: float | None = None

    def fetch(self, stopped: Callable[[], bool] | None = None) -> dict[str, dict[str, Any]]:
        """The chat models; ProviderError when the listing can't be read, one
        with no chat model in it included: nothing is known of the models
        then, which isn't that they are gone. A Stop (`stopped`) ends it."""
        with self._lock:
            fresh = self._entries is not None and 0 <= self._clock() - self._at < (
                LISTING_MAX_AGE_SECONDS
            )
            if fresh:
                return dict(self._entries or {})
        client = self._client or make_client(self.url, follow_redirects=False)
        try:
            # No key, no header of ours but what httpx sends: it is public.
            response = get_within(
                client,
                self.url,
                seconds=LISTING_TIMEOUT_SECONDS,
                stopped=stopped,
                timeout=LISTING_TIMEOUT_SECONDS,
            )
            if response.status_code >= 300:
                raise ProviderError(
                    f"Tinfoil's model list answered HTTP {response.status_code}",
                    status_code=response.status_code,
                )
            entries = listing_entries(reply_json(response))
            if not entries:
                raise ProviderError("Tinfoil's model list had no chat model in it")
        except httpx.HTTPError as exc:
            raise ProviderError(f"Tinfoil's model list couldn't be read: {exc}") from exc
        except ValueError as exc:
            raise ProviderError("Tinfoil's model list wasn't JSON") from exc
        finally:
            if self._client is None:
                client.close()
        with self._lock:
            self._entries, self._at = entries, self._clock()
        return dict(entries)

    def known(self, stopped: Callable[[], bool] | None = None) -> dict[str, dict[str, Any]] | None:
        """The listing as last read, fetched if never or not lately; None when
        it can't be read, nor asked for again for LISTING_RETRY_SECONDS.
        StreamCancelled on a Stop (`stopped`)."""
        with self._lock:
            failed = self._failed_at
        if failed is not None and 0 <= self._clock() - failed < LISTING_RETRY_SECONDS:
            return None
        try:
            entries = self.fetch(stopped)
        except StreamCancelled:
            raise
        except ProviderError:
            entries = None
        with self._lock:
            self._failed_at = self._clock() if entries is None else None
        return entries


# --- the request -----------------------------------------------------------------------


def chosen_effort(wanted: str | None, efforts: list[str] | None) -> str | None:
    """The `reasoning_effort` to send: `wanted` if the model lists it, else
    the nearest it lists (the higher on a tie; "none" only when asked for),
    and nothing when it lists none or the listing is unknown: a value the
    model doesn't list is refused with a 400."""
    if not wanted or not efforts:
        return None
    if wanted in efforts:
        return wanted
    if wanted == "none" or wanted not in EFFORT_SCALE:
        return None
    listed = [e for e in efforts if e in EFFORT_SCALE and e != "none"]
    if not listed:
        return None
    target = EFFORT_SCALE.index(wanted)
    return min(listed, key=lambda e: (abs(EFFORT_SCALE.index(e) - target), -EFFORT_SCALE.index(e)))


def direct_body(
    payload: dict[str, Any], request: ChatRequest, efforts: list[str] | None
) -> dict[str, Any]:
    """The body sealed to the router: its own fields, the messages as plain
    text (cache_control blocks mean nothing to vLLM), a stream with its
    usage, and the effort only as the model lists one."""
    body = dict(payload)
    body["messages"] = to_wire_messages(request.messages, use_cache_control=False)
    body["model"] = request.model
    body["stream"] = True
    body["stream_options"] = {"include_usage": True}
    reasoning = body.pop("reasoning", None)
    wanted = reasoning.get("effort") if isinstance(reasoning, dict) else None
    effort = chosen_effort(str(wanted) if wanted else None, efforts)
    if effort:
        body["reasoning_effort"] = effort
    else:
        body.pop("reasoning_effort", None)
    return {key: value for key, value in body.items() if key in DIRECT_FIELDS}


class TinfoilDirect(SealedEhbpProvider):
    relay_name = "Tinfoil"

    def __init__(
        self,
        config: ProviderConfig,
        *,
        enclave: Enclave | None = None,
        transport_factory: SealingTransport = _sealing_transport,
        listing: Listing | None = None,
    ) -> None:
        base = config.base_url.strip().rstrip("/")
        if not urlparse(base).path.strip("/"):
            base += "/v1"  # Tinfoil's API is under /v1
        self.base = base
        self.host = host_of(base)
        super().__init__(
            config,
            enclave=enclave or Enclave(origin_of(base), verifier=partial(v3_verify, self.host)),
            transport_factory=transport_factory,
        )
        self.listing = listing or Listing(base)

    def _twin(self) -> TinfoilDirect:
        return TinfoilDirect(
            self.config,
            enclave=self.enclave,
            transport_factory=self._transport_factory,
            listing=self.listing,
        )

    @property
    def sealed_url(self) -> str:
        return self.base

    @property
    def endpoint(self) -> str:
        return self.base + "/chat/completions"

    def _before_attest(self) -> None:
        """Only https, and to a host: the attestation names the host the key
        may go to."""
        try:
            require_https(self.base)
        except ValueError as exc:
            raise ProviderError(f"{exc}; nothing was sent") from exc
        if urlparse(self.base).scheme != "https" or not self.host:
            raise ProviderError(
                f"{shown(self.base)} isn't an https address, which Tinfoil's attestation "
                "and its TLS pin need; nothing was sent"
            )

    # --- the listing ------------------------------------------------------------------

    def fetch_model_prices(self) -> dict[str, dict[str, Any]]:
        """Tinfoil's chat models, fetched without the key."""
        return self.listing.fetch()

    def fetch_reasoning_defaults(self) -> dict[str, dict[str, Any]] | None:
        return None  # the listing says what each takes, not what it does unasked

    def still_offered(self, model: str) -> bool | None:
        """Whether Tinfoil still lists `model` (public: no key sent). None when
        the list couldn't be read."""
        entries = self.listing.known(self._was_cancelled)
        return None if entries is None else model in entries

    def check_offered(self, model: str) -> None:
        """Raise `ModelRetired`, with what is offered instead, if Tinfoil no
        longer lists `model` (a worker thread)."""
        entries = self.listing.known(self._was_cancelled)
        if entries is not None and model not in entries:
            raise ModelRetired(model, sorted(entries), service=SERVICE_NAME)

    # --- one request ------------------------------------------------------------------

    def _trace(self, event_name: str, info: dict[str, Any]) -> None:
        """Never a request's own trace (`_request_trace` is): one that reaches
        here has no pin, and sends nothing."""
        super()._trace(event_name, info)  # the socket, for Stop
        if event_name.endswith(".send_request_headers.started"):
            raise TlsPinMismatch(NOT_PINNED)

    def _request_trace(self) -> Callable[[str, dict[str, Any]], None]:
        """A fresh pin for this request alone, on the attestation its client
        was made for: what one request's handshake found is never another's
        (two at once on one provider behind an https proxy let the second go
        on the first's check). Nothing of the pin is kept on the provider."""
        verified = self._verified
        if verified is None:
            raise TlsPinMismatch(NOT_PINNED)
        pin = TlsPin(self.host, verified.tls_public_key)
        socket_trace = super()._trace

        def trace(event_name: str, info: dict[str, Any]) -> None:
            socket_trace(event_name, info)  # the socket, for Stop
            pin(event_name, info)

        return trace

    def _prepare(self, request: ChatRequest) -> tuple[str, dict[str, Any], dict[str, str]]:
        self._before_attest()
        # Attested first: nothing goes to the host before the enclave has
        # proved what it is, and the pin is the attested key.
        self._get_client()
        verified = self._verified
        assert verified is not None
        entries = self.listing.known(self._was_cancelled)
        if entries is not None and request.model not in entries:
            raise ModelRetired(request.model, sorted(entries), service=SERVICE_NAME)
        efforts = None
        if entries is not None:
            efforts = list(entries[request.model].get("reasoning_efforts") or [])
        body = direct_body(self._body(request), request, efforts)
        body[CACHE_SECRET_FIELD] = self.enclave.cache_secret
        headers = {**self._headers(), "Accept": "text/event-stream"}
        return self.endpoint, body, headers

    def _stream(self, request: ChatRequest) -> Iterator[StreamEvent]:
        try:
            yield from super()._stream(request)
        except TlsPinMismatch:
            # Whatever answers at the host isn't the enclave attested: attest
            # again before anything more is tried.
            self.enclave.invalidate(self._verified)
            raise


def tinfoil_context(base_url: str, model: str) -> Any:
    """A Tinfoil model's context window from its listing, read without the
    key (Settings → Private → Detect); None when it isn't listed."""
    from sealedlore.providers.context_probe import ContextSize

    entry = (Listing(base_url).known() or {}).get(model)
    tokens = entry.get("context_length") if entry else None
    return ContextSize(tokens=tokens, source="Tinfoil's model list") if tokens else None
