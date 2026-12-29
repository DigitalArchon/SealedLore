"""Token estimation.

No exact tokenizer exists across providers, so this is deliberately an
estimator: tiktoken's o200k_base, scaled by a per-model correction factor
that is updated from the provider's reported prompt_tokens after each
response. Estimates must always be presented as approximate in the UI.

tiktoken fetches its encoding on first use, so the encoder is loaded lazily
and falls back to a character heuristic when unavailable — a desktop app has
to keep working offline, and tests must never reach the network.

**Nothing waits long for the vocabulary** (`_Vocabulary`). tiktoken's own
fetch is `requests.get` with no timeout, made under its registry's lock, and
a story opened meanwhile counted on the window's thread, which waited on
that lock for as long as the download took (with `--story`, it made the
download itself). The vocabulary is now loaded once, on a thread of its own,
and fetched by us when tiktoken has none cached: https only, within
FETCH_SECONDS, its sha256 checked, into the file tiktoken reads it from; so
tiktoken itself is only ever asked for one it has. Counting waits for the
load only until WAIT_SECONDS after it began, on whatever thread counts, and
counts approximately while it is still under way or has failed (tried again
after RETRY_SECONDS). A correction learned from a count made approximately
is the process's alone (`rough_factors`), never the config's: a factor
learned against the character count, saved, skewed every exact count after.

**The vocabulary ships with the source** (`SHIPPED`), so a run from source
reads it there and fetches nothing: tiktoken's own cache is a temporary
folder by default, and every time that was emptied (most often by a restart)
the next start downloaded the vocabulary again, a contact nobody asked for.
The shipped copy wins over any cache folder the environment names (one of
the user's may not hold it); the AppImage's AppRun points tiktoken at the
copy it bundles in the same way, as SHIPPED isn't in the wheel. Only where
no copy ships (an install from a built wheel) is it fetched.
"""

from __future__ import annotations

import hashlib
import math
import os
import tempfile
import threading
import time
from collections.abc import Callable, MutableMapping
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from sealedlore.threads import BackgroundThread

DEFAULT_ENCODING = "o200k_base"
FALLBACK_CHARS_PER_TOKEN = 4.0

# Corrections beyond this range mean something other than tokenizer drift is
# going on (a wrong section, a provider counting images), so don't chase them.
MIN_CORRECTION_FACTOR = 0.5
MAX_CORRECTION_FACTOR = 2.0
DEFAULT_SMOOTHING = 0.25

# Where tiktoken fetches each encoding the app counts with, and the sha256 it
# checks it by (tiktoken_ext/openai_public.py; packaging/appimage/build.sh pins
# the same file for the AppImage, which carries it).
VOCABULARIES = {
    "o200k_base": (
        "https://openaipublic.blob.core.windows.net/encodings/o200k_base.tiktoken",
        "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d",
    ),
}
# The vocabularies above, kept in the source under the names tiktoken caches
# them by (the sha1 of their address), so tiktoken reads them where they are
# (`_read_shipped`): the same bytes the AppImage bundles. Not in the wheel
# (pyproject's package-data): the AppImage carries its own copy.
SHIPPED = Path(__file__).with_name("vocabulary")

# The whole fetch of a vocabulary (3.6 MB), and each read in it.
FETCH_SECONDS = 30.0
FETCH_READ_SECONDS = 10.0
FETCH_MAX_BYTES = 16 * 1024 * 1024
# How long counting waits for a vocabulary being loaded, from when its load
# began (from tiktoken's cache it takes ~0.25 s): on the window's thread too.
WAIT_SECONDS = 2.0
# A load that failed (offline, nothing cached) is tried again after this.
RETRY_SECONDS = 600.0


def fallback_counter(text: str) -> int:
    return math.ceil(len(text) / FALLBACK_CHARS_PER_TOKEN)


def cache_path(url: str) -> Path | None:
    """The file tiktoken reads `url`'s vocabulary from (as its
    `load.read_file_cached` names it), or None where it keeps no cache (it
    would then fetch it itself, with no limit, every time)."""
    if "TIKTOKEN_CACHE_DIR" in os.environ:
        folder = os.environ["TIKTOKEN_CACHE_DIR"]
    elif "DATA_GYM_CACHE_DIR" in os.environ:
        folder = os.environ["DATA_GYM_CACHE_DIR"]
    else:
        folder = os.path.join(tempfile.gettempdir(), "data-gym-cache")
    if folder == "":
        return None
    return Path(folder) / cache_name(url)


def cache_name(url: str) -> str:
    """The name tiktoken caches `url`'s vocabulary under."""
    return hashlib.sha1(url.encode()).hexdigest()


def _read_shipped(environ: MutableMapping[str, str] = os.environ) -> None:
    """Point tiktoken at the vocabularies shipped with the source wherever
    they are there, over any cache folder the environment names (tiktoken
    reads TIKTOKEN_CACHE_DIR before DATA_GYM_CACHE_DIR). Run as this module
    is imported, on the thread that imports it: tiktoken reads the variable
    at each load, and setting one while other threads run can crash a C
    library reading the environment. The user's own value is kept for what
    the app opens for them (no_telemetry.user_environment)."""
    if all((SHIPPED / cache_name(url)).is_file() for url, _sha in VOCABULARIES.values()):
        environ["TIKTOKEN_CACHE_DIR"] = str(SHIPPED)


_read_shipped()


def _cached(path: Path, sha256: str) -> bool:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest() == sha256
    except OSError:
        return False


def fetch_vocabulary(url: str, sha256: str, path: Path, *, client: Any = None) -> None:
    """`url`'s vocabulary into `path`, where tiktoken reads it: over https,
    within FETCH_SECONDS, no more than FETCH_MAX_BYTES, and only if its sha256
    is `sha256`. Raises OSError (any failure: the caller counts approximately).
    An address that isn't https is refused before anything is sent: no
    vocabulary is fetched in the clear (a redirect to one is refused too,
    `providers.http.refuse_insecure_redirect`)."""
    if urlsplit(url).scheme.lower() != "https":
        raise OSError(f"{url} isn't an https address: the vocabulary is fetched over https only")
    import httpx

    from sealedlore.providers.http import make_client

    deadline = time.monotonic() + FETCH_SECONDS
    own = client is None
    if own:
        client = make_client(url, timeout=httpx.Timeout(FETCH_READ_SECONDS))
    digest = hashlib.sha256()
    parts: list[bytes] = []
    size = 0
    try:
        with client.stream("GET", url) as response:
            if response.status_code != 200:
                raise OSError(f"{url} answered HTTP {response.status_code}")
            for part in response.iter_bytes():
                size += len(part)
                if size > FETCH_MAX_BYTES:
                    raise OSError(f"{url} sent more than a vocabulary is")
                if time.monotonic() > deadline:
                    raise OSError(f"{url} wasn't fetched within {FETCH_SECONDS:g} seconds")
                digest.update(part)
                parts.append(part)
    except httpx.HTTPError as exc:
        raise OSError(f"{url} couldn't be fetched: {exc}") from exc
    finally:
        if own:
            client.close()
    if digest.hexdigest() != sha256:
        raise OSError(f"{url} didn't have the sha256 tiktoken checks it by")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        temporary.write_bytes(b"".join(parts))
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


class _Vocabulary:
    """One encoding of tiktoken's, loaded once a process on a thread of its
    own (see the module's note)."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.encoding: Any = None
        self._lock = threading.Lock()
        self._loaded = threading.Event()
        self._began: float | None = None  # while loading: when
        self._failed_at: float | None = None

    def start(self) -> float | None:
        """Begin loading, unless loaded, loading, or failed a moment ago;
        when the load under way began, or None."""
        with self._lock:
            if self.encoding is not None:
                return None
            if self._began is None:
                failed = self._failed_at
                if failed is not None and time.monotonic() - failed < RETRY_SECONDS:
                    return None
                self._began = time.monotonic()
                self._loaded.clear()
                BackgroundThread(target=self._load, name="tokenizer").start()
            return self._began

    def get(self) -> Any:
        """The encoding, or None (counting approximately for now): waited
        for only until WAIT_SECONDS after its load began."""
        if self.encoding is not None:
            return self.encoding
        began = self.start()
        if began is not None:
            self._loaded.wait(max(0.0, began + WAIT_SECONDS - time.monotonic()))
        return self.encoding

    def _load(self) -> None:
        encoding = None
        try:
            encoding = _load_encoding(self.name)
        except Exception:  # noqa: BLE001 - counted approximately; tried again later
            encoding = None
        finally:
            with self._lock:
                self.encoding = encoding
                self._began = None
                self._failed_at = None if encoding is not None else time.monotonic()
            self._loaded.set()


def _load_encoding(name: str) -> Any:
    """tiktoken's `name`, only ever from its cache: what isn't there is
    fetched first (`fetch_vocabulary`). Raises on any failure."""
    known = VOCABULARIES.get(name)
    if known is None:
        raise LookupError(f"no vocabulary known for {name}")
    url, sha256 = known
    path = cache_path(url)
    if path is None:
        raise LookupError("tiktoken keeps no cache here")
    if not _cached(path, sha256):
        if path.parent == SHIPPED:
            # Never fetched into the source (nor left to tiktoken, which
            # would delete it): counted approximately, said here.
            raise OSError(f"{path} isn't the vocabulary SealedLore ships (its sha256 differs)")
        fetch_vocabulary(url, sha256, path)
    import tiktoken

    return tiktoken.get_encoding(name)


_vocabularies: dict[str, _Vocabulary] = {}
_vocabularies_lock = threading.Lock()


def vocabulary(name: str = DEFAULT_ENCODING) -> _Vocabulary:
    with _vocabularies_lock:
        found = _vocabularies.get(name)
        if found is None:
            found = _vocabularies[name] = _Vocabulary(name)
        return found


def warm_up(name: str = DEFAULT_ENCODING) -> None:
    """Begin loading the vocabulary now, waiting for nothing."""
    vocabulary(name).start()


class TokenEstimator:
    """Counts tokens in text, corrected per model.

    Pass `counter` to supply an exact counter or to keep tests off the network.
    """

    def __init__(
        self,
        *,
        factors: dict[str, float] | None = None,
        counter: Callable[[str], int] | None = None,
        encoding_name: str = DEFAULT_ENCODING,
    ) -> None:
        self.factors = factors if factors is not None else {}
        # Learned for this process alone, from calls that must teach the
        # config nothing (a chat or a private scene kept in memory only).
        # Apart from `factors`, which the window shares with the config: set
        # there, a factor reached config.json with its next save.
        self.process_factors: dict[str, float] = {}
        # Learned from prompts counted approximately (the vocabulary not
        # loaded yet, or not to be had), and used only for such counts: for
        # this process alone, never the config's (see the module's note).
        self.rough_factors: dict[str, float] = {}
        # How many counts so far were approximate (`AssembledPrompt.rough`).
        self.rough_counts = 0
        self._encoding_name = encoding_name
        self._counter = counter

    @property
    def is_approximate(self) -> bool:
        """True when counts come from the character heuristic, not a tokenizer."""
        return self._counter is None and vocabulary(self._encoding_name).get() is None

    def _count(self, text: str) -> tuple[int, bool]:
        """`text`'s count, and whether it was exact."""
        if self._counter is not None:
            return self._counter(text), True
        encoding = vocabulary(self._encoding_name).get()
        if encoding is None:
            self.rough_counts += 1
            return fallback_counter(text), False
        try:
            # Any text is counted as text. By default tiktoken refuses one that
            # holds its own markers, and a "<|endoftext|>" a model let slip into
            # a reply stopped every prompt of that story from then on.
            return len(encoding.encode(text, disallowed_special=())), True
        except Exception:
            # Something it can't split (a million spaces, say): counted
            # roughly, never a story that can't be played.
            self.rough_counts += 1
            return fallback_counter(text), False

    def factor_for(self, model: str | None, *, rough: bool = False) -> float:
        """The correction for `model`'s counts: `rough`, for one counted
        approximately."""
        if model is None:
            return 1.0
        if rough:
            return self.rough_factors.get(model, 1.0)
        if model in self.process_factors:
            return self.process_factors[model]
        return self.factors.get(model, 1.0)

    def raw_count(self, text: str) -> int:
        if not text:
            return 0
        return self._count(text)[0]

    def estimate(self, text: str, model: str | None = None) -> int:
        if not text:
            return 0
        count, exact = self._count(text)
        return math.ceil(count * self.factor_for(model, rough=not exact))


def updated_correction_factor(
    current_factor: float,
    corrected_estimate: int,
    reported_prompt_tokens: int,
    *,
    smoothing: float = DEFAULT_SMOOTHING,
) -> float:
    """Roll the per-model correction factor towards what the provider reported.

    `corrected_estimate` is what we predicted *including* `current_factor`, so
    the raw estimate is recovered by dividing it back out.
    """
    if corrected_estimate <= 0 or reported_prompt_tokens <= 0 or current_factor <= 0:
        return current_factor

    raw_estimate = corrected_estimate / current_factor
    observed = reported_prompt_tokens / raw_estimate
    rolled = current_factor * (1.0 - smoothing) + observed * smoothing
    return min(max(rolled, MIN_CORRECTION_FACTOR), MAX_CORRECTION_FACTOR)
