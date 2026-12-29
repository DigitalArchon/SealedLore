"""Nothing waits without a limit, and quitting always ends the app.

The rule for every public DA app (Nov 2026): nothing that can wait goes on
the GUI thread without a short, fixed limit; every wait has one; a Stop or a
Close gives control back within seconds, letting go of what can't be ended,
whose results are then neither used nor saved; and quitting ends the
process, whatever is still at work. These are the engine's and the
storage's parts; tests/test_never_freeze_gui.py has the window's.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from sealedlore import threads
from sealedlore.threads import Stopped, thread_pool

SRC = Path(__file__).resolve().parents[1] / "src"


def _run_python(code: str, *, timeout: float = 60.0, env: dict | None = None) -> str:
    """`code` in a Python of its own, which must end by itself in `timeout`
    seconds; what it printed."""
    environment = {
        **os.environ,
        "PYTHONPATH": str(SRC),
        "QT_QPA_PLATFORM": "offscreen",
        **(env or {}),
    }
    try:
        done = subprocess.run(
            [sys.executable, "-c", textwrap.dedent(code)],
            capture_output=True,
            text=True,
            timeout=timeout,
            env=environment,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired as exc:
        raise AssertionError(f"the process didn't end within {timeout:g} s") from exc
    assert done.returncode == 0, done.stderr
    return done.stdout


# --- pools of daemon threads ------------------------------------------------------------


def _ended(before: int, within: float = 5.0) -> bool:
    """Whether the pool threads a test let go of have ended (counted back down to
    `before`): left still ending, they were counted by the next test (one run in
    five on Fedora 44, Dec 2 2026)."""
    deadline = time.monotonic() + within
    while threads.alive() > before and time.monotonic() < deadline:
        time.sleep(0.01)
    return threads.alive() <= before


def test_a_pool_left_by_an_exception_waits_for_nothing():
    gate = threading.Event()
    before = threads.alive()
    began = time.monotonic()
    with pytest.raises(RuntimeError, match="given up"):
        with thread_pool(2) as pool:
            pool.submit(gate.wait, 30)
            raise RuntimeError("given up")
    assert time.monotonic() - began < 2
    gate.set()
    assert _ended(before)


def test_a_pools_threads_are_daemons_and_counted_until_the_last_ends():
    gate = threading.Event()
    seen: list[bool] = []
    before = threads.alive()
    with pytest.raises(RuntimeError):
        with thread_pool(1) as pool:
            pool.submit(lambda: seen.append(threading.current_thread().daemon) or gate.wait(30))
            deadline = time.monotonic() + 5
            while not seen and time.monotonic() < deadline:
                time.sleep(0.01)
            raise RuntimeError("left")
    assert seen == [True]
    assert threads.alive() == before + 1, "a pool let go of is counted while its thread works"
    gate.set()
    assert _ended(before) and threads.alive() == before
    threads.resume_collector()


def test_a_stopped_map_gives_up_the_wait():
    gate = threading.Event()
    stop = threading.Event()
    before = threads.alive()
    threading.Timer(0.2, stop.set).start()
    began = time.monotonic()
    with pytest.raises(Stopped):
        with thread_pool(2) as pool:
            list(pool.map(lambda _: gate.wait(30), range(2), stopped=stop.is_set))
    assert time.monotonic() - began < 2
    gate.set()
    assert _ended(before)


def test_a_share_childs_pipes_are_closed_once_it_has_ended(tmp_path):
    """A write the child refused left its stdin pipe open with unsent bytes,
    and the collector closed it later with a BrokenPipeError printed (the
    3.5.0b5 lab round, four of five suites); its output pipes were left even
    when it succeeded."""
    import gc
    import warnings

    from sealedlore.storage import disk

    blocker = tmp_path / "blocker"
    blocker.write_text("a file, not a folder", encoding="utf-8")
    kept = tmp_path / "kept.bin"
    kept.write_bytes(b"kept")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", ResourceWarning)
        with pytest.raises(OSError):
            disk._child("write", blocker / "x.bin", data=b"x" * (8 << 20))
        assert disk._child("read", kept, "100") == b"kept"
        # The streaming writer (exports), refused and whole.
        with pytest.raises(OSError):
            with disk.writing(blocker / "y.bin") as stream:
                stream.write(b"x" * (8 << 20))
        with disk.writing(tmp_path / "whole.bin") as stream:
            stream.write(b"whole")
        assert (tmp_path / "whole.bin").read_bytes() == b"whole"
        deadline = time.monotonic() + 5
        while any(t.name in ("share-write", "share-feed") for t in threading.enumerate()):
            assert time.monotonic() < deadline, "the writing thread ended"
            time.sleep(0.01)
        gc.collect()
    assert not [w for w in caught if "unclosed file" in str(w.message)], [
        str(w.message) for w in caught
    ]


def test_a_calls_own_timeout_is_its_failure_not_the_waits():
    """A socket's timeout is a TimeoutError, as a future's wait is: taken for
    the wait's, a stoppable map waited for good."""

    def times_out(_):
        raise TimeoutError("the socket's")

    with pytest.raises(TimeoutError, match="the socket's"):
        with thread_pool(1) as pool:
            list(pool.map(times_out, [1], stopped=lambda: False))


def test_a_process_ends_with_a_pools_thread_still_at_work():
    """A ThreadPoolExecutor's threads are joined as Python ends, however the
    pool was shut down: the window had gone, and the process stayed."""
    printed = _run_python(
        """
        import threading
        from sealedlore.threads import thread_pool

        forever = threading.Event()
        try:
            with thread_pool(2) as pool:
                pool.submit(forever.wait)
                raise RuntimeError("stopped")
        except RuntimeError:
            pass
        print("left")
        """,
        timeout=30,
    )
    assert printed.strip() == "left"


# --- the keychain -----------------------------------------------------------------------


class _Silent:
    """A keychain that asks for its password and gets no answer until
    `answer` is set (keyring's unlock prompt, which waits for good)."""

    priority = 5

    def __init__(self, inner) -> None:
        self.inner = inner
        self.answer = threading.Event()
        self.asked: list[str] = []
        self.silent = {"get_password", "set_password", "delete_password"}

    def _wait(self, what: str) -> None:
        self.asked.append(what)
        if what in self.silent:
            self.answer.wait(30)

    def get_password(self, service, name):
        self._wait("get_password")
        return self.inner.get_password(service, name)

    def set_password(self, service, name, value):
        self._wait("set_password")
        self.inner.set_password(service, name, value)

    def delete_password(self, service, name):
        self._wait("delete_password")
        self.inner.delete_password(service, name)


@pytest.fixture
def silent_keychain(memory_keychain, monkeypatch):
    from sealedlore.storage import keychain

    monkeypatch.setattr(keychain, "ANSWER_SECONDS", 0.3)
    silent = _Silent(memory_keychain)
    keychain.use_backend(silent)
    yield silent
    silent.answer.set()
    deadline = time.monotonic() + 5
    while keychain._asker is not None and time.monotonic() < deadline:
        time.sleep(0.01)


def _keyed_config():
    from sealedlore.models.config import Config, ProviderConfig

    return Config(
        providers=[
            ProviderConfig(name="default", base_url="https://nano-gpt.com/api/v1", api_key="sk-1")
        ],
        active_provider_name="default",
    )


def test_a_keychain_that_doesnt_answer_is_given_up_on_and_then_not_waited_for(silent_keychain):
    from sealedlore.storage import keychain

    began = time.monotonic()
    with pytest.raises(keychain.KeychainError, match="didn't answer"):
        keychain.read("provider:default", None)
    assert time.monotonic() - began < 1.5
    # Still waiting for its password: the next call doesn't wait behind it.
    began = time.monotonic()
    with pytest.raises(keychain.NotAnswering):
        keychain.read("embeddings", None)
    assert time.monotonic() - began < 0.2
    assert silent_keychain.asked == ["get_password"], "nothing more was put to it"
    # Answered at last: it is asked again as before, and what the call given
    # up brought is never used.
    silent_keychain.answer.set()
    deadline = time.monotonic() + 5
    while keychain._current is not None and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not keychain.known("provider:default", None)
    silent_keychain.silent.clear()
    assert keychain.read("embeddings", None) is None


def test_settings_load_with_a_silent_keychain_and_lose_no_key(silent_keychain, tmp_path):
    """Before the window shows, the keys are read: a keychain waiting for its
    password held the app off the screen for good."""
    from sealedlore.storage import keychain
    from sealedlore.storage.repository import load_config_or_recover, save_config

    silent_keychain.silent.clear()
    save_config(_keyed_config(), root=tmp_path)
    keychain.forget()
    silent_keychain.silent.add("get_password")
    began = time.monotonic()
    config, notice = load_config_or_recover(root=tmp_path)
    assert time.monotonic() - began < 1.5
    assert config.providers[0].api_key == ""
    assert "didn't answer" in notice and "Unlock it" in notice
    # Saved meanwhile: the key stays listed and in the keychain.
    save_config(config, root=tmp_path)
    assert "provider:default" in config.keychain_slots
    assert ("SealedLore", keychain.account("provider:default", tmp_path)) in (
        silent_keychain.inner.store
    )


class _Prompting(_Silent):
    """keyring's Secret Service backend over a collection that is `locked`:
    any call then raises the desktop's unlock prompt (`prompts`), which stays
    up, queued behind the others, after the app has given up on it and quit
    (KDE Wallet, GNOME Keyring), and waits for its password (`answer`).
    keychain._state, standing in for the Locked property, says what `locked`
    is (the `prompting` fixture): neither prompts."""

    def __init__(self, inner) -> None:
        super().__init__(inner)
        self.silent = set()
        self.locked = True
        self.prompts: list[str] = []

    def _wait(self, what: str) -> None:
        self.asked.append(what)
        if self.locked:
            self.prompts.append(what)
            self.answer.wait(30)
            self.locked = False


@pytest.fixture
def prompting(memory_keychain, monkeypatch):
    from sealedlore.storage import keychain

    monkeypatch.setattr(keychain, "ANSWER_SECONDS", 0.3)
    ring = _Prompting(memory_keychain)
    keychain.use_backend(ring)
    monkeypatch.setattr(
        keychain,
        "_state",
        lambda b: (
            (keychain.LOCKED if b.locked else keychain.OPEN) if b is ring else keychain.UNKNOWN
        ),
    )
    yield ring
    ring.answer.set()
    deadline = time.monotonic() + 5
    while keychain._asker is not None and time.monotonic() < deadline:
        time.sleep(0.01)


def test_the_start_and_the_saves_after_it_raise_no_unlock_prompt(prompting, tmp_path):
    """The start read the keys, and a read of a locked KDE Wallet raised its
    unlock prompt, which stayed after the app had given up on it and quit: one
    for every start, one after another. Nor does the move of an older file's
    keys, a save made by itself once the window is up."""
    from sealedlore.storage import keychain
    from sealedlore.storage.repository import load_config_or_recover, save_config

    prompting.locked = False
    save_config(_keyed_config(), root=tmp_path)
    keychain.forget()
    prompting.locked, prompting.prompts = True, []
    began = time.monotonic()
    config, notice = load_config_or_recover(root=tmp_path)
    assert time.monotonic() - began < 0.3 and prompting.prompts == []
    assert config.providers[0].api_key == ""
    assert "which is locked, so they couldn't be read: Unlock keychain… asks" in notice
    config.providers[0].api_key = "sk-typed-elsewhere"
    save_config(config, root=tmp_path)  # a save after anything but Settings
    assert prompting.prompts == []
    assert keychain.last_problem == "the keychain refused the key (it is locked)"


def test_settings_saved_asks_for_the_password_once(prompting, tmp_path):
    from sealedlore.storage import keychain
    from sealedlore.storage.repository import save_config

    config = _keyed_config()
    began = time.monotonic()
    with keychain.users_own():  # as Settings' Save, and a command in a terminal
        save_config(config, root=tmp_path)
        assert keychain.last_problem and "asks for its password" in keychain.last_problem
        with pytest.raises(keychain.Unlocking):
            keychain.read("embeddings", tmp_path)
    assert time.monotonic() - began < 1 and prompting.prompts == ["set_password"], "never a second"
    prompting.answer.set()  # its password given
    deadline = time.monotonic() + 5
    while keychain._current is not None and time.monotonic() < deadline:
        time.sleep(0.01)
    keychain.try_again()
    save_config(config, root=tmp_path)
    assert "provider:default" in config.keychain_slots and keychain.last_problem is None


def test_whether_the_keychain_is_locked_is_asked_without_unlocking_it(monkeypatch):
    # The Secret Service (GNOME Keyring, KWallet) is Linux's: secretstorage isn't
    # installed on Windows (the 3.5.0b5 lab round on Windows 11).
    secretstorage = pytest.importorskip("secretstorage")
    from keyring.backends import SecretService
    from secretstorage.exceptions import ItemNotFoundException

    from sealedlore.storage import keychain

    asked = []

    class Bus:
        def close(self):
            asked.append("closed")

    class Collection:
        locked = True

        def __init__(self, bus, path):
            asked.append(path)
            if path == "/gone":
                raise ItemNotFoundException("No such object")

        def is_locked(self):
            return Collection.locked

        def unlock(self):
            raise AssertionError("never asked to unlock")

    monkeypatch.setattr(secretstorage, "dbus_init", Bus)
    monkeypatch.setattr(secretstorage, "Collection", Collection)
    backend = SecretService.Keyring()
    assert keychain._state(backend) == keychain.LOCKED
    assert asked == [keychain.DEFAULT_COLLECTION, "closed"]
    Collection.locked = False
    assert keychain._state(backend) == keychain.OPEN
    backend.preferred_collection = "/gone"
    assert keychain._state(backend) == keychain.NONE
    asked.clear()
    assert keychain._state(_Silent(None)) == keychain.UNKNOWN and asked == []


def test_a_write_it_didnt_answer_is_not_asked_again_at_every_save(silent_keychain, tmp_path):
    """The window saves after nearly everything: each save waited on the
    keychain's prompt again."""
    import json

    from sealedlore.storage import keychain
    from sealedlore.storage.repository import save_config

    def written() -> dict:
        return json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))

    config = _keyed_config()
    began = time.monotonic()
    save_config(config, root=tmp_path)
    assert time.monotonic() - began < 1.5
    assert written()["providers"][0]["api_key"] == "sk-1", "kept in the file this time"
    assert "didn't answer" in keychain.last_problem
    asked = len(silent_keychain.asked)
    began = time.monotonic()
    for _ in range(3):
        save_config(config, root=tmp_path)
    assert time.monotonic() - began < 0.5
    assert len(silent_keychain.asked) == asked, "nothing more was put to it"
    # Unlocked at last: the next save moves the key out of the file.
    silent_keychain.silent.clear()
    silent_keychain.answer.set()
    deadline = time.monotonic() + 5
    while keychain._current is not None and time.monotonic() < deadline:
        time.sleep(0.01)
    save_config(config, root=tmp_path)
    assert written()["providers"][0]["api_key"] == ""
    assert written()["keychain_slots"] == ["provider:default"]


def test_a_refused_write_is_not_asked_again_until_it_answers(memory_keychain, tmp_path):
    from sealedlore.storage import keychain
    from sealedlore.storage.repository import save_config

    asked: list[str] = []

    def refuse(*args):
        asked.append("set")
        raise RuntimeError("Prompt dismissed")

    memory_keychain.set_password = refuse
    config = _keyed_config()
    for _ in range(4):
        save_config(config, root=tmp_path)
        assert "Prompt dismissed" in keychain.last_problem
    assert asked == ["set"]
    # Settings saved: asked once more.
    keychain.try_again()
    save_config(config, root=tmp_path)
    assert asked == ["set", "set"]


# --- tiktoken's vocabulary --------------------------------------------------------------


class _Encoding:
    def encode(self, text: str, **_options) -> list[int]:
        return list(range(len(text.split())))


@pytest.fixture
def stuck_vocabulary(monkeypatch):
    """A vocabulary whose load doesn't come (tiktoken's download, with no
    timeout, under its registry's lock) until `gate` is set."""
    from sealedlore.engine import tokens

    gate = threading.Event()
    monkeypatch.setattr(tokens, "_vocabularies", {})
    monkeypatch.setattr(tokens, "WAIT_SECONDS", 0.2)
    monkeypatch.setattr(tokens, "_load_encoding", lambda name: gate.wait(30) and _Encoding())
    yield gate
    gate.set()


def test_counting_waits_for_the_vocabulary_only_a_moment(stuck_vocabulary):
    """A story opened while it downloaded waited on the window's thread for
    as long as the download took."""
    from sealedlore.engine.tokens import TokenEstimator, fallback_counter

    estimator = TokenEstimator()
    began = time.monotonic()
    assert estimator.raw_count("one two three four five") == fallback_counter(
        "one two three four five"
    )
    assert time.monotonic() - began < 1.0
    began = time.monotonic()
    assert estimator.is_approximate
    estimator.raw_count("and again")
    assert time.monotonic() - began < 0.1, "waited for once, not at every count"
    stuck_vocabulary.set()
    deadline = time.monotonic() + 5
    while estimator.is_approximate and time.monotonic() < deadline:
        time.sleep(0.01)
    assert estimator.raw_count("one two three") == 3


def test_a_correction_learned_while_counting_by_characters_is_never_saved(
    stuck_vocabulary, tmp_path, story, cast
):
    """Learned against the character count and saved, a factor skewed every
    exact count after it, in every later run."""
    from sealedlore.engine.prompt import TurnRequest
    from sealedlore.engine.session import StorySession
    from sealedlore.engine.tokens import TokenEstimator
    from sealedlore.models.config import Config
    from sealedlore.models.node import Usage
    from sealedlore.providers.mock import MockChatProvider
    from sealedlore.storage.repository import StoryBundle, load_config, save_story_bundle

    story.defaults.main_model = "some/model"
    bundle = StoryBundle(story=story, cast=cast)
    save_story_bundle(bundle, root=tmp_path)
    config = Config()
    estimator = TokenEstimator(factors=config.token_correction_factors)
    session = StorySession(
        bundle,
        config,
        MockChatProvider(["The door gives."], usage=Usage(prompt_tokens=5_000)),
        root=tmp_path,
        estimator=estimator,
    )
    turn = TurnRequest(
        speaker_id="char-serrik", user_text="I push.", controlled_character_id="char-serrik"
    )
    list(session.send(turn))
    assert session.last_prompt.rough
    assert estimator.factor_for("some/model", rough=True) > 1.0, "learned, for this run's counts"
    assert estimator.factor_for("some/model") == 1.0
    assert config.token_correction_factors == {}
    assert load_config(root=tmp_path).token_correction_factors == {}


def test_the_vocabulary_is_fetched_within_a_limit_and_checked(tmp_path, monkeypatch):
    import hashlib

    import httpx

    from sealedlore.engine import tokens

    fetch = tokens.fetch_vocabulary.real
    body = b"vocabulary " * 100
    sha = hashlib.sha256(body).hexdigest()
    url = "https://vocab.example/o200k_base.tiktoken"

    def client(handler) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(handler))

    target = tmp_path / "cache" / "file"
    fetch(url, sha, target, client=client(lambda request: httpx.Response(200, content=body)))
    assert target.read_bytes() == body
    with pytest.raises(OSError, match="sha256"):
        fetch(
            url,
            "0" * 64,
            tmp_path / "other",
            client=client(lambda r: httpx.Response(200, content=body)),
        )
    assert not (tmp_path / "other").exists()
    with pytest.raises(OSError, match="HTTP 404"):
        fetch(url, sha, tmp_path / "other", client=client(lambda r: httpx.Response(404)))

    class Trickle(httpx.SyncByteStream):
        def __iter__(self):
            while True:
                time.sleep(0.05)
                yield b"x"

    monkeypatch.setattr(tokens, "FETCH_SECONDS", 0.3)
    began = time.monotonic()
    with pytest.raises(OSError, match="within"):
        fetch(
            url,
            sha,
            tmp_path / "other",
            client=client(lambda r: httpx.Response(200, stream=Trickle())),
        )
    assert time.monotonic() - began < 2


def test_the_vocabulary_is_never_fetched_in_the_clear(tmp_path):
    """Global rule 2: https only. Given a plain http address, the fetch sent
    a request to it (Windows 11 lab, Nov 29 2026: the server answered 400)."""
    import httpx

    from sealedlore.engine import tokens

    fetch = tokens.fetch_vocabulary.real
    sent: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(str(request.url))
        return httpx.Response(200, content=b"x")

    for address in (
        "http://openaipublic.blob.core.windows.net/encodings/o200k_base.tiktoken",
        "HTTP://vocab.example/x",
        "ftp://vocab.example/x",
        "vocab.example/x",
    ):
        with pytest.raises(OSError, match="https"):
            fetch(
                address,
                "0" * 64,
                tmp_path / "v",
                client=httpx.Client(transport=httpx.MockTransport(handler)),
            )
    assert sent == [], "nothing was sent"
    assert not (tmp_path / "v").exists()


def test_tiktoken_reads_the_vocabulary_from_where_it_is_fetched_to(tmp_path, monkeypatch):
    """Asked for one it hasn't got, tiktoken downloads it itself, with no
    limit: it must find ours where we put it."""
    import hashlib

    import tiktoken.load

    from sealedlore.engine import tokens

    monkeypatch.setenv("TIKTOKEN_CACHE_DIR", str(tmp_path))
    url = "https://vocab.example/o200k_base.tiktoken"
    body = b"what we fetched"
    tokens.cache_path(url).write_bytes(body)

    def never(blobpath):
        raise AssertionError("tiktoken fetched it itself")

    monkeypatch.setattr(tiktoken.load, "read_file", never)
    assert tiktoken.load.read_file_cached(url, hashlib.sha256(body).hexdigest()) == body
    monkeypatch.setenv("TIKTOKEN_CACHE_DIR", "")
    assert tokens.cache_path(url) is None, "no cache: never asked of tiktoken"


def test_the_vocabulary_is_the_one_tiktoken_names():
    from pathlib import Path as _Path

    openai_public = pytest.importorskip("tiktoken_ext.openai_public")
    from sealedlore.engine.tokens import DEFAULT_ENCODING, VOCABULARIES

    url, sha = VOCABULARIES[DEFAULT_ENCODING]
    source = _Path(openai_public.__file__).read_text(encoding="utf-8")
    assert f'"{url}",\n        expected_hash="{sha}"' in source


# --- attestations a Stop reaches --------------------------------------------------------


def _in_thread(work):
    """`work()` on a thread: (the thread, what it returned or raised)."""
    outcome: dict = {}

    def run():
        try:
            outcome["value"] = work()
        except BaseException as exc:  # noqa: BLE001 - looked at by the test
            outcome["error"] = exc

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, outcome


def test_a_private_mode_attestation_has_a_deadline_and_a_stop_ends_its_wait(monkeypatch):
    """It ran under the lock every client of the endpoint shares, with no
    deadline, before any socket a Stop could shut: a background chapter
    attesting held the author's turn, and Stop couldn't reach it."""
    from sealedlore.models.config import ProviderConfig
    from sealedlore.providers import sealed_ehbp
    from sealedlore.providers.base import ProviderError, StreamCancelled
    from sealedlore.providers.private_mode import PrivateModeProvider
    from sealedlore.providers.sealed_ehbp import Enclave
    from sealedlore.providers.tee import TIMED_OUT, unreached
    from tests.test_private_mode import FakeEnclave, record

    gate = threading.Event()
    calls: list[str] = []
    fake = FakeEnclave()

    def verifier(relay, secret):
        calls.append(relay)
        gate.wait(30)
        return record(fake)

    config = ProviderConfig(name="NanoGPT", base_url="https://nano-gpt.com/api/v1", api_key="k")
    enclave = Enclave("https://nano-gpt.com/api/v1/private/tinfoil", verifier=verifier)
    turn = PrivateModeProvider(config, enclave=enclave)
    chapter = turn.detached()
    background, _ = _in_thread(chapter.attest)  # a background chapter attesting
    waiting, outcome = _in_thread(turn.attest)  # the author's turn, waiting behind it
    time.sleep(0.2)
    began = time.monotonic()
    turn.cancel()
    waiting.join(2)
    assert not waiting.is_alive() and time.monotonic() - began < 1
    assert isinstance(outcome.get("error"), StreamCancelled)
    gate.set()
    background.join(5)
    assert calls == ["https://nano-gpt.com/api/v1/private/tinfoil"], "attested once for both"

    # Past its deadline: given up, said as a timeout, and its result never used.
    gate.clear()
    calls.clear()
    monkeypatch.setattr(sealed_ehbp, "ATTEMPT_SECONDS", 0.3)
    late = Enclave("https://nano-gpt.com/api/v1/private/tinfoil", verifier=verifier)
    with pytest.raises(ProviderError, match="wasn't attested within") as given_up:
        late.current()
    assert unreached(given_up.value) == TIMED_OUT
    gate.set()
    time.sleep(0.1)
    assert late.attestation is None
    late.current()
    assert len(calls) == 2, "attested anew, the late one let go of"


class _SilentServer:
    """A server on this computer that takes connections and never answers."""

    def __init__(self) -> None:
        import socket

        self.server = socket.socket()
        self.server.bind(("127.0.0.1", 0))
        self.server.listen()
        self.port = self.server.getsockname()[1]
        self.accepted = threading.Event()
        self.held: list = []
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                connection, _ = self.server.accept()
            except OSError:
                return
            self.held.append(connection)
            self.accepted.set()

    def close(self) -> None:
        for connection in self.held:
            connection.close()
        self.server.close()


def test_a_stop_shuts_the_private_mode_check_down_at_once():
    """nano-gpt's check before a sealed request waited out its own timeout:
    no Stop reached its socket."""
    import httpx

    from sealedlore.models.config import ProviderConfig
    from sealedlore.providers.base import ChatRequest, StreamCancelled
    from sealedlore.providers.private_mode import PrivateModeProvider
    from sealedlore.providers.sealed_ehbp import Enclave
    from tests.test_private_mode import FakeEnclave, record

    silent = _SilentServer()

    class Here(httpx.HTTPTransport):
        def handle_request(self, request):
            request.url = request.url.copy_with(scheme="http", host="127.0.0.1", port=silent.port)
            return super().handle_request(request)

    fake = FakeEnclave()
    provider = PrivateModeProvider(
        ProviderConfig(name="NanoGPT", base_url="https://nano-gpt.com/api/v1", api_key="k"),
        enclave=Enclave(
            "https://nano-gpt.com/api/v1/private/tinfoil", verifier=lambda *a: record(fake)
        ),
        preflight_client=httpx.Client(transport=Here(), timeout=30),
    )
    request = ChatRequest(model="private/glm-5-3", messages=[])
    thread, outcome = _in_thread(lambda: list(provider.stream(request)))
    try:
        assert silent.accepted.wait(10)
        began = time.monotonic()
        provider.cancel()
        thread.join(5)
        assert not thread.is_alive() and time.monotonic() - began < 2
        assert isinstance(outcome.get("error"), StreamCancelled)
    finally:
        silent.close()


def test_a_stop_ends_the_wait_for_another_requests_chutes_attestation():
    from sealedlore.providers.base import StreamCancelled
    from tests.test_chutes_provider import FakeChutes, provider

    chutes = provider(FakeChutes())
    chutes.state.attesting.acquire()  # a sibling attesting
    try:
        thread, outcome = _in_thread(lambda: chutes._attesting("m").__enter__())
        time.sleep(0.2)
        began = time.monotonic()
        chutes.cancel()
        thread.join(2)
        assert not thread.is_alive() and time.monotonic() - began < 1
        assert isinstance(outcome.get("error"), StreamCancelled)
    finally:
        chutes.state.attesting.release()


def test_a_stop_ends_the_wait_for_a_tee_models_attestation_and_keeps_nothing(tmp_path):
    """Attested again every fifteen minutes on the request's thread, up to
    three minutes that Stop couldn't reach."""
    import httpx

    from sealedlore.providers.base import StreamCancelled
    from sealedlore.providers.tee import REATTEST_SECONDS, TeeClient
    from tests.test_private import _attestation, build, enter

    session, _main, _held = build(tmp_path)
    enter(session)
    gate = threading.Event()
    clock = [1000.0]
    attested: list = []

    class Client(TeeClient):
        def _attest(inner):
            if attested:
                while not gate.wait(0.02):
                    inner._left()  # where an attestation looks for its Stop
            attested.append(1)
            return _attestation()

    tee = Client(
        "https://nano-gpt.com/api/v1",
        "k",
        "TEE/x",
        client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(404))),
        clock=lambda: clock[0],
    )
    tee.attest()
    session.private_tee = tee
    clock[0] += REATTEST_SECONDS
    thread, outcome = _in_thread(lambda: session._attest_again(tee))
    time.sleep(0.2)
    began = time.monotonic()
    session.private_provider.cancel()
    thread.join(2)
    assert not thread.is_alive() and time.monotonic() - began < 1
    assert isinstance(outcome.get("error"), StreamCancelled)
    # The attestation ends at its next step, and nothing it found is kept.
    session.private_provider.reset_cancel()  # the next job
    deadline = time.monotonic() + 5
    while session.tee_attesting and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not session.tee_attesting and session.tee_block is None
    assert tee.due(), "still to be attested: the one let go of left nothing"
    assert session.take_reattestation() is None
    gate.set()


def test_an_attestation_that_timed_out_is_said_so_not_as_refused(tmp_path):
    from sealedlore.engine.attestation_check import _refused
    from sealedlore.providers.base import ProviderError
    from sealedlore.providers.tee import REATTEST_SECONDS, TIMED_OUT, TeeRefused
    from tests.test_private import AttestedTee, build, enter, play, turn

    timed_out = TeeRefused("TEE/x's attestation wasn't done within 3 minutes")
    timed_out.unreached = TIMED_OUT
    session, _main, held = build(tmp_path)
    enter(session)
    clock = [1000.0]
    AttestedTee(session, clock, [_attestation_for_test(), timed_out])
    clock[0] += REATTEST_SECONDS
    with pytest.raises(TeeRefused, match="timed out"):
        play(session, turn(held, "Two."))
    assert session.tee_block.startswith("The attestation timed out: ")
    assert session.take_reattestation()[0] == "timed out"

    # Test attestation: a network that failed is no refusal of the enclave's.
    import httpx

    unreachable = ProviderError("the private model's enclave couldn't be attested: no route")
    unreachable.__cause__ = httpx.ConnectError("no route to host")
    assert _refused(unreachable).outcome == "error"
    assert _refused(timed_out).headline.startswith("The check timed out")
    assert _refused(TeeRefused("Intel has revoked it")).outcome == "refused"


def _attestation_for_test():
    from tests.test_private import _attestation

    return _attestation()


# --- background jobs ----------------------------------------------------------------------


class _Stalled:
    """A detached client whose calls never come back until cancelled (an
    endpoint that stalls, trickling, inside each read's timeout)."""

    def __init__(self) -> None:
        self.cancelled = threading.Event()
        self.closed = False

    def complete(self, request):
        from sealedlore.providers.base import StreamCancelled

        self.cancelled.wait(30)
        raise StreamCancelled()

    def cancel(self) -> None:
        self.cancelled.set()

    def build_payload(self, request):
        return {"model": request.model}

    def close(self) -> None:
        self.closed = True


def test_a_background_call_has_a_limit(monkeypatch):
    from sealedlore.engine import background
    from sealedlore.providers.base import ChatRequest, ProviderError

    stalled = _Stalled()
    began = time.monotonic()
    with pytest.raises(ProviderError, match="no reply within"):
        background.complete_within(stalled, ChatRequest(model="m", messages=[]), 0.2)
    assert stalled.cancelled.is_set() and time.monotonic() - began < 1.5


def test_a_stalled_background_job_ends_and_frees_its_slot(monkeypatch, tmp_path, story, cast):
    """Its slot stayed taken until the story was closed: nothing else of its
    kind could start meanwhile."""
    from sealedlore.engine import background
    from sealedlore.engine.session import StorySession
    from sealedlore.engine.tokens import TokenEstimator, fallback_counter
    from sealedlore.models.config import Config
    from sealedlore.providers.mock import MockChatProvider
    from sealedlore.storage.repository import StoryBundle

    monkeypatch.setattr(background, "CALL_SECONDS", 0.3)

    class Detaching(MockChatProvider):
        def detached(self):
            return _Stalled()

    session = StorySession(
        StoryBundle(story=story, cast=cast),
        Config(),
        Detaching(["ok"]),
        root=tmp_path,
        estimator=TokenEstimator(counter=fallback_counter),
    )
    assert session.start_condensing([cast[0]])
    job = session._condense_job
    assert job.done.wait(5)
    assert "no reply within" in job.items[0].error
    session.adopt_condensed()
    assert session._condense_job is None, "free for the next"


def test_closing_a_story_waits_for_its_background_jobs_together_and_stops_the_rest(
    tmp_path, story, cast
):
    """Five seconds for each job in turn, on the window's thread: some 25 at
    quit, and what was still out went on."""
    from sealedlore.engine.session import CLOSE_WAIT_SECONDS, StorySession
    from sealedlore.engine.session_archival import _ArchiveJob
    from sealedlore.engine.session_cast import _CondenseJob
    from sealedlore.engine.session_merge import _MergeJob
    from sealedlore.engine.session_rebuild import _RebuildJob
    from sealedlore.engine.tokens import TokenEstimator, fallback_counter
    from sealedlore.models.config import Config
    from sealedlore.providers.base import ChatRequest
    from sealedlore.providers.mock import MockChatProvider
    from sealedlore.storage.repository import StoryBundle

    session = StorySession(
        StoryBundle(story=story, cast=cast),
        Config(),
        MockChatProvider(["ok"]),
        root=tmp_path,
        estimator=TokenEstimator(counter=fallback_counter),
    )
    clients = [_Stalled() for _ in range(4)]
    request = ChatRequest(model="m", messages=[])
    session._archive_job = _ArchiveJob(chapters=[], scan=None, clients=[clients[0]])
    session._merge_job = _MergeJob(
        run_ids=[], contents=[], request=request, model="m", clients=[clients[1]]
    )
    session._rebuild_job = _RebuildJob(items=[], clients=[clients[2]])
    session._condense_job = _CondenseJob(items=[], clients=[clients[3]])
    began = time.monotonic()
    session.close()
    assert time.monotonic() - began < CLOSE_WAIT_SECONDS + 1
    assert all(client.cancelled.is_set() for client in clients), "every call still out stopped"
    assert session._archive_job is None and session._merge_job is None


# --- embeddings and the lore pick ---------------------------------------------------------


def _embeddings_here(port: int):
    from sealedlore.models.config import EmbeddingProviderConfig
    from sealedlore.providers.embeddings import OpenAICompatibleEmbeddings

    return OpenAICompatibleEmbeddings(
        EmbeddingProviderConfig(base_url=f"http://127.0.0.1:{port}/v1", model="bge-m3")
    )


def test_a_stop_shuts_an_embedding_request_down_at_once():
    """Embeddings had no cancel: a turn embedding its query waited out the
    request's timeout, and a lorebook's embedding each request's."""
    from sealedlore.providers.base import StreamCancelled

    silent = _SilentServer()
    stop = threading.Event()
    backend = _embeddings_here(silent.port)
    thread, outcome = _in_thread(lambda: backend.embed(["a", "b"], stopped=stop.is_set))
    try:
        assert silent.accepted.wait(10)
        began = time.monotonic()
        stop.set()
        thread.join(5)
        assert not thread.is_alive() and time.monotonic() - began < 2
        assert isinstance(outcome.get("error"), StreamCancelled)
    finally:
        silent.close()
        backend.close()


def test_a_stop_ends_embedding_in_batches_with_what_was_done_kept(tmp_path, story, cast):
    from sealedlore.engine import session_recall
    from sealedlore.engine.session import StorySession
    from sealedlore.engine.session_recall import EmbeddingStopped
    from sealedlore.engine.tokens import TokenEstimator, fallback_counter
    from sealedlore.models.config import Config
    from sealedlore.providers.mock import MockChatProvider
    from sealedlore.storage.repository import StoryBundle

    silent = _SilentServer()
    session = StorySession(
        StoryBundle(story=story, cast=cast),
        Config(),
        MockChatProvider(["ok"]),
        root=tmp_path,
        estimator=TokenEstimator(counter=fallback_counter),
        embeddings=_embeddings_here(silent.port),
    )
    stop = threading.Event()
    texts = ["word " * session_recall.EMBED_BATCH_TOKENS for _ in range(4)]  # a batch each
    thread, outcome = _in_thread(lambda: session.embed_in_batches(texts, stopped=stop.is_set))
    try:
        assert silent.accepted.wait(10)
        began = time.monotonic()
        stop.set()
        thread.join(5)
        assert not thread.is_alive() and time.monotonic() - began < 2
        assert isinstance(outcome.get("error"), EmbeddingStopped)
        assert outcome["error"].vectors == {}
    finally:
        silent.close()


def test_a_stop_ends_the_wait_for_the_lore_pick(tmp_path, story, cast):
    """Waited for up to a minute after the passage, out of Stop's reach."""
    from types import SimpleNamespace

    from sealedlore.engine.session import StorySession
    from sealedlore.engine.tokens import TokenEstimator, fallback_counter
    from sealedlore.models.config import Config
    from sealedlore.models.node import Node
    from sealedlore.providers.mock import MockChatProvider
    from sealedlore.storage.repository import StoryBundle

    session = StorySession(
        StoryBundle(story=story, cast=cast),
        Config(),
        MockChatProvider(["ok"]),
        root=tmp_path,
        estimator=TokenEstimator(counter=fallback_counter),
    )
    gate = threading.Event()
    pick_thread = threading.Thread(target=gate.wait, args=(30,), daemon=True)
    pick_thread.start()
    pick = SimpleNamespace(
        thread=pick_thread,
        request=None,
        node=Node(kind="assistant", speaker_id="narrator", content="x"),
    )
    threading.Timer(0.2, session.provider.cancel).start()
    began = time.monotonic()
    list(session._finish_lore_pick(pick))
    assert time.monotonic() - began < 1.5
    gate.set()


# --- writes ---------------------------------------------------------------------------------


@pytest.fixture
def stuck_write(monkeypatch, tmp_path):
    """A write to `slow.json` that hangs as it is swapped in (a folder of the
    author's on a share that has gone, a disk that stalls in its fsync)."""
    from sealedlore.storage import atomic

    gate = threading.Event()
    inside = threading.Event()
    replacing = atomic.replace
    slow = tmp_path / "slow.json"

    def replace(source, target):
        if Path(target) == slow:
            inside.set()
            gate.wait(30)
        replacing(source, target)

    monkeypatch.setattr(atomic, "replace", replace)
    thread = threading.Thread(target=atomic.atomic_write_json, args=(slow, {"a": 1}), daemon=True)
    thread.start()
    assert inside.wait(5)
    yield slow
    gate.set()
    thread.join(5)


def test_a_write_that_hangs_holds_up_no_other_file(stuck_write, tmp_path):
    """One lock for every write of the app's, held through each fsync: a
    card exported to a share that had gone held the window's next save of
    config.json, on its thread."""
    from sealedlore.storage.atomic import append_jsonl, atomic_write_json

    began = time.monotonic()
    atomic_write_json(tmp_path / "config.json", {"b": 2})
    append_jsonl(tmp_path / "api_log.jsonl", {"c": 3})
    assert time.monotonic() - began < 1


def test_a_temp_file_being_written_is_never_swept(stuck_write, tmp_path):
    from sealedlore.storage.atomic import TEMP_SUFFIX, sweep_temps

    writing = [p for p in tmp_path.iterdir() if p.name.endswith(TEMP_SUFFIX)]
    assert writing, "the write under way has its temp file"
    sweep_temps(tmp_path)
    assert all(p.exists() for p in writing)


def test_a_thread_let_go_of_writes_nothing(tmp_path):
    from sealedlore import threads
    from sealedlore.storage.atomic import append_jsonl, atomic_write_bytes, atomic_write_json

    def late() -> None:
        threads.let_go_of(threading.get_ident())
        try:
            atomic_write_json(tmp_path / "story.json", {"late": True})
            atomic_write_bytes(tmp_path / "picture.png", b"png")
            append_jsonl(tmp_path / "api_log.jsonl", {"late": True})
        finally:
            threads.forget_let_go(threading.get_ident())

    thread = threading.Thread(target=late)
    thread.start()
    thread.join(5)
    assert list(tmp_path.iterdir()) == []
    atomic_write_json(tmp_path / "story.json", {"now": True})
    assert (tmp_path / "story.json").exists(), "only that thread's writes are dropped"


# --- files on a network share -------------------------------------------------------------

MOUNTINFO = """\
22 1 8:2 / / rw,relatime shared:1 - ext4 /dev/sda2 rw
40 22 0:41 / /mnt/nas rw,relatime shared:20 - cifs //nas/share rw,vers=3.1.1
41 22 0:42 / /media/usb rw,relatime shared:21 - fuseblk /dev/sdb1 rw
42 22 0:43 / /run/user/1000/gvfs rw,nosuid shared:22 - fuse.gvfsd-fuse gvfsd-fuse rw
43 22 0:44 / /mnt/with\\040space rw shared:23 - nfs4 nas:/export rw
"""


@pytest.mark.skipif(sys.platform == "win32", reason="Linux's mount table (Windows': the next test)")
def test_a_network_share_is_told_by_its_mount_never_by_asking_it():
    from sealedlore.storage import disk

    assert disk.remote("/mnt/nas/stories/backup.json", MOUNTINFO)
    assert disk.remote("/run/user/1000/gvfs/smb-share:server=nas/x.png", MOUNTINFO)
    assert disk.remote("/mnt/with space/plot.md", MOUNTINFO)
    assert not disk.remote("/home/me/plot.md", MOUNTINFO)
    assert not disk.remote("/media/usb/plot.md", MOUNTINFO), "a local disk through FUSE"
    assert not disk.remote("/mnt/nasty/x", MOUNTINFO), "a mount point's name, not its start"


def test_on_windows_a_unc_path_and_a_mapped_network_drive_are_shares(monkeypatch):
    import ctypes

    from sealedlore.storage import disk

    assert disk._remote_on_windows(r"\\nas\share\plot.md")
    assert disk._remote_on_windows("//nas/share/plot.md")
    assert disk._remote_on_windows(r"\\?\UNC\nas\share\plot.md")
    assert not disk._remote_on_windows(r"\\?\C:\Users\me\plot.md")
    kinds = {"Z:\\": 4, "C:\\": 3}

    class Kernel:
        @staticmethod
        def GetDriveTypeW(root):  # noqa: N802 - Windows' name
            return kinds[root]

    monkeypatch.setattr(ctypes, "windll", type("W", (), {"kernel32": Kernel})(), raising=False)
    assert disk._remote_on_windows(r"Z:\stories\plot.md")
    assert not disk._remote_on_windows(r"C:\Users\me\plot.md")


@pytest.fixture
def on_a_share(monkeypatch, tmp_path):
    """Everything under tmp_path taken as on a network share, so it goes
    through a Python of its own, as a real share's does."""
    from sealedlore.storage import disk

    monkeypatch.setattr(
        disk, "remote", lambda path, mountinfo=None: str(path).startswith(str(tmp_path))
    )
    monkeypatch.setattr(disk, "SHARE_SECONDS", 0.8)
    return tmp_path


def test_a_file_on_a_share_is_read_and_written_by_a_python_of_its_own(on_a_share):
    from sealedlore.storage import disk

    target = on_a_share / "sub" / "plot.md"
    disk.write_bytes(target, b"# Doomsville\n" * 1000)
    assert target.read_bytes() == b"# Doomsville\n" * 1000
    assert disk.read_bytes(target) == b"# Doomsville\n" * 1000
    with pytest.raises(OSError, match="larger"):
        disk.read_bytes(target, limit=10)
    with pytest.raises(OSError):
        disk.read_bytes(on_a_share / "none.md")
    assert disk.is_file(target) and not disk.is_file(on_a_share / "none.md")


@pytest.mark.skipif(sys.platform == "win32", reason="a FIFO stands in for the share")
def test_a_share_that_doesnt_answer_counts_as_gone_and_cancel_ends_the_wait(on_a_share):
    """Read in the app's own process, a file on a share that had gone waited
    for good: nothing could end the wait, not even quitting."""
    from sealedlore.storage import disk

    silent = on_a_share / "gone.json"
    os.mkfifo(silent)  # opened for reading, it waits for a writer that never comes
    began = time.monotonic()
    with pytest.raises(disk.ShareGone, match="didn't answer"):
        disk.read_bytes(silent)
    assert time.monotonic() - began < 0.8 + disk.END_SECONDS + 1
    cancel = threading.Event()
    threading.Timer(0.1, cancel.set).start()
    began = time.monotonic()
    with pytest.raises(disk.Cancelled):
        disk.read_bytes(silent, cancel=cancel)
    assert time.monotonic() - began < disk.END_SECONDS + 1
    assert disk.ask(silent, 0.5) is not None, "a look at it answers: it is there"


def test_a_backup_to_a_share_is_written_whole_or_not_at_all(on_a_share, story, cast):
    from sealedlore.storage import disk
    from sealedlore.storage.archive import read_archive, write_archive
    from sealedlore.storage.repository import StoryBundle

    target = on_a_share / "Doomsville.sealedlore.json"
    bundle = StoryBundle(story=story, cast=cast)
    write_archive(
        target,
        bundle,
        [{"id": "1", "kind": "x"}],
        {"images/a.png": b"png"},
        opened=lambda p: disk.writing(p),
    )
    read, log = read_archive(target)
    assert read.story.title == story.title and log == [{"id": "1", "kind": "x"}]
    before = target.read_bytes()
    cancel = threading.Event()
    with pytest.raises(disk.Cancelled):
        with disk.writing(target, cancel=cancel) as handle:
            handle.write(b"{half")
            cancel.set()
            time.sleep(0.3)
            handle.write(b"x" * (1 << 20))
    assert target.read_bytes() == before, "left as it was"


@pytest.mark.skipif(sys.platform == "win32", reason="a sleeping grandchild stands in for the share")
def test_a_backup_whose_writer_cant_be_ended_is_given_up_at_its_limit(on_a_share, monkeypatch):
    """Windows 11 lab, Nov 29 2026: a backup written to a share cut a moment
    before said it had gone only after 20 seconds, not ten. The venv's
    python.exe is a launcher that starts the real Python as a process of its
    own, which inherits the pipe; ending the launcher left that one waiting on
    the share with the pipe open, so the write into it waited as long as the
    share did. Here a process the child starts holds the pipe the same way."""
    from sealedlore.storage import disk

    monkeypatch.setattr(
        disk,
        "_CHILD",
        "import subprocess, sys, time\n"
        "subprocess.Popen([sys.executable, '-I', '-S', '-c', 'import time; time.sleep(6)'])\n"
        "time.sleep(6)\n",
    )
    began = time.monotonic()
    with pytest.raises(disk.ShareGone):
        with disk.writing(on_a_share / "b.json") as handle:
            for _ in range(256):
                handle.write(b"x" * (1 << 16))  # more than any pipe holds
    assert time.monotonic() - began < 0.8 + disk.END_SECONDS + 2


def _child_here(monkeypatch, *argv: str, names: dict | None = None) -> tuple[object, bytes, str]:
    """storage/disk.py's child code run in this process (to see what it
    asks of the system): its exit code, what it printed, what it said."""
    import io

    from sealedlore.storage import disk

    out, err = io.BytesIO(), io.StringIO()
    monkeypatch.setattr(sys, "argv", ["-c", *argv])
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(out))
    monkeypatch.setattr(sys, "stderr", err)
    code: object = 0
    try:
        exec(disk._CHILD, {"__name__": "__main__", **(names or {})})  # noqa: S102 - our own code
    except SystemExit as exc:
        code = exc.code
    sys.stdout.flush()
    return code, out.getvalue(), err.getvalue()


def test_a_look_at_a_share_asks_the_server_not_the_cache(monkeypatch, tmp_path):
    """DA Privacy Kit's finding (Nov 29 2026): on Linux, right after a cut, a
    look at a file or folder on an NFS or SMB share is answered from the
    client's cache, while statvfs goes to the server (Windows: its free space,
    GetDiskFreeSpaceEx). The probe a file dialog's start folder is asked by
    said a folder on a share that had gone was there."""
    import shutil

    asked: list[str] = []

    def to_the_server(folder):
        asked.append(str(folder))
        raise OSError(112, "Host is down")

    monkeypatch.setattr(os, "statvfs", to_the_server, raising=False)
    monkeypatch.setattr(shutil, "disk_usage", to_the_server)
    (tmp_path / "plots").mkdir()
    code, printed, _said = _child_here(monkeypatch, "ask", str(tmp_path / "plots"))
    assert asked == [str(tmp_path / "plots")], "the server is asked"
    assert code == 2 and printed == b"", "and its silence isn't taken for an answer"
    asked.clear()
    code, _printed, _said = _child_here(monkeypatch, "ask", str(tmp_path / "plots" / "x.md"))
    assert asked == [str(tmp_path / "plots")], "a file's folder is asked about"


def test_windows_saying_the_network_path_is_gone_is_said_as_that(monkeypatch, on_a_share):
    """Once Windows has given up on a share, its answer came back as "No such
    file or directory" (Windows 11 lab, Nov 29 2026): said now as a share
    that isn't answering, never as a file that is missing."""
    from sealedlore.storage import disk

    def gone(*_args, **_kwargs):
        error = OSError(2, "No such file or directory")
        error.winerror = 53  # ERROR_BAD_NETPATH
        raise error

    code, _printed, said = _child_here(
        monkeypatch, "read", str(on_a_share / "plot.md"), "-1", names={"open": gone}
    )
    assert code == 4 and said == "gone"
    monkeypatch.undo()
    monkeypatch.setattr(
        disk, "remote", lambda path, mountinfo=None: str(path).startswith(str(on_a_share))
    )
    monkeypatch.setattr(disk, "_CHILD", "import sys\nsys.stderr.write('gone'); sys.exit(4)\n")
    with pytest.raises(disk.ShareGone, match="isn't answering") as raised:
        disk.read_bytes(on_a_share / "plot.md")
    assert "No such file" not in str(raised.value)


def test_windows_open_of_a_file_on_a_share_it_gave_up_on_is_said_as_gone(monkeypatch, on_a_share):
    """Windows' open() keeps only the C runtime's errno: once Windows has given
    up on a share, opening a file there fails as "No such file or directory",
    with no winerror, while a stat of it says ERROR_BAD_NETPATH (53). Live on
    the Windows 11 lab (Nov 29 2026, 3.5.0b3): a card imported from a share cut
    100 s before said "ada.json: No such file or directory" in 0.4 s. The
    child asks the stat when open() says the file is missing."""
    target = str(on_a_share / "ada.json")
    real_stat = os.stat

    def missing(*_args, **_kwargs):
        raise FileNotFoundError(2, "No such file or directory")  # no winerror, as on Windows

    def stat(path, *args, **kwargs):
        if str(path) != target:
            return real_stat(path, *args, **kwargs)
        error = FileNotFoundError(2, "The network path was not found")
        error.winerror = 53  # ERROR_BAD_NETPATH
        raise error

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(os, "stat", stat)
    code, _printed, said = _child_here(monkeypatch, "read", target, "-1", names={"open": missing})
    assert code == 4 and said == "gone"
    monkeypatch.undo()

    # A file that really isn't there is still said as missing, in the words it was.
    def not_there(path, *args, **kwargs):
        if str(path) != target:
            return real_stat(path, *args, **kwargs)
        error = FileNotFoundError(2, "The system cannot find the file specified")
        error.winerror = 2  # ERROR_FILE_NOT_FOUND
        raise error

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(os, "stat", not_there)
    code, _printed, said = _child_here(monkeypatch, "read", target, "-1", names={"open": missing})
    assert code == 2 and said == "No such file or directory"
    monkeypatch.undo()

    # Linux is unchanged: open() alone, never a stat.
    asked: list[str] = []

    def counted(path, *args, **kwargs):
        asked.append(str(path))
        return real_stat(path, *args, **kwargs)

    # Set, as Windows is above: on Windows itself the real platform would take
    # Windows' path (the 3.5.0b5 lab round on Windows 11).
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(os, "stat", counted)
    code, _printed, said = _child_here(monkeypatch, "read", target, "-1", names={"open": missing})
    assert code == 2 and said == "No such file or directory" and target not in asked


def test_a_write_to_a_share_clears_its_own_leftover_temp_files(on_a_share):
    """A child ended mid-write (a share that went) left its temp file there.
    The next write of that file removes such leftovers, if untouched for ten
    minutes: never another file's, never one still being written."""
    from sealedlore.storage import disk

    folder = on_a_share / "plots"
    folder.mkdir()
    stale = folder / ".plot.md.4242.tmp"
    fresh = folder / ".plot.md.4343.tmp"
    others = [folder / ".other.md.4242.tmp", folder / ".plot.md.notapid.tmp"]
    for path in (stale, fresh, *others):
        path.write_bytes(b"half")
    hour_ago = time.time() - 3600
    for path in (stale, *others):
        os.utime(path, (hour_ago, hour_ago))
    disk.write_bytes(folder / "plot.md", b"# Glass Harbor\n")
    assert (folder / "plot.md").read_bytes() == b"# Glass Harbor\n"
    assert not stale.exists(), "its own leftover, removed"
    assert fresh.exists(), "one that may still be being written stays"
    assert all(path.exists() for path in others), "nothing else is touched"


def test_a_folder_on_a_share_is_listed_by_a_python_of_its_own(on_a_share):
    from sealedlore.storage import disk

    (on_a_share / "a.json").write_bytes(b"{}")
    (on_a_share / "b").mkdir()
    assert sorted(disk.names_in(on_a_share)) == ["a.json", "b"]


def test_a_backup_of_characters_streams_to_a_share_and_reads_back(on_a_share, tmp_path):
    """Your characters backed up to a share: a zip streamed into the child's
    pipe, which can't seek (`_Pipe.flush`), and read back from its bytes."""
    from sealedlore.models.character import Character
    from sealedlore.storage import disk
    from sealedlore.storage.collection_backup import open_backup, write_backup
    from sealedlore.storage.picture_store import DiskPictures

    target = on_a_share / "Your characters.zip"
    store = DiskPictures("collection", tmp_path / "data")
    written = write_backup(
        target,
        [Character(name="Ada Vell")],
        store,
        opened=lambda p: disk.writing(p),
    )
    assert written == 0
    with open_backup(target, target.read_bytes()) as backup:
        assert [c.name for c in backup.characters] == ["Ada Vell"]


def test_a_dialogs_start_folder_on_a_share_that_doesnt_answer_is_home(monkeypatch):
    from sealedlore.storage import disk

    monkeypatch.setattr(disk, "remote", lambda path, mountinfo=None: True)
    monkeypatch.setattr(disk, "ask", lambda path, timeout: None)
    assert disk.start_folder("/mnt/nas/plots") == str(Path.home())
    monkeypatch.setattr(disk, "ask", lambda path, timeout: (True, True, False))
    assert disk.start_folder("/mnt/nas/plots") == "/mnt/nas/plots"
    monkeypatch.setattr(disk, "remote", lambda path, mountinfo=None: False)
    assert disk.start_folder("/home/me/plots") == "/home/me/plots", "a local one isn't asked"


def test_a_video_never_made_is_asked_after_only_so_long(monkeypatch, tmp_path):
    """Asked after for as long as the service said "not yet", with no limit."""
    from sealedlore.engine import videos as video_engine
    from sealedlore.engine.videos import follow_video, submit_video
    from sealedlore.providers.base import StreamCancelled
    from sealedlore.storage.picture_store import DiskPictures
    from tests.test_video_jobs import Endpoint, client, request, saved  # noqa: F401

    saved_bundle = _video_story(tmp_path)
    store = DiskPictures(saved_bundle.story.id, tmp_path)
    endpoint = Endpoint(states=["IN_PROGRESS"])
    videos = client(endpoint)
    pending = submit_video(videos, request(saved_bundle), store)
    monkeypatch.setattr(video_engine, "FOLLOW_SECONDS", 0.2)
    began = time.monotonic()
    with pytest.raises(StreamCancelled):
        follow_video(videos, pending, store, poll_seconds=0.05)
    assert time.monotonic() - began < 2, "left pending, to be asked after again"


def _video_story(tmp_path):
    from sealedlore.models.story import Story
    from sealedlore.storage.repository import StoryBundle, save_story_bundle

    bundle = StoryBundle(story=Story(title="Doomsville"))
    save_story_bundle(bundle, root=tmp_path)
    return bundle


def test_the_built_in_models_state_is_never_asked_behind_its_load(monkeypatch, tmp_path):
    """downloading() and remove() took the lock held through the whole load
    of the model, on the window's thread."""
    from sealedlore.providers import local_embeddings

    local_embeddings._LOAD_LOCK.acquire()  # a load under way
    try:
        began = time.monotonic()
        assert not local_embeddings.downloading(tmp_path)
        local_embeddings.remove(tmp_path)
        assert time.monotonic() - began < 0.5
    finally:
        local_embeddings._LOAD_LOCK.release()


def test_a_stop_shuts_the_built_in_models_download_down_at_once(tmp_path):
    """Stop was asked between megabytes: a stalled read waited out its
    minute's timeout first."""
    import httpx

    from sealedlore.providers import local_embeddings

    silent = _SilentServer()

    class Here(httpx.HTTPTransport):
        def handle_request(self, request):
            request.url = request.url.copy_with(scheme="http", host="127.0.0.1", port=silent.port)
            return super().handle_request(request)

    stop = threading.Event()
    client = httpx.Client(
        transport=Here(), timeout=60, limits=httpx.Limits(max_keepalive_connections=0)
    )
    thread, outcome = _in_thread(
        lambda: local_embeddings.download(tmp_path, stopped=stop.is_set, client=client)
    )
    try:
        assert silent.accepted.wait(10)
        began = time.monotonic()
        stop.set()
        thread.join(5)
        assert not thread.is_alive() and time.monotonic() - began < 2
        assert isinstance(outcome.get("error"), local_embeddings.DownloadStopped)
    finally:
        silent.close()
        client.close()
