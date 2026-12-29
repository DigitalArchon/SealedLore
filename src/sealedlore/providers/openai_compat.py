"""Streaming client for any OpenAI-compatible /chat/completions endpoint.

Default target is nano-gpt (https://nano-gpt.com/api/v1); anything speaking
the same protocol works, including OpenRouter. Endpoint-specific request
fields go through ProviderConfig.extra_body rather than growing a flag here.
The HTTP machinery (one client, cancel, retries, siblings) is
`providers/streaming.py`, shared with the native Anthropic client.
"""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable, Iterator
from typing import Any

import httpx

from sealedlore.call_log import CALLS
from sealedlore.models.config import on_chutes, on_nanogpt
from sealedlore.providers.base import (
    ChatRequest,
    ProviderError,
    ReasoningDelta,
    StreamCancelled,
    StreamCompleted,
    StreamEvent,
    TextDelta,
    checked_key,
    parse_usage,
    stated_cost,
    stated_count,
)
from sealedlore.providers.http import get_within, reply_json
from sealedlore.providers.privacy import plain_refusal, privacy_for
from sealedlore.providers.private_catalog import (
    fetch_private_ids,
    offers_private_mode,
    private_entries,
)
from sealedlore.providers.reasoning_defaults import fetch_reasoning_defaults
from sealedlore.providers.streaming import StreamingHttpProvider, read_lines
from sealedlore.providers.tee_price import Carried
from sealedlore.providers.wire import build_chat_payload, cache_headers
from sealedlore.storage.atomic import outside_json

SSE_DATA_PREFIX = "data:"
SSE_DONE = "[DONE]"


def _malformed(data: str) -> ProviderError:
    return ProviderError(f"malformed stream chunk: {data[:200]!r}")


def with_reported_cost(usage: dict[str, Any], pricing: dict[str, Any]) -> dict[str, Any]:
    """Fill a missing `cost` from a separate pricing record, when one came.

    The usage block stays as the endpoint sent it otherwise, so the API log
    keeps the verbatim record plus the one field we could vouch for.
    """
    if not pricing or stated_cost(usage.get("cost")) is not None:
        return usage
    cost = pricing.get("cost", pricing.get("amount"))
    if stated_cost(cost) is None:
        return usage
    return {**usage, "cost": cost, "cost_source": "x_nanogpt_pricing"}


class OpenAICompatibleProvider(StreamingHttpProvider):
    @property
    def endpoint(self) -> str:
        return self.config.base_url.rstrip("/") + "/chat/completions"

    def fetch_model_prices(self) -> dict[str, dict[str, Any]]:
        """GET /models (detailed): nano-gpt lists prices only with ?detailed=true.
        A Chutes endpoint lists Chutes' public list, without the key
        (providers/chutes_catalog.py)."""
        if on_chutes(self.config.base_url):
            from sealedlore.providers.chutes_catalog import fetch_chutes_models

            return fetch_chutes_models(self._get_client())
        url = self.config.base_url.rstrip("/") + "/models"
        try:
            response = get_within(
                self._get_client(),
                url,
                params={"detailed": "true"},
                headers=self._headers(),
                timeout=30.0,
            )
        except httpx.HTTPError as exc:
            raise ProviderError(f"couldn't fetch the models list: {exc}") from exc
        if response.status_code >= 400:
            raise ProviderError(
                f"{url} returned HTTP {response.status_code}", status_code=response.status_code
            )
        try:
            data = reply_json(response)
        except ValueError as exc:
            raise ProviderError("the models list wasn't JSON") from exc
        items = data.get("data", []) if isinstance(data, dict) else data
        if not isinstance(items, list):
            # `{"data": null}`, say: an endpoint with no model to list may
            # answer so, and it is one whose list isn't known.
            raise ProviderError("the models list wasn't a list of models")
        listing = {
            item["id"]: item
            for item in items
            if isinstance(item, dict) and isinstance(item.get("id"), str)
        }
        if offers_private_mode(self.config.base_url):
            # The end-to-end encrypted models, listed apart (private_catalog).
            listing.update(private_entries(fetch_private_ids(self.config.base_url), listing))
        return listing

    def fetch_reasoning_defaults(self) -> dict[str, dict[str, Any]] | None:
        """NanoGPT states each model's default reasoning in its web listing;
        no other endpoint is known to."""
        if not on_nanogpt(self.config.base_url):
            return None
        return fetch_reasoning_defaults(self.config.base_url)

    def _headers(self) -> dict[str, str]:
        if self.config.key_withheld:
            raise ProviderError(self.config.key_withheld)
        headers = {"Content-Type": "application/json"}
        if self.config.api_key:
            key = checked_key(self.config.api_key, self.config.name or "this endpoint")
            headers["Authorization"] = f"Bearer {key}"
        return headers

    def build_payload(self, request: ChatRequest) -> dict[str, Any]:
        """The body as sent, the request remembered for the call log
        (call_log.py `built`)."""
        CALLS.built(request)
        return self._body(request)

    def _body(self, request: ChatRequest) -> dict[str, Any]:
        return build_chat_payload(request, provider_extra_body=self.config.extra_body)

    # --- what a subclass may change about one request (providers/private_mode.py)

    def _prepare(self, request: ChatRequest) -> tuple[str, dict[str, Any], dict[str, str]]:
        """The URL, body and headers of one request."""
        # A sealed endpoint first, by its address (`plain_refusal`), or one of
        # Chutes' TEE models on its hosts, then an end-to-end encrypted model
        # on any other (a `private/` one): each is only ever sent sealed to
        # its attested enclave, and this client would send it in the clear
        # (providers/privacy.py).
        refusal = plain_refusal(self.endpoint, api=self.config.api, model=request.model)
        if refusal:
            raise ProviderError(refusal)
        if privacy_for(request.model, self.config).sealed:
            raise ProviderError(
                f"{request.model} is end-to-end encrypted and can only be sent through "
                "the encrypted client; nothing was sent"
            )
        return (
            self.endpoint,
            self._body(request),
            {**self._headers(), **cache_headers(request)},
        )

    def _request_trace(self) -> Callable[[str, dict[str, Any]], None]:
        """The `trace` extension for one request, made as it goes: the
        provider's own (the socket, for Stop). A subclass whose check is the
        request's own (providers/tinfoil_direct.py, its TLS pin) makes one per
        request, so two at once never share what one of them found."""
        return self._trace

    def _sealing(self) -> str | None:
        """The suite an end-to-end encrypted client sealed the request with."""
        return None

    def _accept(self, response: httpx.Response) -> None:
        """Called on a successful response before its body is read."""

    def _finish(self, finish_reason: str | None, saw_done: bool) -> None:
        """Called once the stream has ended, before it counts as complete."""

    sealed_replies = False

    def _stream(self, request: ChatRequest) -> Iterator[StreamEvent]:
        url, payload, headers = self._prepare(request)
        usage_raw: dict[str, Any] = {}
        pricing: dict[str, Any] = {}
        finish_reason: str | None = None
        response_id: str | None = None
        saw_done = False
        saw_data = False
        reasoning_chars = 0

        sent_at = time.time()
        client = self._get_client()
        trace = self._request_trace()
        with client.stream(
            "POST",
            url,
            json=payload,
            headers=headers,
            extensions={"trace": trace},
        ) as response:
            if response.status_code >= 400:
                raise self._http_error(url, response)
            self._accept(response)
            if response.status_code >= 300:
                # Not followed (the client follows none), and never read as
                # an empty reply.
                raise self._redirected(url, response)
            # A TEE reply's receipt names the hash of the exact bytes the
            # stream carried (providers/tee.py): hashed as they come, to the
            # end, and the receipt's id and route kept. A TEE/ model's are kept
            # too, for the price nano-gpt takes out of them (tee_price.py).
            attested = privacy_for(request.model, self.config).kind == "tee"
            body: Any = Carried() if attested else hashlib.sha256()
            altered = response.headers.get("x-nanogpt-tee-response") or ""
            receipt_id = response.headers.get("x-receipt-id") or response.headers.get(
                "x-tee-signature-id"
            )
            tee_route = response.headers.get("x-tee-verification-route")

            for line in read_lines(response, body):
                if saw_done or not line or not line.startswith(SSE_DATA_PREFIX):
                    continue
                saw_data = True
                data = line[len(SSE_DATA_PREFIX) :].strip()
                if data == SSE_DONE:
                    # Read on (nothing after it is taken), so the hash covers
                    # every byte the stream carried.
                    saw_done = True
                    continue

                try:
                    chunk = outside_json(data)
                except (ValueError, RecursionError) as exc:
                    # Any JSON nothing can read, a whole number of thousands
                    # of digits among it (a ValueError of json's own).
                    raise _malformed(data) from exc
                if not isinstance(chunk, dict):
                    raise _malformed(data)

                error = chunk.get("error")
                if error:
                    message = error.get("message") if isinstance(error, dict) else str(error)
                    raise ProviderError(f"provider reported an error: {message}")

                if response_id is None and isinstance(chunk.get("id"), str):
                    response_id = chunk["id"]
                if isinstance(chunk.get("usage"), dict) and chunk["usage"]:
                    usage_raw = chunk["usage"]
                # nano-gpt's own record of the charge. Its `usage.cost` comes
                # and goes between responses; this object is the fallback.
                if isinstance(chunk.get("x_nanogpt_pricing"), dict):
                    pricing = chunk["x_nanogpt_pricing"]

                # Each part is held to the shape it must have: anything else is
                # the endpoint's malformed chunk, said as one, never a TypeError
                # from somewhere down the line.
                choices = chunk.get("choices") or []
                if not isinstance(choices, list):
                    raise _malformed(data)
                for choice in choices:
                    if not isinstance(choice, dict):
                        continue
                    if choice.get("finish_reason"):
                        if not isinstance(choice["finish_reason"], str):
                            raise _malformed(data)
                        finish_reason = choice["finish_reason"]
                    delta = choice.get("delta")
                    if not isinstance(delta, dict):
                        continue

                    reasoning = delta.get("reasoning") or delta.get("reasoning_content")
                    if reasoning:
                        if not isinstance(reasoning, str):
                            raise _malformed(data)
                        reasoning_chars += len(reasoning)
                        yield ReasoningDelta(text=reasoning)

                    content = delta.get("content")
                    if isinstance(content, str) and content:
                        yield TextDelta(text=content)
                    elif isinstance(content, list):
                        # Some proxies echo Anthropic-style block deltas back.
                        for block in content:
                            text = block.get("text") if isinstance(block, dict) else None
                            if text:
                                if not isinstance(text, str):
                                    raise _malformed(data)
                                yield TextDelta(text=text)

        if self._cancelled:
            # Shut down mid-stream, the connection just reads as ended.
            raise StreamCancelled()
        self._finish(finish_reason, saw_done)
        if not saw_data:
            # Not one event: whatever came wasn't a reply, and an empty
            # passage would say nothing of why.
            raise self._no_stream(url, response)
        usage_raw = with_reported_cost(usage_raw, pricing)
        completed = StreamCompleted(
            usage=parse_usage(usage_raw),
            finish_reason=finish_reason,
            raw_usage=usage_raw,
            response_id=response_id,
            receipt_id=receipt_id,
            body_hash="sha256:" + body.hexdigest(),
            tee_route=tee_route,
            sent_at=sent_at,
            tee_altered=altered.strip().lower() == "sanitized",
            carried=body if attested else None,
            stop=self._wake,
            sealed=self.sealed_replies,
            sealing=self._sealing() if self.sealed_replies else None,
            reasoning_tokens=max(_reasoning_tokens(usage_raw), reasoning_chars // 4),
            # Neither said: the connection closed partway (a gateway's
            # timeout reads as a clean end). Either is enough for a whole one.
            unterminated=not (finish_reason or saw_done),
        )
        self._report_route(request, completed)
        self._report_reasoning(request, completed)
        self._report_tee(request, completed)
        yield completed


def _reasoning_tokens(usage: dict[str, Any]) -> int:
    """The reply's reported reasoning tokens, wherever the endpoint put them."""
    details = usage.get("completion_tokens_details")
    count = stated_count(details.get("reasoning_tokens")) if isinstance(details, dict) else None
    if count is None:
        count = stated_count(usage.get("reasoning_tokens"))
    return count or 0
