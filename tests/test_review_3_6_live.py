"""What asking the real services showed (Dec 30 2026)."""

from __future__ import annotations

import json

import httpx
import pytest

from sealedlore.models.config import ProviderConfig
from sealedlore.providers.base import ProviderError
from sealedlore.providers.private_mode import PrivateModeProvider
from tests.test_private_mode import BASE, RELAY, fake, record, request, setup  # noqa: F401

PAUSED = (
    "Private Mode is paused for this account after repeated responses for a different model "
    "than the one authorized. Please retry later."
)


def refusal(message: str, code: str) -> dict:
    return {"error": {"message": message, "type": "invalid_request_error", "code": code}}


def refusing(fake, provider, status: int, body: dict, times: int = 99) -> list:  # noqa: F811
    """The relay refuses the first `times` sealed requests so; no wait is waited out."""
    asked: list = []
    answer = fake.handler

    def handler(sent: httpx.Request) -> httpx.Response:
        asked.append(sent.url.path)
        if len(asked) > times:
            return answer(sent)
        sent.read()
        return httpx.Response(status, json=body, headers={"Retry-After": "60"})

    fake.handler = handler
    provider._wake.wait = lambda _seconds: False
    return asked


@pytest.mark.parametrize(
    ("status", "code", "said"),
    [
        (429, "private_model_mismatch_paused", "has paused Private Mode on your account"),
        (502, "private_model_mismatch", "was answered as another model"),
        (429, "private_model_mismatch", "was answered as another model"),
    ],
)
def test_a_private_model_answered_as_another_is_never_asked_again(fake, setup, status, code, said):  # noqa: F811
    """NanoGPT paused Private Mode on the whole account, every private/ model with
    it, once SealedLore had asked again after each such refusal."""
    provider, *_ = setup
    asked = refusing(fake, provider, status, refusal(PAUSED, code))
    with pytest.raises(ProviderError) as caught:
        list(provider.stream(request()))
    assert len(asked) == 1
    assert caught.value.final and said in str(caught.value)
    # NanoGPT's words, as its own, and not the JSON they came in
    assert f"relay said (unauthenticated): {PAUSED}" in str(caught.value)
    assert "{" not in str(caught.value)


def test_a_busy_relay_is_still_asked_again(fake, setup):  # noqa: F811
    provider, *_ = setup
    asked = refusing(fake, provider, 503, refusal("Busy", "overloaded"), times=2)
    list(provider.stream(request()))
    assert len(asked) == 3


def test_the_check_before_a_request_isnt_made_again_while_private_mode_is_paused(fake):  # noqa: F811
    checks: list = []

    def relay(sent: httpx.Request) -> httpx.Response:
        if sent.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "private/glm-5-3"}]})
        checks.append(json.loads(sent.read())["model"])
        return httpx.Response(429, json=refusal(PAUSED, "private_model_mismatch_paused"))

    from sealedlore.providers.sealed_ehbp import Enclave

    provider = PrivateModeProvider(
        ProviderConfig(name="nano", base_url=BASE, api_key="sk-test"),
        enclave=Enclave(RELAY, verifier=lambda relay_url, secret: record(fake)),
        preflight_client=httpx.Client(transport=httpx.MockTransport(relay)),
    )
    provider._wake.wait = lambda _seconds: False
    with pytest.raises(ProviderError, match="has paused Private Mode on your account"):
        list(provider.stream(request()))
    assert checks == ["private/glm-5-3"]
