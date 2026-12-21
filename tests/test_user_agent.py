"""What the app's requests say of themselves: its name alone (providers/http.py
USER_AGENT), never httpx's python-httpx/<version>, and none of the headers by
which software describes itself and this computer (X-Stainless-*). The author's
rule, Dec 21 2026: no telemetry of any kind, those headers included. Seen on the
wire: a server on this computer reads each request's head as it arrives.
Tinfoil's SDK's and Sigstore's fetches are tests/test_sdk_redirects.py's."""

from __future__ import annotations

import httpx
import pytest

from sealedlore.providers.http import USER_AGENT, make_client
from tests.test_sdk_redirects import HeadServer, says_only_its_name


@pytest.fixture
def server():
    made = HeadServer()
    yield made
    made.close()


def test_the_apps_name_is_all_a_request_says_of_itself(server):
    assert USER_AGENT == "SealedLore"
    with make_client(server.url()) as client:
        client.get(server.url("/models"), timeout=10)
        # Whatever a caller gives it.
        client.get(
            server.url("/models"),
            headers={"User-Agent": "python-httpx/0.28.1", "X-Stainless-Lang": "python"},
            timeout=10,
        )
    seen = server.headers()
    assert len(seen) == 2
    for headers in seen:
        says_only_its_name(headers)
        assert headers["accept-encoding"] == "gzip, deflate"


def test_tinfoils_attestation_document_is_fetched_saying_only_the_apps_name(server):
    from sealedlore.providers.tinfoil_direct import fetch_document

    assert fetch_document(server.url("/.well-known/tinfoil-attestation?nonce=00")) == b"fine"
    [headers] = server.headers()
    says_only_its_name(headers)
    assert "authorization" not in headers


def test_a_sealed_request_says_only_the_apps_name_in_the_clear():
    """EHBP seals the body, not the headers: what they say goes in the clear."""
    from ehbp import EHBPTransport

    from sealedlore.models.config import TINFOIL_BASE_URL, ProviderConfig
    from sealedlore.providers.sealed_ehbp import Enclave
    from sealedlore.providers.tinfoil_direct import TinfoilDirect
    from tests.test_private_mode import request
    from tests.test_tinfoil_direct import FakeEnclave, listing, record

    fake = FakeEnclave()
    fake.private_header = False
    provider = TinfoilDirect(
        ProviderConfig(name="Tinfoil", base_url=TINFOIL_BASE_URL, api_key="tk", api="tinfoil"),
        enclave=Enclave("https://inference.tinfoil.sh", verifier=lambda o, s: record(fake)),
        transport_factory=lambda key, route=None: EHBPTransport.from_public_key_hex(
            key, inner=httpx.MockTransport(fake.handler)
        ),
        listing=listing(),
    )
    list(provider.stream(request("glm-5-3")))
    headers = {k.lower(): v for k, v in fake.headers[0].items()}
    says_only_its_name(headers)
