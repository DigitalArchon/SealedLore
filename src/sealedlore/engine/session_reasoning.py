"""The session's side of reasoning levels (engine/reasoning.py): what each
model lists and does by default, which models reason unasked, and each
request's parameters.

Every request the engine builds takes its `params` from `story_params` (the
story model's own turns) or `side_params` (everything else);
tests/test_reasoning.py fails on one that doesn't.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sealedlore.engine.background import STOP_POLL_SECONDS
from sealedlore.engine.pricing import parse_price
from sealedlore.engine.reasoning import (
    EXCESSIVE_REASONING,
    CallKind,
    caught_note,
    level_for,
    listed,
    params_for,
    reasoning_for,
    reasons_unasked,
)
from sealedlore.ids import utc_now_iso
from sealedlore.models.config import ModelPrice, ModelReasoning
from sealedlore.models.generation import GenerationParams, ReasoningConfig
from sealedlore.models.node import Node
from sealedlore.providers.base import ChatProvider, ChatRequest, StreamCompleted
from sealedlore.providers.privacy import NANOGPT_PRIVATE
from sealedlore.providers.private_catalog import tee_counterpart
from sealedlore.storage.repository import CONFIG_LOCK
from sealedlore.threads import BackgroundThread, on_window_thread

# How long a model's listed reasoning levels are kept before they're fetched again.
LISTING_DAYS = 7
# The longest the calls of a session wait, in all, for the endpoints' lists of
# models. Every endpoint in Settings is asked, one after another, and one that
# doesn't answer would hold every request: they go without, and what the lists
# say is used from when it comes.
LISTING_WAIT_SECONDS = 30.0
# The window's own thread, once they are asked for, no longer than this.
WINDOW_WAIT_SECONDS = 0.5
# Lists that couldn't be read are asked for again after this long.
LISTING_RETRY_SECONDS = 60.0


@dataclass
class _ListingRead:
    """One reading of the endpoints' lists, on a thread of its own."""

    began: float
    until: float  # nobody waits for it past this
    done: threading.Event = field(default_factory=threading.Event)
    ended: float = 0.0


def _fresh(facts: ModelReasoning) -> bool:
    if not facts.fetched_at or not facts.defaults_checked:
        return False
    try:
        fetched = datetime.fromisoformat(facts.fetched_at.replace("Z", "+00:00"))
    except ValueError:
        return False
    if fetched.tzinfo is None:
        fetched = fetched.replace(tzinfo=UTC)
    return datetime.now(UTC) - fetched < timedelta(days=LISTING_DAYS)


class ReasoningRuntime:
    """Mixed into StorySession."""

    def _init_reasoning(self) -> None:
        self._reasoning_lock = threading.Lock()
        # A memory-only chat's: it teaches the config nothing.
        self._session_reasoning: dict[str, ModelReasoning] = {}
        self._reasoning_misses: set[str] = set()
        # Both listings, read once a session into each model's facts and
        # prices (the two are ~2.7 MB; nothing else of them is kept).
        self._listing_lock = threading.Lock()
        self._listing_read: _ListingRead | None = None
        self._listed: dict[str, ModelReasoning] | None = None
        self._listed_prices: dict[str, ModelPrice] | None = None
        # Models caught reasoning unasked since the notices were last said.
        self._caught_reasoning: list[str] = []

    def _reasoning_store(self) -> dict[str, ModelReasoning]:
        return self._session_reasoning if self.memory_only else self.config.model_reasoning

    def reasoning_facts(self, model: str) -> ModelReasoning | None:
        """What is known about `model`'s reasoning: the listing (fetched when
        missing or a week old, never in a private scene, where the main
        endpoint isn't called) and the "reasons unasked" mark."""
        known = self._known_reasoning(model)
        if known is not None and _fresh(known):
            return known
        if model in self._reasoning_misses or self.in_private:
            return known
        self._read_listing()
        if self._listed is None:
            return known  # not read, which says nothing of the model
        found = self._listed.get(model)
        if found is None:
            self._reasoning_misses.add(model)
            return known
        found = found.model_copy()
        found.fetched_at = utc_now_iso()
        found.unasked_at = known.unasked_at if known is not None else None

        # On whichever thread asked: the store is the config's (CONFIG_LOCK),
        # and the window's thread doesn't wait long for it (`_learned`).
        def put() -> None:
            with self._reasoning_lock:
                self._reasoning_store()[model] = found

        self._learned(put)
        return found

    def _read_listing(self) -> None:
        """Every listed model's facts and prices (`_listed`), read on first
        need in the session, on a thread of its own: waited for within
        LISTING_WAIT_SECONDS and until a Stop, never by a request that could
        go without. Lists that couldn't be read are asked for again after
        LISTING_RETRY_SECONDS, waited for with what is left of that time."""
        with self._listing_lock:
            if self._listed is not None:
                return
            now, read = time.monotonic(), self._listing_read
            if read is None or (read.done.is_set() and now - read.ended >= LISTING_RETRY_SECONDS):
                left = LISTING_WAIT_SECONDS if read is None else max(0.0, read.until - read.ended)
                read = self._listing_read = _ListingRead(now, now + left)
                BackgroundThread(
                    target=self._fetch_listing, args=(read, self.provider), name="model-lists"
                ).start()
        until = read.until
        if on_window_thread():
            until = min(until, read.began + WINDOW_WAIT_SECONDS)
        while not read.done.is_set() and not self.stop_pressed():
            wait = until - time.monotonic()
            if wait <= 0:
                return
            read.done.wait(min(wait, STOP_POLL_SECONDS))

    def _fetch_listing(self, read: _ListingRead, provider: ChatProvider) -> None:
        """On the reading's own thread. Whatever goes wrong, a list of a shape
        nothing here foresaw included, nothing is known then, and the turn that
        wanted it goes; a model's odd entry costs that model's facts alone. A
        `private/` model takes its `TEE/` counterpart's default, as it takes
        its prices. Defaults that couldn't be read leave the facts unchecked,
        so a later session tries again."""
        try:
            listing = provider.fetch_model_prices()
            try:
                defaults = provider.fetch_reasoning_defaults() or {}
                checked = True
            except Exception:  # noqa: BLE001 - the list itself was read
                defaults, checked = {}, False
            facts_by_model: dict[str, ModelReasoning] = {}
            prices: dict[str, ModelPrice] = {}
            for model, entry in listing.items():
                try:
                    own = defaults.get(model)
                    if own is None and self.privacy(model).service == NANOGPT_PRIVATE:
                        twin = tee_counterpart(model, defaults)
                        own = defaults.get(twin) if twin else None
                    facts = listed(entry, own)
                    price = parse_price(entry) if entry else None
                except Exception:  # noqa: BLE001, S112 - this model's facts alone
                    continue
                if facts is not None:
                    facts.defaults_checked = checked
                    facts_by_model[model] = facts
                if price is not None:
                    prices[model] = price
            # The prices first: `_listed` says both are in.
            self._listed_prices, self._listed = prices, facts_by_model
        except Exception:  # noqa: BLE001, S110 - asked for again later
            pass
        finally:
            read.ended = time.monotonic()
            read.done.set()

    def listed_prices(self) -> dict[str, ModelPrice] | None:
        """The listing's prices, read with the facts; None when it couldn't
        be read, or hasn't been yet."""
        self._read_listing()
        return self._listed_prices

    def _known_reasoning(self, model: str) -> ModelReasoning | None:
        with self._reasoning_lock:
            return self._reasoning_store().get(model) or self.config.model_reasoning.get(model)

    def _params(self, kind: CallKind, model: str, fixed: dict[str, Any]) -> GenerationParams:
        """Every level needs the listing now, "as low as possible" for the
        model's default: fetched once a session, kept a week per model."""
        return params_for(
            self.config,
            kind,
            model,
            self.reasoning_facts(model),
            privacy=self.privacy(model),
            **fixed,
        )

    def reasoning_sent(self, kind: CallKind, model: str) -> ReasoningConfig:
        """What a call of `kind` to `model` would ask, from what is known now
        (nothing is fetched: for the window's tools)."""
        return reasoning_for(
            level_for(self.config, kind),
            model,
            self._known_reasoning(model),
            privacy=self.privacy(model),
        )

    def story_params(self, model: str, **fixed: Any) -> GenerationParams:
        """A story-model turn's parameters: the author's generation settings
        and their story reasoning level."""
        return self._params("story", model, fixed)

    def side_params(self, model: str, **fixed: Any) -> GenerationParams:
        """Any other call's parameters: its own limits, and the author's level
        for other calls."""
        return self._params("side", model, fixed)

    def _watch_reasoning(self, request: ChatRequest, completed: StreamCompleted) -> None:
        """On whichever thread the reply came back: it reasoned though its
        request asked for nothing. At length, the model is marked."""
        if completed.reasoning_tokens < EXCESSIVE_REASONING:
            return
        model = request.model
        with CONFIG_LOCK, self._reasoning_lock:  # the store is the config's (CONFIG_LOCK)
            store = self._reasoning_store()
            known = store.get(model) or self.config.model_reasoning.get(model)
            if reasons_unasked(known):
                return
            facts = (known or ModelReasoning()).model_copy()
            facts.unasked_at = utc_now_iso()
            store[model] = facts
            self._caught_reasoning.append(model)
        self._save_config()

    def reasoning_notices(self, passage: Node | None = None) -> list[str]:
        """What to tell the author about models caught reasoning unasked since
        last asked, once each. With `passage`, they are kept on it too, for
        the transcript to show under it."""
        with self._reasoning_lock:
            caught, self._caught_reasoning = self._caught_reasoning, []
        models = list(dict.fromkeys(caught))
        if models and passage is not None:
            passage.meta.reasoning_caught = list(
                dict.fromkeys([*passage.meta.reasoning_caught, *models])
            )
            self.save()
        return [caught_note(model) for model in models]
