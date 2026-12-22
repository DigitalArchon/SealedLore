"""Token estimation and the rolling per-model correction. See §5.1."""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from sealedlore.engine import tokens
from sealedlore.engine.tokens import (
    MAX_CORRECTION_FACTOR,
    MIN_CORRECTION_FACTOR,
    TokenEstimator,
    fallback_counter,
    updated_correction_factor,
)

ROOT = Path(__file__).resolve().parents[1]


def test_fallback_counter_is_deterministic():
    assert fallback_counter("") == 0
    assert fallback_counter("abcd") == 1
    assert fallback_counter("abcde") == 2


def test_injected_counter_is_treated_as_exact():
    estimator = TokenEstimator(counter=fallback_counter)
    assert estimator.is_approximate is False
    assert estimator.raw_count("abcdefgh") == 2


def test_correction_factor_scales_the_estimate():
    estimator = TokenEstimator(counter=lambda text: 100, factors={"model-a": 1.5})
    assert estimator.estimate("whatever", "model-a") == 150
    assert estimator.estimate("whatever", "model-b") == 100
    assert estimator.estimate("whatever") == 100


def test_empty_text_costs_nothing():
    estimator = TokenEstimator(counter=lambda text: 99)
    assert estimator.estimate("") == 0
    assert estimator.raw_count("") == 0


def test_factor_rolls_towards_the_reported_count():
    # Predicted 1000 at factor 1.0, provider actually charged 1200.
    rolled = updated_correction_factor(1.0, 1000, 1200, smoothing=0.5)
    assert rolled == 1.1  # halfway between 1.0 and the observed 1.2


def test_factor_divides_out_the_current_factor_before_comparing():
    # A corrected estimate of 1200 at factor 1.2 means the raw estimate was
    # 1000; a reported 1200 therefore confirms the factor rather than raising it.
    assert updated_correction_factor(1.2, 1200, 1200, smoothing=0.5) == 1.2


def test_factor_is_clamped():
    # Smoothing alone keeps a single wild observation from moving the factor
    # far, so drive it fully to check the clamp itself.
    assert updated_correction_factor(1.0, 100, 100_000, smoothing=1.0) == MAX_CORRECTION_FACTOR
    assert updated_correction_factor(1.0, 100_000, 100, smoothing=1.0) == MIN_CORRECTION_FACTOR


def test_smoothing_limits_how_far_one_observation_moves_the_factor():
    # The provider reported 40% more than predicted; the factor moves towards
    # that without jumping straight to it.
    rolled = updated_correction_factor(1.0, 1000, 1400)
    assert 1.0 < rolled < 1.4


def test_factor_ignores_unusable_inputs():
    assert updated_correction_factor(1.3, 0, 500) == 1.3
    assert updated_correction_factor(1.3, 500, 0) == 1.3


def test_with_no_vocabulary_cached_the_tests_count_approximately_and_fetch_nothing(
    tmp_path, monkeypatch
):
    """A cache named in the environment that lacks the vocabulary: its
    download used to trip the network guard in every test that warmed the
    tokenizer (3.1.0b13's CI, before the vocabulary shipped with the source)."""
    import tiktoken.registry

    from sealedlore.engine import tokens

    monkeypatch.setenv("TIKTOKEN_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(tiktoken.registry, "ENCODINGS", {})
    monkeypatch.setattr(tokens, "_vocabularies", {})
    assert TokenEstimator().is_approximate
    assert list(tmp_path.iterdir()) == []


# --- the vocabulary, shipped with the source ------------------------------------------


def test_the_vocabulary_ships_with_the_source_as_tiktoken_caches_it():
    """Under the name tiktoken looks for (the sha1 of its address), with the
    sha256 tiktoken checks it by, which the AppImage's build pins too; kept
    byte for byte by git (no line endings changed on a Windows checkout)."""
    build = (ROOT / "packaging" / "appimage" / "build.sh").read_text(encoding="utf-8")
    pinned = re.search(r'^TIKTOKEN_URL="([^"]+)"', build, re.M)[1]
    assert tokens.VOCABULARIES["o200k_base"][0] == pinned
    for url, sha256 in tokens.VOCABULARIES.values():
        shipped = tokens.SHIPPED / hashlib.sha1(url.encode()).hexdigest()
        assert hashlib.sha256(shipped.read_bytes()).hexdigest() == sha256
        assert f'TIKTOKEN_SHA256="{sha256}"' in build
    assert sorted(p.name for p in tokens.SHIPPED.iterdir()) == [
        tokens.cache_name(url) for url, _sha in tokens.VOCABULARIES.values()
    ]
    attributes = (ROOT / ".gitattributes").read_text(encoding="utf-8")
    assert "src/sealedlore/engine/vocabulary/* -text" in attributes.splitlines()


def test_the_wheel_leaves_it_out_for_the_appimage_carries_its_own():
    import fnmatch
    import tomllib

    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    patterns = data["tool"]["setuptools"]["package-data"]["sealedlore"]
    shipped = f"engine/vocabulary/{tokens.cache_name(tokens.VOCABULARIES['o200k_base'][0])}"
    assert not [p for p in patterns if fnmatch.fnmatch(shipped, p)]


@pytest.mark.parametrize(
    "environ",
    [
        {"PATH": "/usr/bin"},
        {"TIKTOKEN_CACHE_DIR": "/home/me/.cache/tiktoken"},
        {"DATA_GYM_CACHE_DIR": "/srv/cache"},
    ],
)
def test_the_shipped_copy_wins_over_any_folder_the_environment_names(environ):
    """A cache folder named in the environment may not hold the vocabulary:
    the copy that ships is read wherever it is there."""
    before = dict(environ)
    tokens._read_shipped(environ)
    assert environ == {**before, "TIKTOKEN_CACHE_DIR": str(tokens.SHIPPED)}


def test_without_the_shipped_copy_nothing_is_pointed_at_it(tmp_path, monkeypatch):
    """An install from a built wheel, which leaves the vocabulary out: tiktoken's
    own cache as before."""
    monkeypatch.setattr(tokens, "SHIPPED", tmp_path)
    environ: dict[str, str] = {}
    tokens._read_shipped(environ)
    assert environ == {}


@pytest.mark.parametrize("named", [None, "TIKTOKEN_CACHE_DIR", "DATA_GYM_CACHE_DIR"])
def test_a_run_from_source_counts_exactly_and_fetches_nothing(tmp_path, named):
    """As the app runs from a checkout, with an emptied temporary folder (a
    restart's), or with a cache folder of the user's named that doesn't hold
    the vocabulary: tiktoken's cache is the shipped folder, the vocabulary
    loads from it, and neither the app's fetch nor tiktoken's own is
    reached."""
    code = (
        "import tiktoken.load\n"
        "from sealedlore.engine import tokens\n"
        "def refused(*args, **kwargs):\n"
        "    raise SystemExit('fetched')\n"
        "tokens.fetch_vocabulary = refused\n"
        "reading = tiktoken.load.read_file\n"
        "tiktoken.load.read_file = lambda p: refused() if '://' in p else reading(p)\n"
        "import os\n"
        "print(os.environ['TIKTOKEN_CACHE_DIR'])\n"
        "print(len(tokens._load_encoding('o200k_base').encode('The door gives with a groan.')))\n"
    )
    temporary = tmp_path / "tmp"
    temporary.mkdir()
    env = {
        "PATH": "",
        "HOME": str(tmp_path),
        "TMPDIR": str(temporary),
        "LC_ALL": "C.UTF-8",
        "PYTHONPATH": str(ROOT / "src"),
    }
    theirs = tmp_path / "their-cache"
    theirs.mkdir()
    if named:
        env[named] = str(theirs)
    out = subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert out.returncode == 0, out.stdout + out.stderr
    folder, count = out.stdout.split()
    assert folder == str(tokens.SHIPPED) and int(count) == 8
    assert list(temporary.iterdir()) == [] and list(theirs.iterdir()) == []
    sha256 = tokens.VOCABULARIES["o200k_base"][1]
    shipped = tokens.SHIPPED / tokens.cache_name(tokens.VOCABULARIES["o200k_base"][0])
    assert hashlib.sha256(shipped.read_bytes()).hexdigest() == sha256  # left as it was


def test_a_damaged_shipped_copy_is_neither_fetched_over_nor_handed_to_tiktoken(
    tmp_path, monkeypatch
):
    """tiktoken deletes a cached file whose sum is wrong and downloads it
    again: never into the source. Counted approximately instead."""
    url, _sha256 = tokens.VOCABULARIES["o200k_base"]
    damaged = tmp_path / tokens.cache_name(url)
    damaged.write_bytes(b"not a vocabulary\r\n")
    fetched: list[str] = []
    monkeypatch.setattr(tokens, "SHIPPED", tmp_path)
    monkeypatch.setenv("TIKTOKEN_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(tokens, "fetch_vocabulary", lambda url, *a, **k: fetched.append(url))
    with pytest.raises(OSError, match="isn't the vocabulary SealedLore ships"):
        tokens._load_encoding("o200k_base")
    assert fetched == [] and damaged.read_bytes() == b"not a vocabulary\r\n"


@pytest.mark.skipif(sys.platform == "win32", reason="the AppImage and its AppRun are Linux's")
def test_the_appimages_own_copy_wins_over_a_folder_the_environment_names():
    """AppRun points tiktoken at the copy the AppImage bundles whatever the
    environment named: a folder of the user's without it would have had it
    fetched."""
    apprun = (ROOT / "packaging" / "appimage" / "AppRun").read_text(encoding="utf-8")
    [line] = [ln for ln in apprun.splitlines() if ln.startswith("export TIKTOKEN_CACHE_DIR=")]
    out = subprocess.run(
        ["sh", "-c", f'{line}; printf %s "$TIKTOKEN_CACHE_DIR"'],
        env={"PATH": os.environ.get("PATH", ""), "HERE": "/app", "TIKTOKEN_CACHE_DIR": "/mine"},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert out.stdout == "/app/usr/share/sealedlore/tiktoken"
