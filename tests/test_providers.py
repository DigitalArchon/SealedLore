"""Provider layer: mock behaviour, payload building, SSE parsing, usage parsing.

Nothing here touches the network — the HTTP client is driven through an httpx
MockTransport.
"""

from __future__ import annotations

import json

import httpx
import pytest

from sealedlore.messages import ContentPart, PromptMessage
from sealedlore.models.config import ProviderConfig
from sealedlore.models.generation import GenerationParams, ReasoningConfig
from sealedlore.models.node import Usage
from sealedlore.providers.base import (
    ChatRequest,
    ProviderError,
    ReasoningDelta,
    StreamCancelled,
    StreamCompleted,
    TextDelta,
    parse_usage,
)
from sealedlore.providers.mock import MockChatProvider
from sealedlore.providers.openai_compat import OpenAICompatibleProvider

MESSAGES = [
    PromptMessage(role="system", parts=(ContentPart(text="rules", cache_breakpoint=True),)),
    PromptMessage(role="user", parts=(ContentPart(text="the turn"),)),
]


def sse(*chunks: dict) -> bytes:
    lines = [f"data: {json.dumps(chunk)}\n\n" for chunk in chunks]
    lines.append("data: [DONE]\n\n")
    return "".join(lines).encode()


def delta_chunk(content: str | None = None, **extra) -> dict:
    delta = {"content": content} if content is not None else {}
    delta.update(extra)
    return {"choices": [{"delta": delta}]}


def provider_with(handler) -> OpenAICompatibleProvider:
    config = ProviderConfig(name="test", base_url="https://example.test/api/v1", api_key="sk-x")
    return OpenAICompatibleProvider(
        config, client=httpx.Client(transport=httpx.MockTransport(handler))
    )


def request_for(**kwargs) -> ChatRequest:
    kwargs.setdefault("model", "anthropic/claude-sonnet-4.5")
    kwargs.setdefault("messages", MESSAGES)
    return ChatRequest(**kwargs)


# --- mock provider --------------------------------------------------------


def test_mock_streams_text_then_completes():
    provider = MockChatProvider(["Hello there."], chunk_size=5)
    events = list(provider.stream(request_for()))

    assert "".join(e.text for e in events if isinstance(e, TextDelta)) == "Hello there."
    assert isinstance(events[-1], StreamCompleted)
    assert events[-1].finish_reason == "stop"


def test_mock_records_requests_for_assertions():
    provider = MockChatProvider()
    list(provider.stream(request_for(use_cache_control=True)))
    assert provider.last_request is not None
    assert provider.last_request.model == "anthropic/claude-sonnet-4.5"
    assert provider.payloads[0]["messages"][0]["content"][0]["text"] == "rules"


def test_mock_cycles_through_scripted_responses():
    provider = MockChatProvider(["first", "second"])
    assert provider.complete(request_for())[0] == "first"
    assert provider.complete(request_for())[0] == "second"
    assert provider.complete(request_for())[0] == "first"


def test_mock_can_emit_reasoning():
    provider = MockChatProvider(["text"], reasoning="thinking")
    events = list(provider.stream(request_for()))
    assert isinstance(events[0], ReasoningDelta)
    assert events[0].text == "thinking"


def test_mock_can_fail():
    provider = MockChatProvider(error=ProviderError("boom"))
    with pytest.raises(ProviderError):
        list(provider.stream(request_for()))


def test_complete_drains_the_stream():
    provider = MockChatProvider(["one two three"], chunk_size=2)
    text, completed = provider.complete(request_for())
    assert text == "one two three"
    assert completed.usage.prompt_tokens == 1200


# --- payload --------------------------------------------------------------


def test_payload_sends_blocks_when_cache_control_is_on():
    provider = provider_with(lambda request: httpx.Response(200))
    payload = provider.build_payload(request_for(use_cache_control=True))

    assert payload["messages"][0]["content"][0]["cache_control"] == {"type": "ephemeral"}
    assert payload["stream"] is True
    assert payload["stream_options"] == {"include_usage": True}


def test_payload_sends_plain_strings_when_cache_control_is_off():
    provider = provider_with(lambda request: httpx.Response(200))
    payload = provider.build_payload(request_for(use_cache_control=False))
    assert payload["messages"][0]["content"] == "rules"


def test_payload_omits_unset_generation_params():
    provider = provider_with(lambda request: httpx.Response(200))
    payload = provider.build_payload(
        request_for(params=GenerationParams(temperature=0.8, max_tokens=500))
    )

    assert payload["temperature"] == 0.8
    assert payload["max_tokens"] == 500
    assert "top_p" not in payload
    assert "seed" not in payload
    assert "stop" not in payload
    assert "reasoning" not in payload


def test_payload_includes_reasoning_when_enabled():
    provider = provider_with(lambda request: httpx.Response(200))
    params = GenerationParams(reasoning=ReasoningConfig(enabled=True, effort="high"))
    payload = provider.build_payload(request_for(params=params))
    assert payload["reasoning"] == {"enabled": True, "effort": "high"}


def test_extra_body_is_merged_last():
    config = ProviderConfig(
        name="test",
        base_url="https://example.test/api/v1",
        extra_body={"usage": {"include": True}},
    )
    provider = OpenAICompatibleProvider(config)
    payload = provider.build_payload(request_for(extra_body={"transforms": ["middle-out"]}))

    assert payload["usage"] == {"include": True}
    assert payload["transforms"] == ["middle-out"]


def test_mock_and_real_provider_build_the_same_payload():
    """The inspector and the API log must show the same request in mock mode."""
    provider = provider_with(lambda request: httpx.Response(200))
    request = request_for(
        use_cache_control=True, params=GenerationParams(temperature=0.7, max_tokens=800)
    )
    assert MockChatProvider().build_payload(request) == provider.build_payload(request)


def test_endpoint_is_built_from_the_base_url():
    config = ProviderConfig(name="test", base_url="https://nano-gpt.com/api/v1/")
    assert (
        OpenAICompatibleProvider(config).endpoint == "https://nano-gpt.com/api/v1/chat/completions"
    )


# --- streaming ------------------------------------------------------------


def test_stream_parses_text_reasoning_and_usage():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=sse(
                delta_chunk(reasoning="weighing it up"),
                delta_chunk("The door "),
                delta_chunk("gives."),
                {
                    "choices": [{"delta": {}, "finish_reason": "stop"}],
                    "usage": {
                        "prompt_tokens": 2000,
                        "completion_tokens": 40,
                        "cache_read_input_tokens": 1800,
                        "cache_creation_input_tokens": 120,
                        "cost": 0.0021,
                    },
                },
            ),
        )

    events = list(provider_with(handler).stream(request_for()))
    assert [e.text for e in events if isinstance(e, ReasoningDelta)] == ["weighing it up"]
    assert "".join(e.text for e in events if isinstance(e, TextDelta)) == "The door gives."

    completed = events[-1]
    assert isinstance(completed, StreamCompleted)
    assert completed.finish_reason == "stop"
    assert completed.usage.prompt_tokens == 2000
    assert completed.usage.cache_read_tokens == 1800
    assert completed.usage.cache_creation_tokens == 120
    assert completed.usage.cost == pytest.approx(0.0021)


def test_stream_sends_the_payload_to_the_endpoint():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, content=sse(delta_chunk("ok")))

    list(provider_with(handler).stream(request_for(use_cache_control=True)))
    assert seen["url"] == "https://example.test/api/v1/chat/completions"
    assert seen["auth"] == "Bearer sk-x"
    assert seen["body"]["model"] == "anthropic/claude-sonnet-4.5"


def test_stream_handles_anthropic_style_block_deltas():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=sse({"choices": [{"delta": {"content": [{"type": "text", "text": "hi"}]}}]}),
        )

    events = list(provider_with(handler).stream(request_for()))
    assert [e.text for e in events if isinstance(e, TextDelta)] == ["hi"]


def test_http_error_raises_provider_error_with_the_body():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "bad key"}})

    with pytest.raises(ProviderError) as info:
        list(provider_with(handler).stream(request_for()))
    assert info.value.status_code == 401
    assert "bad key" in (info.value.body or "")


def test_error_inside_the_stream_raises():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=sse({"error": {"message": "upstream exploded"}}))

    with pytest.raises(ProviderError, match="upstream exploded"):
        list(provider_with(handler).stream(request_for()))


def test_malformed_chunk_raises():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"data: {not json}\n\n")

    with pytest.raises(ProviderError, match="malformed stream chunk"):
        list(provider_with(handler).stream(request_for()))


def test_a_timeout_raises_provider_error():
    # Callers that must never lose the author's turn catch ProviderError only.
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    with pytest.raises(ProviderError, match="timed out"):
        list(provider_with(handler).stream(request_for()))


def test_a_connection_error_raises_provider_error():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("", request=request)

    with pytest.raises(ProviderError, match="ConnectError"):
        list(provider_with(handler).stream(request_for()))


def test_a_chunk_that_is_not_an_object_raises():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"data: [1, 2]\n\n")

    with pytest.raises(ProviderError, match="malformed stream chunk"):
        list(provider_with(handler).stream(request_for()))


def test_odd_choice_shapes_are_skipped_not_fatal():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=sse(
                {"choices": ["junk", {"delta": None}], "usage": "n/a"}, delta_chunk("fine")
            ),
        )

    events = list(provider_with(handler).stream(request_for()))
    assert "".join(e.text for e in events if isinstance(e, TextDelta)) == "fine"


@pytest.mark.parametrize("status", [301, 302, 307, 308])
def test_a_redirect_is_said_with_where_to_and_never_taken_for_an_empty_reply(status):
    """The client follows no redirect (it would re-send the prompt and the
    key): a 308 from www to the bare host ended the turn with an empty
    passage, and no reason."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status, headers={"location": "https://apex.test/api/v1/chat/x"})

    with pytest.raises(ProviderError) as info:
        list(provider_with(handler).stream(request_for()))
    said = str(info.value)
    assert f"redirected (HTTP {status}) to https://apex.test/api/v1/chat/x" in said
    assert "Settings → Endpoints" in said and info.value.status_code == status
    assert len(seen) == 1, "nothing was followed, nor retried"


def test_a_relative_redirect_names_the_whole_address():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(308, headers={"location": "/v2/chat/completions"})

    with pytest.raises(ProviderError, match=r"to https://example\.test/v2/chat/completions"):
        list(provider_with(handler).stream(request_for()))


@pytest.mark.parametrize(
    ("body", "kind"),
    [
        (b"<html><body>Sign in to the Wi-Fi</body></html>", "text/html"),
        (b"", "text/event-stream"),
        (b'{"id": "x", "choices": []}', "application/json"),
    ],
)
def test_an_answer_with_no_stream_in_it_is_said_never_an_empty_passage(body, kind):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=body, headers={"content-type": kind})

    with pytest.raises(ProviderError) as info:
        list(provider_with(handler).stream(request_for()))
    said = str(info.value)
    assert f"answered HTTP 200 ({kind}) with no reply in it" in said
    assert "Settings → Endpoints" in said


def test_a_stream_is_read_whatever_its_content_type_says():
    """Real servers label their streams every way (llama.cpp, proxies): a body
    with `data:` lines is the reply."""
    for kind in ("text/html", "application/json", "text/plain", None):

        def handler(request: httpx.Request, kind=kind) -> httpx.Response:
            headers = {"content-type": kind} if kind else {}
            return httpx.Response(200, content=sse(delta_chunk("fine")), headers=headers)

        events = list(provider_with(handler).stream(request_for()))
        assert "".join(e.text for e in events if isinstance(e, TextDelta)) == "fine", kind
    # And one that says nothing but [DONE] is an empty reply, as the endpoint sent it.
    done = provider_with(lambda r: httpx.Response(200, content=b"data: [DONE]\n\n"))
    assert isinstance(list(done.stream(request_for()))[-1], StreamCompleted)


def test_stream_ignores_keepalive_and_comment_lines():
    def handler(request: httpx.Request) -> httpx.Response:
        body = b": keepalive\n\n" + sse(delta_chunk("fine"))
        return httpx.Response(200, content=body)

    events = list(provider_with(handler).stream(request_for()))
    assert "".join(e.text for e in events if isinstance(e, TextDelta)) == "fine"


# --- usage parsing --------------------------------------------------------


def test_parse_usage_reads_openai_cached_token_details():
    usage = parse_usage(
        {
            "prompt_tokens": 900,
            "completion_tokens": 30,
            "prompt_tokens_details": {"cached_tokens": 800},
        }
    )
    assert usage.cache_read_tokens == 800
    assert usage.prompt_tokens == 900


def test_parse_usage_reads_openrouters_cache_writes():
    """OpenRouter's usage for a Claude request that wrote the cache (its
    shape, live Nov 15 2026): the write is in `cache_write_tokens`, and the
    cost it reports stands."""
    usage = parse_usage(
        {
            "prompt_tokens": 12990,
            "completion_tokens": 43,
            "total_tokens": 13033,
            "cost": 0.002617,
            "is_byok": False,
            "prompt_tokens_details": {
                "cached_tokens": 0,
                "cache_write_tokens": 12965,
                "audio_tokens": 0,
                "video_tokens": 0,
            },
            "cost_details": {
                "upstream_inference_cost": 0.002617,
                "upstream_inference_prompt_cost": 0.0025955,
                "upstream_inference_completions_cost": 2.15e-05,
            },
            "completion_tokens_details": {"reasoning_tokens": 24},
        }
    )
    assert usage.cache_creation_tokens == 12965
    assert usage.cache_read_tokens == 0
    assert usage.cost == 0.002617 and usage.cost_reported
    read = parse_usage(
        {
            "prompt_tokens": 12990,
            "prompt_tokens_details": {"cached_tokens": 12965, "cache_write_tokens": 0},
        }
    )
    assert (read.cache_read_tokens, read.cache_creation_tokens) == (12965, 0)


def test_parse_usage_reads_anthropic_field_names():
    usage = parse_usage({"input_tokens": 10, "output_tokens": 5, "cache_creation_input_tokens": 7})
    assert usage.prompt_tokens == 10
    assert usage.completion_tokens == 5
    assert usage.cache_creation_tokens == 7


def test_parse_usage_tolerates_nothing():
    assert parse_usage(None) == Usage()
    assert parse_usage({}) == Usage()
    assert parse_usage("n/a") == Usage()  # type: ignore[arg-type]
    assert parse_usage({"prompt_tokens": 3, "prompt_tokens_details": 7}).prompt_tokens == 3


def test_parse_usage_ignores_non_numeric_cost():
    assert parse_usage({"prompt_tokens": 1, "cost": "free"}).cost == 0.0


def test_a_missing_cost_is_taken_from_nano_gpts_pricing_record():
    """nano-gpt's usage.cost comes and goes; x_nanogpt_pricing carries the charge."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=sse(
                delta_chunk("Hi."),
                {
                    "choices": [{"delta": {}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                    "x_nanogpt_pricing": {"amount": 0.000105, "cost": 0.000105},
                },
            ),
        )

    completed = list(provider_with(handler).stream(request_for()))[-1]
    assert completed.usage.cost == pytest.approx(0.000105)
    assert completed.raw_usage["cost_source"] == "x_nanogpt_pricing"


def test_a_reported_cost_is_never_overwritten():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=sse(
                {
                    "choices": [{"delta": {"content": "x"}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 10, "cost": 0.5},
                    "x_nanogpt_pricing": {"cost": 9.9},
                }
            ),
        )

    completed = list(provider_with(handler).stream(request_for()))[-1]
    assert completed.usage.cost == 0.5 and "cost_source" not in completed.raw_usage


def test_a_sibling_is_built_once_and_cancelled_with_its_provider():
    from sealedlore.models.config import ProviderConfig
    from sealedlore.providers.openai_compat import OpenAICompatibleProvider

    provider = OpenAICompatibleProvider(ProviderConfig(name="t", base_url="https://example.test"))
    side = provider.sibling()
    assert provider.sibling() is side and side is not provider
    provider.cancel()
    assert side._cancelled
    provider.reset_cancel()
    assert not side._cancelled
    provider.close()


def test_a_rate_limit_is_waited_out_before_anything_streams(monkeypatch):
    import sealedlore.providers.streaming as streaming

    waits: list[float] = []
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) < 3:
            return httpx.Response(429, headers={"retry-after": "2"}, text="slow down")
        return httpx.Response(200, content=sse(delta_chunk("Hi")))

    provider = provider_with(handler)
    monkeypatch.setattr(provider._wake, "wait", lambda seconds: waits.append(seconds) or False)
    text, _ = provider.complete(request_for())
    assert text == "Hi" and len(calls) == 3 and waits == [2.0, 2.0]
    assert streaming.RETRY_ATTEMPTS >= 2


def test_a_rate_limit_that_persists_still_fails(monkeypatch):
    provider = provider_with(lambda request: httpx.Response(503, text="unavailable"))
    monkeypatch.setattr(provider._wake, "wait", lambda seconds: False)
    with pytest.raises(ProviderError) as error:
        provider.complete(request_for())
    assert error.value.status_code == 503


def test_other_errors_are_not_retried():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(400, text="bad request")

    with pytest.raises(ProviderError):
        provider_with(handler).complete(request_for())
    assert len(calls) == 1


def test_kitanis_free_tier_limit_is_said_and_never_retried(monkeypatch):
    """Kitani's free tier answers 429 "free_tier_limit" when the day's free
    requests are used up and when a request is larger than it takes (live,
    Dec 10 2026): no wait changes either, so it isn't retried, and the error
    says what it means."""
    calls = []
    body = {
        "detail": "Free tier limit reached. Add credits at https://kitani.ai for unlimited, "
        "priority access.",
        "error": {
            "message": "Free tier limit reached.",
            "type": "free_tier_limit",
            "code": "free_tier_limit",
        },
    }

    def handler(request):
        calls.append(request)
        return httpx.Response(429, json=body)

    provider = provider_with(handler)
    monkeypatch.setattr(provider._wake, "wait", lambda seconds: pytest.fail("waited"))
    with pytest.raises(ProviderError) as error:
        provider.complete(request_for())
    assert len(calls) == 1 and error.value.status_code == 429 and error.value.final
    assert "today's free requests" in str(error.value) and "28,000" in str(error.value)


def test_a_rate_limit_with_another_code_is_still_retried(monkeypatch):
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(429, json={"error": {"code": "rate_limit_exceeded"}})
        return httpx.Response(200, content=sse(delta_chunk("Hi")))

    provider = provider_with(handler)
    monkeypatch.setattr(provider._wake, "wait", lambda seconds: False)
    text, _ = provider.complete(request_for())
    assert text == "Hi" and len(calls) == 2


def test_a_cancel_ends_the_wait_for_a_retry():
    import threading

    provider = provider_with(lambda request: httpx.Response(429, headers={"retry-after": "20"}))
    threading.Timer(0.05, provider.cancel).start()
    with pytest.raises(StreamCancelled):
        provider.complete(request_for())


def test_an_empty_reply_cut_off_by_reasoning_is_asked_for_again():
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(
                200, content=sse({"choices": [{"delta": {}, "finish_reason": "length"}]})
            )
        return httpx.Response(200, content=sse(delta_chunk('{"ok": true}')))

    text, _ = provider_with(handler).complete(request_for())
    assert text == '{"ok": true}' and len(calls) == 2


def runaway_then(second_usage: dict):
    """A reply that reasoned to its limit with nothing to show, then one that answered."""
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            ran_away = {
                "prompt_tokens": 1000,
                "completion_tokens": 4000,
                "completion_tokens_details": {"reasoning_tokens": 4000},
                "cost": 0.02,
            }
            return httpx.Response(
                200,
                content=sse(
                    {"choices": [{"delta": {}, "finish_reason": "length"}], "usage": ran_away}
                ),
            )
        return httpx.Response(
            200,
            content=sse(
                delta_chunk("{}"),
                {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": second_usage},
            ),
        )

    return handler


def test_the_attempt_that_ran_away_is_counted_with_the_one_that_answered():
    """Asked again, the reply the caller logs and prices was the second
    alone: the first attempt's 4,000 tokens were paid for and never counted."""
    second = {"prompt_tokens": 1000, "completion_tokens": 30, "cost": 0.001}
    text, completed = provider_with(runaway_then(second)).complete(request_for())
    assert text == "{}" and completed.finish_reason == "stop"
    assert completed.usage.prompt_tokens == 2000 and completed.usage.completion_tokens == 4030
    assert completed.usage.cost == pytest.approx(0.021) and completed.usage.cost_reported
    # The log's copy too, which the story's totals are read from.
    assert parse_usage(completed.raw_usage) == completed.usage
    assert completed.raw_usage["completion_tokens_details"] == {"reasoning_tokens": 4000}


def test_a_cost_stated_for_one_attempt_only_leaves_both_to_be_priced():
    second = {"prompt_tokens": 1000, "completion_tokens": 30}
    _text, completed = provider_with(runaway_then(second)).complete(request_for())
    assert completed.usage.completion_tokens == 4030
    assert completed.usage.cost == 0 and not completed.usage.cost_reported
    assert "cost" not in completed.raw_usage


def test_a_reported_zero_cost_is_a_cost():
    from sealedlore.providers.base import parse_usage

    usage = parse_usage({"prompt_tokens": 100, "completion_tokens": 10, "cost": 0})
    assert usage.cost == 0 and usage.cost_reported
    assert not parse_usage({"prompt_tokens": 100, "completion_tokens": 10}).cost_reported
