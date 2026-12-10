"""Kitani offered beside NanoGPT: the first-run welcome's two services and
their referral links, Set up Kitani… on a new setup and on a saved one, and
Settings → Endpoints → Add Kitani. Offline, offscreen."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from sealedlore.gui.settings_dialog import SettingsDialog  # noqa: E402
from sealedlore.gui.welcome import (  # noqa: E402
    KITANI_REFERRAL_URL,
    REFERRAL_URL,
    welcome_html,
)
from sealedlore.models.config import (  # noqa: E402
    DEFAULT_BASE_URL,
    KITANI_BASE_URL,
    KITANI_FREE_BUDGET,
    KITANI_STORY_MODEL,
    SERVICE_MODELS,
    Config,
    ProviderConfig,
)

MISSING = ["an endpoint", "an API key", "a story model"]


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_the_welcome_offers_both_services_with_what_each_is_for():
    text = welcome_html(MISSING, partly_set=False)
    assert KITANI_REFERRAL_URL == "https://kitani.ai/signup?ref=sealedlore"
    assert f'href="{REFERRAL_URL}"' in text and f'href="{KITANI_REFERRAL_URL}"' in text
    nano, kitani = text.index("<b>NanoGPT</b>"), text.index("<b>Kitani</b>")
    assert nano < kitani, "NanoGPT first, as before"
    assert "Claude" in text[nano:kitani] and "private models" in text[nano:kitani]
    assert "free tier" in text[kitani:] and "from 200 to 400 a day" in text
    assert "aren't private" in text, "Kitani's models are said to be readable"
    assert "OpenAI for a content check" in text, "the free tier's moderation is said"
    # The models' own names may say it, but never the welcome (the author's call).
    assert "uncensored" not in text.lower()
    assert "Add Tinfoil" in text and "Add Chutes" in text, "others are set up by hand"
    assert f"{KITANI_FREE_BUDGET:,}" in text and "32,768" in text
    assert "<b>Set up Kitani…</b>" in text and "<b>Set up NanoGPT…</b>" in text


def test_with_an_endpoint_saved_the_welcome_points_to_add_kitani():
    text = welcome_html(["a story model"], partly_set=True, nothing_saved=False)
    assert "Set up Kitani…" not in text and "Set up NanoGPT…" not in text
    assert "<b>Add Kitani</b>" in text and "<b>Make default</b>" in text


def test_set_up_kitani_on_a_new_setup_puts_it_in_nanogpts_place(app):
    cfg = Config()
    dialog = SettingsDialog(cfg, None)
    dialog.begin_with_kitani()
    assert dialog.tabs.tabText(dialog.tabs.currentIndex()) == "Endpoints"
    assert dialog.base_url.text() == KITANI_BASE_URL == "https://api.kitani.ai/v1"
    assert dialog.provider_name.text() == "Kitani"
    assert dialog.model.text() == KITANI_STORY_MODEL
    assert len(dialog._endpoints) == 1
    dialog.api_key.setText("kt-test")
    dialog._save()
    provider = cfg.active_provider()
    assert provider is not None
    assert (provider.name, provider.base_url, provider.model, provider.api_key) == (
        "Kitani",
        KITANI_BASE_URL,
        KITANI_STORY_MODEL,
        "kt-test",
    )
    # Kitani's own models for the small calls, not NanoGPT's (which would fail).
    kitani = SERVICE_MODELS["kitani"]
    assert (cfg.scene_model, cfg.plot_model, cfg.lore_model) == (
        kitani["scene_model"],
        kitani["plot_model"],
        kitani["lore_model"],
    )


def test_set_up_kitani_on_a_saved_setup_adds_it_beside_the_others(app):
    cfg = Config(
        providers=[ProviderConfig(name="default", base_url=DEFAULT_BASE_URL, api_key="sk-x")],
        active_provider_name="default",
    )
    dialog = SettingsDialog(cfg, None)
    dialog.begin_with_kitani()
    names = [p.name for p in dialog._endpoints]
    assert names == ["default", "Kitani"]
    assert dialog._default_index == 0, "the saved default stays until Make default"
    assert dialog.base_url.text() == KITANI_BASE_URL
    assert "Make default" in dialog.endpoints_note.text()
    assert "32,768" in dialog.endpoints_note.text()


def test_add_kitani_fills_in_its_address(app):
    dialog = SettingsDialog(Config(), None)
    dialog.add_kitani.click()
    assert dialog.provider_name.text() == "Kitani"
    assert dialog.base_url.text() == KITANI_BASE_URL
    assert dialog.chat_api.currentData() in ("auto", "openai")
    assert "not private" in dialog.add_kitani.toolTip()
    dialog.add_kitani.click()
    assert dialog.provider_name.text() == "Kitani 2"
