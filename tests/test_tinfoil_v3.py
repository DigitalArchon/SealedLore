"""Tinfoil's V3 attestation, verified in a process of its own (providers/tinfoil_v3.py).

The runner's contract is tested on a stand-in `tinfoil.verifier` in a folder
made here, so every way it can go (an answer, a refusal, a crash, a hang, a
lie) is met on any machine. The real tinfoil 0.16.1, where it is installed
(tools/install_tinfoil_v3.py; CI installs it, SEALEDLORE_TINFOIL_V3 naming the
folder), verifies a real V3 document recorded from inference.tinfoil.sh on
Dec 21 2026 (tests/data/tinfoil/v3_document.json), as of when it was
received. Nothing here uses the network."""

from __future__ import annotations

import ast
import datetime as dt
import json
import os
import re
import sys
import textwrap
import time
from dataclasses import replace
from pathlib import Path

import pytest

from sealedlore.providers import tinfoil_v3
from sealedlore.providers.tinfoil_v3 import (
    MLKEM768_X25519,
    X25519,
    Facts,
    NotInstalled,
    Rejected,
    RunnerFailed,
)

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "tests" / "data"
APPIMAGE = ROOT / "packaging" / "appimage"
CAPTURE = json.loads((DATA / "tinfoil" / "v3_capture.json").read_text(encoding="utf-8"))
DOCUMENT = (DATA / "tinfoil" / "v3_document.json").read_bytes()
NONCE = bytes.fromhex(CAPTURE["nonce"])
RECEIVED = dt.datetime.fromisoformat(CAPTURE["received_at"])
CONTRACT = json.loads((DATA / "tinfoil_direct_contract.json").read_text(encoding="utf-8"))
# What the recorded document proves (checked below by the real verifier).
RECORDED_TLS = "16ed4361bb04c43d56084d0c9554578858cc3a88be2ba2554d37e9e4235cd3b1"
RECORDED_DIGEST = "6b25ed9c0d992f7f61a825a50c1b122573bfebf96aad26e457f2816409ea5792"
RECORDED_LAUNCH = (
    "3f06cc930718c35a1cb161841a35d85aab02778d0126c577dddd1b98e70a1d07"
    "6991db84c5414f6c62a355f3f12320b0"
)

# A stand-in for tinfoil.verifier: what it does is FAKE_MODE's (the child's
# environment is only what the parent gives it).
FAKE_VERIFIER = """
import os, sys, time
from dataclasses import dataclass

CRYPTO_MATERIAL_ID_TLS = "tls"
CRYPTO_MATERIAL_ID_HPKE = "hpke"
CRYPTO_MATERIAL_ID_HPKE_PQ = "hpke-pq"


class VerifyError(Exception):
    pass


class UsageError(VerifyError):
    pass


class VerificationError(VerifyError):
    def __init__(self, layer, message):
        super().__init__(f"{layer}: {message}")
        self.layer, self.message = layer, message


@dataclass
class Pin:
    repo: str = ""


@dataclass
class Item:
    id: str
    format: str
    data: str


FORMATS = {
    "tls": "https://tinfoil.sh/key/spki-fp-sha256/v1",
    "hpke": "https://tinfoil.sh/key/x25519-hpke/v1",
    "hpke-pq": "https://tinfoil.sh/key/mlkem768-x25519-hpke/v1",
}


class Facts:
    def __init__(self, items):
        self.crypto_material = items
        self.code_digest = "ab" * 32
        self.code_tag = "v9.9.9"
        self.config_repo = "tinfoilsh/confidential-model-router"

    def _item(self, id):
        found = [i.data for i in self.crypto_material if i.id == id and i.format == FORMATS[id]]
        return found[0] if found else None

    @property
    def tls_public_key_fp(self):
        return self._item("tls")

    @property
    def hpke_public_key(self):
        return self._item("hpke")

    @property
    def hpke_public_key_format(self):
        return FORMATS["hpke"] if self.hpke_public_key else None

    @property
    def hpke_pq_public_key(self):
        return self._item("hpke-pq")


LAYERS = ("envelope", "provenance", "quote", "policy")


class Report:
    def __init__(self, facts, at):
        self.verified_facts, self.at = facts, at

    def to_dict(self):
        return {
            "steps": [{"layer": l, "status": "passed"} for l in LAYERS],
            "verified_facts": {
                "enclave_measurement": {"platform": "sev-snp", "launch": "cd" * 48},
                "freshness_expires_at": os.environ.get("FAKE_EXPIRES", "2999-01-01T00:00:00Z"),
            },
            "metadata": {"verified_at": self.at},
        }


class Verifier:
    def verify_v3(self, doc, nonce, pin):
        return self._verify(doc, nonce, pin, "2026-12-21T20:20:53Z")

    def verify_v3_at(self, doc, nonce, pin, at):
        if at.tzinfo is None:
            raise UsageError("a naive time")
        return self._verify(doc, nonce, pin, at.isoformat())

    def _verify(self, doc, nonce, pin, at):
        mode = os.environ.get("FAKE_MODE", "pass")
        if mode == "sleep":
            time.sleep(60)
        if mode == "crash":
            raise RuntimeError("the verifier fell over")
        if mode == "garbage":
            sys.stdout.write("not an answer")
            sys.stdout.flush()
            os._exit(0)
        if doc != b"the document" or nonce != bytes(range(32)):
            raise VerificationError("envelope", "challenge nonce does not match")
        if pin.repo != "tinfoilsh/confidential-model-router":
            raise VerificationError("provenance", "another repository")
        items = [Item("tls", FORMATS["tls"], "ef" * 32), Item("hpke", FORMATS["hpke"], "12" * 32)]
        if mode == "pq":
            items.append(Item("hpke-pq", FORMATS["hpke-pq"], "34" * 1216))
        if mode == "pq-in-another-format":
            items.append(Item("hpke-pq", FORMATS["hpke"], "34" * 32))
        if mode == "no-tls":
            items = items[1:]
        return Report(Facts(items), at)
"""


@pytest.fixture
def stand_in(tmp_path) -> Path:
    """A folder as tools/install_tinfoil_v3.py makes one, with the stand-in."""
    folder = tmp_path / "tinfoil-v3"
    (folder / "tinfoil" / "verifier").mkdir(parents=True)
    (folder / "tinfoil" / "__init__.py").write_text("", encoding="utf-8")
    (folder / "tinfoil" / "verifier" / "__init__.py").write_text(FAKE_VERIFIER, encoding="utf-8")
    info = folder / f"tinfoil-{tinfoil_v3.TINFOIL_VERSION}.dist-info"
    info.mkdir()
    (info / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: tinfoil\nVersion: {tinfoil_v3.TINFOIL_VERSION}\n",
        encoding="utf-8",
    )
    return folder


def run(folder: Path, mode: str = "pass", **kwargs) -> Facts:
    environment = {"FAKE_MODE": mode, **kwargs.pop("environment", {})}
    return tinfoil_v3.verify(
        b"the document", bytes(range(32)), folder, environment=environment, **kwargs
    )


# --- the runner's contract -------------------------------------------------------------


def test_the_verifier_runs_in_a_process_of_its_own_and_answers(stand_in):
    facts = run(stand_in)
    assert facts.tls_public_key_fp == "ef" * 32 and facts.hpke_public_key == "12" * 32
    assert facts.hpke_public_key_format == tinfoil_v3.X25519_FORMAT
    assert facts.hpke_pq_public_key == "" and facts.code_tag == "v9.9.9"
    assert facts.platform == "sev-snp" and facts.hardware == "AMD SEV-SNP"
    assert facts.measurement == {"launch": "cd" * 48}
    assert facts.steps == tuple((layer, "passed") for layer in tinfoil_v3.LAYERS)
    assert facts.freshness_expires_at == dt.datetime(2999, 1, 1, tzinfo=dt.UTC)
    assert facts.report["metadata"]["verified_at"] == "2026-12-21T20:20:53Z"
    assert run(stand_in, "pq").hpke_pq_public_key == "34" * 1216


def test_folders_of_the_apps_own_packages_come_after_the_verifiers(stand_in, tmp_path):
    """An app whose packages aren't in its site-packages names their folder:
    it is on the child's path after the verifier's folder, so a tinfoil
    there (the relay's 0.15) never stands in for 0.16.1."""
    packages = tmp_path / "packages"
    (packages / "tinfoil" / "verifier").mkdir(parents=True)
    (packages / "tinfoil" / "__init__.py").write_text("", encoding="utf-8")
    (packages / "tinfoil" / "verifier" / "__init__.py").write_text(
        "raise SystemExit('the wrong tinfoil')", encoding="utf-8"
    )
    (packages / "only_here.py").write_text("SEEN = True\n", encoding="utf-8")
    verifier = stand_in / "tinfoil" / "verifier" / "__init__.py"
    verifier.write_text(
        "import only_here\n" + verifier.read_text(encoding="utf-8"), encoding="utf-8"
    )
    assert run(stand_in, paths=[packages]).code_tag == "v9.9.9"
    with pytest.raises(NotInstalled, match="couldn't be loaded"):
        run(stand_in)


def test_a_recorded_document_is_checked_as_of_when_it_was_received(stand_in):
    facts = run(stand_in, at=RECEIVED)
    assert facts.verified_at == RECEIVED
    with pytest.raises(ValueError, match="time zone"):
        run(stand_in, at=dt.datetime(2026, 12, 21))


def test_a_refusal_names_the_step_that_refused(stand_in):
    with pytest.raises(Rejected) as refused:
        tinfoil_v3.verify(b"another", bytes(range(32)), stand_in)
    assert refused.value.layer == "envelope" and "nonce does not match" in str(refused.value)
    with pytest.raises(Rejected, match="provenance: another repository"):
        run(stand_in, repo="someone/else")


def test_keys_the_sdk_would_refuse_are_refused(stand_in):
    """tinfoil 0.16.1's clients refuse an hpke-pq item in a format its
    accessor doesn't read, and a document with no TLS key: so does this."""
    with pytest.raises(Rejected, match='"hpke-pq" item'):
        run(stand_in, "pq-in-another-format")
    with pytest.raises(Rejected, match='no "tls" key'):
        run(stand_in, "no-tls")


def test_a_verifier_past_its_time_is_killed_and_not_waited_for(stand_in):
    started = time.monotonic()
    with pytest.raises(RunnerFailed, match="didn't finish within 0.5 s"):
        run(stand_in, "sleep", seconds=0.5)
    assert time.monotonic() - started < 0.5 + tinfoil_v3.KILL_WAIT_SECONDS + 2


def test_a_crash_or_a_stray_answer_is_the_runner_failing(stand_in):
    with pytest.raises(RunnerFailed, match="status 1: RuntimeError: the verifier fell over"):
        run(stand_in, "crash")
    with pytest.raises(RunnerFailed, match="wasn't JSON"):
        run(stand_in, "garbage")


def test_a_missing_or_mixed_folder_is_not_installed(stand_in, tmp_path):
    with pytest.raises(NotInstalled, match="holds no tinfoil.verifier"):
        tinfoil_v3.verify(b"d", bytes(32), tmp_path / "nowhere")
    assert tinfoil_v3.folder_problem(None) and tinfoil_v3.folder_problem("")
    (stand_in / "tinfoil-0.15.0.dist-info").mkdir()
    assert "another tinfoil too" in tinfoil_v3.folder_problem(stand_in)
    for info in stand_in.glob("*.dist-info"):
        (info / "METADATA").unlink(missing_ok=True)
    assert "holds no tinfoil 0.16.1" in tinfoil_v3.folder_problem(stand_in)


def answer(**facts) -> bytes:
    base = {
        "tls_public_key_fp": "ef" * 32,
        "hpke_public_key": "12" * 32,
        "hpke_public_key_format": tinfoil_v3.X25519_FORMAT,
        "hpke_pq_public_key": "",
        "code_digest": "ab" * 32,
        "code_tag": "v1",
        "config_repo": tinfoil_v3.ROUTER_REPO,
        "platform": "tdx",
        "measurement": {"mrtd": "aa" * 48, "rtmr3": "bb" * 48},
        "freshness_expires_at": "2999-01-01T00:00:00Z",
        "verified_at": "2026-12-21T00:00:00Z",
        "steps": [[layer, "passed"] for layer in tinfoil_v3.LAYERS],
    }
    base.update(facts)
    said = {"verified": True, "tinfoil": tinfoil_v3.TINFOIL_VERSION, "facts": base}
    return json.dumps(said).encode()


def read(out: bytes, at: dt.datetime | None = None) -> Facts:
    return tinfoil_v3._answer(out, b"", 0, tinfoil_v3.ROUTER_REPO, at)


def test_what_the_child_says_is_checked_again():
    """Its facts are never trusted for their shape: a step not passed, another
    repository, a key of the wrong length or format, a deadline gone."""
    assert read(answer()).hardware == "Intel TDX"
    refusals = {
        "not every step passed": answer(steps=[["envelope", "passed"], ["quote", "skipped"]]),
        "not every step": answer(steps=[["envelope", "passed"]]),
        "release is from someone/else": answer(config_repo="someone/else"),
        "hpke_public_key isn't": answer(hpke_public_key="12" * 31),
        "names no known KEM": answer(hpke_public_key_format="https://example/other"),
        "hpke_pq_public_key isn't": answer(hpke_pq_public_key="34" * 32),
        "tls_public_key_fp isn't": answer(tls_public_key_fp="EF" * 32),
        "freshness has run out": answer(freshness_expires_at="2020-01-01T00:00:00Z"),
        "times aren't times": answer(freshness_expires_at="soon"),
        "no measured platform": answer(platform="sgx"),
    }
    for words, out in refusals.items():
        with pytest.raises(Rejected, match=words):
            read(out)
    # A recorded document's deadline is judged as of when it was received.
    old = answer(freshness_expires_at="2026-12-26T20:19:30Z")
    assert read(old, at=RECEIVED).freshness_expires_at.day == 26
    with pytest.raises(NotInstalled, match="tinfoil 0.15.0"):
        read(answer().replace(b'"0.16.1"', b'"0.15.0"'))
    with pytest.raises(RunnerFailed, match="too long"):
        read(b" " * (tinfoil_v3.MAX_ANSWER_BYTES + 1))


def test_the_fetch_rules_hold_whatever_the_client():
    nonce = tinfoil_v3.new_nonce()
    assert len(nonce) == 32 and nonce != tinfoil_v3.new_nonce()
    url = tinfoil_v3.document_url("https://inference.tinfoil.sh/", nonce)
    assert (
        url == f"https://inference.tinfoil.sh/.well-known/tinfoil-attestation?nonce={nonce.hex()}"
    )
    with pytest.raises(ValueError):
        tinfoil_v3.document_url("https://inference.tinfoil.sh", b"short")
    assert tinfoil_v3.FETCH_HEADERS["Accept-Encoding"] == "gzip, deflate"
    assert tinfoil_v3.read_capped([b"ab", b"cd"], limit=4) == b"abcd"
    with pytest.raises(tinfoil_v3.V3Error, match="larger than"):
        tinfoil_v3.read_capped([b"ab", b"cde"], limit=4)
    with pytest.raises(tinfoil_v3.V3Error, match="in time"):
        tinfoil_v3.read_capped([b"ab"], deadline=time.monotonic() - 1)


def test_a_document_whose_stream_ends_after_the_deadline_is_refused():
    """Every chunk came in time, but the end of the stream didn't: the
    deadline holds for the whole read, not only as each chunk arrives."""

    def ends_late():
        yield b'{"format": '
        yield b'"v3"}'
        time.sleep(0.6)  # the server holding the end of the stream back

    with pytest.raises(tinfoil_v3.V3Error, match="in time"):
        tinfoil_v3.read_capped(ends_late(), deadline=time.monotonic() + 0.2)


def test_a_read_that_fails_at_the_deadline_is_said_as_the_deadline():
    """The caller's client keeps each read to the time left: the read the
    server leaves hanging times out at the deadline, and that is the
    deadline, not a connection gone wrong."""

    def hangs():
        yield b'{"format": '
        time.sleep(0.4)  # the read, given the time left, runs out with it
        raise TimeoutError("timed out")

    with pytest.raises(tinfoil_v3.V3Error, match="in time"):
        tinfoil_v3.read_capped(hangs(), deadline=time.monotonic() + 0.3)


# --- the key to seal to ----------------------------------------------------------------


def keys() -> tuple[str, str]:
    """A real X25519 key and a real ML-KEM-768 + X25519 (X-Wing) key."""
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    from ehbp.xwing import XWingPrivateKey

    x25519 = X25519PrivateKey.generate().public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    return x25519.hex(), XWingPrivateKey(os.urandom(32)).to_public_bytes().hex()


def facts_with(hpke: str, pq: str = "") -> Facts:
    return replace(read(answer()), hpke_public_key=hpke, hpke_pq_public_key=pq)


def test_the_post_quantum_key_is_sealed_to_where_the_document_offers_it():
    x25519, xwing = keys()
    assert tinfoil_v3.sealing_key(facts_with(x25519, xwing)) == (xwing, MLKEM768_X25519)
    assert tinfoil_v3.sealing_key(facts_with(x25519)) == (x25519, X25519)


def test_a_post_quantum_key_that_fails_its_check_is_refused_not_passed_over():
    """FIPS 203's check of the encapsulation key: coefficients past q."""
    x25519, xwing = keys()
    broken = "ff" * 1184 + xwing[2 * 1184 :]
    with pytest.raises(Rejected, match="mlkem768-x25519 key doesn't load"):
        tinfoil_v3.sealing_key(facts_with(x25519, broken))


def test_without_ml_kem_here_the_x25519_key_is_used_as_the_sdk_does(monkeypatch):
    from cryptography.exceptions import UnsupportedAlgorithm
    from ehbp import InvalidKeyConfigError, ServerIdentity

    x25519, xwing = keys()
    real = ServerIdentity.from_public_key_hex.__func__

    def no_ml_kem(cls, key):
        if len(key) == 2 * 1216:
            try:
                raise UnsupportedAlgorithm("ML-KEM isn't in this OpenSSL")
            except UnsupportedAlgorithm as exc:
                raise InvalidKeyConfigError(f"invalid public key: {exc}") from exc
        return real(cls, key)

    monkeypatch.setattr(ServerIdentity, "from_public_key_hex", classmethod(no_ml_kem))
    assert tinfoil_v3.sealing_key(facts_with(x25519, xwing)) == (x25519, X25519)


# --- the real verifier, on a recorded document -------------------------------------------


def installed() -> Path | None:
    from sealedlore.providers.tinfoil_direct import verifier_folder

    folder = verifier_folder()
    return None if tinfoil_v3.folder_problem(folder) else folder


real = pytest.mark.skipif(
    installed() is None,
    reason="tinfoil 0.16.1 isn't installed here (python tools/install_tinfoil_v3.py)",
)


@real
def test_the_recorded_document_verifies_as_of_when_it_was_received():
    facts = tinfoil_v3.verify(DOCUMENT, NONCE, installed(), at=RECEIVED)
    assert facts.code_tag == "v0.0.193" and facts.code_digest == RECORDED_DIGEST
    assert facts.config_repo == tinfoil_v3.ROUTER_REPO == CONTRACT["router_repo"]
    assert facts.tls_public_key_fp == RECORDED_TLS
    assert facts.platform == "sev-snp" and facts.measurement == {"launch": RECORDED_LAUNCH}
    assert facts.hpke_public_key_format == tinfoil_v3.X25519_FORMAT
    assert len(facts.hpke_pq_public_key) == 2 * 1216
    assert facts.freshness_expires_at == dt.datetime(2026, 12, 26, 20, 19, 30, tzinfo=dt.UTC)
    assert tinfoil_v3.sealing_key(facts) == (facts.hpke_pq_public_key, MLKEM768_X25519)


@real
def test_the_recorded_document_is_refused_for_anything_else():
    folder = installed()
    with pytest.raises(Rejected, match="envelope"):
        tinfoil_v3.verify(DOCUMENT, bytes(32), folder, at=RECEIVED)
    with pytest.raises(Rejected, match="provenance"):
        tinfoil_v3.verify(DOCUMENT, NONCE, folder, at=RECEIVED, repo="tinfoilsh/other")
    # Another TLS key put in its crypto material: not the one the quote binds.
    import base64

    document = json.loads(DOCUMENT)
    material = base64.b64decode(document["crypto_material"]).replace(
        RECORDED_TLS.encode(), b"0" * 64
    )
    assert b"0" * 64 in material
    document["crypto_material"] = base64.b64encode(material).decode()
    with pytest.raises(Rejected):
        tinfoil_v3.verify(json.dumps(document).encode(), NONCE, folder, at=RECEIVED)
    # Once its own deadline has passed, it holds no more.
    with pytest.raises(Rejected):
        tinfoil_v3.verify(DOCUMENT, NONCE, folder, at=RECEIVED + dt.timedelta(days=6))


@real
def test_the_installed_sdk_asks_for_what_the_record_says():
    import importlib.metadata

    (dist,) = importlib.metadata.distributions(path=[str(installed())])
    assert dist.version == CONTRACT["v3_sdk"]["version"]
    assert sorted(dist.requires or []) == sorted(CONTRACT["v3_sdk"]["requires_dist"])


# --- what it rests on ---------------------------------------------------------------------


def _locked(name: str) -> dict[str, str]:
    text = (APPIMAGE / name).read_text(encoding="utf-8")
    return dict(re.findall(r"^([A-Za-z0-9_.-]+)==(\S+) \\$", text, re.M))


def test_the_apps_lock_meets_what_tinfoil_0_16_1_asks_for():
    """The verifier's process runs on the app's own packages: every one
    tinfoil 0.16.1 asks for (as its wheel's metadata says, recorded in the
    contract) is in the AppImage's lock at a version it accepts."""
    from packaging.requirements import Requirement

    locked = {k.lower(): v for k, v in _locked("requirements.lock").items()}
    for text in CONTRACT["v3_sdk"]["requires_dist"]:
        wanted = Requirement(text)
        if wanted.marker and not wanted.marker.evaluate({"extra": ""}):
            continue
        version = locked.get(wanted.name.lower())
        assert version and wanted.specifier.contains(version), f"{wanted}: locked {version}"


def test_tinfoil_0_16_1_is_locked_alone_by_hash():
    assert _locked("tinfoil-v3.lock") == {"tinfoil": tinfoil_v3.TINFOIL_VERSION}
    lock = (APPIMAGE / "tinfoil-v3.lock").read_text(encoding="utf-8")
    assert f"sha256:{CONTRACT['v3_sdk']['wheel_sha256']}" in lock
    wanted = (APPIMAGE / "tinfoil-v3.in").read_text(encoding="utf-8")
    assert re.search(rf"^tinfoil=={re.escape(tinfoil_v3.TINFOIL_VERSION)}$", wanted, re.M)
    lock_sh = (APPIMAGE / "lock.sh").read_text(encoding="utf-8")
    assert "compile tinfoil-v3.in tinfoil-v3.lock --no-deps" in lock_sh
    # The app's own stays the relay's.
    assert _locked("requirements.lock")["tinfoil"] == "0.15.0"


def test_the_module_needs_nothing_of_any_app_to_run_as_the_child():
    """Run by path in a process of its own, and copied line for line into the
    author's other apps: at its top, the standard library alone."""
    tree = ast.parse(Path(tinfoil_v3.__file__).read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Import | ast.ImportFrom):
            names = (
                [node.module] if isinstance(node, ast.ImportFrom) else [n.name for n in node.names]
            )
            for name in names:
                top = (name or "").split(".")[0]
                assert top == "__future__" or top in sys.stdlib_module_names, name


def _install_tool(monkeypatch, *, verifies: bool = True):
    """tools/install_tinfoil_v3.py, with pip standing in (it makes the folder
    pip would: tinfoil and its dist-info) and the recorded document's check
    standing in too; what pip was asked is kept."""
    import importlib.util
    import subprocess
    import types

    spec = importlib.util.spec_from_file_location(
        "install_v3", ROOT / "tools" / "install_tinfoil_v3.py"
    )
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    made: list[list[str]] = []

    def pip(command, **kwargs):
        made.append(command)
        target = Path(command[command.index("--target") + 1])
        (target / "tinfoil" / "verifier").mkdir(parents=True)
        (target / "tinfoil" / "verifier" / "__init__.py").write_text("", encoding="utf-8")
        info = target / f"tinfoil-{tinfoil_v3.TINFOIL_VERSION}.dist-info"
        info.mkdir()
        (info / "METADATA").write_text("Name: tinfoil\n", encoding="utf-8")
        return subprocess.CompletedProcess(command, 0)

    def verify(*args, **kwargs):
        if not verifies:
            raise tinfoil_v3.V3Error("refused")
        return types.SimpleNamespace(code_tag="v0.0.193")

    monkeypatch.setattr(subprocess, "run", pip)
    monkeypatch.setattr(tinfoil_v3, "verify", verify)
    return tool, made


def _install(monkeypatch, target: Path, **kwargs) -> list[list[str]]:
    tool, made = _install_tool(monkeypatch, **kwargs)
    monkeypatch.setattr(sys, "argv", ["install_tinfoil_v3.py", "--folder", str(target)])
    assert tool.main() == 0
    return made


def _tree(folder: Path) -> dict[str, str]:
    return {
        str(p.relative_to(folder)): p.read_text(encoding="utf-8") if p.is_file() else "/"
        for p in sorted(folder.rglob("*"))
    }


def test_the_installer_never_replaces_a_folder_that_isnt_a_verifier(tmp_path, monkeypatch):
    """--folder naming a folder of the user's (anything but a tinfoil
    package and its dist-info in it): refused before pip runs, everything
    there as it was."""
    target = tmp_path / "my-documents"
    target.mkdir()
    (target / "letter.txt").write_text("my own", encoding="utf-8")
    tool, made = _install_tool(monkeypatch)
    monkeypatch.setattr(sys, "argv", ["install_tinfoil_v3.py", "--folder", str(target)])
    with pytest.raises(SystemExit, match="letter.txt"):
        tool.main()
    assert made == [] and _tree(target) == {"letter.txt": "my own"}
    assert sorted(p.name for p in tmp_path.iterdir()) == ["my-documents"]


def test_the_installer_leaves_whatever_is_beside_the_folder_alone(tmp_path, monkeypatch):
    """Folders beside the target with the names a fixed scheme would use
    (.new, .old) are the user's: never removed, never used."""
    target = tmp_path / "tinfoil-v3"
    for beside in ("tinfoil-v3.new", "tinfoil-v3.old"):
        (tmp_path / beside).mkdir()
        (tmp_path / beside / "keep.txt").write_text(beside, encoding="utf-8")
    made = _install(monkeypatch, target)
    staged = Path(made[0][made[0].index("--target") + 1])
    assert staged.parent == tmp_path and staged.name not in ("tinfoil-v3.new", "tinfoil-v3.old")
    for beside in ("tinfoil-v3.new", "tinfoil-v3.old"):
        assert _tree(tmp_path / beside) == {"keep.txt": beside}
    assert tinfoil_v3.folder_problem(target) is None
    left = sorted(p.name for p in tmp_path.iterdir())
    assert left == ["tinfoil-v3", "tinfoil-v3.new", "tinfoil-v3.old"], "nothing of its own left"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows' access lists")
def test_the_installed_folder_is_the_users_to_read_whatever_window_it_was_made_in(
    tmp_path, monkeypatch
):
    """From a window opened as administrator, pip's own temporary folder and
    this tool's (mkdtemp) are the administrators' alone: the app, run normally,
    was refused its own verifier."""
    from sealedlore.storage import winacl

    target = tmp_path / "tinfoil-v3"
    _install(monkeypatch, target)
    for path in (target, *target.rglob("*")):
        trustees = {entry.rsplit(";", 1)[1] for entry in winacl.entries(path)}
        assert trustees == {winacl.user_sid(), winacl.SYSTEM_SID}, winacl.folder_sddl(path)


def test_the_installer_says_a_folder_it_cannot_read_and_how_to_replace_it(tmp_path, monkeypatch):
    """The very install it is run again to put right: it died on it with a bare
    PermissionError."""
    target = tmp_path / "tinfoil-v3"
    target.mkdir()
    tool, made = _install_tool(monkeypatch)
    monkeypatch.setattr(sys, "argv", ["install_tinfoil_v3.py", "--folder", str(target)])
    real = Path.iterdir

    def iterdir(self):
        if self == target:
            raise PermissionError(13, "Access is denied")
        return real(self)

    monkeypatch.setattr(Path, "iterdir", iterdir)
    monkeypatch.setattr(sys, "platform", "win32")
    with pytest.raises(SystemExit, match="can't be read .*opened as administrator"):
        tool.main()
    assert made == []


def test_the_installer_goes_on_where_a_drive_keeps_no_access_lists(tmp_path, monkeypatch, capsys):
    import types

    import sealedlore.storage

    def none_kept(_folder):
        raise OSError(1, "Incorrect function")

    fake = types.SimpleNamespace(restrict_to_owner=none_kept)
    monkeypatch.setitem(sys.modules, "sealedlore.storage.winacl", fake)
    monkeypatch.setattr(sealedlore.storage, "winacl", fake, raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    target = tmp_path / "tinfoil-v3"
    _install(monkeypatch, target)
    assert tinfoil_v3.folder_problem(target) is None
    assert "couldn't be set: [Errno 1] Incorrect function" in capsys.readouterr().out


def test_the_installer_puts_the_old_install_back_when_the_swap_fails(tmp_path, monkeypatch):
    """The new one goes in by rename, the old kept until it has; a failed
    rename puts the old one back as it was, and the staged one goes."""
    target = tmp_path / "tinfoil-v3"
    _install(monkeypatch, target)
    (target / "tinfoil" / "verifier" / "__init__.py").write_text("the old", encoding="utf-8")
    before = _tree(target)
    real = Path.rename

    def rename(self, destination):
        if Path(destination) == target and self.parent == tmp_path:
            raise OSError("in use")  # the staged folder into the target's place
        return real(self, destination)

    monkeypatch.setattr(Path, "rename", rename)
    tool, _made = _install_tool(monkeypatch)
    monkeypatch.setattr(sys, "argv", ["install_tinfoil_v3.py", "--folder", str(target)])
    with pytest.raises(SystemExit, match="as it was"):
        tool.main()
    assert _tree(target) == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["tinfoil-v3"]


def test_the_source_installs_tool_puts_it_in_place_only_once_it_verifies(tmp_path, monkeypatch):
    """tools/install_tinfoil_v3.py: pip into a folder beside, the recorded
    document verified with it, then in place of the old one. A folder that
    doesn't verify leaves the old one as it was."""
    import importlib.util
    import subprocess

    spec = importlib.util.spec_from_file_location(
        "install_v3", ROOT / "tools" / "install_tinfoil_v3.py"
    )
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    target = tmp_path / "data" / "tinfoil-v3"
    (target / "tinfoil").mkdir(parents=True)
    (target / "tinfoil" / "old.py").write_text("the install before", encoding="utf-8")
    (target / "tinfoil-0.16.0.dist-info").mkdir()
    made: list[list[str]] = []

    def pip(command, **kwargs):
        made.append(command)
        fresh = Path(command[command.index("--target") + 1])
        fresh.mkdir(parents=True, exist_ok=True)  # made for the run, as pip's target
        (fresh / "tinfoil").mkdir()
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", pip)
    monkeypatch.setattr(sys, "argv", ["install_tinfoil_v3.py", "--folder", str(target)])
    with pytest.raises(SystemExit, match="isn't right"):
        tool.main()
    assert (target / "tinfoil" / "old.py").exists()
    assert [p.name for p in target.parent.iterdir()] == ["tinfoil-v3"], "nothing of its own left"
    [command] = made
    assert command[1:4] == ["-m", "pip", "install"]
    for flag in ("--no-deps", "--require-hashes", "--only-binary=:all:", "--isolated"):
        assert flag in command
    assert command[-1] == str(APPIMAGE / "tinfoil-v3.lock")
    source = textwrap.dedent((ROOT / "tools" / "install_tinfoil_v3.py").read_text("utf-8"))
    assert "tinfoil_v3.verify(" in source and "at=" in source
