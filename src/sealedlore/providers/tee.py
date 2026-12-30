"""TEE models on nano-gpt: attestation when a private scene or TEE chat begins
(and again before a request once it is REATTEST_SECONDS old), and a signature
check on every reply.

nano-gpt's `TEE/*` models run inside a trusted execution environment. Two
calls let a client check that (docs.nano-gpt.com/api-reference/tee-verification):

- `GET {base}/tee/attestation?model=&nonce=` returns the enclave's
  `signing_address`, an Intel TDX quote (`intel_quote`) and NVIDIA GPU evidence
  (`nvidia_payload`), or, for a model Chutes answers, each instance's evidence.
  The quote's report data, read from its own bytes, must be the signing
  address, zero padding, then our nonce. With `&report=aci` (Nov 10 2026),
  RedPill's gateway's own report: its quote binds the gateway's whole keyset,
  the receipt key and the record-signing keys, to our nonce
  (`_attest_gateway`). Both are asked for, each with its own nonce. The quote is verified up
  to Intel's pinned root, with Intel's revocation lists and TCB ratings
  (providers/dcap.py). The GPU evidence goes to NVIDIA's attestation service,
  and NVIDIA's signed answer must be for our nonce and pass
  (providers/nras.py). `attest` refuses (`TeeRefused`) or returns a "full" or
  "partial" attestation: see its docstring.
- `GET {base}/tee/signature/{receipt or completion id}?model=` returns a
  `text` and an EIP-191 `signature`; the signer recovered from them must be
  the attested address (providers/ethsig.py). Since Nov 2026 (RedPill's signed
  receipts; nano-gpt's fix of the lookup, which had answered 404) the text's
  `sha256(response)` is the hash of the exact bytes a stream carried, and the
  answer carries RedPill's receipt too (`check_reply`).

What this proves: a genuine, current, non-debug Intel TDX machine (and, when
evidence is offered, NVIDIA GPUs) holds the key, bound to our nonce; a record
for each reply was signed by that key, for the exact text received (where
nano-gpt passes a model's stream through); and the gateway's receipt for that
reply says it was served after the request went, its upstream verified (a
reply whose receipt isn't read is unchecked). What it doesn't
prove: which software that machine runs (no measurement is compared to a
published one), what was sent (the request is hashed as nano-gpt forwarded
it), or, where nano-gpt has no gateway report for a model, that the
receipt's key is in the quote (`RECEIPT_KEYS_LOOSE`). Nor is the call
end-to-end private: plaintext passes nano-gpt's gateway. For that, a
`private/` model (providers/private_mode.py). Every request is streamed, so
nano-gpt's exact mode for whole replies (`X-NanoGPT-TEE-Response: exact`)
isn't needed. Since Dec 2026 nano-gpt changes the streams too, after the
gateway signed them, and says so in that header (`sanitized`), exact asked for
or not: it takes out what RedPill charged, which is found and put back before
the bytes are compared (providers/tee_price.py). Until then every reply read
"failed".

Which machine is attested (`Attestation.attested`, `what_was_attested`):
for every model RedPill serves, its gateway (live, Nov 11 2026: the plain
report's quote is the gateway's image, its signing key the gateway's), which
passes requests on to the machine running the model; that machine is the
gateway's word in the receipt (`upstream.verified`). Its session record
(api.redpill.ai/v1/aci/sessions/{id}, named by its sha256 in the receipt)
says which provider that is. It is fetched only when Settings asks (`check`
with `name_upstream`, `served_by`: off by default, since it goes to
api.redpill.ai directly), once a session, and never for a model Chutes
serves: a Chutes instance has a session of its own (3.4 MB for
TEE/deepseek-v3.2) and replies are spread over the instances, so it would be
megabytes nearly every message (the author: not every message). The GPU
evidence nano-gpt's report carries is for our nonce but not in the quote
(`GPUS_LOOSE`).
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import secrets
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlparse

import httpx

from sealedlore.models.config import addresses_shown, split_model
from sealedlore.models.private import Attestation, TeeUpstream
from sealedlore.providers import dcap, nras, tee_price
from sealedlore.providers.base import ProviderError, StreamCancelled, checked_key, relay_said
from sealedlore.providers.ethsig import keccak256, recover_personal
from sealedlore.providers.http import make_client, reply_json, within
from sealedlore.storage.atomic import outside_json
from sealedlore.threads import Stopped, thread_pool

NRAS_URL = "https://nras.attestation.nvidia.com/v3/attest/gpu"
TIMEOUT_SECONDS = 30.0
# Chutes' evidence can take about a minute (nano-gpt, Nov 10 2026; live, 25 s
# for TEE/gemma4-31b:thinking's 40 instances).
ATTESTATION_TIMEOUT_SECONDS = 90.0
# One attestation, all of it, is given this long (DA Toolkit's, the DA apps'
# standard): each request of it waits only for what is left, and none is
# begun, nor Intel's or NVIDIA's check, once it has passed (`TeeClient._left`).
# The endpoints may live under three paths, each asked in turn, for the
# gateway's report and then the model's own: at 90 seconds each, an address
# that never answered kept a model "being attested" for nine minutes. Three
# minutes is the gateway's report, a model's own that timed out upstream (a
# 504, about a minute) asked once more, and Intel's and NVIDIA's checks.
ATTEMPT_SECONDS = 180.0
# A stream's receipt is complete just after the stream ends (nano-gpt's own
# example waits up to about 20 seconds).
RECEIPT_WAIT_SECONDS = 20.0
RECEIPT_RETRY_SECONDS = 2.0
# And one asked for once Stop is pressed: what is ready comes in a fraction of
# a second, and a Stop gives control back within a few.
STOPPED_RECORD_SECONDS = 3.0
# A receipt is this request's only if the gateway served it between the
# request being sent and now: the response hash alone ties a receipt to a
# stream, and a relay could hand back an earlier signed stream with its
# receipt. This much leeway either way, for this computer's clock and the
# gateway's not quite agreeing.
RECEIPT_CLOCK_SKEW_SECONDS = 5 * 60
# Models whose streams nano-gpt rebuilds from the upstream's, so their bytes
# never match the receipt's hash (nano-gpt, Nov 2026).
REBUILT_STREAMS = frozenset({"tee/gemma-4-31b-it"})
# A usage is read with the rest of its line, so a reply of long lines full of
# them costs the two multiplied. An honest one is a few megabytes of that, a
# usage a line; past this many bytes no price is looked for.
USAGES_MOST_BYTES = 16 * 1024 * 1024
# An honest usage ends its line, and a lone one the reply. With more than this
# after one no price is looked for either: what follows a lone one is hashed
# again for each price tried, and a long usage takes long, and much memory, to
# read, which nothing can stop partway.
AFTER_USAGE_MOST_BYTES = 64 * 1024
# Named on the model button (a shortfall): the quote binds the key that signs
# each reply's record, not the receipt keys around it.
RECEIPT_KEYS_LOOSE = "receipt keys not in the quote"
# Named on the model button too: NVIDIA vouched for GPU evidence made with our
# nonce, but the quote of the machine attested doesn't commit to it (nano-gpt's
# report: the signing address and our nonce only), so the GPUs may be another
# machine's, the model's upstream say, relayed. A Chutes instance's quote binds
# its GPU evidence's nonce, so its GPUs are its own.
GPUS_LOOSE = "GPUs not tied to the quote"
# Named on the model button too (DA Toolkit's words, the DA apps' standard):
# what was attested is RedPill's gateway, which passes each request on to the
# machine that runs the model; that machine's own enclave is the gateway's
# word in each receipt, not checked here. So such an attestation is partial,
# never full (it counted as full here until Nov 14 2026).
OWN_ENCLAVE_UNCHECKED = "the model's own enclave unchecked (RedPill's gateway)"
# And: a model Chutes answers first, which RedPill's gateway answers now and
# then, attested while nano-gpt gave no report of the gateway for a reason
# but that RedPill doesn't serve the model (its 400): a rate limit, an
# outage, an answer in no shape read. Whether the gateway may answer isn't
# known, so an outage never reads better than the report would.
GATEWAY_UNCHECKED = "RedPill's gateway unchecked"
# Chutes' own end-to-end encryption (providers/chutes_provider.py), always
# partial (the author's D6): the VM image is measured, but the workload in it
# that makes, binds and uses the encryption key (Chutes' aegis library, a
# closed binary) is admitted by Chutes' signature, not measured; and the
# measurements it is held to are Chutes' published list, not rebuilt here.
WORKLOAD_UNMEASURED = "the workload holding the key unmeasured (Chutes signs it)"
MEASUREMENTS_LISTED = "measurements from Chutes' own list"
# The GPUs NVIDIA didn't vouch for (`_check_gpus`): no evidence offered, its
# attestation service out of reach, or its signing keys. A TEE/ model's
# attestation is partial for them; a Chutes instance with any is left out
# (providers/chutes_provider.py): the model runs on those GPUs, and a request
# is sealed to that instance alone.
NO_GPU_EVIDENCE = "no GPU evidence"
GPUS_UNVERIFIED = "GPUs unverified"
NVIDIA_UNCHECKED = "NVIDIA signature unchecked"
GPU_SHORTFALLS = frozenset({NO_GPU_EVIDENCE, GPUS_UNVERIFIED, NVIDIA_UNCHECKED})
# RedPill's public records of its gateway's sessions with the machines that
# run the models (Settings → Private, "Name the provider behind each TEE
# reply"; `served_by`). Each receipt's `upstream.verified` names its session
# by the sha256 of the record's RFC 8785 JSON, so the attested gateway's
# signature pins it whoever serves it. No key goes with it.
SESSION_RECORDS = "https://api.redpill.ai/v1/aci/sessions/"
# A record past this is never read: a Chutes instance's is megabytes (3.4 MB
# for TEE/deepseek-v3.2, Nov 11 2026), and its replies spread over instances
# with a session each, so it would be megabytes nearly every message (the
# author: not that). Live, the others were 3 KB-0.3 MB, one an hour a model.
SESSION_RECORD_MAX_BYTES = 1_000_000
# Records already read, by session id (content-addressed, so the same for
# every client): a session serves every reply to its provider for an hour.
SESSION_RECORDS_KEPT = 64
_records: dict[str, _Record] = {}
_records_lock = threading.Lock()
# RedPill's names for its upstreams as the app shows them (`upstream_label`);
# any other is shown as RedPill writes it.
_UPSTREAM_LABELS = {
    "tinfoil": "Tinfoil",
    "phala": "Phala",
    "fortanix": "Fortanix",
    "armet": "Armet",
    "near-ai": "NEAR AI",
    "0g-private-computer": "0G",
    "chutes": "Chutes",
    "privatemode": "Privatemode",
}
# An attestation this old is made again before the next request to the model
# (engine/session_private.py `_tee_guard`), on dcap.since_boot, a clock that
# runs on while the machine sleeps. It matters most for a per-instance
# provider (Chutes), which signs no replies: an instance started after the
# attestation would otherwise never be checked, nor a revocation seen. As the
# author's other apps do (DA Assistant's TEE_MAX_AGE_SECONDS, DA Vibe
# Manager's TEE_REATTEST_SECONDS, Nov 2026).
REATTEST_SECONDS = 15 * 60


def _price_put_back(
    carried: tee_price.Carried | None, signed: str, stop: threading.Event | None = None
) -> str:
    """The price which, put back in the reply's bytes, makes their hash the one
    `signed`; or tee_price.MORE, when none does, or tee_price.UNTOLD, when that
    couldn't be told (`check`): in the time there is for it, or before `stop`."""
    data = carried.data if carried is not None else None
    if data is None:
        return tee_price.UNTOLD
    usage, usages, read = b'"usage":{', 0, 0
    at = first = data.find(usage)
    while at >= 0:
        end = data.find(b"\n", at)
        usages += 1
        rest = (len(data) if end < 0 else end) - at
        read += rest
        if rest > AFTER_USAGE_MOST_BYTES or read > USAGES_MOST_BYTES:
            return tee_price.UNTOLD
        at = data.find(usage, at + len(usage))
    if usages == 1 and len(data) - first > AFTER_USAGE_MOST_BYTES:
        return tee_price.UNTOLD
    began = False

    def clock() -> float:
        """The search's own, looked at once as it begins and then as it goes: once
        Stop is pressed, its time is up."""
        nonlocal began
        up = began and stop is not None and stop.is_set()
        began = True
        return time.monotonic() + (tee_price.SEARCH_SECONDS + 1 if up else 0)

    return tee_price.restored(carried, signed, clock=clock)


def _canonical(value: Any) -> bytes:
    """RFC 8785 JSON, which is this simple for documents of ASCII keys,
    strings and integers (RedPill's keysets and receipts)."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def _digest(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _day(seconds: float) -> str:
    """A time as the day it falls on (UTC), or "a day long past" for one no
    calendar holds."""
    try:
        return time.strftime("%Y-%m-%d", time.gmtime(seconds))
    except (OverflowError, OSError, ValueError):
        return "a day long past"


def _hex(value: Any) -> bytes:
    if not isinstance(value, str):
        raise ValueError("not hex")
    return bytes.fromhex(value.removeprefix("0x"))


def _keyset_of(body: dict[str, Any]) -> dict[str, Any] | None:
    """RedPill's aci/1 `workload_keyset`, as nano-gpt relays it."""
    report = body.get("attestation")
    keyset = report.get("workload_keyset") if isinstance(report, dict) else None
    return keyset if isinstance(keyset, dict) else None


def _statement(keyset: dict[str, Any], nonce: str) -> bytes:
    """The report data RedPill's quote holds for a keyset and a nonce: the
    SHA-256 of its attestation statement, zero padded (its verifier's
    `computeReportData`, read Nov 2026)."""
    statement = (
        f'{{"keyset_digest":"{_digest(_canonical(keyset))}","nonce":"{nonce}",'
        '"purpose":"aci.report_data.v1"}'
    ).encode()
    return hashlib.sha256(statement).digest() + bytes(32)


def _holds_key(keyset: dict[str, Any], address: str) -> bool:
    """The keyset lists the secp256k1 key whose address is `address`: the
    gateway's e2ee key is the one it signs reply records with (live, Nov 2026)."""
    return any(
        _address_of_public(entry.get("public_key")) == address.lower()
        for entry in keyset.get("e2ee_public_keys") or []
        if isinstance(entry, dict)
    )


def _address_of_public(value: Any) -> str | None:
    """The address of an uncompressed secp256k1 public key (04…), lowercase."""
    try:
        key = _hex(value)
    except ValueError:
        return None
    if len(key) != 65 or key[0] != 4:
        return None
    return "0x" + keccak256(key[1:])[-20:].hex()


def _json(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return outside_json(value)
        except ValueError:
            return None
    return value


def _kind_of(model: str) -> str:
    """The bare id as a model's kind is read from it: the model may name its
    endpoint ("NanoGPT::TEE/glm-5.3", models/config.py), and a capital or a
    stray space ("Private/glm-5-3", " private/glm-5-3") never makes a model
    less private. When in doubt, sealed (as DA Vibe Manager and DA Private
    Coder read it, Nov 2026): it used to take the exact lowercase prefix, so
    such a model went to nano-gpt's plain endpoint."""
    return split_model(str(model or ""))[1].strip().lower()


def is_tee(model: str) -> bool:
    """NanoGPT's own test, by the id: a model that runs in a trusted execution
    environment, its `TEE/*` (attested and signed) or `private/*` (end-to-end
    encrypted). Whether a model is private is the endpoint's to say as well
    (providers/privacy.py `privacy_of`): decide by that, never by this."""
    return _kind_of(model).startswith(("tee/", "private/"))


def is_private_mode(model: str) -> bool:
    """NanoGPT's own test, by the id: its Private Mode, end-to-end encrypted
    to an attested enclave (providers/private_mode.py), never sent any other
    way. Decide by providers/privacy.py, never by this."""
    return _kind_of(model).startswith("private/")


def move_refusal(current: str, new: str) -> str | None:
    """Why a chat on `current` may not move to `new`, or None, both judged by
    their ids alone (providers/privacy.py `move_refusal`, which the app calls
    with each model's endpoint)."""
    from sealedlore.providers.privacy import move_refusal as refusal
    from sealedlore.providers.privacy import privacy_at

    return refusal(current, new, privacy=privacy_at)


def what_was_attested(attestation: Attestation) -> str:
    """What an attestation that held was of, and what it leaves to someone's
    word, plainly: on the model button and in Test attestation (the author,
    Nov 11 2026: "always make clear to the user what is actually happening
    and if it is properly attested or not"). Live, Nov 11 2026: every model
    RedPill serves is attested as its gateway, which passes requests to the
    model's own provider (Phala, Fortanix, NEAR AI, 0G, Tinfoil's router or
    Chutes, by RedPill's session records); a model Chutes serves itself, as
    its instances."""
    clear = (
        " Your text passes NanoGPT's servers in the clear on the way; a private/ "
        "model is end-to-end encrypted instead."
    )
    if attestation.attested == "gateway":
        return (
            "Attested: RedPill's TEE gateway, which NanoGPT sends this model's requests "
            "through and which passes them on to the machine that runs the model. That "
            "machine isn't attested by this app: that it is a verified TEE is the "
            "gateway's word, in each reply's signed receipt." + clear
        )
    if attestation.attested == "instances":
        count = attestation.instances
        listed = f"each of the {count} instances" if count > 1 else "the instance"
        said = (
            f"Attested: {listed} this model's provider listed. They sign no replies, so "
            "nothing shows which machine answered a request: NanoGPT routes each one, "
            "and a model may be served elsewhere when its provider is busy."
        )
        if OWN_ENCLAVE_UNCHECKED in attestation.shortfalls:
            # RedPill's gateway attested beside them (DA Toolkit's words).
            said += (
                " A reply RedPill's gateway answers in their place is checked against the "
                "gateway's attested keys, the machine behind it then the gateway's word."
            )
        return said + clear
    if attestation.attested == "enclave":
        return (
            "Attested: the enclave whose key signs this model's replies. Whether that "
            "machine runs the model itself or passes requests on isn't shown." + clear
        )
    if attestation.attested == "router" and attestation.service == "tinfoil":
        release = attestation.release_tag or f"release {attestation.release_digest[:12]}"
        measured = attestation.hardware or "its hardware"
        older = (
            f" (an older release than the latest, {attestation.latest_release})"
            if attestation.latest_release
            else ""
        )
        if attestation.sealing:
            # Tinfoil's V3 attestation (providers/tinfoil_direct.py).
            from sealedlore.providers.tinfoil_v3 import SUITE_WORDS

            sealed = SUITE_WORDS.get(attestation.sealing, attestation.sealing)
            when = attestation.checked_at.replace("T", " ")[:16]
            return (
                f"Attested: Tinfoil's router enclave at {attestation.enclave}, running "
                f"tinfoilsh/confidential-model-router {release}, built from its public "
                f"source by its release workflow (the build's Sigstore record), measured by "
                f"{measured}: Tinfoil's V3 attestation, checked on this computer ({when} "
                f"UTC). Your text is sealed on this computer to that enclave's key, "
                f"{sealed}, over a connection pinned to its attested TLS key. Tinfoil sees "
                "your account, the model, timing, sizes and cost, never the text. That the "
                "router hands your request only to attested model enclaves is the router's "
                "published code, not checked by this app."
            )
        return (
            f"Attested: Tinfoil's router enclave at {attestation.enclave}, running "
            f"tinfoilsh/confidential-model-router {release}{older}, a Sigstore-attested "
            f"build of its public source, measured by {measured}. Your text is sealed on "
            "this computer to that enclave's key, over a connection pinned to its "
            "attested TLS key. Tinfoil sees your account, the model, timing, sizes and "
            "cost, never the text. That the router hands your request only to attested "
            "model enclaves is the router's published code, not checked by this app."
        )
    if attestation.attested == "instance":
        # Chutes' own end-to-end encryption (providers/chutes_provider.py), in the
        # design's words (SealedLoreDocs design/e2ee-providers.md 2.5).
        count = attestation.instances
        among = f" (one of the {count} attested)" if count > 1 else ""
        return (
            "Sealed on this computer to the key of one Chutes instance" + among + ", a TDX "
            "machine run by a third-party miner, whose quote binds that key and whose VM "
            "image is one Chutes publishes (reproducible from chutesai/sek8s). Not attested: "
            "the workload that holds the key, which Chutes signs, and whose encryption is a "
            "closed binary. Chutes sees your account, the model, timing, sizes and cost; the "
            "miner, ciphertext. The instance's prompt cache is shared by everyone it serves, "
            "so how soon a reply begins could hint at what another user sent."
        )
    return ""


@dataclass(frozen=True)
class ReplyCheck:
    """What `TeeClient.check` found of a reply: its mark ("verified",
    "signed", "failed"), and who ran its model, when asked to look."""

    mark: str
    upstream: TeeUpstream | None = None


@dataclass(frozen=True)
class _Record:
    """What a session record says, read once (`_session_record`)."""

    name: str
    verifier: str
    scope: str
    gpus: str
    established: int
    expires: int


def upstream_label(upstream: TeeUpstream) -> str:
    """The provider as the transcript names it: "Tinfoil" for "tinfoil",
    "Phala" for "phala-244", else as RedPill writes it."""
    name = upstream.name
    return _UPSTREAM_LABELS.get(re.sub(r"-\d+$", "", name), name)


def upstream_words(upstream: TeeUpstream) -> str:
    """A reply's provider, said plainly, for its tooltip: whose word it is,
    and what it doesn't prove."""
    if not upstream.name:
        return f"The provider that ran it wasn't named: {upstream.note}."
    scope = upstream.scope
    what = (
        "the machine that ran the model"
        if scope == "model_instance"
        else "its router, which passes requests on to the model"
        if scope == "router"
        else "its gateway, which passes requests on to the model"
        if "gateway" in scope
        else "it"
    )
    gpus = {
        "asserted": "RedPill's verifier found no GPU or NVSwitch on it outside its attestation",
        "refuted": "RedPill's record says a GPU or NVSwitch on it isn't attested",
        "unknown": "RedPill's record doesn't say whether every GPU on it is attested",
    }.get(upstream.gpus, "")
    model = f" (as {upstream.model})" if upstream.model else ""
    return (
        f"Run by {upstream_label(upstream)}{model}: RedPill's record of its gateway's "
        f"session says its verifier ({upstream.verifier or 'unnamed'}) checked {what}"
        + (f"; {gpus}" if gpus else "")
        + ". That is RedPill's word, fetched from api.redpill.ai and matched to the receipt "
        "the attested gateway signed; this app doesn't check that machine."
    )


def _session_record(
    client: httpx.Client, session_id: str, stopped: Callable[[], bool] | None = None
) -> _Record:
    """RedPill's record of one session, read once a process: from
    api.redpill.ai, no key, at most SESSION_RECORD_MAX_BYTES within
    TIMEOUT_SECONDS, and only if its sha256 is the id the receipt named.
    Raises ProviderError, in words a tooltip can carry, for what kept it from
    being read, a Stop (`stopped`) included."""
    with _records_lock:
        if session_id in _records:
            return _records[session_id]
    body = bytearray()
    try:
        with (
            within(TIMEOUT_SECONDS, stopped) as extensions,
            client.stream(
                "GET",
                SESSION_RECORDS + session_id,
                timeout=TIMEOUT_SECONDS,
                extensions=extensions,
            ) as response,
        ):
            if response.status_code != 200:
                raise ProviderError(f"api.redpill.ai answered HTTP {response.status_code}")
            length = response.headers.get("content-length", "")
            if length.isdigit() and int(length) > SESSION_RECORD_MAX_BYTES:
                raise ProviderError(
                    f"its record is {int(length) // 1000:,} KB, more than is read for one reply"
                )
            for chunk in response.iter_bytes():
                body += chunk
                if len(body) > SESSION_RECORD_MAX_BYTES:
                    raise ProviderError("its record is more than is read for one reply")
    except StreamCancelled as exc:
        raise ProviderError("stopped before RedPill's record was read") from exc
    except httpx.HTTPError as exc:
        raise ProviderError(f"api.redpill.ai couldn't be reached ({type(exc).__name__})") from exc
    try:
        record = outside_json(bytes(body))
    except ValueError as exc:
        raise ProviderError("RedPill's record couldn't be read") from exc
    if not isinstance(record, dict) or hashlib.sha256(_canonical(record)).hexdigest() != (
        session_id
    ):
        raise ProviderError("the record api.redpill.ai sent isn't the one the receipt names")
    claims = record.get("claims") if isinstance(record.get("claims"), dict) else {}
    extra = claims.get("extra") if isinstance(claims.get("extra"), dict) else {}
    # That no GPU or NVSwitch on it is outside its attestation; gateways before
    # RedPill renamed it call it gpu_attested.
    gpus = claims.get("no_unattested_accelerators", claims.get("gpu_attested"))
    gpus = gpus if isinstance(gpus, dict) else {}
    established, expires = record.get("established_at"), record.get("expires_at")
    found = _Record(
        name=relay_said(str(record.get("upstream_name") or ""), 60),
        verifier=relay_said(str(record.get("verifier_id") or ""), 80),
        scope=relay_said(str(extra.get("evidence_scope") or extra.get("trust_boundary") or ""), 40),
        gpus=relay_said(str(gpus.get("status") or ""), 20),
        established=established if isinstance(established, int) else 0,
        expires=expires if isinstance(expires, int) else 0,
    )
    with _records_lock:
        while len(_records) >= SESSION_RECORDS_KEPT:
            _records.pop(next(iter(_records)))
        _records[session_id] = found
    return found


def _bases(base_url: str) -> list[str]:
    """Where the TEE endpoints may live: the docs give the path three ways."""
    base = base_url.rstrip("/")
    parsed = urlparse(base)
    root = f"{parsed.scheme}://{parsed.netloc}"
    found = [base, f"{root}/api/v1", f"{root}/v1"]
    return list(dict.fromkeys(found))


# A 404 that says only that it is one.
_BARE_404 = re.compile(r"(\W|404|http|page|route|path|the|requested|url|error)*not found\W*", re.I)


def _is_json(response: httpx.Response) -> bool:
    return "json" in response.headers.get("content-type", "").lower()


def _error_text(response: httpx.Response) -> str:
    """The provider's message from an error response, or "": nano-gpt's
    gateway's words, never the enclave's, so said on one line and without
    what a reader can't see (`relay_said`), as everything of the gateway's
    quoted here is."""
    try:
        body = reply_json(response)
    except ValueError:
        return relay_said(response.text or "")
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):
            error = error.get("message")
        return relay_said(str(error or body.get("message") or ""))
    return ""


def _instance_key(certificate: bytes, body: bytes, signature: bytes) -> bytes | None:
    """sha256 of the certificate's public key (DER SubjectPublicKeyInfo) when its
    signature over `body` holds, else None (a Chutes instance's evidence)."""
    from cryptography import x509
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    try:
        key = x509.load_der_x509_certificate(certificate).public_key()
        if isinstance(key, rsa.RSAPublicKey):
            key.verify(signature, body, padding.PKCS1v15(), hashes.SHA256())
        elif isinstance(key, ec.EllipticCurvePublicKey):
            key.verify(signature, body, ec.ECDSA(hashes.SHA256()))
        else:
            return None
    except (InvalidSignature, ValueError):
        return None
    return hashlib.sha256(
        key.public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    ).digest()


@dataclass(frozen=True)
class QuoteFacts:
    """What an instance's quote holds that its checks here don't judge: its
    report data (all 64 bytes, from the quote's own bytes) and its MRTD and
    RTMR0-3, for a provider that checks them too (providers/chutes_provider.py:
    the first half binds its encryption key; the registers are held to the
    sets Chutes publishes)."""

    report_data: bytes
    mrtd: bytes
    rtmrs: tuple[bytes, bytes, bytes, bytes]

    @classmethod
    def of(cls, quote: dcap.Quote) -> QuoteFacts:
        # The TD report body's fields (Intel TDX, a version 4 quote): MRTD at
        # 136, RTMR0-3 at 328, 376, 424 and 472, 48 bytes each.
        body = quote.body
        return cls(
            report_data=quote.report_data,
            mrtd=body[136:184],
            rtmrs=(body[328:376], body[376:424], body[424:472], body[472:520]),
        )


class _Checks:
    """What one attestation's checks found, gathered across quotes and instances."""

    def __init__(self, *notes: str) -> None:
        self.notes = list(notes)
        self.shortfalls: list[str] = []
        self.status = ""
        self.gpus = 0
        # One instance's quote, as `_check_instance` read it (not merged).
        self.quote: QuoteFacts | None = None

    def note(self, *notes: str) -> None:
        for note in notes:
            if note not in self.notes:
                self.notes.append(note)

    def fall_short(self, what: str) -> None:
        if what not in self.shortfalls:
            self.shortfalls.append(what)

    def tcb(self, status: str) -> None:
        """Keep the worst Intel TCB status seen."""

        def rank(value: str) -> int:
            return dcap.STATUSES.index(value) if value in dcap.STATUSES else len(dcap.STATUSES)

        if status and (not self.status or rank(status) > rank(self.status)):
            self.status = status

    def merge(self, other: _Checks) -> None:
        self.note(*other.notes)
        for what in other.shortfalls:
            self.fall_short(what)
        self.tcb(other.status)
        self.gpus += other.gpus

    def attestation(
        self, attested: str, *, signing_address: str | None = None, instances: int = 0
    ) -> Attestation:
        return Attestation(
            verified=True,
            level="partial" if self.shortfalls else "full",
            shortfalls=list(self.shortfalls),
            signing_address=signing_address,
            gpu_ok=True if self.gpus else None,
            gpus=self.gpus,
            tcb_status=self.status,
            instances=instances,
            attested=attested,
            detail="; ".join(self.notes),
        )


class TeeRefused(ProviderError):
    """The enclave's attestation doesn't hold: nothing may be sent to it."""


# What `unreached` says of an attestation that wasn't refused but couldn't be
# had: it ran out of time, or what it needed couldn't be reached.
TIMED_OUT = "timed out"
OUT_OF_REACH = "out of reach"


def unreached(exc: BaseException) -> str | None:
    """TIMED_OUT or OUT_OF_REACH when `exc`, an attestation's failure, is no
    refusal of the enclave's (the evidence never came, in time or at all);
    None when the evidence was had and didn't hold. A timeout used to read as
    "refused", the enclave's fault, where it was the network's."""
    seen: set[int] = set()
    found: str | None = None
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        marked = getattr(exc, "unreached", None)
        if marked:
            return marked
        if (
            isinstance(exc, (httpx.TimeoutException, TimeoutError))
            or "Timeout" in type(exc).__name__
        ):
            return TIMED_OUT
        if found is None and (
            isinstance(exc, (httpx.TransportError, ConnectionError))
            or "ConnectionError" in type(exc).__name__
        ):
            found = OUT_OF_REACH
        exc = exc.__cause__ or exc.__context__
    return found


# As much of why an attestation failed as is said (DA Toolkit's engine, Nov 2026).
FAILURE_CHARS = 700


def failure_words(exc: BaseException) -> str:
    """Why attesting failed, as it may be shown, logged or held in tee_block:
    a refusal's own words, or a fetch's that failed, on one line, short, and
    without what a reader can't see (`relay_said`: they may quote the relay,
    a provider, a certificate's names). Anything else reading the evidence
    raised (an AttributeError, a KeyError) is named by its type alone: its
    text is the evidence's, and went into the refusal as it came ("'str'
    object has no attribute 'get'"). (DA Toolkit's, Nov 2026.)"""
    if isinstance(exc, (ProviderError, ImportError, httpx.HTTPError, OSError)):
        said = relay_said(addresses_shown(str(exc)), FAILURE_CHARS)
        if said:
            return said
    return f"what was sent to check couldn't be read ({type(exc).__name__})"


@dataclass(frozen=True)
class _Gateway:
    """RedPill's gateway, attested for our nonce (`TeeClient._attest_gateway`)."""

    keyset: dict[str, Any]
    # The addresses of the secp256k1 keys the keyset lists: those that sign
    # each reply's record (the gateway's e2ee keys, live Nov 2026).
    signers: frozenset[str]
    check: _Checks


class _HeldClient:
    """The client as Intel's and NVIDIA's own checks (dcap.py, nras.py) are
    handed it: each fetch of theirs is held whole to TIMEOUT_SECONDS or what is
    left of the attestation's time, and ended by its Stop. They limit each read
    of a reply, which one sent a little at a time never runs out of."""

    def __init__(self, tee: TeeClient) -> None:
        self._tee = tee

    def get(self, url: str, **kwargs: Any) -> httpx.Response:
        tee = self._tee
        with within(tee._left(), tee.stopped) as extensions:
            return tee._client.get(url, extensions=extensions, **kwargs)


class _Keys:
    """What an attestation found for replies to be held to: the attested
    signing key; who may sign a reply's record (that key, or every key of the
    keyset a quote binds, lowercase addresses); whether the model was attested
    by its instances (Chutes), whose replies carry no record; the receipt
    keys, when tied to the attested quote (`_take_keyset`), and their digest."""

    __slots__ = ("signing_address", "signers", "instances", "keyset", "keyset_digest")

    def __init__(self) -> None:
        self.signing_address: str | None = None
        self.signers: frozenset[str] = frozenset()
        self.instances = False
        self.keyset: dict[str, Any] | None = None
        self.keyset_digest: str | None = None


def _kept(name: str) -> property:
    """One of `_Keys`' own on the client, as the thread asking is to see it
    (`TeeClient._keys`)."""

    def get(client: TeeClient) -> Any:
        return getattr(client._keys(), name)

    def put(client: TeeClient, value: Any) -> None:
        setattr(client._keys(), name, value)

    return property(get, put)


class TeeClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        *,
        client: httpx.Client | None = None,
        intel: Callable[..., dcap.Result] | None = None,
        nvidia: Callable[..., int] | None = None,
        clock: Callable[[], float] = dcap.since_boot,
        wall: Callable[[], float] = time.time,
    ) -> None:
        self.base_url = base_url
        self.api_key = api_key
        self.model = model
        self._client = client or make_client(base_url, timeout=httpx.Timeout(TIMEOUT_SECONDS))
        self._owns = client is None
        # What the attestation in force found for replies to be held to
        # (`signing_address`, `signers`, `instances`, `keyset`,
        # `keyset_digest`), and each thread's own look at it (`_keys`).
        self._standing = _Keys()
        self._view = threading.local()
        self._base: str | None = None
        # The two verifiers, replaceable so tests can stand in for Intel and NVIDIA. Intel's
        # and NVIDIA's own fetches are given what is left of the attestation's time
        # (`_deadline`), so none outlasts its ATTEMPT_SECONDS.
        self._intel = intel or (
            lambda raw, session: dcap.verify(raw, session, deadline=self._deadline)
        )
        self._nvidia = nvidia or (
            lambda answer, nonce, session: nras.verify(
                answer, nonce, session, deadline=self._deadline
            )
        )
        # When the attestation in force began, on `clock`; None until one holds.
        self._clock = clock
        self.attested_at: float | None = None
        # The time of day, which receipts are dated in (`served_at`, Unix
        # seconds); replaceable for tests.
        self._wall = wall
        # When the attestation under way must be over (time.monotonic;
        # ATTEMPT_SECONDS), else None.
        self._deadline: float | None = None
        # Asked before each step of an attestation, and while each request
        # of one is out (its socket shut down at once): a Stop, which ends
        # it (StreamCancelled), and nothing it found is kept. None: no Stop
        # reaches it (the window's own attestation, which nothing waits on).
        self.stopped: Callable[[], bool] | None = None

    def _keys(self) -> _Keys:
        """What this thread holds replies to: what the attestation it is
        making has found so far, what stood when the check it is making began
        (`_as_it_stood`), else what stands."""
        return getattr(self._view, "keys", None) or self._standing

    signing_address = _kept("signing_address")
    signers = _kept("signers")
    instances = _kept("instances")
    keyset = _kept("keyset")
    keyset_digest = _kept("keyset_digest")

    @contextmanager
    def _as_it_stood(self) -> Iterator[None]:
        """A reply's check, held from beginning to end to what was attested
        when it began, and to its own time and Stop. One client is used by
        two threads: a background reply (a chapter of a TEE chat) is checked
        on its own while the next turn attests the model again, which empties
        the keys as it begins and gives every request its deadline and its
        Stop. The check then found its signer among no keys and said
        "failed", of an honest reply; begun a moment later, it was given up
        with the attestation's Stop.

        So a check begun before an attestation that is then refused still
        ends by what stood when it began ("verified", if the reply holds to
        it): the reply was sent while that attestation was in force, and is
        judged by it. Only checks that begin after a refusal find nothing to
        be held to."""
        view = self._view
        if getattr(view, "keys", None) is not None:
            yield  # inside one already
            return
        view.keys, view.checking = self._standing, True
        try:
            yield
        finally:
            view.keys, view.checking = None, False

    def _checking(self) -> bool:
        return getattr(self._view, "checking", False)

    def close(self) -> None:
        if self._owns:
            self._client.close()

    def due(self) -> bool:
        """Whether the enclave must be attested again before anything more is
        sent to it: no attestation has held, or the one in force is
        REATTEST_SECONDS old."""
        if self.attested_at is None:
            return True
        return not 0 <= self._clock() - self.attested_at < REATTEST_SECONDS

    def doubt(self) -> None:
        """A reply failed its check (`check_reply`): the enclave is attested
        again before anything more is sent to it (`due`)."""
        self.attested_at = None

    def _left(self, wanted: float = TIMEOUT_SECONDS) -> float:
        """How long a request of the attestation under way may wait: `wanted`,
        or what is left of ATTEMPT_SECONDS when that is less. Refuses once it
        has passed: asked before each request, and before Intel's and NVIDIA's
        checks. Outside an attestation (a reply's check), `wanted`."""
        if self._checking():
            return wanted  # a reply's check beside another thread's attestation
        if self.stopped is not None and self.stopped():
            raise StreamCancelled()
        if self._deadline is None:
            return wanted
        left = self._deadline - time.monotonic()
        if left <= 0:
            refusal = TeeRefused(
                f"{self.model}'s attestation wasn't done within {ATTEMPT_SECONDS / 60:g} "
                "minutes, and was given up; this may pass if tried again"
            )
            refusal.unreached = TIMED_OUT
            raise refusal
        return min(wanted, left)

    def _get(
        self,
        path: str,
        params: dict[str, str],
        *,
        route: str | None = None,
        timeout: float | None = None,
        stopped: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """`path`'s JSON from the first address that has it, its whole answer
        within `timeout` (TIMEOUT_SECONDS, and in an attestation what is left
        of its time). `stopped` (or, in an attestation, `self.stopped`) shuts
        the request's socket down the moment it says so: StreamCancelled.
        (Said before the request, a reply's record is asked for all the same,
        for a moment (STOPPED_RECORD_SECONDS): one that is ready is still
        read.)"""
        attesting = not self._checking()
        stopped = stopped or (self.stopped if attesting else None)
        headers = (
            {"Authorization": f"Bearer {checked_key(self.api_key, 'nano-gpt')}"}
            if self.api_key
            else {}
        )
        if route:
            # nano-gpt names a route on a reply now and then: its checks name it too.
            headers["X-TEE-Verification-Route"] = route
        last: str = ""
        last_status: int | None = None
        said = ""  # nano-gpt's own words beside a 404, which its API answers with too
        timed_out = False
        wanted = TIMEOUT_SECONDS if timeout is None else timeout
        for base in [self._base] if self._base else _bases(self.base_url):
            limit = wanted
            if self._deadline is not None and attesting:
                # Of an attestation: each address waits only for what is left.
                limit = self._left(wanted)
            elif stopped is not None and stopped():
                stopped, limit = None, min(wanted, STOPPED_RECORD_SECONDS)
            try:
                with within(limit, stopped) as extensions:
                    response = self._client.get(
                        f"{base}{path}",
                        params=params,
                        headers=headers,
                        extensions=extensions,
                        timeout=limit,
                    )
            except httpx.HTTPError as exc:
                last, last_status = str(exc), None
                timed_out = timed_out or isinstance(exc, httpx.TimeoutException)
                continue
            if response.status_code == 404:
                last, last_status = f"{base}{path}: 404", 404
                words = _error_text(response) if _is_json(response) else ""
                if words and (not said or _BARE_404.fullmatch(said)):
                    said = words  # the first that says more than that
                continue
            if response.status_code >= 400:
                # nano-gpt's own words, when it gives any: "Unable to reach RedPill
                # attestation service" says far more than a status code.
                reason = _error_text(response)
                raise ProviderError(
                    f"nano-gpt answered HTTP {response.status_code}"
                    + (f": {reason}" if reason else ""),
                    status_code=response.status_code,
                    body=reason,
                )
            try:
                body = reply_json(response)
            except ValueError as exc:
                raise ProviderError(f"{base}{path} returned a non-JSON body") from exc
            if not isinstance(body, dict):
                raise ProviderError(f"{base}{path} returned {type(body).__name__}")
            self._base = base
            return body
        if last_status == 404 and said:
            raise ProviderError(f"nano-gpt answered HTTP 404: {said}", status_code=404, body=said)
        failure = ProviderError(f"no TEE endpoint answered ({last})", status_code=last_status)
        if last_status is None:
            failure.unreached = TIMED_OUT if timed_out else OUT_OF_REACH
        raise failure

    def attest(self) -> Attestation:
        """Check the enclave now, with a fresh nonce (network; a worker thread).

        nano-gpt's TEE/ models come from more than one provider, attesting in two
        shapes (both measured live, Sept 2026; ported from the author's
        AI-Assistant app):

        - aci/1: one enclave, whose TDX quote binds its reply-signing key and our
          nonce, with GPU evidence made with our nonce (`_attest_signing_key`);
        - per instance (Chutes: TEE/kimi-k3 and others): a list of instances, each
          quote binding that instance's own key, which signs a body carrying our
          nonce, the quote and the GPU evidence (`_attest_instances`).

        Refuses (`TeeRefused`, and nothing may be sent) when an enclave can't be
        trusted: no attestation, a quote that doesn't bind our nonce (directly, or
        by a key the quote binds), a quote Intel's chain doesn't vouch for (forged,
        revoked, a debug TD, a TCB Intel revoked or never listed), GPU evidence
        whose NVIDIA verdict is unsigned, stale, for another nonce or negative
        (providers/dcap.py, providers/nras.py), any instance that failed to attest
        (a request could be routed to it), evidence relayed for a nonce the relay
        chose (RedPill: replayable), or a gateway's keys past the time its keyset
        holds them until.

        What merely couldn't be checked (Intel's collateral, NVIDIA's service or
        NVIDIA's signing keys out of reach, no GPU evidence offered) or isn't
        current (any Intel TCB status but UpToDate) makes the attestation
        "partial", each reason in `shortfalls`. Without NVIDIA's keys only its
        signature goes unchecked: its verdict is still held to our nonce, its
        time and every GPU's results.

        Until Sept 2026 a nonce that merely came back in nano-gpt's JSON counted,
        the report data was read from nano-gpt's copy, and neither Intel's nor
        NVIDIA's signatures were checked. Anything can echo a string.

        One that holds is in force from when it began (`attested_at`) until
        REATTEST_SECONDS later (`due`).

        The whole of it is given ATTEMPT_SECONDS (`_left`). Evidence that
        isn't in the shape it should be (a list where an object belongs, a key
        that isn't hex) refuses like any other that doesn't hold, named by
        what it raised, never in its own words (DA Toolkit's, the DA apps'
        standard): until Nov 14 2026 that error itself (an AttributeError, a
        TypeError) came out as the attestation's failure.
        """
        started = self._clock()
        self._deadline = time.monotonic() + ATTEMPT_SECONDS
        # What it finds is this thread's alone until it holds, then put in
        # place in one step: a reply being checked meanwhile on another
        # thread is held to what stood (`_as_it_stood`).
        self._view.keys = found = _Keys()
        try:
            attestation = self._attest()
        except Exception as exc:  # noqa: BLE001 - whatever reading the evidence raised
            if self.stopped is not None and self.stopped():
                # A Stop ends it by shutting its request down, and whatever
                # came of that says nothing of the enclave: no refusal. (One
                # refused in the same moment is still `due`: checked again.)
                # What stood before it stands: it is what the replies sent
                # before it were sent under.
                raise StreamCancelled() from exc
            # Refused, or unread: nothing is left for a reply to be held to.
            self._standing = _Keys()
            if isinstance(exc, (ProviderError, ImportError)):
                raise  # a refusal already; or no cryptography
            raise TeeRefused(
                f"{self.model}'s attestation couldn't be read: what its provider sent isn't "
                f"in the shape it should be ({type(exc).__name__})"
            ) from exc
        finally:
            self._deadline = None
            self._view.keys = None
        if self.stopped is not None and self.stopped():
            # Stopped as it ended: let go of, so nothing it found is kept.
            raise StreamCancelled()
        self._standing = found
        self.attested_at = started
        return attestation

    def _attest(self) -> Attestation:
        self.signing_address = None
        self.signers = frozenset()
        self.keyset = self.keyset_digest = None
        self.instances = False
        gateway, unheard = self._attest_gateway()
        try:
            body, nonce = self._fetch_attestation()
        except StreamCancelled:  # a Stop: no word on the enclave, so no refusal
            raise
        except ProviderError as exc:
            if gateway is not None and exc.status_code == 504:
                # nano-gpt's `tee_attestation_upstream_timeout`, asked twice (live, Nov 10
                # 2026: TEE/qwen3.6-27b). Only that: on a rate limit (429, seen live in the
                # author's other apps) or an outage, the gateway standing in would send a
                # model Chutes answers first (TEE/glm-5.1) to instances not attested this time.
                return self._attest_gateway_alone(gateway, "its own attestation timed out")
            if isinstance(exc, TeeRefused):  # out of time (`_left`): said as it is
                raise
            raise self._refused(exc) from exc
        if isinstance(body.get("evidence"), list):
            return self._attest_instances(body, nonce, gateway, unheard)
        if isinstance(body.get("all_attestations"), list) and "signing_address" not in body:
            # RedPill relaying Chutes (live, Sept 2026: TEE/glm-5.1, TEE/qwen3.5-27b,
            # TEE/qwen3.5-397b-a17b; Nov 10 2026: TEE/deepseek-v3.2). The quotes are
            # made for a nonce the relay chose, not ours nor derived from it, and
            # nothing signed ties them to ours: they would read the same replayed
            # from any earlier day. The gateway that answers, attested for our
            # nonce, can stand in (`_attest_gateway_alone`).
            if gateway is not None:
                return self._attest_gateway_alone(
                    gateway, "its upstream's evidence was relayed for a nonce not ours"
                )
            why = (
                "made for a nonce the relay chose, not ours"
                if body.get("nonce") != nonce
                else "carries no binding of our nonce this app can check"
            )
            raise TeeRefused(
                f"{self.model}'s attestation, relayed by its provider "
                f"({relay_said(str(body.get('attestation_type') or ''), 60) or 'unnamed'}), "
                f"was {why}, so it can't show the enclave is live for this request"
            )
        if body.get("signing_address") or body.get("intel_quote"):
            return self._attest_signing_key(body, nonce, gateway)
        # An answer holding nothing to check is refused, the gateway's report or none: the
        # gateway stands in only for a report relayed for a nonce not ours, or a timeout.
        if body.get("error"):
            said = relay_said(str(body["error"]))
            raise TeeRefused(f"nano-gpt couldn't attest {self.model}: {said}")
        raise TeeRefused(
            f"{self.model}'s attestation is in a shape this app doesn't recognise "
            f"(it holds {relay_said(', '.join(sorted(body))) or 'nothing'})"
        )

    def _fetch_attestation(self, *, aci: bool = False) -> tuple[dict[str, Any], str]:
        """nano-gpt's attestation for a fresh nonce, and the nonce. A 504 (the
        provider's evidence took too long: `tee_attestation_upstream_timeout`)
        is asked once more with a new nonce, as nano-gpt says to."""
        for attempt in range(2):
            nonce = secrets.token_hex(32)
            params = {"model": self.model, "nonce": nonce}
            if aci:
                params["report"] = "aci"
            try:
                body = self._get("/tee/attestation", params, timeout=ATTESTATION_TIMEOUT_SECONDS)
            except ProviderError as exc:
                if exc.status_code == 504 and not attempt:
                    continue
                raise
            return body, nonce
        raise AssertionError("unreachable")  # pragma: no cover

    def _refused(self, exc: ProviderError) -> TeeRefused:
        """Why the attestation couldn't be had, as a refusal."""
        reason = exc.body or ""
        if exc.status_code == 400:
            # Live (Sept 2026): the Tinfoil-hosted TEE/ models offer no
            # attestation here; nano-gpt says fresh attestation for them only
            # comes through Tinfoil's own flow, the one their private/ twins use.
            hint = (
                "; its end-to-end encrypted private/ version, where nano-gpt offers "
                "one, is attested that way"
                if "tinfoil" in reason.lower()
                else ""
            )
            return TeeRefused(
                f"{self.model} offers no attestation"
                + (f" (nano-gpt: {reason})" if reason else "")
                + hint
            )
        # Live (Dec 29 2026): "RedPill attestation is currently unavailable for
        # model …" came as a 404.
        unavailable = exc.status_code == 404 and "unavailable" in reason.lower()
        if unavailable or (exc.status_code is not None and exc.status_code >= 500):
            refusal = TeeRefused(
                f"nano-gpt couldn't fetch {self.model}'s attestation just now ({exc}); "
                "this is on the provider's side, and may pass if tried again"
            )
            refusal.unreached = TIMED_OUT if exc.status_code == 504 else OUT_OF_REACH
            return refusal
        refusal = TeeRefused(f"{self.model}'s attestation couldn't be fetched: {exc}")
        refusal.unreached = unreached(exc)
        return refusal

    def _attest_gateway(self) -> tuple[_Gateway | None, str]:
        """RedPill's gateway, attested for our nonce (`report=aci`, nano-gpt,
        Nov 10 2026), or None where nano-gpt has no such report: a model only
        Chutes or Tinfoil serves (HTTP 400), an outage, or another shape.
        With it, why there was none where that wasn't RedPill not serving the
        model (its 400): a rate limit, an outage, an answer in no shape read
        (`unheard`, for `_attest_instances`); else "".

        The quote's report data is the SHA-256 of RedPill's attestation
        statement, the gateway's whole keyset and our nonce, zero padded
        (`_statement`): the hardware binds the receipt key and the keys that
        sign each reply's record, which nano-gpt's other report doesn't (it
        binds one signing key, the keyset published beside it). Every model
        RedPill serves is answered by the same gateway image (live, 14 of 14
        quotes alike, plain and aci). Refuses a report in RedPill's shape that
        doesn't bind our nonce, Intel doesn't vouch for, or whose keys are past
        their time."""
        try:
            body, nonce = self._fetch_attestation(aci=True)
        except StreamCancelled:
            raise
        except ProviderError as exc:
            # "report=aci is only available for models served through RedPill"
            return None, "" if exc.status_code == 400 else failure_words(exc)[:200]
        report = body.get("attestation") if body.get("api_version") == "aci/1" else None
        evidence = report.get("evidence") if isinstance(report, dict) else None
        keyset = report.get("workload_keyset") if isinstance(report, dict) else None
        if not (isinstance(evidence, dict) and isinstance(keyset, dict) and evidence.get("quote")):
            # Answered, but not as RedPill's report (DA Assistant's reading):
            # no more known of the gateway than if it hadn't been.
            return None, "its report was in no shape this app reads"
        try:
            raw = bytes.fromhex(str(evidence["quote"]))
            quote = dcap.parse_quote(raw)
        except (ValueError, dcap.DcapError) as exc:
            raise TeeRefused(
                f"{self.model}'s gateway's Intel TDX quote couldn't be read ({exc})"
            ) from exc
        # From the quote's own bytes, never nano-gpt's copy (`report_data`,
        # `quote_report_data`).
        if quote.report_data != _statement(keyset, nonce):
            raise TeeRefused(f"{self.model}'s gateway didn't bind its keys to our nonce")
        self._refuse_expired(keyset)
        check = _Checks("the gateway's Intel TDX quote binds its keys to our nonce")
        self._check_quote(raw, check)
        signers = frozenset(
            address
            for entry in keyset.get("e2ee_public_keys") or []
            if isinstance(entry, dict)
            and (address := _address_of_public(entry.get("public_key"))) is not None
        )
        return _Gateway(keyset=keyset, signers=signers, check=check), ""

    def _refuse_expired(self, keyset: dict[str, Any] | None) -> None:
        """Keys the gateway's keyset holds only until a time now past are
        refused, as the author's other apps refuse them (DA Assistant's, Nov
        2026): what was attested is keys no longer in force. Only a whole number
        of seconds is a time (never a bool, which Python counts as an integer,
        nor a fraction: the DA apps' rule); a keyset that names no such time
        isn't used for the receipts, and falls short (`_take_keyset`)."""
        expires = keyset.get("not_after") if keyset is not None else None
        if isinstance(expires, int) and not isinstance(expires, bool) and expires < time.time():
            raise TeeRefused(f"{self.model}'s attested keys expired on {_day(expires)}")

    def _attest_gateway_alone(self, gateway: _Gateway, why: str) -> Attestation:
        """The gateway, attested for our nonce, stands for a model whose own
        attestation can't be had or checked (live, Nov 10 2026: TEE/deepseek-v3.2,
        relayed for a nonce not ours; TEE/qwen3.6-27b, a 504). Its replies are
        signed by the gateway's bound keys and carry its receipts; the model's
        own enclave and GPUs are then the gateway's word in each receipt
        (`upstream.verified`), not checked here: so it falls short."""
        check = _Checks(f"{why}: the gateway that answers it is attested instead")
        check.merge(gateway.check)
        check.fall_short(NO_GPU_EVIDENCE)
        check.fall_short(OWN_ENCLAVE_UNCHECKED)
        check.note(
            "its own enclave isn't attested here: each reply's receipt carries the "
            "gateway's word that its upstream was verified"
        )
        self.signers = gateway.signers
        self._take_keyset(gateway.keyset, "the quote binds its receipt keys", check)
        return check.attestation("gateway")

    def _attest_signing_key(
        self, body: dict[str, Any], nonce: str, gateway: _Gateway | None = None
    ) -> Attestation:
        """aci/1: one enclave, its reply-signing key and our nonce in its quote."""
        address = body.get("signing_address")
        address = address if isinstance(address, str) and address.startswith("0x") else None
        if address is None:
            raise TeeRefused(f"{self.model}'s attestation named no signing key")
        try:
            raw = bytes.fromhex(str(body.get("intel_quote") or ""))
            quote = dcap.parse_quote(raw)
        except (ValueError, dcap.DcapError) as exc:
            raise TeeRefused(f"{self.model}'s Intel TDX quote couldn't be read ({exc})") from exc
        # From the quote's own bytes, the part Intel's chain signs, never from
        # nano-gpt's JSON copy. Either the signing address, zero padding and our
        # nonce (as nano-gpt serves it), or RedPill's own attestation statement:
        # the gateway's keyset and our nonce, the signing key in that keyset.
        report_data = quote.report_data
        keyset = _keyset_of(body)
        holds = keyset is not None and _holds_key(keyset, address)
        signers = frozenset({address.lower()})
        # The machine whose key signs the replies: RedPill's gateway when the
        # key is one of the gateway's own (its keyset), else not known to be.
        attested = "enclave"
        if (
            report_data[:20] == bytes.fromhex(address[2:])
            and not any(report_data[20:32])
            and report_data[32:] == bytes.fromhex(nonce)
        ):
            check = _Checks("the Intel TDX quote binds the signing key to our nonce")
            if gateway is not None and address.lower() in gateway.signers:
                # The gateway's report binds the keyset this key is in: the
                # receipt key is the hardware's too (nano-gpt's report=aci, Nov
                # 10 2026). Its keys sign records as this one does. The keyset
                # published beside the key is refused past its time too, as DA
                # Assistant refuses it: it is the relay's word of the keys.
                check.merge(gateway.check)
                self._refuse_expired(keyset)
                keyset, signers = gateway.keyset, gateway.signers
                tie = "the gateway's quote binds its receipt keys, the signing key among them"
                attested = "gateway"
            else:
                tie = (
                    "its receipt keys are published beside the attested signing key"
                    if holds
                    else ""
                )
                # The receipts' word that the model was verified then rests on
                # the relay's JSON, not the hardware, and the same with no
                # keyset at all: said either way, so leaving it out never reads
                # better than sending it.
                check.fall_short(RECEIPT_KEYS_LOOSE)
                if gateway is not None:
                    check.note("the gateway's attested keys don't include the signing key")
        elif keyset is not None and holds and report_data == _statement(keyset, nonce):
            check = _Checks(
                "the Intel TDX quote binds the gateway's keys, its signing key among them, "
                "to our nonce"
            )
            tie = "the quote binds its receipt keys"
            attested = "gateway"
        else:
            raise TeeRefused(f"{self.model}'s attestation didn't bind its signing key to our nonce")
        self._refuse_expired(keyset)
        caps = body.get("service_capabilities")
        if attested != "gateway" and (
            body.get("api_version") == "aci/1"
            or (isinstance(caps, dict) and caps.get("serving") == "aggregator")
        ):
            # The report says it is RedPill's (aci/1, an aggregator), though no
            # report of the gateway's own bound the key (DA Toolkit's reading).
            attested = "gateway"
        if attested == "gateway":
            # RedPill's gateway, which passes each request on to the machine
            # that runs the model: its quote and the GPUs' evidence are
            # checked, not that the model itself runs in an enclave (RedPill
            # says so in each reply's signed receipt). Partial, never full, as
            # every DA app reads it (it counted as full here until Nov 14 2026).
            check.fall_short(OWN_ENCLAVE_UNCHECKED)
            check.note(
                "this is RedPill's gateway, which passes each request on to the model's host: "
                "the gateway's quote and the GPUs' evidence are checked, not that the model "
                "itself runs in an enclave"
            )
        self._check_quote(raw, check)
        payload = _json(body.get("nvidia_payload"))
        payload = payload if isinstance(payload, dict) else None
        self._check_gpus(payload, nonce, check, "this request's nonce")
        if payload is not None and payload.get("evidence_list"):
            # The quote's report data is the signing key and our nonce (or the
            # keyset and our nonce): nothing in it commits to the GPU evidence.
            check.fall_short(GPUS_LOOSE)
            check.note(
                "the quote doesn't commit to the GPU evidence, so the GPUs may be another machine's"
            )
        self.signing_address = address
        self.signers = signers
        self._take_keyset(keyset if tie else None, tie, check)
        return check.attestation(attested, signing_address=address)

    def _take_keyset(self, keyset: dict[str, Any] | None, tie: str, check: _Checks) -> None:
        """The gateway's receipt-signing keys (RedPill's aci/1 `workload_keyset`),
        kept for the receipts (`check`) only when tied to the quote: it
        commits to them (RedPill's statement, or the gateway's report=aci), or
        they are published with the signing key it binds (nano-gpt's other
        report). The second is the weaker tie: the quote binds that key, not
        the keyset around it. A keyset tied neither way is not used, and
        receipts go unread (every reply is then unchecked); nor is one that
        names no whole second it holds until (one past it was refused
        already), which falls short."""
        self.keyset = self.keyset_digest = None
        if keyset is None:
            return
        not_after = keyset.get("not_after")
        if not isinstance(not_after, int) or not_after <= time.time():
            check.note(
                "its receipt keys name no time they hold until, so receipts aren't checked, and "
                "no reply reads as verified"
            )
            check.fall_short("receipt keys expired")
            return
        self.keyset, self.keyset_digest = keyset, _digest(_canonical(keyset))
        check.note(tie)

    def _attest_instances(
        self,
        body: dict[str, Any],
        nonce: str,
        gateway: _Gateway | None = None,
        unheard: str = "",
    ) -> Attestation:
        """Per instance: each quote binds an instance key, which signed our nonce.

        For each instance, all of these before it counts:
        - its certificate's public key hashes to the second half of its quote's
          report data, so the key belongs to that TD (the certificate's issuer, the
          provider's private CA, is not a trust anchor and isn't relied on);
        - that key's signature over `attested_body` verifies, and the body carries
          our nonce and exactly this quote: an instance whose key the hardware
          vouches for answered this request;
        - the quote passes Intel's checks, like any other;
        - the GPU evidence (the signed copy) passes NVIDIA's checks. It is made
          with the first half of the report data as its nonce (measured live:
          NVIDIA's verdict matches that and nothing else), so it is bound to the
          quote, and through the signature to this request.
        The instances are checked in parallel; the attestation takes the worst.

        A model Chutes answers first falls back to RedPill now and then (nano-gpt,
        Nov 10 2026): with the gateway attested too, such a reply's record and
        receipt are checked against its bound keys, and the gateway's checks
        count with the instances'. A request may then go through RedPill's
        gateway, whose host is its word, not attested here: so the model falls
        short as any the gateway answers does (`OWN_ENCLAVE_UNCHECKED`; DA
        Toolkit's, DA Assistant's and DA Vibe Manager's reading; counted whole
        here until Nov 14 2026). Where nano-gpt had no gateway report for a
        reason but that RedPill doesn't serve the model (`unheard`: a rate
        limit, an outage), whether the gateway may answer isn't known: that
        falls short too (`GATEWAY_UNCHECKED`), so an outage never reads better
        than the report would.
        """
        failed = [str(i) for i in body.get("failed_instance_ids") or []]
        instances = body["evidence"]
        if failed:
            raise TeeRefused(
                f"{len(failed)} of {len(failed) + len(instances)} of {self.model}'s "
                "instances couldn't be attested, and a request could be routed to one"
            )
        if not instances:
            raise TeeRefused(f"{self.model}'s attestation listed no instances")
        try:
            with thread_pool(min(8, len(instances))) as pool:
                results = list(
                    pool.map(
                        lambda item: self._check_instance(item, nonce),
                        instances,
                        stopped=self.stopped,
                    )
                )
        except Stopped as exc:
            raise StreamCancelled() from exc
        check = _Checks(
            f"each of {len(instances)} instances' keys, bound into its TDX quote, signed our nonce"
        )
        for result in results:
            check.merge(result)
        self.instances = True
        if gateway is None:
            if unheard:
                check.fall_short(GATEWAY_UNCHECKED)
                check.note(
                    f"nano-gpt gave no report of RedPill's gateway just now ({unheard}), and it "
                    "answers some models Chutes serves first now and then: such a reply can't "
                    "be checked"
                )
            attestation = check.attestation("instances", instances=len(instances))
            attestation.detail += "; this provider signs no replies, so answers show as unsigned"
            return attestation
        check.merge(gateway.check)
        check.fall_short(OWN_ENCLAVE_UNCHECKED)
        self.signers = gateway.signers
        self._take_keyset(
            gateway.keyset,
            "a reply RedPill's gateway answers instead is checked against its attested keys, "
            "the model's own enclave behind it then the gateway's word in its receipt",
            check,
        )
        attestation = check.attestation("instances", instances=len(instances))
        attestation.detail += "; the instances sign no replies, so their answers show as unsigned"
        return attestation

    def _check_instance(self, item: dict[str, Any], nonce: str) -> _Checks:
        name = relay_said(str(item.get("instance_id") or ""), 8) or "an instance"
        try:
            raw = base64.b64decode(item["quote"])
            quote = dcap.parse_quote(raw)
            signed = base64.b64decode(item["attested_body"])
            certificate = base64.b64decode(item["certificate"])
            signature = base64.b64decode(item["signature"])
        except (KeyError, TypeError, ValueError, binascii.Error, dcap.DcapError) as exc:
            raise TeeRefused(
                f"{self.model}'s instance {name} sent unreadable evidence ({exc})"
            ) from exc
        key_hash = _instance_key(certificate, signed, signature)
        if key_hash is None:
            raise TeeRefused(
                f"{self.model}'s instance {name} didn't sign its evidence with the key it presented"
            )
        if quote.report_data[32:] != key_hash:
            raise TeeRefused(
                f"{self.model}'s instance {name} signed with a key its TDX quote doesn't bind"
            )
        try:
            attested = outside_json(signed)
            evidence = attested["evidence"]
        except (ValueError, KeyError, TypeError) as exc:
            raise TeeRefused(f"{self.model}'s instance {name} signed unreadable evidence") from exc
        if attested.get("nonce") != nonce:
            raise TeeRefused(f"{self.model}'s instance {name} didn't sign our nonce")
        # Chutes names it "quote" now ("tdx_quote" until Nov 2026).
        if base64.b64decode(evidence.get("quote") or evidence.get("tdx_quote") or "") != raw:
            raise TeeRefused(f"{self.model}'s instance {name} signed a different quote")
        check = _Checks()
        self._check_quote(raw, check)
        gpu = _json(evidence.get("nvtrust_evidence"))
        payload = None
        gpu_nonce = quote.report_data[:32].hex()
        if isinstance(gpu, list) and gpu:
            payload = {
                "nonce": gpu_nonce,
                "arch": gpu[0].get("arch", "HOPPER"),
                "evidence_list": gpu,
            }
        self._check_gpus(payload, gpu_nonce, check, "the nonce its quote binds")
        check.quote = QuoteFacts.of(quote)
        return check

    def check_instance(self, item: dict[str, Any], nonce: str) -> _Checks:
        """One instance's evidence checked as `_attest_instances` checks each
        (certificate key bound into the quote and signing our nonce and this
        quote, Intel's checks, NVIDIA's for the nonce the quote binds), for a
        provider that chooses its instance and leaves out one that fails
        (providers/chutes_provider.py). Refuses (TeeRefused) as a failing
        instance refuses there; evidence in a shape that raises anything else
        is refused named by what it raised, as `attest` refuses it. What it
        found, with its quote's report data and registers in `quote`. Within
        an `attempt`, it is given what is left of that attempt's time."""
        try:
            return self._check_instance(item, nonce)
        except (ProviderError, ImportError):
            raise
        except Exception as exc:  # noqa: BLE001 - whatever reading the evidence raised
            raise TeeRefused(
                f"{self.model}'s instance evidence couldn't be read: it isn't in the shape it "
                f"should be ({type(exc).__name__})"
            ) from exc

    @contextmanager
    def attempt(self, deadline: float) -> Iterator[None]:
        """Checks made outside `attest` (`check_instance`) held to `deadline`
        (time.monotonic), as `attest` holds its own to ATTEMPT_SECONDS
        (`_left`)."""
        self._deadline = deadline
        try:
            yield
        finally:
            self._deadline = None

    def _check_quote(self, raw: bytes, check: _Checks) -> None:
        """Intel's verification of one quote, into `check`. Refuses a bad quote,
        and one whose verification raised anything else: it couldn't be read.
        Why is said short and on one line (`relay_said`): a refusal can name a
        certificate of the quote's own chain, which its sender wrote. Not begun
        once the attempt's time is up (`_left`). (DA Toolkit's.)"""
        self._left()
        try:
            intel = self._intel(raw, _HeldClient(self))
        except dcap.DcapError as exc:
            raise TeeRefused(
                f"{self.model}'s Intel TDX quote failed verification: {relay_said(str(exc), 300)}"
            ) from exc
        except (ProviderError, ImportError):
            raise
        except Exception as exc:  # noqa: BLE001 - not verified, whatever it raised
            raise TeeRefused(
                f"{self.model}'s Intel TDX quote couldn't be read ({type(exc).__name__})"
            ) from exc
        # Out of time meanwhile: a fetch it cut short reads as Intel's service
        # out of reach, which would only make the attestation partial.
        self._left()
        check.note(*intel.notes)
        check.tcb(intel.status)
        if not intel.collateral:
            check.fall_short("Intel TCB unchecked")
        elif intel.status != "UpToDate":
            check.fall_short(f"Intel TCB {intel.status}")

    def _check_gpus(
        self, payload: dict[str, Any] | None, nonce: str, check: _Checks, bound_to: str
    ) -> None:
        """NVIDIA's verdict on one set of GPU evidence, into `check`."""
        if not (isinstance(payload, dict) and payload.get("evidence_list")):
            # Live, several TEE/ models send an empty evidence list: not a
            # rejection, but nothing for NVIDIA to vouch for either.
            check.fall_short(NO_GPU_EVIDENCE)
            check.note("no GPU evidence was offered")
            return
        answer = self._nras_answer(payload)
        self._left()  # as after Intel's: out of time isn't out of reach
        if answer is None:
            check.fall_short(GPUS_UNVERIFIED)
            check.note("NVIDIA's attestation service couldn't be reached")
            return
        try:
            gpus = self._nvidia(answer, nonce, _HeldClient(self))
        except nras.KeysUnavailable as exc:
            self._left()
            # Only NVIDIA's signature is unchecked: nras held everything else
            # to our nonce, its issuer, its time and each GPU's results first,
            # and refused (NrasError) a verdict that says no or was made for
            # another request.
            check.fall_short(NVIDIA_UNCHECKED)
            check.note(f"{exc}, so NVIDIA's verdict is unchecked")
        except nras.NrasError as exc:
            raise TeeRefused(
                f"{self.model}'s GPU attestation failed: {relay_said(str(exc), 300)}"
            ) from exc
        except (ProviderError, ImportError):
            raise
        except Exception as exc:  # noqa: BLE001 - not verified, whatever it raised
            raise TeeRefused(
                f"{self.model}'s GPU attestation couldn't be read ({type(exc).__name__})"
            ) from exc
        else:
            check.gpus += gpus
            check.note(
                f"NVIDIA's signed verdict vouches for {gpus} GPU{'s' if gpus != 1 else ''}, "
                f"for {bound_to}"
            )

    def _nras_answer(self, payload: Any) -> Any:
        """NVIDIA's answer to the GPU evidence, or None if the service couldn't be
        reached. HTTP 4xx is NVIDIA refusing the evidence: that refuses. (It used
        to read "rejected" for an outage too.)"""
        try:
            left = self._left()
            with within(left, self.stopped) as extensions:
                response = self._client.post(
                    NRAS_URL, json=payload, timeout=left, extensions=extensions
                )
        except httpx.HTTPError:
            return None
        if response.status_code >= 500:
            return None
        if response.status_code >= 400:
            raise TeeRefused(
                f"NVIDIA rejected {self.model}'s GPU evidence (HTTP {response.status_code})"
            )
        try:
            return reply_json(response)
        except ValueError:
            return None

    def check_reply(
        self,
        response_id: str | None,
        *,
        receipt_id: str | None = None,
        body_hash: str | None = None,
        route: str | None = None,
        sent_at: float | None = None,
        altered: bool = False,
        carried: tee_price.Carried | None = None,
        stop: threading.Event | None = None,
    ) -> str:
        """`check`'s mark alone, nothing more looked up."""
        return self.check(
            response_id,
            receipt_id=receipt_id,
            body_hash=body_hash,
            route=route,
            sent_at=sent_at,
            altered=altered,
            carried=carried,
            stop=stop,
        ).mark

    def check(self, response_id: str | None, **how: Any) -> ReplyCheck:
        """`_check`, held from beginning to end to what was attested when it
        began (`_as_it_stood`)."""
        with self._as_it_stood():
            return self._check(response_id, **how)

    def _check(
        self,
        response_id: str | None,
        *,
        receipt_id: str | None = None,
        body_hash: str | None = None,
        route: str | None = None,
        sent_at: float | None = None,
        altered: bool = False,
        carried: tee_price.Carried | None = None,
        name_upstream: bool = False,
        stop: threading.Event | None = None,
    ) -> ReplyCheck:
        """Was this reply the attested enclave's, as received? "verified":
        signed by the attested key, for these exact bytes, its receipt
        holding; "signed": the same, the bytes not comparable (a model whose
        streams nano-gpt rebuilds, or a reply that wasn't streamed); "failed".
        Raises ProviderError when the check couldn't be made, any part of it
        (the reply is then "unchecked").

        nano-gpt's record for a reply (Nov 2026: RedPill's signed receipts,
        looked up by the receipt id its headers name, or the reply's id):

        - `text`, "sha256(request):sha256(response)" as the gateway hashed
          them, signed (EIP-191) by the signing key the quote bound;
        - the response's hash is the hash of the exact bytes a stream carried
          (`body_hash`), except where nano-gpt rebuilds a model's stream
          (`REBUILT_STREAMS`) or a reply wasn't streamed. Where they differ,
          the price nano-gpt has taken out of every reply since Dec 2026 is
          looked for and put back in the bytes themselves (`carried`,
          tee_price.py): one that makes them those signed proves that nothing
          else was changed, whatever nano-gpt says of it. Where none does, the
          reply is "failed". Only where not every price could be tried, and
          nano-gpt says it changed the reply (`altered`) or Stop ended the
          search, can neither be said: unchecked, and never "signed", or a
          gateway could have any change read so by saying it made one and
          making the prices take too long;
        - the receipt, signed (Ed25519) by a key of the attested keyset
          (`_take_keyset`), naming the same two hashes, and that its upstream
          was verified, as nano-gpt now requires;
        - served after `sent_at` (when the request went, time.time()), so it
          is this request's and not an earlier exchange's handed back: one
          served before is "failed", and with no `sent_at` a receipt can't be
          dated, so the reply is unchecked.

        A stream's receipt is complete just after it ends: a lookup that
        finds none yet is tried again for a while (RECEIPT_WAIT_SECONDS), on
        the reply's thread. `stop`, the Stop of the client the reply came
        through (`StreamCompleted.stop`), ends that wait at once, the reply
        then unchecked (StreamCancelled).

        `name_upstream`: for a reply that checks out, who ran its model too
        (`served_by`: a lookup on api.redpill.ai). It never changes the
        mark."""
        lookup = receipt_id or response_id
        if not lookup:
            raise ProviderError("the reply carried no id to check")
        if not self.signers or (self.instances and receipt_id is None):
            # Per-instance providers (Chutes) sign no replies: nano-gpt answers "TEE
            # signature is not available for this model". Every instance that
            # could answer was attested before sending instead. Only a reply
            # RedPill's gateway answered names a receipt (nano-gpt, Nov 10 2026).
            raise ProviderError("this model's provider signs no replies")
        body = self._signature(lookup, route, wait=receipt_id is not None, stop=stop)
        text, signature = body.get("text"), body.get("signature")
        if not isinstance(text, str) or not isinstance(signature, str):
            raise ProviderError("the signature reply held no text or signature")
        try:
            signer = recover_personal(text, signature)
        except ValueError:
            return ReplyCheck("failed")
        if signer.lower() not in self.signers:
            return ReplyCheck("failed")
        request_hash, _colon, response_hash = text.partition(":")
        compared = bool(body_hash) and self.model.strip().lower() not in REBUILT_STREAMS
        untold = False
        if compared and f"sha256:{response_hash.lower()}" != body_hash:
            price = _price_put_back(carried, response_hash, stop)
            untold = price == tee_price.UNTOLD
            stopped = stop is not None and stop.is_set()
            if price == tee_price.MORE or (untold and not altered and not stopped):
                return ReplyCheck("failed")
        receipt = body.get("receipt")
        # The signature alone says that the attested key signed this text: not
        # when (a relay can hand back an earlier reply, signed as this one is),
        # nor that the machine the gateway passed the request to was verified.
        # Only the receipt says those, so a record that comes without one, or
        # with one no attested key can be held to, is unchecked: it read
        # "verified", where the same record with its receipt could fail.
        if not isinstance(receipt, dict):
            raise ProviderError(
                "the reply's record came with no receipt to say when it was served, or that the "
                "model's enclave answered"
            )
        if self.keyset is None:
            raise ProviderError("the reply's receipt can't be read: no attested key signs receipts")
        if not self._receipt_holds(receipt, request_hash, response_hash, sent_at):
            return ReplyCheck("failed")
        if untold:
            raise ProviderError(
                "the reply isn't as it was signed, and whether more than the price at its end was "
                "changed couldn't be told"
            )
        mark = "verified" if compared else "signed"
        if not name_upstream:
            return ReplyCheck(mark)
        try:
            return ReplyCheck(mark, self.served_by(receipt, stop=stop))
        except Exception as exc:  # noqa: BLE001 - whatever kept it from being named, the mark stands
            return ReplyCheck(
                mark, TeeUpstream(note=f"RedPill's record couldn't be read ({type(exc).__name__})")
            )

    def served_by(
        self, receipt: dict[str, Any], *, stop: threading.Event | None = None
    ) -> TeeUpstream:
        """`_served_by`, by what was attested when it was asked (`_as_it_stood`)."""
        with self._as_it_stood():
            return self._served_by(receipt, stop=stop)

    def _served_by(
        self, receipt: dict[str, Any], *, stop: threading.Event | None = None
    ) -> TeeUpstream:
        """Who ran the model of a reply whose receipt held (`check`), by
        RedPill's public record of its gateway's session with that machine:
        named by the receipt, fetched once a session (`_session_record`).
        Not for a model Chutes serves: each of its instances has a session
        of its own, megabytes each. What the record says is RedPill's word;
        anything that kept it from being read is a note, never a failure."""
        event = next(
            (
                e
                for e in receipt.get("event_log") or []
                if isinstance(e, dict) and e.get("type") == "upstream.verified"
            ),
            {},
        )
        model = relay_said(str(event.get("model_id") or ""), 80)
        if self.instances:
            return TeeUpstream(
                model=model,
                note=(
                    "not looked up for a model Chutes serves: each of its instances has a "
                    "record of its own, megabytes each"
                ),
            )
        session = event.get("session_id")
        if not (isinstance(session, str) and re.fullmatch(r"[0-9a-f]{64}", session)):
            return TeeUpstream(model=model, note="its receipt names no session")
        try:
            record = _session_record(
                self._client, session, stop.is_set if stop is not None else None
            )
        except ProviderError as exc:
            return TeeUpstream(model=model, note=str(exc))
        served = receipt.get("served_at")
        if not (isinstance(served, int) and record.established <= served <= record.expires):
            return TeeUpstream(
                model=model, note="it was served outside the session its receipt names"
            )
        return TeeUpstream(
            name=record.name or "an unnamed provider",
            verifier=record.verifier,
            scope=record.scope,
            gpus=record.gpus,
            model=model,
        )

    def _signature(
        self, lookup: str, route: str | None, *, wait: bool, stop: threading.Event | None = None
    ) -> dict[str, Any]:
        """The reply's record; for a reply that named its receipt, tried again
        while it isn't ready (404, 502, 503). One that named none is looked up
        once: live, TEE/gemma-4-31b-it's replies have no receipt to wait for.
        A Stop (`stop` set) ends the wait between lookups at once, as it ends
        a chat client's wait before a retry: StreamCancelled."""
        params = {"model": self.model}
        path = f"/tee/signature/{quote(lookup, safe='')}"
        deadline = time.monotonic() + (RECEIPT_WAIT_SECONDS if wait else 0)
        while True:
            try:
                return self._get(
                    path, params, route=route, stopped=stop.is_set if stop is not None else None
                )
            except StreamCancelled:
                raise
            except ProviderError as exc:
                # By the status, never the words: an error that merely says
                # "404" (a receipt id, the gateway's own message) isn't one.
                ready_later = exc.status_code in (404, 502, 503)
                if not ready_later or time.monotonic() >= deadline:
                    # Live: some TEE/ models' providers keep no signature for a reply.
                    raise ProviderError("the provider has no signature for this reply") from exc
            if stop is None:
                time.sleep(RECEIPT_RETRY_SECONDS)
            elif stop.wait(RECEIPT_RETRY_SECONDS):
                raise StreamCancelled()

    def _receipt_holds(
        self,
        receipt: dict[str, Any],
        request_hash: str,
        response_hash: str,
        sent_at: float | None,
    ) -> bool:
        """The receipt was signed by a key of the attested keyset, under that
        keyset, for this exchange (the hashes the attested key signed), its
        upstream was verified, as nano-gpt requires, and it was served for
        this request, after it was sent (RECEIPT_CLOCK_SKEW_SECONDS either
        way). Raises ProviderError when that can't be told."""
        # Imported here, as the quote checks do: the window imports this module.
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        assert self.keyset is not None
        if receipt.get("workload_keyset_digest") != self.keyset_digest:
            # The gateway renews its keys now and then: not a failed reply.
            raise ProviderError("the gateway's keys changed since it was attested")
        served = receipt.get("served_at")
        if receipt.get("api_version") != "aci/1" or not isinstance(served, int):
            return False
        if served >= self.keyset.get("not_after", 0):
            return False
        entry = next(
            (
                key
                for key in self.keyset.get("receipt_signing_keys") or []
                if isinstance(key, dict) and key.get("key_id") == receipt.get("key_id")
            ),
            None,
        )
        if entry is None or entry.get("algo") != "ed25519":
            return False
        unsigned = {key: value for key, value in receipt.items() if key != "signature"}
        try:
            Ed25519PublicKey.from_public_bytes(_hex(entry.get("public_key"))).verify(
                _hex(receipt.get("signature")), _canonical(unsigned)
            )
        except (InvalidSignature, ValueError, TypeError):
            return False
        events: dict[str, dict[str, Any]] = {}
        for event in receipt.get("event_log") or []:
            if isinstance(event, dict):
                events.setdefault(str(event.get("type")), event)
        hashes = (
            events.get("request.received", {}).get("body_hash"),
            events.get("response.returned", {}).get("body_hash"),
        )
        if hashes != (f"sha256:{request_hash.lower()}", f"sha256:{response_hash.lower()}"):
            return False
        upstream = events.get("upstream.verified", {})
        if upstream.get("result") != "verified" or upstream.get("required") is not True:
            return False
        if sent_at is None:
            # Nothing dates the record's text, and the receipt can't be held to
            # a request whose time isn't known.
            raise ProviderError("when this reply's request was sent isn't known")
        # An exchange the attested gateway says it served before this request
        # went (or long after now) isn't this request's: a relay handing back
        # an earlier signed stream, its bytes and hashes all as they were.
        return (
            sent_at - RECEIPT_CLOCK_SKEW_SECONDS
            <= served
            <= self._wall() + RECEIPT_CLOCK_SKEW_SECONDS
        )
