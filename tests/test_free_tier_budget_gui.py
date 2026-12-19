"""Kitani's free tier refusing a request too large for it: the failure's own
dialog offers to lower the story's context budget to what the tier takes."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from sealedlore.gui.main_window import MainWindow  # noqa: E402
from sealedlore.models.config import KITANI_FREE_BUDGET  # noqa: E402
from sealedlore.providers.streaming import FINAL_REFUSALS  # noqa: E402
from sealedlore.storage.repository import (  # noqa: E402
    StoryBundle,
    load_story_bundle,
    save_story_bundle,
)
from tests.conftest import make_exchange  # noqa: E402

REFUSED = (
    "https://api.kitani.ai/v1/chat/completions returned HTTP 429: "
    + FINAL_REFUSALS["free_tier_limit"]
)


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _window(tmp_path, story, cast) -> MainWindow:
    nodes = make_exchange(1)
    story.active_leaf_id = nodes[-1].id
    story.held_character_id = "char-serrik"
    save_story_bundle(StoryBundle(story=story, cast=cast, nodes=nodes), root=tmp_path)
    window = MainWindow(root=tmp_path, use_mock=True)
    window.open_story(story.id)
    window._job_name = "Turn"
    return window


def _answer(monkeypatch, label: str, asked: list[str]) -> None:
    def exec_(box: QMessageBox) -> int:
        asked.append(box.text())
        next(b for b in box.buttons() if b.text().startswith(label)).click()
        return 0

    monkeypatch.setattr(QMessageBox, "exec", exec_)


def test_the_refusal_offers_the_budget_the_free_tier_takes(app, tmp_path, story, cast, monkeypatch):
    """Every story starts at a budget twice what the free tier takes, and the
    message alone left the change to be found under Settings → Context."""
    window = _window(tmp_path, story, cast)
    asked: list[str] = []
    _answer(monkeypatch, "Lower", asked)
    window._failed = REFUSED
    window._say_failed(False)
    assert asked and "60,000" in asked[0]
    assert window.session.story.defaults.context_token_budget == KITANI_FREE_BUDGET
    saved = load_story_bundle(story.id, root=tmp_path)
    assert saved.story.defaults.context_token_budget == KITANI_FREE_BUDGET
    window.close()


def test_leaving_it_keeps_the_budget(app, tmp_path, story, cast, monkeypatch):
    window = _window(tmp_path, story, cast)
    asked: list[str] = []
    _answer(monkeypatch, "Leave", asked)
    window._failed = REFUSED
    window._say_failed(False)
    assert asked
    assert window.session.story.defaults.context_token_budget == 60_000
    window.close()


def test_any_other_failure_is_only_said(app, tmp_path, story, cast, monkeypatch):
    window = _window(tmp_path, story, cast)
    warned: list[str] = []
    monkeypatch.setattr(window, "_warn_plain", lambda title, text: warned.append(text))
    window._failed = "https://api.kitani.ai/v1/chat/completions returned HTTP 500"
    window._say_failed(False)
    assert warned and window.session.story.defaults.context_token_budget == 60_000
    window.session.story.defaults.context_token_budget = KITANI_FREE_BUDGET
    window._failed = REFUSED
    window._say_failed(False)  # within what the tier takes: nothing to offer
    assert len(warned) == 2
    window.close()
