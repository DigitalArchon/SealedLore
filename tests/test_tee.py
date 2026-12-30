"""TEE verification and context detection, against fixed vectors and mocked servers."""

from __future__ import annotations

import base64
import json
import struct
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from sealedlore.models.config import ProviderConfig
from sealedlore.providers import dcap, nras
from sealedlore.providers.base import ChatRequest, ProviderError, StreamCompleted
from sealedlore.providers.context_probe import detect_context
from sealedlore.providers.ethsig import (
    address_of,
    keccak256,
    personal_hash,
    recover,
    recover_personal,
    sign,
)
from sealedlore.providers.openai_compat import OpenAICompatibleProvider
from sealedlore.providers.tee import (
    GATEWAY_UNCHECKED,
    GPUS_LOOSE,
    NRAS_URL,
    OWN_ENCLAVE_UNCHECKED,
    REATTEST_SECONDS,
    RECEIPT_KEYS_LOOSE,
    TeeClient,
    TeeRefused,
    is_tee,
    what_was_attested,
)

KEY = 0xB25C7DB31FEED9122727BF0939DC769A96564B2DE4C4726D035B36ECF1E5B364
ADDRESS = "0x5ce9454909639D2D17A3F753ce7d93fa0b9aB12E"


def test_keccak_and_addresses_match_known_vectors():
    assert keccak256(b"").hex() == (
        "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470"
    )
    assert keccak256(b"abc").hex() == (
        "4e03657aea45a94fc7d47ba826c8d667c0d1e6e33a64a036ec44f58fa12d6c45"
    )
    assert address_of(1) == "0x7E5F4552091A69125d5DfCb7b8C2659029395Bdf"
    assert address_of(KEY) == ADDRESS


def test_a_signature_recovers_its_signer_and_only_its_signer():
    digest = personal_hash(b"req:resp")
    signature = sign(digest, KEY, 987654321)
    assert recover(digest, signature) == ADDRESS
    assert recover_personal("req:resp", signature.hex()) == ADDRESS
    assert recover(personal_hash(b"tampered"), signature) != ADDRESS


def jwt(claims: dict) -> str:
    def part(data: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")

    return f"{part({'alg': 'ES384'})}.{part(claims)}.c2ln"


def fake_quote(report_data: bytes) -> str:
    """A version 4 TDX quote with every field in place and nothing signed: enough
    for parse_quote, and for tests that stand in for Intel's verification."""
    header = (
        struct.pack("<HHI", 4, dcap.ECDSA_P256, dcap.TDX_TEE_TYPE)
        + bytes(4)
        + dcap.INTEL_QE_VENDOR_ID
        + bytes(20)
    )
    body = bytes(520) + report_data
    inner = struct.pack("<HI", dcap.PCK_CHAIN, 0)
    cert = bytes(dcap.QE_REPORT_LEN) + bytes(64) + struct.pack("<H", 0) + inner
    signature_data = bytes(128) + struct.pack("<HI", dcap.QE_REPORT_DATA, len(cert)) + cert
    return (header + body + struct.pack("<I", len(signature_data)) + signature_data).hex()


UP_TO_DATE = dcap.Result(
    status="UpToDate", platform="UpToDate", qe="UpToDate", notes=["Intel's chain verifies"]
)


def tee_server(
    *,
    nonce_bound: bool = True,
    echo_nonce: bool = False,
    gpu: bool = True,
    signer: int = KEY,
    evidence: bool = True,
    attestation_status: int = 200,
    nras_status: int = 200,
):
    address = address_of(KEY).lower()

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.startswith(NRAS_URL):
            if nras_status != 200:
                return httpx.Response(nras_status, text="NRAS says no")
            return httpx.Response(
                200, json=[["JWT", jwt({"x-nvidia-overall-att-result": gpu})], {}]
            )
        if "/tee/attestation" in url:
            if attestation_status != 200:
                return httpx.Response(attestation_status, text="no attestation")
            nonce = request.url.params["nonce"]
            report = (
                bytes.fromhex(address[2:])
                + bytes(12)
                + (bytes.fromhex(nonce) if nonce_bound else bytes(32))
            )
            return httpx.Response(
                200,
                json={
                    "signing_address": address,
                    # nano-gpt's JSON copy: never believed over the quote's bytes.
                    "attestation": {"report_data": report.hex()},
                    "nonce": nonce if echo_nonce else None,
                    "intel_quote": fake_quote(report),
                    "nvidia_payload": json.dumps(
                        {"evidence_list": [{"evidence": "e"}] if evidence else []}
                    ),
                },
            )
        if "/tee/signature/" in url:
            text = "aa:bb"
            signature = sign(personal_hash(text.encode()), signer, 12345).hex()
            return httpx.Response(
                200, json={"text": text, "signature": signature, "signing_address": address}
            )
        return httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(handler))


def client_for(*, intel=UP_TO_DATE, nvidia=8, clock=None, **server) -> TeeClient:
    """A TeeClient on the fake server, Intel's and NVIDIA's checks stood in for
    (a result to return, or an exception to raise); the real ones are checked
    against real evidence below."""

    def intel_verify(raw, session):
        if isinstance(intel, BaseException):
            raise intel
        return intel

    def nvidia_verify(answer, nonce, session):
        if isinstance(nvidia, BaseException):
            raise nvidia
        return nvidia

    return TeeClient(
        "https://nano-gpt.com/api/v1",
        "k",
        "TEE/x",
        client=tee_server(**server),
        intel=intel_verify,
        nvidia=nvidia_verify,
        **({"clock": clock} if clock is not None else {}),
    )


def besides_receipts(result) -> list[str]:
    """The shortfalls other than the two nano-gpt's form always has: the
    receipt keys, and GPUs its quote doesn't commit to."""
    return [what for what in result.shortfalls if what not in (RECEIPT_KEYS_LOOSE, GPUS_LOOSE)]


def test_a_bound_quote_intel_and_nvidia_vouch_for_is_attested_its_receipt_keys_named():
    # The quote binds the signing key, as nano-gpt serves it (Nov 2026): the
    # receipts' keys aren't in it, said on the model button.
    client = client_for()
    result = client.attest()
    # Its GPUs too: NVIDIA vouches for them, for our nonce, but the quote's
    # report data is the signing key and the nonce, nothing of the GPUs'.
    assert result.verified and result.shortfalls == [RECEIPT_KEYS_LOOSE, GPUS_LOOSE]
    assert (result.gpus, result.tcb_status, result.gpu_ok) == (8, "UpToDate", True)
    assert result.signing_address == address_of(KEY).lower()
    assert "binds the signing key to our nonce" in result.detail
    assert "vouches for 8 GPUs" in result.detail
    assert "the GPUs may be another machine's" in result.detail
    # No gateway report: the machine whose key signs, not known to be a gateway.
    assert result.attested == "enclave"
    assert "Whether that machine runs the model itself" in what_was_attested(result)
    with pytest.raises(ProviderError, match="no receipt"):
        client.check_reply("req_1")


def test_a_nonce_merely_echoed_back_is_refused():
    """The old fallback: a nonce in nano-gpt's JSON proves nothing."""
    with pytest.raises(TeeRefused, match="didn't bind"):
        client_for(nonce_bound=False, echo_nonce=True).attest()


def test_a_quote_intel_does_not_vouch_for_is_refused():
    with pytest.raises(TeeRefused, match="failed verification: .*revoked"):
        client_for(intel=dcap.DcapError("the PCK certificate has been revoked")).attest()
    with pytest.raises(TeeRefused, match="debug TD"):
        client_for(intel=dcap.DcapError("it is a debug TD")).attest()


def test_what_couldnt_be_checked_or_isnt_current_is_partial_and_named():
    stale = dcap.Result(status="OutOfDate", platform="OutOfDate", qe="UpToDate")
    assert besides_receipts(client_for(intel=stale).attest()) == ["Intel TCB OutOfDate"]
    unchecked = client_for(intel=dcap.Result(collateral=False)).attest()
    assert unchecked.level == "partial" and besides_receipts(unchecked) == ["Intel TCB unchecked"]
    no_gpu = client_for(evidence=False).attest()
    assert no_gpu.level == "partial" and no_gpu.gpu_ok is None
    assert besides_receipts(no_gpu) == ["no GPU evidence"]


def test_nvidia_unreachable_is_partial_and_nvidia_rejecting_is_refused():
    down = client_for(nras_status=503).attest()
    assert down.level == "partial" and besides_receipts(down) == ["GPUs unverified"]
    assert "couldn't be reached" in down.detail
    # nras held the verdict to all but NVIDIA's signature before saying it had
    # no keys (test_nras.py): only the signature is unchecked.
    keys = client_for(nvidia=nras.KeysUnavailable("keys could not be fetched")).attest()
    assert besides_receipts(keys) == ["NVIDIA signature unchecked"]
    with pytest.raises(TeeRefused, match="NVIDIA rejected"):
        client_for(nras_status=400).attest()
    with pytest.raises(TeeRefused, match="GPU attestation failed: .*nonce"):
        client_for(nvidia=nras.NrasError("not made for this request's nonce")).attest()


def test_no_attestation_is_refused():
    with pytest.raises(TeeRefused, match="offers no attestation"):
        client_for(attestation_status=400).attest()


def test_a_reply_signed_by_another_key_fails():
    client = client_for(signer=1)
    client.attest()
    assert client.check_reply("req_1") == "failed"


def test_an_attestation_is_due_again_fifteen_minutes_after_it_began():
    """The session attests again before a request once it is (engine
    `_tee_guard`), as the author's other apps do: a TEE/ model used to be
    attested only as a scene or chat began."""
    now = [1000.0]

    def slow(_request):
        now[0] += 5  # the attestation takes a while: it counts from its start
        return None

    client = client_for(clock=lambda: now[0])
    client._client.event_hooks["request"] = [slow]
    assert client.due() and client.attested_at is None, "never attested"
    client.attest()
    assert client.attested_at == 1000.0 < now[0]
    now[0] = 1000.0 + REATTEST_SECONDS - 1
    assert not client.due()
    now[0] += 1
    assert client.due()
    # Refused, it stays due: the attestation in force is still the old one.
    refusing = client_for(clock=lambda: now[0], attestation_status=400)
    with pytest.raises(TeeRefused):
        refusing.attest()
    assert refusing.attested_at is None and refusing.due()
    # On a clock that runs on while the machine sleeps.
    assert TeeClient("https://nano-gpt.com/api/v1", "k", "TEE/x")._clock is dcap.since_boot


# --- real evidence: Intel's and NVIDIA's own signatures ---------------------------------

FIXTURE = Path(__file__).parent / "data" / "tee_attestation.json"


def fixture_server(fixture: dict, *, intel_status: int = 200, jwks: dict | None = None):
    """One real attestation, captured live from TEE/glm-5.3-flash with Intel's
    collateral and NVIDIA's answer and keys exactly as they came (in the author's
    AI-Assistant app, Sept 26 2026; the same nano-gpt endpoint)."""

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url.copy_with(query=None))
        params = dict(request.url.params)
        if "/tee/attestation" in url:
            return httpx.Response(
                200,
                json={
                    "signing_address": fixture["signing_address"],
                    "intel_quote": fixture["intel_quote"],
                    "nvidia_payload": json.dumps(
                        {"nonce": fixture["nonce"], "evidence_list": [{"evidence": "e"}]}
                    ),
                },
            )
        if url == NRAS_URL:
            return httpx.Response(200, json=fixture["nras_answer"])
        if url == nras.JWKS_URL:
            return httpx.Response(200, json=fixture["jwks"] if jwks is None else jwks)
        for item in fixture["collateral"]:
            if item["url"] == url and (item["params"] or {}) == params:
                if intel_status != 200:
                    return httpx.Response(intel_status)
                return httpx.Response(
                    item["status"],
                    content=base64.b64decode(item["body"]),
                    headers=item["headers"],
                )
        return httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture
def real():
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    dcap._cache.clear()
    nras._keys.update(at=0.0, keys={})
    yield fixture
    dcap._cache.clear()
    nras._keys.update(at=0.0, keys={})


def at(fixture: dict) -> datetime:
    return datetime.fromtimestamp(fixture["now"], UTC)


def intel(fixture: dict, raw: bytes | None = None, **server) -> dcap.Result:
    quote = raw or bytes.fromhex(fixture["intel_quote"])
    return dcap.verify(quote, fixture_server(fixture, **server), now=at(fixture))


def nvidia(fixture: dict, answer=None, nonce=None, now=None, **server) -> int:
    return nras.verify(
        answer or fixture["nras_answer"],
        nonce or fixture["nonce"],
        fixture_server(fixture, **server),
        now=now or fixture["now"],
    )


def test_the_quote_verifies_up_to_intels_root_and_is_current(real):
    result = intel(real)
    assert result.collateral and result.status == "UpToDate"
    assert (result.platform, result.module, result.qe) == ("UpToDate",) * 3
    assert result.fmspc == "20a06f000000"


def test_a_changed_report_breaks_the_quotes_signature(real):
    tampered = bytearray(bytes.fromhex(real["intel_quote"]))
    tampered[dcap.HEADER_LEN + 520] ^= 1  # the report data: the signing key
    with pytest.raises(dcap.DcapError, match="quote's signature"):
        intel(real, bytes(tampered))


def test_a_debug_td_is_refused(real):
    debug = bytearray(bytes.fromhex(real["intel_quote"]))
    debug[dcap.HEADER_LEN + 120] |= 0x01  # TDATTRIBUTES.DEBUG
    with pytest.raises(dcap.DcapError, match="debug TD"):
        intel(real, bytes(debug))


def test_a_chain_to_any_other_root_is_refused(real, monkeypatch):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name(
        [
            x509.NameAttribute(x509.NameOID.COMMON_NAME, "Intel SGX Root CA"),
            x509.NameAttribute(x509.NameOID.ORGANIZATION_NAME, "Intel Corporation"),
            x509.NameAttribute(x509.NameOID.LOCALITY_NAME, "Santa Clara"),
            x509.NameAttribute(x509.NameOID.STATE_OR_PROVINCE_NAME, "CA"),
            x509.NameAttribute(x509.NameOID.COUNTRY_NAME, "US"),
        ]
    )
    impostor = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(datetime(2018, 1, 1, tzinfo=UTC))
        .not_valid_after(datetime(2049, 1, 1, tzinfo=UTC))
        .sign(key, hashes.SHA256())
    )
    monkeypatch.setattr(dcap, "intel_root", lambda: impostor)
    with pytest.raises(dcap.DcapError, match="signature does not verify"):
        intel(real)


def test_a_revocation_list_intel_did_not_sign_is_refused(real):
    forged = json.loads(json.dumps(real))
    crl = bytearray(base64.b64decode(forged["collateral"][0]["body"]))
    crl[-5] ^= 1  # inside the CRL's signature
    forged["collateral"][0]["body"] = base64.b64encode(bytes(crl)).decode()
    with pytest.raises(dcap.DcapError, match="CRL is not signed"):
        intel(forged)


def test_tcb_information_intel_did_not_sign_is_refused(real):
    forged = json.loads(json.dumps(real))
    body = base64.b64decode(forged["collateral"][2]["body"]).decode()
    body = body.replace('"tcbEvaluationDataNumber":', '"tcbEvaluationDataNumber":1', 1)
    forged["collateral"][2]["body"] = base64.b64encode(body.encode()).decode()
    with pytest.raises(dcap.DcapError, match="signature on its tcbInfo"):
        intel(forged)


def test_intels_collateral_out_of_reach_is_reported_not_passed(real):
    result = intel(real, intel_status=503)
    assert not result.collateral and result.status == ""
    assert "could not be fetched" in result.notes[-1]


def test_nvidias_verdict_verifies_for_every_gpu(real):
    assert nvidia(real) == 8


def test_a_verdict_for_another_nonce_is_refused(real):
    with pytest.raises(nras.NrasError, match="nonce"):
        nvidia(real, nonce="00" * 32)


def test_an_old_verdict_is_refused(real):
    with pytest.raises(nras.NrasError, match="validity window"):
        nvidia(real, now=real["now"] + 86400)


def test_edited_claims_break_nvidias_signature(real):
    answer = json.loads(json.dumps(real["nras_answer"]))
    header, claims, signature = answer[0][1].split(".")
    decoded = json.loads(base64.urlsafe_b64decode(claims + "=="))
    decoded["jti"] = "replayed"
    claims = base64.urlsafe_b64encode(json.dumps(decoded).encode()).decode().rstrip("=")
    answer[0][1] = f"{header}.{claims}.{signature}"
    with pytest.raises(nras.NrasError, match="signature does not verify"):
        nvidia(real, answer)


def test_a_gpu_token_swapped_for_another_is_refused(real):
    answer = json.loads(json.dumps(real["nras_answer"]))
    gpus = sorted(answer[1])
    answer[1][gpus[0]] = answer[1][gpus[1]]
    with pytest.raises(nras.NrasError, match="not the one"):
        nvidia(real, answer)


def test_a_key_nvidia_does_not_publish_is_refused(real):
    with pytest.raises(nras.NrasError, match="does not publish"):
        nvidia(real, jwks={"keys": []})


def test_the_whole_real_attestation_holds_with_only_its_receipt_keys_and_gpus_short(
    real, monkeypatch
):
    import sealedlore.providers.tee as tee_module

    client = TeeClient(
        "https://nano-gpt.com/api/v1",
        "k",
        real["model"],
        client=fixture_server(real),
        intel=lambda raw, s: dcap.verify(raw, s, now=at(real)),
        nvidia=lambda a, n, s: nras.verify(a, n, s, now=real["now"]),
    )
    monkeypatch.setattr(tee_module.secrets, "token_hex", lambda _n: real["nonce"])
    result = client.attest()
    # Sept 2026's capture has no keyset: no receipts, so nothing binds them
    # either; and its quote binds the signing key and our nonce, not its GPUs.
    assert result.verified and result.shortfalls == [RECEIPT_KEYS_LOOSE, GPUS_LOOSE]
    assert (result.gpus, result.tcb_status) == (8, "UpToDate")
    assert result.signing_address == real["signing_address"]


def test_the_real_quote_for_another_nonce_is_refused(real):
    """The same genuine quote, replayed against a fresh request."""
    client = TeeClient(
        "https://nano-gpt.com/api/v1",
        "k",
        real["model"],
        client=fixture_server(real),
        intel=lambda raw, s: dcap.verify(raw, s, now=at(real)),
    )
    with pytest.raises(TeeRefused, match="didn't bind"):
        client.attest()  # our nonce is random: the captured quote holds another


def test_tee_models_are_named_so():
    assert is_tee("TEE/glm-5.3-flash")
    assert not is_tee("Steelskull/teething")


@pytest.mark.parametrize(
    "model",
    ["Private/glm-5-3", " private/glm-5-3", "PRIVATE/glm-5-3 ", "NanoGPT:: Private/kimi-k3"],
)
def test_a_private_model_however_it_is_written_is_private(model):
    """When in doubt, sealed: only the exact lowercase prefix counted, so a
    capital or a stray space sent the model the plain way (DA Vibe Manager
    and DA Private Coder read it whatever its case, Nov 2026)."""
    from sealedlore.providers import make_chat_provider
    from sealedlore.providers.private_catalog import privacy_label
    from sealedlore.providers.private_mode import PrivateModeProvider
    from sealedlore.providers.tee import is_private_mode, move_refusal

    assert is_private_mode(model) and is_tee(model)
    assert privacy_label(model)[0] == "🔐 End-to-end encrypted"
    assert move_refusal(model, "anthropic/claude-sonnet-4.6") is not None
    settings = ProviderConfig(name="n", base_url="https://nano-gpt.com/api/v1", model=model)
    assert isinstance(make_chat_provider(settings), PrivateModeProvider)
    sent: list = []
    plain = OpenAICompatibleProvider(
        settings,
        client=httpx.Client(transport=httpx.MockTransport(lambda r: sent.append(r))),
    )
    with pytest.raises(ProviderError, match="end-to-end encrypted"):
        list(plain.stream(ChatRequest(model=model, messages=[])))
    assert sent == []
    for tee in ("Tee/glm-5.3", " TEE/glm-5.3"):
        assert is_tee(tee) and not is_private_mode(tee) and privacy_label(tee)[0] == "TEE"


def test_the_stream_keeps_the_completion_id():
    body = (
        'data: {"id": "req_42", "choices": [{"delta": {"content": "Hi"}}]}\n\n'
        'data: {"id": "req_42", "choices": [{"delta": {}, "finish_reason": "stop"}]}\n\n'
        "data: [DONE]\n\n"
    )
    transport = httpx.MockTransport(lambda r: httpx.Response(200, text=body))
    provider = OpenAICompatibleProvider(
        ProviderConfig(name="p", base_url="https://x.test/v1", model="m"),
        client=httpx.Client(transport=transport),
    )
    events = list(provider.stream(ChatRequest(model="m", messages=[])))
    done = next(e for e in events if isinstance(e, StreamCompleted))
    assert done.response_id == "req_42"


# --- how much context a private model has --------------------------------------------


def probe(routes: dict[str, dict]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        for path, body in routes.items():
            if request.url.path == path:
                return httpx.Response(200, json=body)
        return httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_context_from_each_kind_of_server():
    nano = probe({"/api/v1/models": {"data": [{"id": "TEE/x", "context_length": 131072}]}})
    assert detect_context("https://nano-gpt.com/api/v1", "", "TEE/x", client=nano).tokens == 131072

    ollama = probe({"/api/ps": {"models": [{"name": "llama3:8b", "context_length": 8192}]}})
    found = detect_context("http://localhost:11434/v1", "", "llama3:8b", client=ollama)
    assert found.tokens == 8192 and found.loaded

    lm = probe(
        {
            "/api/v1/models": {
                "models": [
                    {
                        "key": "qwen",
                        "max_context_length": 32768,
                        "loaded_instances": [{"config": {"context_length": 16384}}],
                    }
                ]
            }
        }
    )
    assert detect_context("http://localhost:1234/v1", "", "qwen", client=lm).tokens == 16384

    llama = probe({"/props": {"default_generation_settings": {"n_ctx": 4096}}})
    assert detect_context("http://localhost:8080/v1", "", "any", client=llama).tokens == 4096
    assert detect_context("http://localhost:9/v1", "", "x", client=probe({})) is None


# --- per-instance providers (Chutes), relays and outages ---------------------------------


class InstanceEvidence:
    """Chutes' per-instance attestation, built with real keys: each instance's
    certificate key is bound into its quote's report data, and signs a body
    carrying the nonce, the quote and the GPU evidence (TEE/kimi-k3's shape)."""

    def __init__(self, count: int = 2) -> None:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import rsa

        self.keys, self.certs = [], []
        for i in range(count):
            key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "attestation")])
            cert = (
                x509.CertificateBuilder()
                .subject_name(name)
                .issuer_name(name)
                .public_key(key.public_key())
                .serial_number(i + 1)
                .not_valid_before(datetime(2026, 1, 1, tzinfo=UTC))
                .not_valid_after(datetime(2027, 1, 1, tzinfo=UTC))
                .sign(key, hashes.SHA256())
            )
            self.keys.append(key)
            self.certs.append(cert)
        self.gpu_nonce = "ab" * 32

    def body(
        self,
        nonce: str,
        *,
        sign_with=None,
        bind: bool = True,
        signed_nonce: str | None = None,
        other_quote: bool = False,
        failed: tuple = (),
        quote_field: str = "tdx_quote",
    ) -> dict:
        import hashlib

        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

        evidence = []
        for i, (key, cert) in enumerate(zip(self.keys, self.certs, strict=True)):
            spki = cert.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
            bound = hashlib.sha256(spki).digest() if bind else bytes(32)
            quote = bytes.fromhex(fake_quote(bytes.fromhex(self.gpu_nonce) + bound))
            signed_quote = bytes.fromhex(fake_quote(bytes(64))) if other_quote else quote
            gpu = [{"arch": "HOPPER", "evidence": "e", "certificate": "c"}]
            attested = json.dumps(
                {
                    "nonce": signed_nonce or nonce,
                    "evidence": {
                        quote_field: base64.b64encode(signed_quote).decode(),
                        "nvtrust_evidence": json.dumps(gpu),
                    },
                }
            ).encode()
            signature = (sign_with or key).sign(attested, padding.PKCS1v15(), hashes.SHA256())
            evidence.append(
                {
                    "instance_id": f"inst-{i}",
                    "quote": base64.b64encode(quote).decode(),
                    "certificate": base64.b64encode(cert.public_bytes(Encoding.DER)).decode(),
                    "signature": base64.b64encode(signature).decode(),
                    "attested_body": base64.b64encode(attested).decode(),
                }
            )
        return {"evidence": evidence, "failed_instance_ids": list(failed)}


def shaped(
    respond,
    *,
    model: str = "TEE/kimi-k3",
    seen: dict | None = None,
    aci=(400, {"error": "report=aci is only available for models served through RedPill"}),
) -> TeeClient:
    """A TeeClient whose /tee/attestation answers `respond(nonce) -> (status, body)`,
    and whose gateway report (`report=aci`) answers `aci`: as nano-gpt does for a
    model only Chutes or Tinfoil serves, unless given."""
    seen = seen if seen is not None else {}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.startswith(NRAS_URL):
            seen.setdefault("nras_nonces", []).append(json.loads(request.content)["nonce"])
            return httpx.Response(200, json=[["JWT", jwt({"x-nvidia-overall-att-result": True})]])
        if "/tee/attestation" in url and request.url.params.get("report") == "aci":
            status, body = aci
            return httpx.Response(status, json=body)
        if "/tee/attestation" in url:
            status, body = respond(request.url.params["nonce"])
            return httpx.Response(status, json=body)
        if "/tee/signature/" in url:
            return httpx.Response(400, json={"error": "TEE signature is not available"})
        return httpx.Response(404)

    def nvidia_verify(answer, nonce, session):
        seen.setdefault("verified_nonces", []).append(nonce)
        return 8

    return TeeClient(
        "https://nano-gpt.com/api/v1",
        "k",
        model,
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        intel=lambda raw, session: UP_TO_DATE,
        nvidia=nvidia_verify,
    )


@pytest.fixture(scope="module")
def instances() -> InstanceEvidence:
    return InstanceEvidence()


def test_every_instance_bound_and_signed_is_fully_attested(instances):
    seen: dict = {}
    client = shaped(lambda nonce: (200, instances.body(nonce)), seen=seen)
    result = client.attest()
    # Each instance's quote binds its GPU evidence's nonce: its GPUs are its own.
    assert result.level == "full" and result.instances == 2 and result.gpus == 16
    assert "signs no replies" in result.detail
    assert result.attested == "instances"
    assert "each of the 2 instances" in what_was_attested(result)
    assert "nothing shows which machine answered" in what_was_attested(result)
    # NVIDIA's verdict is sought for the nonce each quote binds, as measured live.
    assert seen["nras_nonces"] == seen["verified_nonces"] == [instances.gpu_nonce] * 2
    with pytest.raises(ProviderError, match="signs no replies"):
        client.check_reply("chatcmpl-1")


@pytest.mark.parametrize(
    "shape, refusal",
    [
        ({"signed_nonce": "00" * 32}, "didn't sign our nonce"),
        ({"bind": False}, "quote doesn't bind"),
        ({"other_quote": True}, "signed a different quote"),
        ({"failed": ("inst-9",)}, "1 of 3 .* couldn't be attested"),
    ],
)
def test_an_instance_that_doesnt_hold_refuses_them_all(instances, shape, refusal):
    with pytest.raises(TeeRefused, match=refusal):
        shaped(lambda nonce: (200, instances.body(nonce, **shape))).attest()


def test_the_quote_chutes_signs_is_read_under_its_new_name_too(instances):
    # Live, Nov 4 2026: Chutes' signed evidence names it "quote", not "tdx_quote".
    result = shaped(lambda nonce: (200, instances.body(nonce, quote_field="quote"))).attest()
    assert result.level == "full" and result.instances == 2
    with pytest.raises(TeeRefused, match="signed a different quote"):
        shaped(
            lambda nonce: (200, instances.body(nonce, quote_field="quote", other_quote=True))
        ).attest()


def test_an_instance_signed_by_another_key_is_refused(instances):
    other = InstanceEvidence(1).keys[0]
    with pytest.raises(TeeRefused, match="didn't sign its evidence"):
        shaped(lambda nonce: (200, instances.body(nonce, sign_with=other))).attest()


def test_an_attestation_relayed_for_the_relays_own_nonce_is_refused():
    body = {
        "attestation_type": "chutes",
        "nonce": "f9" * 32,
        "all_attestations": [{"intel_quote": "", "gpu_evidence": []}],
    }
    with pytest.raises(TeeRefused, match=r"relayed by its provider \(chutes\).*nonce the relay"):
        shaped(lambda nonce: (200, body), model="TEE/glm-5.1").attest()


def test_nano_gpts_reason_is_given_and_tinfoil_models_point_to_their_twin():
    reason = "Fresh nonce-bound attestation is not available for Tinfoil via this endpoint."
    with pytest.raises(TeeRefused) as caught:
        shaped(lambda nonce: (400, {"error": reason}), model="TEE/gemma4-31b").attest()
    assert reason in str(caught.value) and "private/ version" in str(caught.value)


def test_a_provider_outage_says_so():
    with pytest.raises(TeeRefused, match="Unable to reach RedPill.*provider's side.*again"):
        shaped(
            lambda nonce: (502, {"error": "Unable to reach RedPill attestation service"})
        ).attest()


def test_an_unknown_shape_names_what_it_held():
    with pytest.raises(TeeRefused, match="doesn't recognise .*holds novel"):
        shaped(lambda nonce: (200, {"novel": 1})).attest()


# Nobody reads these: a bidi override, zero-width and tag characters, line and
# paragraph separators, NEL. In an error they would hide or reorder its words.
HIDDEN = "\u202e\u200b\U000e0041\u2028\u2029\x85"


def test_what_nano_gpts_gateway_writes_is_quoted_on_one_line_and_hides_nothing():
    """The gateway's words go into a TeeRefused and on to a dialog: only
    controls were taken out, so bidi overrides, zero-width and tag
    characters, U+2028/2029 and NEL went through as written."""
    words = f"Fresh attestation{HIDDEN}\nis not available"
    for status, body in ((400, {"error": words}), (200, {"error": words})):
        with pytest.raises(TeeRefused) as caught:
            shaped(lambda nonce, s=status, b=body: (s, b), model="TEE/gemma4-31b").attest()
        assert "Fresh attestation is not available" in str(caught.value)
        assert not any(ch in str(caught.value) for ch in HIDDEN + "\n")
    with pytest.raises(TeeRefused) as caught:
        shaped(lambda nonce: (200, {f"novel{HIDDEN}": 1})).attest()
    assert "holds novel" in str(caught.value) and not any(ch in str(caught.value) for ch in HIDDEN)


def test_intels_collateral_that_arrived_but_cant_be_read_refuses(real):
    """An outage is "partial"; an answer that doesn't parse is not an outage."""
    from sealedlore.providers import dcap

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<html>not a CRL</html>")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(dcap.DcapError, match="could not be read"):
        dcap.verify(bytes.fromhex(real["intel_quote"]), client, now=at(real))


# --- receipts: a reply's exact bytes and its upstream (Nov 2026) ----------------------

STREAM = (
    b'data: {"id": "req_9", "choices": [{"delta": {"content": "ok"}}]}\n\n'
    b'data: {"id": "req_9", "choices": [{"delta": {}, "finish_reason": "stop"}]}\n\n'
    b"data: [DONE]\n\n"
)
# When the gateway served the reply (its receipt's `served_at`), when the
# request was sent, and the time the check is made, by the client's clock.
SERVED = 1_800_000_000
SENT = SERVED - 2.0
CHECKED = SERVED + 3.0


def _public(private_key: int) -> str:
    """KEY's uncompressed public key, as RedPill's keyset lists the e2ee key
    whose address is the attested signing address."""
    from sealedlore.providers import ethsig

    point = ethsig._mul(private_key, ethsig._G)
    return "04" + point[0].to_bytes(32, "big").hex() + point[1].to_bytes(32, "big").hex()


def receipt_server(
    *,
    stream: bytes = STREAM,
    body_hash: str | None = None,
    upstream: str = "verified",
    receipt_key=None,
    tied: str = "e2ee",
    digest: str | None = None,
    not_ready: int = 0,
    seen: list | None = None,
    not_after: object = 4_000_000_000,
    aci: str = "none",
    plain=None,
    with_receipt: bool = True,
    session: dict | None = None,
    session_body: bytes | None = None,
    session_status: int = 200,
    session_length: str | None = None,
    served_at: int = SERVED,
    signature_error: tuple[int, str] | None = None,
    published_not_after: object | None = None,
):
    """nano-gpt as live (Nov 4 2026): the attestation's quote binds the signing
    key; the keyset beside it lists that key as its e2ee key ("e2ee"), or the
    quote binds the keyset itself ("statement"), or neither ("none"); the
    signature lookup returns the record the signing key signed and RedPill's
    receipt, signed by the keyset's Ed25519 key, for `stream`'s bytes.

    `aci` is what `report=aci` answers (Nov 10 2026): RedPill's report
    binding the keyset to our nonce ("bound"), to another ("unbound"), a 400
    ("400"), or the plain report as before nano-gpt offered it ("none").
    `plain(nonce) -> (status, body)` stands in for the plain report.
    `with_receipt` False: the record comes with no receipt in it.

    `session`: RedPill's record of the gateway's session, which the receipt
    names by its sha256 and api.redpill.ai serves (as `session_body`, or with
    `session_status` / a `session_length` header, when given).

    `served_at`: when the receipt says the gateway served the reply.
    `signature_error`: (status, message) the signature lookup answers instead.
    `published_not_after`: the time the keyset the plain report publishes
    beside its signing key holds until, when not the gateway's own."""
    import hashlib

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from sealedlore.providers import tee

    gateway = Ed25519PrivateKey.generate()
    signer = receipt_key or gateway
    public = gateway.public_key().public_bytes_raw().hex()
    keyset = {
        "subject": None,
        "not_after": not_after,
        "receipt_signing_keys": [
            {"key_id": "dstack-kms-receipt-ed25519-v1", "algo": "ed25519", "public_key": public}
        ],
        "e2ee_public_keys": [
            {
                "key_id": "dstack-kms-e2ee-v1",
                "algo": "secp256k1-aes-256-gcm-hkdf-sha256",
                "public_key": _public(KEY if tied != "none" else 7),
            }
        ],
        "tls_public_keys": [],
    }
    keyset_digest = tee._digest(tee._canonical(keyset))
    address = address_of(KEY).lower()
    request_hash = hashlib.sha256(b"the request forwarded").hexdigest()
    response_hash = (body_hash or "sha256:" + hashlib.sha256(stream).hexdigest())[7:]
    pending = [not_ready]
    session_id = hashlib.sha256(tee._canonical(session)).hexdigest() if session else "s"

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if seen is not None:
            seen.append(request)
        if url.startswith(NRAS_URL):
            return httpx.Response(
                200, json=[["JWT", jwt({"x-nvidia-overall-att-result": True})], {}]
            )
        if url.startswith(tee.SESSION_RECORDS):
            body = session_body if session_body is not None else json.dumps(session).encode()
            headers = {"content-length": session_length} if session_length else {}
            return httpx.Response(session_status, content=body, headers=headers)
        if "/tee/attestation" in url:
            nonce = request.url.params["nonce"]
            if request.url.params.get("report") == "aci" and aci != "none":
                if aci == "400":
                    return httpx.Response(
                        400,
                        json={
                            "error": "report=aci is only available for models served "
                            "through RedPill"
                        },
                    )
                bound_to = nonce if aci == "bound" else "ab" * 32
                statement = (
                    f'{{"keyset_digest":"{keyset_digest}","nonce":"{bound_to}",'
                    '"purpose":"aci.report_data.v1"}'
                ).encode()
                report = hashlib.sha256(statement).digest() + bytes(32)
                return httpx.Response(
                    200,
                    json={
                        "api_version": "aci/1",
                        "workload_keyset_digest": keyset_digest,
                        "attestation": {
                            "tee_type": "tdx",
                            "workload_keyset": keyset,
                            "report_data": report[:32].hex(),
                            "evidence": {"quote": fake_quote(report)},
                        },
                    },
                )
            if plain is not None:
                status, body = plain(nonce)
                return httpx.Response(status, json=body)
            if tied == "statement":
                statement = (
                    f'{{"keyset_digest":"{keyset_digest}","nonce":"{nonce}",'
                    '"purpose":"aci.report_data.v1"}'
                ).encode()
                report = hashlib.sha256(statement).digest() + bytes(32)
            else:
                report = bytes.fromhex(address[2:]) + bytes(12) + bytes.fromhex(nonce)
            return httpx.Response(
                200,
                json={
                    "signing_address": address,
                    "intel_quote": fake_quote(report),
                    "nvidia_payload": json.dumps({"evidence_list": [{"evidence": "e"}]}),
                    "attestation": {
                        "report_data": report[:32].hex(),
                        "workload_keyset": keyset
                        if published_not_after is None
                        else {**keyset, "not_after": published_not_after},
                    },
                },
            )
        if "/tee/signature/" in url:
            if signature_error is not None:
                status, message = signature_error
                return httpx.Response(status, json={"error": message})
            if pending[0]:
                pending[0] -= 1
                return httpx.Response(404, json={"error": "not yet"})
            text = f"{request_hash}:{response_hash}"
            receipt = {
                "api_version": "aci/1",
                "receipt_id": "rcpt-1",
                "key_id": "dstack-kms-receipt-ed25519-v1",
                "served_at": served_at,
                "workload_keyset_digest": digest or keyset_digest,
                "event_log": [
                    {"type": "request.received", "body_hash": f"sha256:{request_hash}"},
                    {
                        "type": "upstream.verified",
                        "result": upstream,
                        "required": True,
                        "session_id": session_id,
                        "model_id": "m",
                    },
                    {"type": "response.returned", "body_hash": f"sha256:{response_hash}"},
                ],
            }
            receipt["signature"] = signer.sign(tee._canonical(receipt)).hex()
            return httpx.Response(
                200,
                json={
                    "text": text,
                    "signature": sign(personal_hash(text.encode()), KEY, 4242).hex(),
                    "signing_address": address,
                    "signing_algo": "ecdsa",
                    **({"receipt": receipt} if with_receipt else {}),
                },
            )
        return httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(handler))


def receipt_client(model: str = "TEE/glm-5.3-flash", **server) -> TeeClient:
    client = TeeClient(
        "https://nano-gpt.com/api/v1",
        "k",
        model,
        client=receipt_server(**server),
        intel=lambda raw, session: UP_TO_DATE,
        nvidia=lambda answer, nonce, session: 8,
        wall=lambda: CHECKED,
    )
    client.attest()
    return client


def streamed(stream: bytes = STREAM) -> str:
    import hashlib

    return "sha256:" + hashlib.sha256(stream).hexdigest()


def test_a_streamed_reply_is_checked_to_its_exact_bytes_and_its_receipt():
    client = receipt_client()
    assert client.keyset is not None, "the keyset holds the attested key"
    assert (
        client.check_reply("req_9", sent_at=SENT, receipt_id="rcpt-1", body_hash=streamed())
        == "verified"
    )


def test_bytes_other_than_those_signed_fail():
    client = receipt_client()
    assert (
        client.check_reply("req_9", sent_at=SENT, body_hash=streamed(b"data: [DONE]\n\n"))
        == "failed"
    )


def test_a_model_whose_streams_nano_gpt_rebuilds_is_checked_by_signature_alone():
    client = receipt_client(model="TEE/gemma-4-31b-it")
    assert client.check_reply("req_9", sent_at=SENT, body_hash=streamed(b"rebuilt")) == "signed"


def test_a_receipt_whose_upstream_wasnt_verified_fails():
    assert (
        receipt_client(upstream="failed").check_reply("req_9", sent_at=SENT, body_hash=streamed())
        == "failed"
    )


def test_a_receipt_signed_by_another_key_fails():
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    client = receipt_client(receipt_key=Ed25519PrivateKey.generate())
    assert client.check_reply("req_9", sent_at=SENT, body_hash=streamed()) == "failed"


def test_a_receipt_under_keys_renewed_since_is_unchecked_not_failed():
    client = receipt_client(digest="sha256:" + "0" * 64)
    with pytest.raises(ProviderError, match="keys changed"):
        client.check_reply("req_9", sent_at=SENT, body_hash=streamed())


def test_a_keyset_the_quote_binds_itself_is_taken_and_one_tied_neither_way_is_not():
    bound = receipt_client(tied="statement")
    assert bound.keyset is not None
    result = bound.attest()
    # RedPill's own form binds the receipt keys; what is attested is its gateway.
    assert result.shortfalls == [OWN_ENCLAVE_UNCHECKED, GPUS_LOOSE]
    assert result.attested == "gateway", "the keyset is the gateway's"
    loose = receipt_client(tied="none")
    assert loose.keyset is None
    # Signed by the attested key, for these bytes, but its receipt goes unread:
    # nothing says when it was served, so it isn't verified.
    with pytest.raises(ProviderError, match="no attested key signs receipts"):
        loose.check_reply("req_9", sent_at=SENT, body_hash=streamed())


def test_a_stream_just_ended_waits_for_its_receipt(monkeypatch):
    from sealedlore.providers import tee

    monkeypatch.setattr(tee, "RECEIPT_RETRY_SECONDS", 0)
    seen: list = []
    client = receipt_client(not_ready=2, seen=seen)
    assert (
        client.check_reply(
            "req_9", sent_at=SENT, receipt_id="rcpt-1", body_hash=streamed(), route="r1"
        )
        == "verified"
    )
    lookups = [r for r in seen if "/tee/signature/" in str(r.url)]
    assert len(lookups) == 3 and "rcpt-1" in str(lookups[-1].url)
    assert all(r.headers.get("X-TEE-Verification-Route") == "r1" for r in lookups)


def test_a_stop_ends_the_wait_for_a_receipt_at_once(monkeypatch):
    """The wait ran on the reply's thread, two seconds asleep between lookups
    for up to twenty, and a Stop didn't end it: the job, or a window being
    closed, waited it out. It waits on the Stop of the reply's client now,
    as a chat client's retry does (providers/streaming.py `_wake`)."""
    import threading
    import time

    from sealedlore.providers import tee
    from sealedlore.providers.base import StreamCancelled

    def lookups(seen: list) -> int:
        return len([r for r in seen if "/tee/signature/" in str(r.url)])

    record = {"sent_at": SENT, "receipt_id": "rcpt-1", "body_hash": streamed()}
    seen: list = []
    client = receipt_client(not_ready=1000, seen=seen)
    stop = threading.Event()
    threading.Timer(0.2, stop.set).start()
    began = time.monotonic()
    with pytest.raises(StreamCancelled):
        client.check_reply("req_9", stop=stop, **record)
    assert time.monotonic() - began < 1.5, "not the 2 s to the next lookup, nor 20 in all"
    assert lookups(seen) == 1
    # Stopped before it began: looked up once, not waited for.
    seen.clear()
    with pytest.raises(StreamCancelled):
        client.check_reply("req_9", stop=stop, **record)
    assert lookups(seen) == 1
    assert receipt_client().check_reply("req_9", stop=stop, **record) == "verified", "ready"
    # Never stopped, it waits as it did.
    monkeypatch.setattr(tee, "RECEIPT_RETRY_SECONDS", 0)
    seen = []
    later = receipt_client(not_ready=2, seen=seen)
    assert later.check_reply("req_9", stop=threading.Event(), **record) == "verified"
    assert lookups(seen) == 3


def test_a_streamed_reply_carries_the_stop_of_its_client():
    """What the session hands the reply's check (`_reply_record`): the client's
    own Stop, so a Stop of that job ends the wait, and one of another client
    (a background job's) doesn't."""
    from sealedlore.engine.session_private import _reply_record

    def provider() -> OpenAICompatibleProvider:
        transport = httpx.MockTransport(
            lambda r: httpx.Response(200, content=STREAM, headers={"X-Receipt-Id": "rcpt-1"})
        )
        return OpenAICompatibleProvider(
            ProviderConfig(name="p", base_url="https://x.test/v1", model="m"),
            client=httpx.Client(transport=transport),
        )

    mine, other = provider(), provider()
    events = list(mine.stream(ChatRequest(model="m", messages=[])))
    done = next(e for e in events if isinstance(e, StreamCompleted))
    stop = _reply_record(done)["stop"]
    assert stop is done.stop and stop is not None and not stop.is_set()
    other.cancel()
    assert not stop.is_set()
    mine.cancel()
    assert stop.is_set()
    mine.reset_cancel()
    assert not stop.is_set(), "the next job's replies are waited for again"
    assert done == StreamCompleted(**{**done.__dict__, "stop": None}), "not part of the reply"


def test_the_stream_keeps_its_receipt_id_and_the_hash_of_every_byte():
    tail = b": a comment after the end\n\n"
    transport = httpx.MockTransport(
        lambda r: httpx.Response(
            200,
            content=STREAM + tail,
            headers={"X-Receipt-Id": "rcpt-7", "X-TEE-Verification-Route": "r2"},
        )
    )
    provider = OpenAICompatibleProvider(
        ProviderConfig(name="p", base_url="https://x.test/v1", model="m"),
        client=httpx.Client(transport=transport),
    )
    events = list(provider.stream(ChatRequest(model="m", messages=[])))
    done = next(e for e in events if isinstance(e, StreamCompleted))
    assert (done.response_id, done.receipt_id, done.tee_route) == ("req_9", "rcpt-7", "r2")
    assert done.body_hash == streamed(STREAM + tail)
    assert "".join(e.text for e in events if hasattr(e, "text")) == "ok"


def test_a_receipt_served_before_the_request_was_sent_fails():
    """Only the response hash tied a receipt to the stream, and served_at was
    held to the keys' expiry alone: a relay could hand back an earlier signed
    stream with its receipt, and it read "verified"."""
    from sealedlore.providers.tee import RECEIPT_CLOCK_SKEW_SECONDS as SKEW

    def mark(served_at: int) -> str:
        client = receipt_client(served_at=served_at)
        return client.check_reply("req_9", sent_at=SENT, receipt_id="rcpt-1", body_hash=streamed())

    assert mark(SERVED) == "verified"
    assert mark(int(SENT - SKEW)) == "verified", "this computer's clock a little ahead"
    assert mark(int(CHECKED + SKEW)) == "verified", "or a little behind"
    assert mark(int(SENT) - 3600) == "failed", "an hour-old exchange handed back"
    assert mark(int(SENT - SKEW) - 1) == "failed"
    assert mark(int(CHECKED + SKEW) + 1) == "failed", "served after it was checked"


def test_a_receipt_with_no_time_its_request_was_sent_is_unchecked():
    client = receipt_client()
    with pytest.raises(ProviderError, match="request was sent isn't known"):
        client.check_reply("req_9", receipt_id="rcpt-1", body_hash=streamed())
    # Nothing to date it by either: a record with no receipt.
    bare = receipt_client(with_receipt=False)
    with pytest.raises(ProviderError, match="no receipt"):
        bare.check_reply("req_9", body_hash=streamed())


def test_a_stream_is_dated_by_when_its_request_went_and_its_receipt_held_to_it():
    import time

    from sealedlore.engine.session_private import _reply_record

    transport = httpx.MockTransport(
        lambda r: httpx.Response(200, content=STREAM, headers={"X-Receipt-Id": "rcpt-1"})
    )
    provider = OpenAICompatibleProvider(
        ProviderConfig(name="p", base_url="https://x.test/v1", model="m"),
        client=httpx.Client(transport=transport),
    )
    before = time.time()
    events = list(provider.stream(ChatRequest(model="m", messages=[])))
    done = next(e for e in events if isinstance(e, StreamCompleted))
    assert done.sent_at is not None and before <= done.sent_at <= time.time()
    record = _reply_record(done)
    assert record["sent_at"] == done.sent_at

    def client_for_receipt(served_at: int) -> TeeClient:
        client = TeeClient(
            "https://nano-gpt.com/api/v1",
            "k",
            "TEE/glm-5.3-flash",
            client=receipt_server(served_at=served_at),
            intel=lambda raw, session: UP_TO_DATE,
            nvidia=lambda answer, nonce, session: 8,
        )
        client.attest()
        return client

    fresh = client_for_receipt(int(done.sent_at) + 1)
    assert fresh.check_reply("req_9", **record) == "verified"
    replayed = client_for_receipt(int(done.sent_at) - 3600)
    assert replayed.check_reply("req_9", **record) == "failed"


def test_a_receipt_lookup_waits_on_its_status_not_its_words(monkeypatch):
    """A lookup was tried again for twenty seconds whenever its error's words
    held "404": a 500 whose message named one, say."""
    from sealedlore.providers import tee

    monkeypatch.setattr(tee, "RECEIPT_RETRY_SECONDS", 0)
    monkeypatch.setattr(tee, "RECEIPT_WAIT_SECONDS", 0.3)
    seen: list = []
    client = receipt_client(seen=seen, signature_error=(500, "the upstream answered 404"))
    with pytest.raises(ProviderError, match="no signature for this reply"):
        client.check_reply("req_9", sent_at=SENT, receipt_id="rcpt-1", body_hash=streamed())
    assert len([r for r in seen if "/tee/signature/" in str(r.url)]) == 1


def test_a_reply_whose_bytes_cant_be_compared_is_signed_not_verified():
    client = receipt_client()
    assert client.check_reply("req_9", sent_at=SENT, body_hash=streamed()) == "verified"
    with pytest.raises(ProviderError, match="weren't kept"):  # no bytes to compare
        client.check_reply("req_9", sent_at=SENT)
    rebuilt = receipt_client(model="TEE/gemma-4-31b-it")
    assert rebuilt.check_reply("req_9", sent_at=SENT, body_hash=streamed(b"rebuilt")) == "signed"
    assert receipt_client(upstream="failed").check_reply(
        "req_9", sent_at=SENT, body_hash=streamed()
    ) == ("failed")


def test_the_receipt_keys_are_named_short_whether_a_keyset_comes_or_not():
    """Leaving the keyset out must never read better than sending it loose."""
    with_keys = receipt_client()
    assert with_keys.keyset is not None
    assert RECEIPT_KEYS_LOOSE in with_keys.attest().shortfalls
    without = receipt_client(tied="none")
    assert without.keyset is None
    assert RECEIPT_KEYS_LOOSE in without.attest().shortfalls


def test_keys_past_their_time_are_refused_as_the_other_apps_refuse_them():
    """They used to fall short ("receipt keys expired") and the attestation went
    ahead: what was attested was keys the gateway no longer holds. The author's
    other apps refuse them (DA Assistant's, Nov 2026), and so does this one, tied
    to the quote either way."""
    for tied in ("statement", "e2ee"):
        with pytest.raises(TeeRefused, match="attested keys expired on 1970-01-01"):
            receipt_client(tied=tied, not_after=1)
    with pytest.raises(TeeRefused, match="attested keys expired on a day long past"):
        receipt_client(not_after=-(10**30))


def test_a_keyset_that_names_no_time_it_holds_until_falls_short_unused():
    # A bool (Python counts True as 1, which read as 1970) or a fraction, even one past,
    # is no time: unused, never refused as expired (the DA apps' rule).
    for undated in (None, "4000000000", "1000000000", True, False, 4.0e9, 1.5e9):
        client = receipt_client(tied="statement", not_after=undated)
        result = client.attest()
        assert client.keyset is None, undated
        assert besides_receipts(result) == [OWN_ENCLAVE_UNCHECKED, "receipt keys expired"], undated
        assert "name no time they hold until" in result.detail


# --- the gateway's own report (report=aci, nano-gpt, Nov 10 2026) ----------------------


def test_the_gateways_report_binds_the_receipt_keys_and_the_gateway_is_what_is_attested():
    """Partial, never full: what is attested is RedPill's gateway, the model's
    own enclave its word in each receipt (the DA apps' standard; this app
    counted it full until Nov 14 2026)."""
    seen: list = []
    client = receipt_client(aci="bound", seen=seen)
    result = client.attest()
    assert result.level == "partial"
    assert result.shortfalls == [OWN_ENCLAVE_UNCHECKED, GPUS_LOOSE]
    assert "binds its receipt keys" in result.detail
    # The signing key is one of the gateway's: what was attested is the gateway.
    assert result.attested == "gateway"
    assert "RedPill's TEE gateway" in what_was_attested(result)
    assert "gateway's word" in what_was_attested(result)
    assert client.keyset is not None
    assert (
        client.check_reply("req_9", sent_at=SENT, receipt_id="rcpt-1", body_hash=streamed())
        == "verified"
    )
    asked = [r for r in seen if "/tee/attestation" in str(r.url)]
    aci = [r for r in asked if r.url.params.get("report") == "aci"]
    assert aci and all(
        len(r.url.params["nonce"]) == 64 and r.url.params["nonce"] == r.url.params["nonce"].lower()
        for r in asked
    )
    assert len({r.url.params["nonce"] for r in asked}) == len(asked), "a fresh nonce for each"
    assert aci[0].extensions["timeout"]["read"] == 90.0, "Chutes' evidence can take a minute"


def test_a_gateway_report_for_another_nonce_is_refused():
    with pytest.raises(TeeRefused, match="gateway didn't bind its keys to our nonce"):
        receipt_client(aci="unbound")


def test_without_the_gateways_report_the_receipt_keys_are_named_short():
    result = receipt_client(aci="400").attest()
    assert RECEIPT_KEYS_LOOSE in result.shortfalls


def test_a_gateway_whose_keys_dont_hold_the_signing_key_counts_for_nothing():
    client = receipt_client(aci="bound", tied="none")
    result = client.attest()
    assert RECEIPT_KEYS_LOOSE in result.shortfalls
    assert "don't include the signing key" in result.detail
    assert client.keyset is None


RELAYED = {
    "attestation_type": "chutes",
    "nonce": "f9" * 32,
    "all_attestations": [{"intel_quote": "", "gpu_evidence": []}],
}


def test_the_gateway_stands_in_for_a_model_whose_own_evidence_was_relayed():
    """Live, TEE/deepseek-v3.2: its own report is Chutes' for the relay's nonce,
    its replies RedPill's, with receipts."""
    client = receipt_client(aci="bound", plain=lambda nonce: (200, RELAYED))
    result = client.attest()
    assert result.level == "partial"
    assert result.shortfalls == ["no GPU evidence", OWN_ENCLAVE_UNCHECKED]
    assert "the gateway that answers it is attested instead" in result.detail
    assert result.attested == "gateway"
    assert (
        client.check_reply("req_9", sent_at=SENT, receipt_id="rcpt-1", body_hash=streamed())
        == "verified"
    )
    # Without the gateway, refused as before.
    with pytest.raises(TeeRefused, match="nonce the relay chose"):
        receipt_client(aci="400", plain=lambda nonce: (200, RELAYED))


def test_through_the_gateway_alone_a_reply_without_a_receipt_is_not_verified():
    """The gateway's signature says only that the reply passed through it; the
    receipt is its word that the model's own enclave answered. A record with no
    receipt was "verified" all the same, as for a model attested itself."""
    bare = receipt_client(aci="bound", plain=lambda nonce: (200, RELAYED), with_receipt=False)
    assert bare.attest().shortfalls == ["no GPU evidence", OWN_ENCLAVE_UNCHECKED]
    with pytest.raises(ProviderError, match="no receipt"):
        bare.check_reply("req_9", sent_at=SENT, receipt_id="rcpt-1", body_hash=streamed())
    # A model attested itself needs one too: its own key signed the reply, but
    # not for this request (tests/test_review_3_6_network.py).
    itself = receipt_client(with_receipt=False)
    with pytest.raises(ProviderError, match="no receipt"):
        itself.check_reply("req_9", sent_at=SENT, body_hash=streamed())


def test_a_slow_attestation_is_asked_again_with_a_new_nonce_then_the_gateway_stands_in():
    timeout = {
        "error": "RedPill attestation service took too long to respond. Please retry.",
        "code": "tee_attestation_upstream_timeout",
    }
    asked: list[str] = []

    def once(nonce):
        asked.append(nonce)
        return (504, timeout) if len(asked) == 1 else (200, RELAYED)

    receipt_client(aci="bound", plain=once)
    assert len(asked) == 2 and asked[0] != asked[1]
    always = receipt_client(aci="bound", plain=lambda nonce: (504, timeout))
    assert always.attest().shortfalls == ["no GPU evidence", OWN_ENCLAVE_UNCHECKED]
    with pytest.raises(TeeRefused, match="provider's side"):
        receipt_client(aci="400", plain=lambda nonce: (504, timeout))


@pytest.mark.parametrize(
    ("status", "body", "refusal"),
    [
        (429, {"error": "Rate limit exceeded"}, "couldn't be fetched"),
        (502, {"error": "Bad gateway"}, "provider's side"),
        (503, {"error": "Unable to reach Chutes TEE evidence service"}, "provider's side"),
        # Live (Dec 29 2026): said "no TEE endpoint answered", as a wrong address is.
        (
            404,
            {
                "error": "RedPill attestation is currently unavailable for model q.",
                "code": "redpill_attestation_unavailable",
            },
            "currently unavailable for model q.*provider's side",
        ),
        (404, {"error": "No such model"}, "couldn't be fetched: .*404: No such model"),
        (200, {}, "shape this app doesn't recognise"),
    ],
)
def test_the_gateway_stands_in_for_nothing_else(status, body, refusal):
    """Only a report relayed for another nonce, or a timeout: live (Nov 10 2026,
    in the author's other apps), a rate limit on a Chutes-first model's own report
    had it attested through the gateway alone, the Chutes instances nano-gpt
    routes it to first unattested."""
    with pytest.raises(TeeRefused, match=refusal):
        receipt_client(model="TEE/glm-5.1", aci="bound", plain=lambda nonce: (status, body))


@pytest.mark.parametrize("bare", ["Not found", "404 page not found", "HTTP 404: Not Found."])
@pytest.mark.parametrize("first", [True, False])
def test_a_404_is_said_in_the_words_of_the_address_that_gave_any(bare, first):
    """The same service answers at more than one address: another's bare "Not
    found" took the place of what one had said."""
    said = [
        {"error": "RedPill attestation is currently unavailable for model q."},
        {"error": bare},
    ]
    if not first:
        said.reverse()

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json=said.pop(0) if len(said) > 1 else said[0])

    client = TeeClient(
        "https://nano-gpt.com/api/v1",
        "k",
        "TEE/q",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    with pytest.raises(ProviderError, match="currently unavailable for model q"):
        client._get("/tee/attestation", {})


def test_a_chutes_model_with_the_gateway_checks_the_replies_redpill_answers(instances):
    """Chutes answers first and signs nothing; a reply RedPill answers instead
    names its receipt, checked against the gateway's bound keys."""
    client = receipt_client(
        model="TEE/glm-5.1", aci="bound", plain=lambda nonce: (200, instances.body(nonce))
    )
    result = client.attest()
    # A request may go through RedPill's gateway, whose host is its word.
    assert result.level == "partial" and result.instances
    assert result.shortfalls == [OWN_ENCLAVE_UNCHECKED]
    assert "gateway's attested keys" in what_was_attested(result)
    assert (
        client.check_reply("req_9", sent_at=SENT, receipt_id="rcpt-1", body_hash=streamed())
        == "verified"
    )
    with pytest.raises(ProviderError, match="signs no replies"):
        client.check_reply("req_9", sent_at=SENT, body_hash=streamed())
    # Chutes alone (report=aci answers 400): unsigned, as before.
    alone = receipt_client(
        model="TEE/kimi-k3", aci="400", plain=lambda nonce: (200, instances.body(nonce))
    )
    with pytest.raises(ProviderError, match="signs no replies"):
        alone.check_reply("req_9", sent_at=SENT, receipt_id="rcpt-1", body_hash=streamed())


# --- who ran the model: RedPill's session records (Settings → Private) ----------------

TINFOIL = {
    "api_version": "aci/1",
    "upstream_name": "tinfoil",
    "verifier_id": "private-ai-verifier/tinfoil/v1",
    "claims": {
        "extra": {"evidence_scope": "router"},
        "no_unattested_accelerators": {"status": "unknown"},
    },
    "established_at": 1_799_999_000,
    "expires_at": 1_800_002_600,
}


@pytest.fixture(autouse=False)
def no_records_kept(monkeypatch):
    """Each test reads RedPill's records afresh: they are kept a process."""
    from sealedlore.providers import tee

    monkeypatch.setattr(tee, "_records", {})


def redpill_asked(seen) -> list:
    from sealedlore.providers import tee

    return [r for r in seen if str(r.url).startswith(tee.SESSION_RECORDS)]


def test_a_reply_names_its_provider_by_redpills_record_read_once_a_session(no_records_kept):
    """The author, Nov 11 2026: name the reply's upstream, by choice, saying it
    goes to api.redpill.ai directly. The receipt the attested gateway signed
    names the session by the record's sha256, so the record is believed only
    as the receipt names it."""
    from sealedlore.providers.tee import upstream_label, upstream_words

    seen: list = []
    client = receipt_client(aci="bound", session=TINFOIL, seen=seen)
    found = client.check(
        "req_9", sent_at=SENT, receipt_id="rcpt-1", body_hash=streamed(), name_upstream=True
    )
    assert found.mark == "verified"
    upstream = found.upstream
    assert (upstream.name, upstream.scope, upstream.gpus, upstream.model) == (
        "tinfoil",
        "router",
        "unknown",
        "m",
    )
    assert upstream_label(upstream) == "Tinfoil"
    words = upstream_words(upstream)
    assert "its router" in words and "doesn't say whether every GPU on it is attested" in words
    assert "RedPill's word, fetched from api.redpill.ai" in words
    asked = redpill_asked(seen)
    assert len(asked) == 1 and asked[0].method == "GET"
    assert "authorization" not in {k.lower() for k in asked[0].headers}, "no key goes to RedPill"
    # The next reply in the same session reads no record again; one not asked
    # to name its provider asks nothing of RedPill at all.
    again = client.check(
        "req_9", sent_at=SENT, receipt_id="rcpt-1", body_hash=streamed(), name_upstream=True
    )
    assert again.upstream.name == "tinfoil"
    assert (
        client.check_reply("req_9", sent_at=SENT, receipt_id="rcpt-1", body_hash=streamed())
        == "verified"
    )
    assert len(redpill_asked(seen)) == 1


@pytest.mark.parametrize(
    "claims, gpus",
    [
        ({"no_unattested_accelerators": {"status": "asserted"}}, "asserted"),
        # a gateway from before RedPill renamed it
        ({"gpu_attested": {"status": "asserted"}}, "asserted"),
        (
            {
                "no_unattested_accelerators": {"status": "refuted"},
                "gpu_attested": {"status": "asserted"},
            },
            "refuted",
        ),
    ],
)
def test_the_gpu_claim_is_read_by_its_new_name_or_its_old_one(no_records_kept, claims, gpus):
    from sealedlore.providers.tee import upstream_words

    record = {**TINFOIL, "claims": {"extra": {"evidence_scope": "router"}, **claims}}
    client = receipt_client(aci="bound", session=record)
    found = client.check(
        "req_9", sent_at=SENT, receipt_id="rcpt-1", body_hash=streamed(), name_upstream=True
    )
    assert found.upstream.gpus == gpus
    said = {
        "asserted": "RedPill's verifier found no GPU or NVSwitch on it outside its attestation",
        "refuted": "RedPill's record says a GPU or NVSwitch on it isn't attested",
    }[gpus]
    assert said in upstream_words(found.upstream)


def test_a_provider_label_is_redpills_name_without_its_number():
    from sealedlore.models.private import TeeUpstream
    from sealedlore.providers.tee import upstream_label

    assert upstream_label(TeeUpstream(name="phala-244")) == "Phala"
    assert upstream_label(TeeUpstream(name="near-ai")) == "NEAR AI"
    assert upstream_label(TeeUpstream(name="somebody-new")) == "somebody-new"


@pytest.mark.parametrize(
    "server, note",
    [
        ({"session_body": b'{"upstream_name": "chutes"}'}, "isn't the one the receipt names"),
        ({"session_length": "3424330"}, "3,424 KB, more than is read"),
        ({"session_status": 503}, "answered HTTP 503"),
        ({"session_body": b"not json"}, "couldn't be read"),
    ],
)
def test_a_record_that_cant_be_read_or_believed_names_nobody(no_records_kept, server, note):
    """Never a failed reply: the mark is the gateway's check, and stands."""
    client = receipt_client(aci="bound", session=TINFOIL, **server)
    found = client.check(
        "req_9", sent_at=SENT, receipt_id="rcpt-1", body_hash=streamed(), name_upstream=True
    )
    assert found.mark == "verified"
    assert found.upstream.name == "" and note in found.upstream.note


def test_a_reply_served_outside_the_session_its_receipt_names_names_nobody(no_records_kept):
    stale = {**TINFOIL, "expires_at": 1_799_999_500}
    client = receipt_client(aci="bound", session=stale)
    found = client.check(
        "req_9", sent_at=SENT, receipt_id="rcpt-1", body_hash=streamed(), name_upstream=True
    )
    assert found.mark == "verified" and "outside the session" in found.upstream.note


def test_a_model_chutes_serves_is_never_looked_up(no_records_kept):
    """A Chutes instance has a session of its own, 3.4 MB for deepseek-v3.2,
    and replies spread over the instances: megabytes nearly every message."""
    seen: list = []
    client = receipt_client(aci="bound", session=TINFOIL, seen=seen)
    client.instances = True
    receipt = {
        "served_at": 1_800_000_000,
        "event_log": [{"type": "upstream.verified", "session_id": "ab" * 32, "model_id": "m"}],
    }
    upstream = client.served_by(receipt)
    assert upstream.name == "" and "Chutes serves" in upstream.note
    assert redpill_asked(seen) == []


def test_a_session_named_by_a_receipt_not_read_is_never_looked_up(no_records_kept):
    seen: list = []
    client = receipt_client(tied="none", session=TINFOIL, seen=seen)
    with pytest.raises(ProviderError, match="no attested key signs receipts"):
        client.check(
            "req_9", sent_at=SENT, receipt_id="rcpt-1", body_hash=streamed(), name_upstream=True
        )
    assert redpill_asked(seen) == []


# --- Intel's and NVIDIA's evidence, read before it is believed (DA Toolkit, Nov 2026) -------------


def test_collateral_that_cant_be_read_is_not_kept_for_the_hour(real):
    """A 200 that isn't Intel's (a proxy's page, a portal's) was cached as it
    came, and refused every quote for an hour, however soon Intel's service
    answered again."""

    def portal(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<html>Sign in to the network</html>")

    quote = bytes.fromhex(real["intel_quote"])
    with pytest.raises(dcap.DcapError, match="could not be read"):
        dcap.verify(quote, httpx.Client(transport=httpx.MockTransport(portal)), now=at(real))
    assert not dcap._cache
    assert intel(real).status == "UpToDate"  # Intel's own, a moment later
    kept = len(dcap._cache)
    assert kept == 4  # the two CRLs, the TCB info, the QE identity

    def none(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"fetched again: {request.url}")

    again = dcap.verify(quote, httpx.Client(transport=httpx.MockTransport(none)), now=at(real))
    assert again.status == "UpToDate" and len(dcap._cache) == kept


def test_collateral_whose_signature_fails_is_not_kept_either(real):
    for item in real["collateral"]:
        if "tcb" in item["url"]:
            item["body"] = base64.b64encode(
                base64.b64decode(item["body"]).replace(b"UpToDate", b"UpToDatf", 1)
            ).decode()
    with pytest.raises(dcap.DcapError, match="signature"):
        intel(real)
    assert not dcap._cache


def test_a_quote_whose_certificates_cant_be_read_is_one_intel_doesnt_vouch_for(monkeypatch):
    """dcap.verify raised the PEM reader's ValueError for a quote whose chain
    is no PEM, and whatever else reading a certificate raised."""
    session = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(503)))
    with pytest.raises(dcap.DcapError, match="PCK chain could not be read"):
        dcap.verify(bytes.fromhex(fake_quote(bytes(64))), session)

    def unreadable(raw, session, now, deadline=None):
        raise IndexError("index out of range")  # an extension cut short, say

    monkeypatch.setattr(dcap, "_verify", unreadable)
    with pytest.raises(dcap.DcapError, match=r"could not be read \(IndexError\)") as refused:
        dcap.verify(b"", session)
    assert isinstance(refused.value.__cause__, IndexError)


def _token(header, claims) -> str:
    def part(data) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")

    return f"{part(header)}.{part(claims)}.{base64.urlsafe_b64encode(bytes(96)).decode()}"


@pytest.mark.parametrize(
    ("header", "claims", "refusal"),
    [
        ([], {}, "malformed token"),
        ({"alg": "ES384"}, [], "malformed token"),
        (
            {"alg": "ES384"},
            {"iss": nras.ISSUER, "nbf": "x", "exp": 9e12},
            "validity window is not given as times",
        ),
    ],
)
def test_a_token_whose_header_or_claims_are_no_such_thing_is_refused_as_nvidias_answer(
    header, claims, refusal
):
    session = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(503)))
    with pytest.raises(nras.NrasError, match=refusal):
        nras._verify([["JWT", _token(header, claims)], {}], "00", session, 1.0, signed=False)


def test_an_answer_of_nvidias_that_cant_be_read_is_no_verdict():
    """Past the checks that name what is wrong: a GPU's token that is no text
    raised AttributeError."""
    session = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(503)))
    claims = {
        "iss": nras.ISSUER,
        "nbf": 0,
        "exp": 9e12,
        "eat_nonce": "00",
        "x-nvidia-overall-att-result": True,
        "submods": {"GPU-0": ["DIGEST", ["SHA-256", "ab"]]},
    }
    with pytest.raises(nras.NrasError, match=r"could not be read \(AttributeError\)"):
        nras.verify(
            [["JWT", _token({"alg": "ES384"}, claims)], {"GPU-0": 5}], "00", session, now=1.0
        )


# --- the DA apps' standard (Nov 14 2026): DA Toolkit's policy where it was stricter ----


@pytest.mark.parametrize(
    ("aci", "why"),
    [
        ((429, {"error": "Rate limit exceeded"}), "HTTP 429"),
        ((503, {"error": "Unavailable"}), "HTTP 503: Unavailable"),
        ((200, {"novel": 1}), "no shape this app reads"),
    ],
)
def test_a_chutes_model_without_the_gateways_report_for_another_reason_falls_short(
    instances, aci, why
):
    """RedPill's gateway answers some models Chutes serves first now and then:
    with its report not had for any reason but its 400 ("only for models
    served through RedPill"), whether it may answer isn't known."""
    result = shaped(lambda nonce: (200, instances.body(nonce)), aci=aci).attest()
    assert result.level == "partial" and result.shortfalls == [GATEWAY_UNCHECKED]
    assert why in result.detail
    whole = shaped(lambda nonce: (200, instances.body(nonce))).attest()
    assert whole.level == "full", "nano-gpt's 400: RedPill doesn't serve it, nothing unknown"


@pytest.mark.parametrize(
    "said",
    [{"api_version": "aci/1"}, {"service_capabilities": {"serving": "aggregator"}}],
)
def test_a_report_that_says_it_is_redpills_is_the_gateway_whatever_bound_the_key(said):
    """No report of the gateway's own bound the key, but the plain report says
    it is RedPill's: what is attested is still its gateway (DA Toolkit's)."""

    def plain(nonce):
        address = address_of(KEY).lower()
        report = bytes.fromhex(address[2:]) + bytes(12) + bytes.fromhex(nonce)
        return 200, {
            "signing_address": address,
            "intel_quote": fake_quote(report),
            "nvidia_payload": json.dumps({"evidence_list": [{"evidence": "e"}]}),
            **said,
        }

    result = receipt_client(aci="400", plain=plain).attest()
    assert result.attested == "gateway" and result.level == "partial"
    assert OWN_ENCLAVE_UNCHECKED in result.shortfalls
    assert "RedPill's TEE gateway" in what_was_attested(result)


def test_the_keyset_published_beside_the_key_is_refused_past_its_time_too():
    """The gateway's own report binds a keyset in force; the plain report's
    copy beside the signing key says it ran out: the relay's word of the keys
    is held to its time as well (DA Assistant's)."""
    with pytest.raises(TeeRefused, match="attested keys expired on 1970-01-01"):
        receipt_client(aci="bound", published_not_after=1)
    assert receipt_client(aci="bound", published_not_after=4_000_000_000).keyset is not None


def test_a_whole_attestation_is_given_three_minutes_and_no_more(monkeypatch):
    """Each request waits only for what is left of ATTEMPT_SECONDS, and none
    is begun once it has passed (DA Toolkit's): three addresses asked in
    turn, 90 seconds each, kept a model "being attested" for nine minutes."""
    import sealedlore.providers.tee as tee_module

    now = [1000.0]
    monkeypatch.setattr(tee_module.time, "monotonic", lambda: now[0])
    seen: list[httpx.Request] = []
    client = receipt_client(seen=seen)  # attested once, at once
    assert tee_module.ATTEMPT_SECONDS == 180
    asked = [r for r in seen if "/tee/attestation" in str(r.url)]
    assert all(r.extensions["timeout"]["read"] <= 90.0 for r in asked)

    def slow(request: httpx.Request) -> httpx.Response:
        now[0] += 100.0  # every answer takes a hundred seconds
        seen.append(request)
        return httpx.Response(404)

    client._client = httpx.Client(transport=httpx.MockTransport(slow))
    client._base = None
    seen.clear()
    with pytest.raises(TeeRefused, match="wasn't done within 3 minutes"):
        client.attest()
    waits = [r.extensions["timeout"]["read"] for r in seen]
    assert waits[0] == 90.0 and waits[1] == 80.0, "the second waits for what is left"
    assert len(seen) == 2, "nothing begun once the time was up"
    assert client._deadline is None


@pytest.mark.parametrize(
    ("body", "what"),
    [
        ({"evidence": [], "failed_instance_ids": 5}, "TypeError"),
        ({"evidence": ["not an instance"]}, "AttributeError"),
    ],
)
def test_evidence_in_no_shape_it_should_be_is_refused_by_what_it_raised(body, what):
    """It used to come out as that error itself, in the evidence's own words."""
    with pytest.raises(TeeRefused, match=rf"couldn't be read: .*shape it should be \({what}\)"):
        shaped(lambda nonce: (200, body)).attest()


def test_intel_or_nvidia_checks_that_raise_anything_refuse(monkeypatch):
    with pytest.raises(TeeRefused, match=r"Intel TDX quote couldn't be read \(KeyError\)"):
        client_for(intel=KeyError("tcbLevels")).attest()
    with pytest.raises(TeeRefused, match=r"GPU attestation couldn't be read \(AttributeError\)"):
        client_for(nvidia=AttributeError("'list' object has no attribute 'get'")).attest()
    # Intel's or NVIDIA's own refusal is quoted short, on one line.
    with pytest.raises(TeeRefused) as caught:
        client_for(intel=dcap.DcapError("revoked\n" + "x" * 2000)).attest()
    assert "\n" not in str(caught.value) and len(str(caught.value)) < 400


def test_an_attestation_never_names_a_route_and_a_signature_lookup_does():
    """A route a past reply named would pin the next attestation to that
    reply's route, or, an hour old, make nano-gpt refuse it (DA Toolkit's
    reading): only the lookups name one."""
    seen: list[httpx.Request] = []
    client = receipt_client(seen=seen)
    client.check_reply("req_9", sent_at=SENT, receipt_id="rcpt-1", body_hash=streamed(), route="r1")
    client.attest()
    attested = [r for r in seen if "/tee/attestation" in str(r.url)]
    looked_up = [r for r in seen if "/tee/signature/" in str(r.url)]
    assert attested and not any("X-TEE-Verification-Route" in r.headers for r in attested)
    assert looked_up and all(r.headers["X-TEE-Verification-Route"] == "r1" for r in looked_up)


def test_a_provider_that_cant_be_named_leaves_the_mark_as_it_is(monkeypatch):
    client = receipt_client(aci="bound")

    def broken(receipt, **_kwargs):
        raise RecursionError("deep")

    monkeypatch.setattr(client, "served_by", broken)
    found = client.check(
        "req_9", sent_at=SENT, receipt_id="rcpt-1", body_hash=streamed(), name_upstream=True
    )
    assert found.mark == "verified" and "RecursionError" in found.upstream.note


def test_test_attestation_reads_a_gateway_model_as_partial(monkeypatch):
    """Through the real client, as Settings' Test attestation runs it."""
    import sealedlore.providers.tee as tee_module
    from sealedlore.engine.attestation_check import check_attestation

    real = tee_module.TeeClient

    def wired(base_url, api_key, model):
        return real(
            base_url,
            api_key,
            model,
            client=receipt_server(aci="bound"),
            intel=lambda raw, session: UP_TO_DATE,
            nvidia=lambda answer, nonce, session: 8,
            wall=lambda: CHECKED,
        )

    monkeypatch.setattr(tee_module, "TeeClient", wired)
    found = check_attestation(
        ProviderConfig(
            name="n", base_url="https://nano-gpt.com/api/v1", api_key="k", model="TEE/glm-5.3"
        )
    )
    assert found.outcome == "partial" and found.usable
    assert found.headline.startswith(
        "⚠ TEE gateway attested, partially: the model's own enclave unchecked"
    )
