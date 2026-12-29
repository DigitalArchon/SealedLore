"""One place to build an httpx client, so every endpoint gets the same care.

Three things every client here needs and none should have to remember:

- **A local server stays local.** httpx honours `HTTP_PROXY` and friends by
  default (`trust_env`), which would route "http://localhost:11434" through a
  proxy in clear text unless `NO_PROXY` happened to say otherwise. A local
  endpoint (this computer or the local network) is built with
  `trust_env=False`; anything else keeps the
  environment's proxies and certificate settings.
- **A redirect never downgrades.** A 307/308 re-sends the whole body — a
  prompt, or every reference picture — to wherever `Location` points. The
  response hook refuses one whose target isn't https (or http to a local server),
  whether or not the client follows redirects, and one from a server on the
  internet into this computer or the local network.
- **A transport of its own still goes through the proxy.** httpx takes no
  proxy from the environment for a client given its own transport, so such a
  client is told the one the environment gives its address
  (`environment_proxy`), by the same rule as everything else.
- **What comes back is read only so far.** Only gzip and deflate are asked
  for and read (`ACCEPT_ENCODING`, `refuse_unbounded_encoding`), and a reply
  read whole is read to `REPLY_MAX_BYTES` at most, decoded bytes counted
  (`_Client`), a refusal's body and a redirect's (one followed included) to
  `ERROR_BODY_BYTES` (`read_redirect_start`). (The DA apps' standard, Nov 14
  2026.)
- **Every request opens a connection of its own.** A Stop ends a request by
  shutting its socket down, and sees the socket only as it is opened
  (`traced_socket`): on a connection kept from the request before, Stop did
  nothing until the read timed out. One more TLS handshake a request. Before
  the socket is open (the name looked up, the connection made), a Stop ends
  the wait for it (providers/connect.py).
- **A request says nothing of the software but the app's name.** Every one
  goes with `USER_AGENT` ("SealedLore"), whatever headers it was given, and
  none of the headers by which a library describes itself and this computer
  (`says_only_its_name`, no_telemetry.strip_fingerprints): httpx's own
  User-Agent named itself and its version. No telemetry of any kind (the
  author, Dec 21 2026).
"""

from __future__ import annotations

import ipaddress
import re
import socket
import sys
import threading
import time
import urllib.request
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any
from urllib.parse import urlparse

import httpx

from sealedlore.models.config import is_local_host, is_loopback_host
from sealedlore.no_telemetry import strip_fingerprints
from sealedlore.providers.base import ProviderError, StreamCancelled
from sealedlore.providers.connect import Opening, make_stoppable, traced_opening
from sealedlore.storage.atomic import outside_json
from sealedlore.threads import BackgroundThread

# The httpcore trace events that complete with the stream a request will be
# read from, whatever opened it: "connection." for a direct connection,
# "proxy." for TLS through an HTTP proxy's tunnel, "socks." through SOCKS.
_SOCKET_STEPS = (".connect_tcp.complete", ".start_tls.complete")


def traced_socket(event_name: str, info: dict[str, Any]) -> socket.socket | Opening | None:
    """For httpcore's `trace` extension: the socket the request in flight is
    read from, once a connect or TLS step has completed, so a Stop can shut
    it down (a thread blocked reading a socket wakes only then); while such a
    step is under way, what stands for it (`connect.Opening`). The latest
    step's supersedes the one before: TLS wraps the TCP socket and detaches
    it. Only "connection." steps were caught once, and behind HTTPS_PROXY the
    TLS socket came from the proxy's own step: Stop shut down the detached
    TCP socket (a swallowed EBADF) and waited for the next chunk."""
    opening = traced_opening(event_name, info)
    if opening is not None:
        return opening
    if not event_name.endswith(_SOCKET_STEPS):
        return None
    stream = info.get("return_value")
    extra = getattr(stream, "get_extra_info", None)
    sock = extra("socket") if callable(extra) else None
    return sock if isinstance(sock, socket.socket) else None


def shut_down(sock: socket.socket | Opening | None) -> None:
    """Wake whatever is blocked reading `sock`: shutting a socket down does,
    closing it doesn't (but on Windows, where Winsock wakes no read on a
    socket shut down: there it is closed too)."""
    if sock is None:
        return
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass  # already closed, or never connected
    if sys.platform == "win32":
        try:
            sock.close()
        except OSError:
            pass


# How often a request made under `shut_when` looks whether it was stopped.
STOP_POLL_SECONDS = 0.1


@contextmanager
def shut_when(
    stopped: Callable[[], bool] | None, *, even_begun: bool = False
) -> Iterator[dict[str, Any]]:
    """The extensions for one request (httpx's `extensions=`) whose socket is
    shut down as soon as `stopped()` says so, while the block lasts: for a
    request no provider's `cancel` reaches (a TEE reply's record, fetched
    after the reply). Without `stopped`, or with it saying so already as the
    request begins (it is made all the same, as asked), none; with
    `even_begun`, one it says so of already is shut down as it opens (a Stop
    pressed in the moment between the caller's look and this one would
    otherwise never reach it). Its socket is seen as it is opened, so the
    client must keep none (`make_client`'s don't)."""
    if stopped is None or (not even_begun and stopped()):
        yield {}
        return
    lock = threading.Lock()
    held: list[socket.socket | Opening] = []
    over = threading.Event()

    def trace(event_name: str, info: dict[str, Any]) -> None:
        sock = traced_socket(event_name, info)
        if sock is None:
            return
        with lock:
            held[:] = [sock]
        if stopped():
            shut_down(sock)

    def watch() -> None:
        while not over.wait(STOP_POLL_SECONDS):
            if stopped():
                with lock:
                    sock = held[0] if held else None
                shut_down(sock)
                return

    BackgroundThread(target=watch, name="shut-when").start()
    try:
        yield {"trace": trace}
    finally:
        over.set()


@contextmanager
def within(
    seconds: float,
    stopped: Callable[[], bool] | None = None,
    *,
    trace: Callable[[str, dict[str, Any]], None] | None = None,
) -> Iterator[dict[str, Any]]:
    """The extensions for one request held to `seconds` in all, its body
    included, and ended by a Stop (`stopped`), however its server answers. A
    client's own timeout is for each read of it, so a reply sent a little at
    a time was read for as long as the other end cared to send it. Past the
    time, an `httpx.ReadTimeout`, as for a read that timed out; on a Stop,
    StreamCancelled. `trace`: the caller's own, called beside this one's.
    Only the request goes in the block: a reply read in it is whole when it
    is left (one shut down partway can read as having ended)."""
    ends = time.monotonic() + seconds

    def over() -> bool:
        return time.monotonic() >= ends or (stopped is not None and stopped())

    def said(exc: httpx.HTTPError | None) -> None:
        if stopped is not None and stopped():
            raise StreamCancelled() from exc
        if time.monotonic() >= ends:
            raise httpx.ReadTimeout(f"no whole answer within {seconds:.3g} seconds") from exc

    try:
        with shut_when(over, even_begun=True) as extensions:
            if trace is not None:
                shut = extensions["trace"]

                def both(event_name: str, info: dict[str, Any]) -> None:
                    trace(event_name, info)
                    shut(event_name, info)

                extensions = {"trace": both}
            yield extensions
    except httpx.HTTPError as exc:
        said(exc)
        raise
    said(None)


# The longest any list a service publishes (its models, their prices, their
# hosts) may take in all: several times what the largest takes on a slow line.
LISTING_SECONDS = 60.0


def get_within(
    client: httpx.Client,
    url: str,
    *,
    seconds: float | None = None,
    stopped: Callable[[], bool] | None = None,
    **kwargs: Any,
) -> httpx.Response:
    """`client.get(url)` held to `seconds` (LISTING_SECONDS) in all and ended
    by a Stop (`within`), for a list: nothing else ends one, as a chat's
    request is ended by its provider's `cancel`. Stopped already, nothing is
    asked: StreamCancelled."""
    if stopped is not None and stopped():
        raise StreamCancelled()
    with within(LISTING_SECONDS if seconds is None else seconds, stopped) as extensions:
        return client.get(url, extensions=extensions, **kwargs)


def is_local(url: str) -> bool:
    """A server on this computer or the local network (`is_local_host`)."""
    return is_local_host(urlparse(url).hostname or "")


def environment_proxy(url: str) -> str | None:
    """The proxy the environment gives `url` (HTTPS_PROXY, HTTP_PROXY or
    ALL_PROXY, less what NO_PROXY names), read as httpx reads them for a
    client `make_client` builds; None for a server on this computer or the
    local network, which is never reached through one. For a client given its
    own transport, which httpx gives no proxy: the end-to-end encrypted
    request alone of all the app's went direct, from this machine's own
    address, beside a preflight that had gone through the proxy (DA
    Assistant's and DA Media Browser's, Nov 2026)."""
    target = httpx.URL(url)
    if is_local_host(target.host):
        return None
    proxies = urllib.request.getproxies()
    for entry in (proxies.get("no") or "").split(","):
        entry = entry.strip()
        if entry == "*":
            return None
        if entry and _passes_by(entry, target):
            return None
    proxy = proxies.get(target.scheme) or proxies.get("all")
    if not proxy:
        return None
    return proxy if "://" in proxy else f"http://{proxy}"


def _passes_by(entry: str, target: httpx.URL) -> bool:
    """Whether one NO_PROXY entry keeps `target` off the proxy, as httpx reads
    it (curl's rules): "example.com" is it and its subdomains, ".example.com"
    its subdomains alone, an address or "localhost" that host alone, and
    "scheme://host:port" that scheme, host and port. One that can't be read
    keeps nothing off the proxy."""
    if "://" in entry:
        pattern = entry
    elif _is_address(entry, ipaddress.IPv4Address):
        pattern = f"all://{entry}"
    elif _is_address(entry, ipaddress.IPv6Address):
        pattern = f"all://[{entry}]"
    elif entry.lower() == "localhost":
        pattern = f"all://{entry}"
    else:
        pattern = f"all://*{entry}"
    try:
        named = httpx.URL(pattern)
    except httpx.InvalidURL:
        return False
    if named.scheme != "all" and named.scheme != target.scheme:
        return False
    host = named.host
    if host.startswith("*."):
        matched = re.fullmatch(rf".+\.{re.escape(host[2:])}", target.host)
    elif host.startswith("*") and host != "*":
        matched = re.fullmatch(rf"(.+\.)?{re.escape(host[1:])}", target.host)
    else:
        matched = host in ("", "*") or host == target.host
    return bool(matched) and (named.port is None or named.port == target.port)


def _is_address(entry: str, kind: type[ipaddress.IPv4Address | ipaddress.IPv6Address]) -> bool:
    try:
        kind(entry.split("/")[0])
    except ValueError:
        return False
    return True


def is_secure(url: str) -> bool:
    """https anywhere, or http on this computer or the local network: the same
    rule as `require_https`."""
    parsed = urlparse(url)
    if parsed.scheme == "https":
        return True
    return parsed.scheme == "http" and is_local_host(parsed.hostname or "")


def this_computer(url: str) -> bool:
    """`url` is this computer itself (`is_loopback_host`), or the address a
    server listens on (0.0.0.0, ::), which a system connects to itself."""
    host = urlparse(url).hostname or ""
    if is_loopback_host(host):
        return True
    try:
        return ipaddress.ip_address(host).is_unspecified
    except ValueError:
        return False


def refuse_insecure_redirect(response: httpx.Response) -> None:
    """A response hook: a redirect to anywhere the app wouldn't send to directly,
    from a server out on the internet into this computer or the local
    network (a card's link must not reach the router's admin page), or from
    any other machine, one on the local network included, into this computer:
    what listens on this computer alone (Ollama, ComfyUI, a development
    server) trusts whoever can reach it, and a machine on a café's network
    isn't that. This computer may redirect to itself, and a machine on the
    network to itself or another there."""
    if not response.is_redirect:
        return
    location = response.headers.get("location")
    if location is None:
        return
    # httpx runs the hooks before it builds the next request, so `Location` is
    # read here as written, and a relative one ("/c/2") is resolved the way the
    # client will resolve it.
    try:
        target = str(response.request.url.join(location))
    except httpx.InvalidURL:
        target = location
    source = str(response.request.url)
    if not is_secure(target):
        raise ProviderError(
            f"{response.request.url.host} redirected to {target[:120]!r}; refusing to "
            "send over an insecure connection"
        )
    if is_local(target) and not is_local(source):
        raise ProviderError(
            f"{response.request.url.host} redirected to {target[:120]!r}, a server on this "
            "computer or your local network; refused"
        )
    if this_computer(target) and not this_computer(source):
        raise ProviderError(
            f"{response.request.url.host} redirected to {target[:120]!r}, a server on this "
            "computer; refused"
        )


def reply_json(response: httpx.Response) -> Any:
    """A reply's body as JSON, held to the depth limit (`outside_json`), in
    place of `response.json()`, which reads any depth: past it, a
    `json.JSONDecodeError` like any body that isn't JSON."""
    return outside_json(response.content)


# What a reply may be compressed as, asked for on every request and the only
# ones read: gzip and deflate expand at most about a thousandfold, so a piece
# of a reply decoded is a few dozen megabytes at worst before a cap counting
# decoded bytes sees it. Brotli's and zstd's expansion has no such bound, and
# httpx asks for and decodes them whenever their packages are installed, which
# a source install may well have.
ACCEPT_ENCODING = "gzip, deflate"
# What every request of the app's says of itself: its name alone, never the
# library's, the runtime's or their versions (httpx's own is
# python-httpx/<version>): no telemetry of any kind, the headers describing
# the software included (the author, Dec 21 2026). Tinfoil's SDK and
# Sigstore's fetches say the same (providers/sdk_guard.py).
USER_AGENT = "SealedLore"
# What httpx would decode: one of gzip or deflate, once, is read; brotli,
# zstd, or any two stacked (each layer multiplies) are refused. A name httpx
# doesn't know it passes through as it is, and so does this.
_DECODED = frozenset({"gzip", "deflate", "br", "zstd"})
_READ = frozenset({"gzip", "deflate"})
# A reply read whole (a listing, a JSON answer, an attestation) is read this
# far and no further, its decoded bytes counted: a stream is read a line at a
# time (streaming.read_lines), a picture or a video to its own limit
# (media_http.MEDIA_MAX_BYTES).
REPLY_MAX_BYTES = 32 * 1024 * 1024
# A refusal's body (HTTP 400 and up), as far as it is ever read: any
# endpoint's own words fit. Read whole, it could be as large as the endpoint
# liked; the rest is left unread (streaming.read_start reads a stream's so).
ERROR_BODY_BYTES = 64 * 1024


class UnreadEncoding(httpx.DecodingError):
    """A reply compressed some way that isn't read (`refuse_unbounded_encoding`)."""


class ReplyTooLarge(httpx.DecodingError):
    """A reply read whole that ran past REPLY_MAX_BYTES, decoded."""


def refuse_unbounded_encoding(response: httpx.Response) -> None:
    """A response hook: a body compressed as anything but gzip or deflate,
    once, is refused before a byte of it is read or decoded."""
    coded = [
        name
        for name in (
            part.strip().lower()
            for part in response.headers.get_list("content-encoding", split_commas=True)
        )
        if name in _DECODED
    ]
    if len(coded) > 1 or any(name not in _READ for name in coded):
        raise UnreadEncoding(
            f"{response.request.url.host} sent its reply compressed as {', '.join(coded)}, "
            "which isn't read: only gzip or deflate, once",
            request=response.request,
        )


class _Client(httpx.Client):
    """`make_client`'s client: a reply read whole (`get`, `post`, anything
    but `stream`) is read a piece at a time to REPLY_MAX_BYTES, decoded bytes
    counted, and refused past it, with nothing more read; a refusal's body
    (400 and up) only to ERROR_BODY_BYTES, its start kept and the rest left
    unread. httpx would read either all into memory first, however large."""

    def send(
        self, request: httpx.Request, *, stream: bool = False, **kwargs: Any
    ) -> httpx.Response:
        response = super().send(request, stream=True, **kwargs)
        if stream:
            return response
        refused = response.status_code >= 400
        try:
            declared = response.headers.get("content-length", "")
            if (
                not refused
                and request.method != "HEAD"  # whose length is of a body never sent
                and declared.isascii()
                and declared.isdigit()
                and int(declared) > REPLY_MAX_BYTES
            ):
                raise ReplyTooLarge(_too_large(request), request=request)
            body = bytearray()
            for piece in response.iter_bytes():
                body += piece
                if refused and len(body) >= ERROR_BODY_BYTES:
                    del body[ERROR_BODY_BYTES:]
                    break  # its words as far as they go; the rest unread
                if len(body) > REPLY_MAX_BYTES:
                    raise ReplyTooLarge(_too_large(request), request=request)
        except BaseException:
            response.close()
            raise
        if refused:
            response.close()
        # As httpx's own `read` keeps it: what `content`, `text` and `json`
        # give (tests/test_reply_limits.py holds this to the httpx in use).
        response._content = bytes(body)
        return response


def read_redirect_start(response: httpx.Response) -> None:
    """A response hook: a redirect's own body (any 3xx) is read to
    ERROR_BODY_BYTES at most, its start kept and the rest left unread. httpx
    reads a redirect it follows whole before following it, however large,
    where `_Client.send` never sees it (the DA apps' standard, Nov 14 2026)."""
    if not 300 <= response.status_code < 400 or hasattr(response, "_content"):
        return
    body = bytearray()
    try:
        for piece in response.iter_bytes():
            body += piece
            if len(body) >= ERROR_BODY_BYTES:
                del body[ERROR_BODY_BYTES:]
                break  # the rest unread
    finally:
        response.close()
    # As httpx's own `read` keeps it: `read`, `content` and `iter_bytes` give it.
    response._content = bytes(body)


def _too_large(request: httpx.Request) -> str:
    return f"{request.url.host} sent more than {REPLY_MAX_BYTES // (1024 * 1024)} MB; not read"


def says_only_its_name(request: httpx.Request) -> None:
    """A request hook: as each request goes, whatever headers it was given,
    the app's own User-Agent and none of the headers by which software
    describes itself and this computer (no_telemetry.FINGERPRINT_PREFIXES: an
    OpenAI-made client's X-Stainless-*, Google's X-Goog-Api-Client; none of
    the app's own sends one, held all the same). A hook, not a transport
    wrapper, is safe here: nothing in the app reads a request's headers back."""
    strip_fingerprints(request.headers, USER_AGENT)


def make_client(base_url: str, **kwargs: Any) -> httpx.Client:
    """An httpx client for `base_url`: no proxies for a local endpoint, the
    redirect guard, only gzip and deflate, a reply read whole read to
    REPLY_MAX_BYTES, no connection kept for the next request (so that a Stop
    reaches every one, while it is being opened too), and the app's own
    User-Agent (USER_AGENT, whatever `headers` says). `kwargs` go to
    `httpx.Client` as they are."""
    kwargs.setdefault("trust_env", not is_local(base_url))
    kwargs.setdefault("limits", httpx.Limits(max_keepalive_connections=0))
    headers = httpx.Headers(kwargs.pop("headers", None))
    headers.setdefault("Accept-Encoding", ACCEPT_ENCODING)
    headers["User-Agent"] = USER_AGENT
    hooks = dict(kwargs.pop("event_hooks", None) or {})
    hooks["request"] = [*hooks.get("request", ()), says_only_its_name]
    hooks["response"] = [
        *hooks.get("response", ()),
        refuse_insecure_redirect,
        refuse_unbounded_encoding,
        read_redirect_start,
    ]
    client = _Client(headers=headers, event_hooks=hooks, **kwargs)
    for transport in (client._transport, *client._mounts.values()):  # its proxies' among them
        make_stoppable(transport)
    return client
