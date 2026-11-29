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


def test_a_pool_left_by_an_exception_waits_for_nothing():
    gate = threading.Event()
    began = time.monotonic()
    with pytest.raises(RuntimeError, match="given up"):
        with thread_pool(2) as pool:
            pool.submit(gate.wait, 30)
            raise RuntimeError("given up")
    assert time.monotonic() - began < 2
    gate.set()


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
    deadline = time.monotonic() + 5
    while threads.alive() > before and time.monotonic() < deadline:
        time.sleep(0.01)
    assert threads.alive() == before
    threads.resume_collector()


def test_a_stopped_map_gives_up_the_wait():
    gate = threading.Event()
    stop = threading.Event()
    threading.Timer(0.2, stop.set).start()
    began = time.monotonic()
    with pytest.raises(Stopped):
        with thread_pool(2) as pool:
            list(pool.map(lambda _: gate.wait(30), range(2), stopped=stop.is_set))
    assert time.monotonic() - began < 2
    gate.set()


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
    def encode(self, text: str) -> list[int]:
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
