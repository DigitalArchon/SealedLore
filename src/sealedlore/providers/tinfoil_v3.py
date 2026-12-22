"""Tinfoil's V3 attestation, verified by tinfoil 0.16.1 in a process of its own.

From Jan 16 2027 Tinfoil's routers accept only the V3 attestation format. The
SDK that reads it, tinfoil 0.16.1, can't share a process with tinfoil 0.15,
which NanoGPT's relay still needs (the relay serves only the older bundle):
both are the package `tinfoil`. So 0.16.1 lives in a folder of its own that
holds nothing else, installed from a hashed lock of its own, and its verifier
runs in a short-lived child process, this file run as a script by the app's
own Python, with that folder first on its path and the app's site-packages
after it (and before them any folders of the app's own packages it names,
for an app that keeps them outside site-packages):

    python -I tinfoil_v3.py <folder> [<packages folder> ...]

- **In**, on stdin, one JSON object: `document` (the document's bytes in
  base64), `nonce` (64 hex), `repo` (the GitHub repository the release must
  come from) and `at` (null, or an RFC 3339 instant to check a recorded
  document as of when it was received, as tests do).
- **Out**, on stdout, one JSON object: `{"verified": true, "tinfoil":
  version, "facts": {...}, "report": report.to_dict()}`, or `{"verified":
  false, "kind": "rejected" | "usage" | "install", "layer": ..., "message":
  ...}`. Exit status 0 either way; anything else is the runner failing.
- It opens no connections and keeps no state. Importing `tinfoil.verifier`
  loads cryptography, rfc3161-client and sigstore-models (with pydantic) from
  the app's site-packages, never httpx or tinfoil-ehbp.

The parent (`verify`) gives the child `RUNNER_SECONDS`, kills it at the limit,
waits `KILL_WAIT_SECONDS` at most after that, and uses nothing it says late.
It checks the answer again before trusting it (`_facts`): every step passed,
the repository is the one pinned, the keys have their formats' shapes, the
freshness deadline is still ahead. The facts are taken from the child's JSON
because nothing but that child, the app's own code from a folder the app
installed, writes to the pipe they come through; never from a file or the
network.

The fetch is the app's own client's (https only, no redirect followed, gzip
or deflate at most, the app's time limits and address rules): a fresh
`new_nonce()` every time, `document_url`, `FETCH_HEADERS`, and `read_capped`
to read the body within `MAX_DOCUMENT_BYTES` and `FETCH_SECONDS` whatever the
client, the end of the stream included. Each read's own timeout is the
caller's to keep to the time left (its client's): a read that fails once the
deadline has passed is said as the deadline. Where the key may go then is
the app's too: only to the host the document came from, on a connection
whose TLS key is the one the document binds (`Facts.tls_public_key_fp`),
sealed to `sealing_key`.

SealedLore's copy is the canonical one: the author's other apps that reach
Tinfoil directly copy it line for line, only this docstring differing, and
their tests hold them to it.
"""

from __future__ import annotations

import base64
import json
import re
import secrets
import subprocess
import sys
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

TINFOIL_VERSION = "0.16.1"
# The router's repository, as Tinfoil names it in the SDK's own router pin;
# its V3 documents carry this repository's release collateral (Dec 2026).
ROUTER_REPO = "tinfoilsh/confidential-model-router"
ATTESTATION_PATH = "/.well-known/tinfoil-attestation"
NONCE_BYTES = 32
# The document is about 88 KB (SEV-SNP, Dec 2026); the SDK takes up to 32 MiB.
MAX_DOCUMENT_BYTES = 4 * 1024 * 1024
# The fetch as a whole, however slowly the body comes or its end: no read, and
# no wait for the end of the stream, goes past it (`read_capped`).
FETCH_SECONDS = 60.0
# What the fetch asks for: JSON, and gzip or deflate at most.
FETCH_HEADERS = {"Accept": "application/json", "Accept-Encoding": "gzip, deflate"}
# The child's whole run (about half a second here, most of it imports).
RUNNER_SECONDS = 30.0
# After a kill, how long the child is waited for before it is let go.
KILL_WAIT_SECONDS = 2.0
# The most the child may say: a report is a few kilobytes.
MAX_ANSWER_BYTES = 1024 * 1024
LAYERS = ("envelope", "provenance", "quote", "policy")

TLS_FORMAT = "https://tinfoil.sh/key/spki-fp-sha256/v1"
X25519_FORMAT = "https://tinfoil.sh/key/x25519-hpke/v1"
MLKEM768_X25519_FORMAT = "https://tinfoil.sh/key/mlkem768-x25519-hpke/v1"
# The sealing suites, by the formats of the keys they seal to.
X25519 = "x25519"
MLKEM768_X25519 = "mlkem768-x25519"
SUITES = {X25519_FORMAT: X25519, MLKEM768_X25519_FORMAT: MLKEM768_X25519}
# Each suite's public key, in bytes, and its HPKE KEM id.
KEY_BYTES = {X25519: 32, MLKEM768_X25519: 1216}
KEM_IDS = {X25519: 0x0020, MLKEM768_X25519: 0x647A}
SUITE_WORDS = {
    MLKEM768_X25519: "ML-KEM-768 with X25519 (post-quantum)",
    X25519: "X25519 (not post-quantum)",
}
PLATFORMS = {"sev-snp": "AMD SEV-SNP", "tdx": "Intel TDX"}

_HEX = re.compile(r"[0-9a-f]+")


class V3Error(Exception):
    """Tinfoil's V3 attestation didn't hold, or couldn't be checked."""


class NotInstalled(V3Error):
    """The folder holding tinfoil 0.16.1 is missing or isn't that."""


class Rejected(V3Error):
    """The document doesn't prove what it must: `layer` is the step that
    refused it ("envelope", "provenance", "quote", "policy"), or "facts" for
    what the checks after the verifier found."""

    def __init__(self, message: str, layer: str = "") -> None:
        super().__init__(message)
        self.layer = layer


class RunnerFailed(V3Error):
    """The verifier's process didn't give an answer: it couldn't start,
    crashed, ran past its time, or said something that isn't one."""


@dataclass(frozen=True)
class Facts:
    """What a V3 document proved, as the verifier's process reported it and
    `_facts` checked it again."""

    tls_public_key_fp: str
    hpke_public_key: str
    hpke_public_key_format: str
    # The optional post-quantum key ("" when the document has none).
    hpke_pq_public_key: str
    code_digest: str
    code_tag: str
    config_repo: str
    # "sev-snp" or "tdx", and the registers the hardware measured (hex).
    platform: str
    measurement: dict[str, str]
    freshness_expires_at: datetime
    verified_at: datetime
    steps: tuple[tuple[str, str], ...]
    report: dict[str, Any] = field(default_factory=dict, compare=False, repr=False)

    @property
    def hardware(self) -> str:
        return PLATFORMS.get(self.platform, self.platform)


def new_nonce() -> bytes:
    """A fresh challenge for one document: never reused."""
    return secrets.token_bytes(NONCE_BYTES)


def document_url(origin: str, nonce: bytes) -> str:
    """Where the enclave at `origin` (https://host[:port]) serves its
    document bound to `nonce`."""
    if len(nonce) != NONCE_BYTES:
        raise ValueError(f"a nonce is {NONCE_BYTES} bytes, not {len(nonce)}")
    return f"{origin.rstrip('/')}{ATTESTATION_PATH}?nonce={nonce.hex()}"


def read_capped(
    chunks: Iterable[bytes],
    limit: int = MAX_DOCUMENT_BYTES,
    deadline: float | None = None,
) -> bytes:
    """A body from `chunks` (decoded), refused past `limit` bytes or unless
    the whole of it, its end included, came before `deadline` (a
    time.monotonic instant). Each read waits no longer than the time left
    when the caller's client keeps its read timeout to it: what the stream
    raises then, the deadline reached, is said as the deadline."""
    late = V3Error("the attestation document didn't arrive in time")
    body = bytearray()
    try:
        for chunk in chunks:
            if deadline is not None and time.monotonic() > deadline:
                raise late
            if len(body) + len(chunk) > limit:
                raise V3Error(f"the attestation document is larger than {limit // 1024} KB")
            body += chunk
    except V3Error:
        raise
    except Exception as exc:
        if deadline is not None and time.monotonic() >= deadline:
            raise late from exc
        raise
    if deadline is not None and time.monotonic() > deadline:
        raise late
    return bytes(body)


def folder_problem(folder: str | Path | None) -> str | None:
    """What is wrong with `folder` as the home of tinfoil 0.16.1, or None."""
    if not folder:
        return "no folder is named for it"
    path = Path(folder)
    if not (path / "tinfoil" / "verifier" / "__init__.py").is_file():
        return f"{path} holds no tinfoil.verifier"
    if not (path / f"tinfoil-{TINFOIL_VERSION}.dist-info" / "METADATA").is_file():
        return f"{path} holds no tinfoil {TINFOIL_VERSION}"
    others = sorted(
        p.name
        for p in path.glob("tinfoil-*.dist-info")
        if p.name != f"tinfoil-{TINFOIL_VERSION}.dist-info"
    )
    if others:
        return f"{path} holds another tinfoil too ({', '.join(others)})"
    return None


def verify(
    document: bytes,
    nonce: bytes,
    folder: str | Path,
    *,
    repo: str = ROUTER_REPO,
    seconds: float = RUNNER_SECONDS,
    python: str | None = None,
    environment: Mapping[str, str] | None = None,
    paths: Sequence[str | Path] = (),
    at: datetime | None = None,
) -> Facts:
    """`document`, fetched for `nonce`, verified by tinfoil 0.16.1 from
    `folder` in a process of its own (`python`, by default this one, with
    `environment`, by default none of this one's, and `paths`, folders of the
    app's packages outside its site-packages, after `folder`) and checked
    again here. Raises NotInstalled, Rejected or RunnerFailed."""
    problem = folder_problem(folder)
    if problem:
        raise NotInstalled(problem)
    executable = python or sys.executable
    if not executable:
        raise RunnerFailed("there is no Python to run it with")
    payload = json.dumps(
        {
            "document": base64.b64encode(document).decode("ascii"),
            "nonce": nonce.hex(),
            "repo": repo,
            "at": _instant_text(at) if at is not None else None,
        }
    ).encode("ascii")
    command = [executable, "-I", str(Path(__file__).resolve()), str(Path(folder).resolve())]
    command += [str(Path(path).resolve()) for path in paths]
    try:
        child = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=dict(environment or {}),
        )
    except OSError as exc:
        raise RunnerFailed(f"it couldn't be started: {exc}") from exc
    try:
        out, err = child.communicate(payload, timeout=seconds)
    except subprocess.TimeoutExpired:
        _end(child)
        raise RunnerFailed(f"it didn't finish within {seconds:g} s, and was stopped") from None
    return _answer(out, err, child.returncode, repo, at)


def _end(child: subprocess.Popen[bytes]) -> None:
    """Kill `child` and wait KILL_WAIT_SECONDS at most: one that can't go
    is let go of, and nothing it says is read."""
    try:
        child.kill()
    except OSError:
        pass
    try:
        child.communicate(timeout=KILL_WAIT_SECONDS)
    except (subprocess.TimeoutExpired, OSError, ValueError):
        pass


def _answer(out: bytes, err: bytes, status: int | None, repo: str, at: datetime | None) -> Facts:
    if status != 0:
        last = (err or b"").decode("utf-8", "replace").strip().splitlines()[-1:] or [""]
        raise RunnerFailed(f"it stopped with status {status}: {last[0][:300]}")
    if len(out) > MAX_ANSWER_BYTES:
        raise RunnerFailed("its answer was too long to be one")
    try:
        # The child's own json.dumps of a fixed shape, MAX_ANSWER_BYTES at most:
        # one nested past the parser's depth is no answer either.
        said = json.loads(out)
    except (ValueError, RecursionError):
        raise RunnerFailed("its answer wasn't JSON") from None
    if not isinstance(said, dict):
        raise RunnerFailed("its answer wasn't an object")
    if said.get("verified") is not True:
        kind, message = said.get("kind"), str(said.get("message") or "")[:500]
        layer = str(said.get("layer") or "")
        if kind == "rejected":
            raise Rejected(f"{layer}: {message}" if layer else message, layer)
        if kind == "install":
            raise NotInstalled(message)
        raise RunnerFailed(message or "it gave no reason")
    if said.get("tinfoil") != TINFOIL_VERSION:
        raise NotInstalled(f"it ran tinfoil {said.get('tinfoil')}, not {TINFOIL_VERSION}")
    return _facts(said.get("facts"), said.get("report"), repo, at)


def _facts(raw: Any, report: Any, repo: str, at: datetime | None) -> Facts:
    """The child's facts, checked again: never trusted for their shape."""
    if not isinstance(raw, dict):
        raise RunnerFailed("its answer held no facts")

    def text(name: str) -> str:
        value = raw.get(name)
        if not isinstance(value, str):
            raise Rejected(f"the facts have no {name}", "facts")
        return value

    def hexadecimal(name: str, length: int | None = None) -> str:
        value = text(name)
        if not _HEX.fullmatch(value) or (length is not None and len(value) != length):
            raise Rejected(f"the facts' {name} isn't the hexadecimal it must be", "facts")
        return value

    steps = raw.get("steps")
    if not isinstance(steps, list) or not all(
        isinstance(s, list) and len(s) == 2 and all(isinstance(p, str) for p in s) for s in steps
    ):
        raise RunnerFailed("its answer held no steps")
    passed = {layer for layer, status in steps if status == "passed"}
    if any(status != "passed" for _layer, status in steps) or not set(LAYERS) <= passed:
        raise Rejected(f"not every step passed: {steps}", "facts")
    if text("config_repo") != repo:
        raise Rejected(f"the release is from {raw.get('config_repo')}, not {repo}", "facts")
    hpke_format = text("hpke_public_key_format")
    if hpke_format not in SUITES:
        raise Rejected(f"the HPKE key's format {hpke_format} names no known KEM", "facts")
    hpke = hexadecimal("hpke_public_key", 2 * KEY_BYTES[SUITES[hpke_format]])
    pq = text("hpke_pq_public_key")
    if pq:
        pq = hexadecimal("hpke_pq_public_key", 2 * KEY_BYTES[MLKEM768_X25519])
    platform = text("platform")
    measurement = raw.get("measurement")
    if platform not in PLATFORMS or not isinstance(measurement, dict) or not measurement:
        raise Rejected("the facts name no measured platform", "facts")
    if not all(isinstance(v, str) and _HEX.fullmatch(v) for v in measurement.values()):
        raise Rejected("the measurement isn't hexadecimal", "facts")
    expires = _instant(text("freshness_expires_at"))
    verified_at = _instant(text("verified_at"))
    if expires is None or verified_at is None:
        raise Rejected("the facts' times aren't times", "facts")
    if expires <= (at or datetime.now(UTC)):
        raise Rejected("the attestation's freshness has run out", "facts")
    return Facts(
        tls_public_key_fp=hexadecimal("tls_public_key_fp", 64),
        hpke_public_key=hpke,
        hpke_public_key_format=hpke_format,
        hpke_pq_public_key=pq,
        code_digest=hexadecimal("code_digest"),
        code_tag=text("code_tag"),
        config_repo=repo,
        platform=platform,
        measurement=dict(measurement),
        freshness_expires_at=expires,
        verified_at=verified_at,
        steps=tuple((layer, status) for layer, status in steps),
        report=report if isinstance(report, dict) else {},
    )


def sealing_key(facts: Facts) -> tuple[str, str]:
    """The key to seal to and its suite: the post-quantum `hpke-pq` key when
    the document has one and this Python's cryptography has ML-KEM, else
    the `hpke` key. A key that doesn't load (an ML-KEM part failing FIPS 203's
    check among them) or whose KEM isn't its format's is refused, never
    passed over for the other: only a missing ML-KEM is (as the SDK does)."""
    from cryptography.exceptions import UnsupportedAlgorithm
    from ehbp import ServerIdentity

    keys = [(facts.hpke_pq_public_key, MLKEM768_X25519)] if facts.hpke_pq_public_key else []
    keys.append((facts.hpke_public_key, SUITES[facts.hpke_public_key_format]))
    for index, (key, suite) in enumerate(keys):
        try:
            identity = ServerIdentity.from_public_key_hex(key)
        except Exception as exc:  # noqa: BLE001 - a key that doesn't load is refused
            if _caused_by(exc, UnsupportedAlgorithm) and index + 1 < len(keys):
                continue  # no ML-KEM in this cryptography: the hpke key, as the SDK does
            raise Rejected(f"the {suite} key doesn't load: {exc}", "facts") from exc
        kem = int.from_bytes(identity.marshal_public_config()[1:3], "big")
        if kem != KEM_IDS[suite]:
            raise Rejected(f"the key named {suite} is another KEM's", "facts")
        return key, suite
    raise Rejected("no key to seal to", "facts")


def _caused_by(exc: BaseException | None, kind: type[BaseException]) -> bool:
    while exc is not None:
        if isinstance(exc, kind):
            return True
        exc = exc.__cause__ or exc.__context__
    return False


def _instant(value: str) -> datetime | None:
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else None


def _instant_text(moment: datetime) -> str:
    if moment.tzinfo is None:
        raise ValueError("an instant needs its time zone")
    return moment.astimezone(UTC).isoformat()


# --- the child ---------------------------------------------------------------------------


def _keys_problem(facts: Any, verifier: Any) -> str | None:
    """What the SDK's clients refuse in a verified document's keys before they
    use it (tinfoil 0.16.1 `_enclave.validate_transport_keys`): a TLS item in
    another format, no TLS key, an `hpke` or `hpke-pq` item in a format its
    accessor doesn't read."""
    for item in facts.crypto_material:
        if item.id == verifier.CRYPTO_MATERIAL_ID_TLS and item.format != TLS_FORMAT:
            return f'its "tls" item is in the format {item.format}'
        if item.id == verifier.CRYPTO_MATERIAL_ID_HPKE and facts.hpke_public_key is None:
            return f'its "hpke" item is in the format {item.format}'
        if item.id == verifier.CRYPTO_MATERIAL_ID_HPKE_PQ and facts.hpke_pq_public_key is None:
            return f'its "hpke-pq" item is in the format {item.format}'
    if facts.tls_public_key_fp is None:
        return 'it endorses no "tls" key'
    if facts.hpke_public_key is None:
        return 'it endorses no "hpke" key'
    return None


def _run(argv: list[str]) -> int:
    """The child: verify the document on stdin, answer on stdout."""
    folder = Path(argv[1]).resolve() if len(argv) >= 2 else None

    def say(answer: dict[str, Any]) -> int:
        sys.stdout.write(json.dumps(answer))
        sys.stdout.flush()
        return 0

    if folder is None:
        return say({"verified": False, "kind": "usage", "message": "no folder named"})
    sys.path[:0] = [str(folder), *argv[2:]]
    try:
        import importlib.metadata

        import tinfoil.verifier as verifier
    except Exception as exc:  # noqa: BLE001 - said: the folder or a package is short
        return say(
            {"verified": False, "kind": "install", "message": f"it couldn't be loaded: {exc}"}
        )
    version = importlib.metadata.version("tinfoil")
    where = Path(verifier.__file__).resolve()
    if version != TINFOIL_VERSION or folder not in where.parents:
        return say(
            {
                "verified": False,
                "kind": "install",
                "message": f"tinfoil {version} from {where}, not {TINFOIL_VERSION} from {folder}",
            }
        )
    asked = json.loads(sys.stdin.buffer.read())
    document = base64.b64decode(asked["document"], validate=True)
    nonce = bytes.fromhex(asked["nonce"])
    pin = verifier.Pin(repo=asked["repo"])
    try:
        check = verifier.Verifier()
        if asked.get("at") is None:
            report = check.verify_v3(document, nonce, pin)
        else:
            report = check.verify_v3_at(document, nonce, pin, datetime.fromisoformat(asked["at"]))
    except verifier.VerificationError as exc:
        return say(
            {"verified": False, "kind": "rejected", "layer": exc.layer, "message": exc.message}
        )
    except verifier.VerifyError as exc:
        return say({"verified": False, "kind": "usage", "message": str(exc)})
    facts = report.verified_facts
    problem = _keys_problem(facts, verifier) if facts is not None else "it proved nothing"
    if problem:
        return say({"verified": False, "kind": "rejected", "layer": "keys", "message": problem})
    whole = report.to_dict()
    measured = dict(whole["verified_facts"]["enclave_measurement"])
    platform = measured.pop("platform", "")
    return say(
        {
            "verified": True,
            "tinfoil": version,
            "facts": {
                "tls_public_key_fp": facts.tls_public_key_fp,
                "hpke_public_key": facts.hpke_public_key,
                "hpke_public_key_format": facts.hpke_public_key_format,
                "hpke_pq_public_key": facts.hpke_pq_public_key or "",
                "code_digest": facts.code_digest,
                "code_tag": facts.code_tag,
                "config_repo": facts.config_repo,
                "platform": platform,
                "measurement": measured,
                "freshness_expires_at": whole["verified_facts"].get("freshness_expires_at", ""),
                "verified_at": whole["metadata"]["verified_at"],
                "steps": [[step["layer"], step["status"]] for step in whole["steps"]],
            },
            "report": whole,
        }
    )


if __name__ == "__main__":
    sys.exit(_run(sys.argv))
