"""Data saved by earlier releases opens, plays and saves again.

tests/data/old_releases/<version>/ is a data folder as that release left it:
an endpoint configured (its key kept in the file, by choice) and a story of
four messages played with the mock provider, each made by that release's own
command-line client. Loading older data otherwise rests on fields being
ignored or defaulted, one-time settling and the saved-file formats: these
show it working on the real files."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from sealedlore.engine.session import StorySession, TurnRequest
from sealedlore.engine.tokens import TokenEstimator, fallback_counter
from sealedlore.models.node import NARRATOR_SPEAKER_ID
from sealedlore.providers.mock import MockChatProvider
from sealedlore.storage.formats import STORY_FORMAT
from sealedlore.storage.repository import (
    load_config_or_recover,
    load_story_bundle,
    read_api_log,
    save_config,
)

OLD = Path(__file__).parent / "data" / "old_releases"
RELEASES = sorted(p.name for p in OLD.iterdir() if p.is_dir())


@pytest.fixture(params=RELEASES)
def folder(request, tmp_path: Path) -> Path:
    shutil.copytree(OLD / request.param, tmp_path / "data")
    return tmp_path / "data"


def _story_id(folder: Path) -> str:
    (story,) = (folder / "stories").iterdir()
    return story.name


def test_there_is_a_release_from_each_line():
    assert {name.split(".")[0] for name in RELEASES} >= {"1", "2", "3"}


def test_its_settings_open_as_they_were_and_save_again(folder: Path):
    config, notice = load_config_or_recover(root=folder)
    assert notice is None
    provider = config.active_provider()
    assert provider is not None and provider.name == "Harbor"
    assert provider.base_url == "https://api.example.test/v1"
    assert provider.api_key == "test-key-not-real" and provider.model == "harbor/model-1"
    save_config(config, root=folder)
    again, notice = load_config_or_recover(root=folder)
    assert notice is None and again.active_provider().api_key == "test-key-not-real"


def test_its_story_opens_plays_a_turn_and_saves(folder: Path):
    story_id = _story_id(folder)
    bundle = load_story_bundle(story_id, root=folder)
    assert bundle.notices == []
    assert bundle.story.title == "Glass Harbor"
    contents = [node.content for node in bundle.nodes]
    assert len(contents) == 4 and contents[0] == "I walk to the harbour."
    assert bundle.story.active_leaf_id == bundle.nodes[-1].id
    logged = len(read_api_log(story_id, root=folder))
    assert logged > 0

    config, _ = load_config_or_recover(root=folder)
    session = StorySession(
        bundle,
        config,
        MockChatProvider(["The keeper points at the grey ship."]),
        root=folder,
        estimator=TokenEstimator(counter=fallback_counter),
        learn_corrections=False,
    )
    request = TurnRequest(speaker_id=NARRATOR_SPEAKER_ID, user_text="I board the ship.")
    for _event in session.send(request):
        pass
    session.save()

    again = load_story_bundle(story_id, root=folder)
    assert again.notices == []
    assert [node.content for node in again.nodes][:4] == contents
    assert len(again.nodes) == 6
    assert again.nodes[-1].content == "The keeper points at the grey ship."
    assert again.story.active_leaf_id == again.nodes[-1].id
    assert len(read_api_log(story_id, root=folder)) > logged
    saved = json.loads((folder / "stories" / story_id / "story.json").read_text("utf-8"))
    assert saved["format_version"] == STORY_FORMAT
