"""One provider for the session that sends each request to its model's endpoint.

The author (Oct 2026): Anthropic doesn't serve most of the models SealedLore
uses, so there may be several endpoints with a key each, and a model names
the one it is reached through ("Anthropic::claude-opus-5-5"; a bare id is the
default endpoint's, models/config.py). The session keeps one `ChatProvider`
and every side call names its model in its `ChatRequest`, so this is the one
place that resolves: a real client per endpoint (`make_chat_provider`), made
on first use, given a copy of the request with the bare id. An end-to-end
encrypted model (providers/privacy.py: a `private/` model, any on a sealed
endpoint, one of Chutes' -TEE models) gets its endpoint's sealing client, as
it always did, because the client is chosen by the model it is first asked
for; a Chutes endpoint's ordinary models get its plain client beside it.

What the session hangs on a provider (`route_watch`, `reasoning_watch`) is
passed down to each client, wrapped so the session sees the qualified
reference and not the bare id the client sent: its facts and prices are
keyed by the reference (`Config.model_reasoning`, `Config.model_prices`).
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from dataclasses import replace
from typing import Any

from sealedlore.call_log import CALLS
from sealedlore.models.config import Config, ProviderConfig, qualify, split_model
from sealedlore.providers.base import (
    ChatProvider,
    ChatRequest,
    ProviderError,
    StreamCancelled,
    StreamCompleted,
    StreamEvent,
)
from sealedlore.providers.privacy import privacy_for

Watch = Callable[[ChatRequest, StreamCompleted], None] | None
# Why a request for a model, about to go where it is this private, mustn't
# (`ChatProvider.privacy_lock`).
Lock = Callable[[str, Any], str | None] | None
# Makes the client for an endpoint, given its settings with the model the
# first request names (`make_chat_provider` chooses the client by it).
Make = Callable[[ProviderConfig], ChatProvider]
# A client is one endpoint's, and a sealing client (an end-to-end encrypted
# model's, `privacy_for`) is kept apart from the plain one on the same
# endpoint, by the service that seals it ("" for the plain one): one endpoint
# may hold two (a `private/` id is NanoGPT's wherever it is typed, a -TEE one
# on a Chutes endpoint Chutes'), and kept as one "sealed" client, whichever
# was made first was handed the other's models and refused them all.
Key = tuple[str, str]


def listing_key(config: Config) -> str:
    """What a fetched listing belongs to: every endpoint's name, address and
    key (as a number of this process's own, never the key) and which is the
    default, so a catalog kept for an hour is refetched when any of them
    changes: with a wrong key typed, the list from before looked right."""
    parts = [
        f"{p.name}={p.base_url.strip().rstrip('/')}|{p.api}|{hash(p.api_key.strip()):x}"
        for p in config.providers
    ]
    return f"{config.active_provider_name or ''}@" + ";".join(parts)


class EndpointsProvider(ChatProvider):
    def __init__(
        self,
        config: Config,
        *,
        make: Make | None = None,
        providers: dict[Key, ChatProvider] | None = None,
    ) -> None:
        """`config` is read live (its endpoints and default), so the clients
        follow a Settings change; one made for settings since changed is
        made again. `make` builds a client (tests give one that hands out
        mocks); `providers` are clients already made, by (endpoint, sealing
        service or "")."""
        self.config = config
        self._make: Make = make or _make_chat_provider
        self._lock = threading.Lock()
        self._providers: dict[Key, ChatProvider] = dict(providers or {})
        # The settings each client was made for, to notice a change.
        self._made_for: dict[Key, ProviderConfig] = {}
        self._cancelled = False
        self._sibling: EndpointsProvider | None = None
        self._route_watch: Watch = None
        self._reasoning_watch: Watch = None
        self._tee_watch: Watch = None
        self._privacy_lock: Lock = None
        # Why an endpoint's listing couldn't be fetched, by name, after a
        # fetch (`fetch_model_prices`): the others' models are still listed.
        self.listing_problems: dict[str, str] = {}

    # --- the watches the session hangs on its provider ----------------------------

    @property
    def route_watch(self) -> Watch:  # type: ignore[override]
        return self._route_watch

    @route_watch.setter
    def route_watch(self, watch: Watch) -> None:
        self._route_watch = watch
        with self._lock:
            for (name, _service), provider in self._providers.items():
                provider.route_watch = self._wrapped(name, watch)

    @property
    def reasoning_watch(self) -> Watch:  # type: ignore[override]
        return self._reasoning_watch

    @reasoning_watch.setter
    def reasoning_watch(self, watch: Watch) -> None:
        self._reasoning_watch = watch
        with self._lock:
            for (name, _service), provider in self._providers.items():
                provider.reasoning_watch = self._wrapped(name, watch)

    @property
    def tee_watch(self) -> Watch:  # type: ignore[override]
        return self._tee_watch

    @tee_watch.setter
    def tee_watch(self, watch: Watch) -> None:
        self._tee_watch = watch
        with self._lock:
            for (name, _service), provider in self._providers.items():
                provider.tee_watch = self._wrapped(name, watch)

    @property
    def privacy_lock(self) -> Lock:  # type: ignore[override]
        return self._privacy_lock

    @privacy_lock.setter
    def privacy_lock(self, lock: Lock) -> None:
        self._privacy_lock = lock

    def _wrapped(self, endpoint: str, watch: Watch) -> Watch:
        """The watch as a client calls it, with its request's model put back
        into the reference the session sent."""
        if watch is None:
            return None

        def report(request: ChatRequest, completed: StreamCompleted) -> None:
            ref = qualify(endpoint, request.model, self.config.active_provider_name)
            watch(replace(request, model=ref), completed)

        return report

    # --- resolving ----------------------------------------------------------------

    def resolve(self, model: str) -> tuple[ProviderConfig, str]:
        """(the endpoint `model` is reached through, its bare id). Raises
        ProviderError for a reference naming an endpoint that isn't set up,
        or a bare id with no default endpoint."""
        name, bare = split_model(model)
        settings = self.config.endpoint_for(model)
        if settings is None:
            if name is None:
                raise ProviderError(
                    "No endpoint is set up: set a base URL, API key and model under "
                    "File → Settings → Endpoints."
                )
            raise ProviderError(
                f"{bare} is on the endpoint {name!r}, which isn't set up (File → Settings → "
                "Endpoints); nothing was sent"
            )
        return settings, bare

    def endpoint_for(self, model: str) -> ProviderConfig | None:
        """The endpoint a reference is reached through, or None (no error)."""
        return self.config.endpoint_for(model)

    def provider_for(self, model: str) -> ChatProvider:
        """The client `model`'s endpoint is reached through, made on first use."""
        settings, bare = self.resolve(model)
        return self._provider(settings.model_copy(update={"model": bare}))

    def _provider(self, settings: ProviderConfig) -> ChatProvider:
        """The client for `settings` (its model the one asked for now): the
        plain one, or its service's sealing one for an end-to-end encrypted
        model (every model on a sealed endpoint)."""
        privacy = privacy_for(settings.model, settings)
        key = (settings.name, privacy.service if privacy.sealed else "")
        with self._lock:
            made = self._providers.get(key)
            made_for = self._made_for.get(key)
            if made is not None and (made_for is None or _same_endpoint(made_for, settings)):
                return made
            if made is not None:
                _close(made)  # the endpoint's settings changed under it
            provider = self._make(settings)
            self._providers[key] = provider
            self._made_for[key] = settings
            provider.route_watch = self._wrapped(settings.name, self._route_watch)
            provider.reasoning_watch = self._wrapped(settings.name, self._reasoning_watch)
            provider.tee_watch = self._wrapped(settings.name, self._tee_watch)
            if self._cancelled:
                provider.cancel()  # a Stop pressed before any client existed still holds
        return provider

    def _forwarded(
        self, request: ChatRequest, *, sending: bool = False
    ) -> tuple[ChatProvider, ChatRequest]:
        """The client for `request`'s model and the request it is given. One
        about to be sent (`sending`) is first held to the session's lock: a
        chat recorded as end-to-end encrypted is never handed to a client
        less private, nor to another service's, whatever its endpoint now
        says (`privacy_lock`)."""
        settings, bare = self.resolve(request.model)
        lock = self._privacy_lock
        if sending and lock is not None:
            refusal = lock(request.model, privacy_for(bare, settings))
            if refusal:
                raise ProviderError(refusal)
        provider = self._provider(settings.model_copy(update={"model": bare}))
        return provider, replace(request, model=bare)

    # --- ChatProvider -------------------------------------------------------------

    def build_payload(self, request: ChatRequest) -> dict[str, Any]:
        provider, inner = self._forwarded(request)
        payload = provider.build_payload(inner)
        # This request, not the copy the client was given, is the one sent.
        CALLS.built(request)
        return payload

    def stream(self, request: ChatRequest) -> Iterator[StreamEvent]:
        with self._lock:
            if self._cancelled:
                raise StreamCancelled()
        provider, inner = self._forwarded(request, sending=True)
        yield from provider.stream(inner)

    def complete(self, request: ChatRequest) -> tuple[str, StreamCompleted]:
        with self._lock:
            if self._cancelled:
                raise StreamCancelled()
        provider, inner = self._forwarded(request, sending=True)
        return provider.complete(inner)

    def cancel(self) -> None:
        with self._lock:
            self._cancelled = True
            made = list(self._providers.values())
        for provider in made:
            provider.cancel()
        if self._sibling is not None:
            self._sibling.cancel()

    def reset_cancel(self) -> None:
        with self._lock:
            self._cancelled = False
            made = list(self._providers.values())
        for provider in made:
            provider.reset_cancel()
        if self._sibling is not None:
            self._sibling.reset_cancel()

    def close(self) -> None:
        with self._lock:
            made, self._providers, self._made_for = list(self._providers.values()), {}, {}
        for provider in made:
            _close(provider)
        if self._sibling is not None:
            self._sibling.close()
            self._sibling = None

    def sibling(self) -> EndpointsProvider:
        """A second provider for a call made alongside one of this one's:
        each endpoint's client is that client's own sibling, made when first
        used, so an endpoint never used opens nothing. Built once; a cancel
        here reaches it, and one that stands as it is made holds for it too
        (a Stop pressed just before the reads after a passage first asked
        for their lines stopped the first read alone). Its own sibling is a
        third line, each client the sibling of the second's
        (`base.side_by_side`)."""
        if self._sibling is None:
            made = EndpointsProvider(self.config, make=self._make_sibling)
            with self._lock:
                # Under the lock `cancel` sets its flag under: it either sees
                # the sibling there, or was seen here.
                self._sibling = made
                cancelled = self._cancelled
            if cancelled:
                made.cancel()
        self._sibling.route_watch = self._route_watch
        self._sibling.reasoning_watch = self._reasoning_watch
        self._sibling.tee_watch = self._tee_watch
        self._sibling.privacy_lock = self._privacy_lock
        return self._sibling

    def detached(self) -> EndpointsProvider:
        """An independent provider for background work: each endpoint's
        client is a detached copy of this one's, made when first used. No
        Stop of a turn reaches it, one standing as it is made included. The
        caller closes it."""
        detached = EndpointsProvider(self.config, make=self._make_detached)
        detached.route_watch = self._route_watch
        detached.reasoning_watch = self._reasoning_watch
        detached.tee_watch = self._tee_watch
        detached.privacy_lock = self._privacy_lock
        return detached

    def _make_sibling(self, settings: ProviderConfig) -> ChatProvider:
        base = self._provider(settings)
        sibling = getattr(base, "sibling", None)
        # A client with no sibling of its own (the scripted mock) serves both.
        return sibling() if callable(sibling) else base

    def _make_detached(self, settings: ProviderConfig) -> ChatProvider:
        base = self._provider(settings)
        detached = getattr(base, "detached", None)
        return detached() if callable(detached) else base

    # --- the listings -------------------------------------------------------------

    def _plain(self, settings: ProviderConfig) -> ChatProvider:
        """An endpoint's plain client (never the sealing one): the listings
        are the endpoint's, whatever model is asked for."""
        return self._provider(settings.model_copy(update={"model": ""}))

    def _endpoints(self) -> list[ProviderConfig]:
        """Every endpoint, the default first."""
        default = self.config.active_provider()
        others = [p for p in self.config.providers if default is None or p is not default]
        return ([default] if default is not None else []) + others

    def fetch_model_prices(self) -> dict[str, dict[str, Any]]:
        """Every endpoint's listing in one, each entry keyed by its reference
        (bare on the default endpoint) and carrying `endpoint` (the name) and
        `endpoint_api` (what it speaks). An endpoint whose listing fails is
        noted in `listing_problems` and the others' models are still listed,
        whatever its listing failed with (one of an odd shape is no reason to
        lose the rest); only every endpoint failing raises."""
        listing: dict[str, dict[str, Any]] = {}
        problems: dict[str, str] = {}
        endpoints = self._endpoints()
        for settings in endpoints:
            try:
                found = self._plain(settings).fetch_model_prices()
            except Exception as exc:  # noqa: BLE001 - said, and the others listed
                problems[settings.name] = _why(exc)
                continue
            for model_id, entry in found.items():
                ref = qualify(settings.name, model_id, self.config.active_provider_name)
                listing[ref] = {
                    **entry,
                    "id": ref,
                    "endpoint": settings.name,
                    "endpoint_api": settings.speaks(),
                }
        self.listing_problems = problems
        if not listing and problems:
            raise ProviderError(
                "; ".join(f"{name}: {why}" for name, why in problems.items())
                if len(problems) > 1
                else next(iter(problems.values()))
            )
        if not endpoints:
            raise ProviderError(
                "No endpoint is set up: set a base URL, API key and model under "
                "File → Settings → Endpoints."
            )
        return listing

    def fetch_reasoning_defaults(self) -> dict[str, dict[str, Any]] | None:
        """Every endpoint's defaults in one, keyed as the listing is; None
        when no endpoint states any. Only every endpoint failing raises."""
        defaults: dict[str, dict[str, Any]] = {}
        failures: list[str] = []
        said = False
        endpoints = self._endpoints()
        for settings in endpoints:
            try:
                found = self._plain(settings).fetch_reasoning_defaults()
            except Exception as exc:  # noqa: BLE001 - as the listing's
                failures.append(f"{settings.name}: {_why(exc)}")
                continue
            if found is None:
                continue
            said = True
            for model_id, entry in found.items():
                defaults[qualify(settings.name, model_id, self.config.active_provider_name)] = entry
        if failures and len(failures) == len(endpoints):
            raise ProviderError("; ".join(failures))
        return defaults if said else None


def _same_endpoint(first: ProviderConfig, second: ProviderConfig) -> bool:
    """The settings a client was made for still stand: everything but the
    model, which is the request's."""
    return first.model_copy(update={"model": ""}) == second.model_copy(update={"model": ""})


def _why(exc: Exception) -> str:
    """A listing's failure in words: ours as written, any other by its kind."""
    if isinstance(exc, ProviderError):
        return str(exc)
    return f"its model list couldn't be read ({type(exc).__name__})"


def _close(provider: ChatProvider) -> None:
    close = getattr(provider, "close", None)
    if callable(close):
        close()


def _make_chat_provider(settings: ProviderConfig) -> ChatProvider:
    # Imported here: providers/__init__.py imports this module.
    from sealedlore.providers import make_chat_provider

    return make_chat_provider(settings)
