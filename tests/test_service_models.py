"""Each service's own models (models/config.py SERVICE_MODELS): a setup on
NanoGPT, Tinfoil, Chutes or Kitani starts with that service's models, in
Settings and in the CLI's configure, and Use recommended models fills in the
default endpoint's service's. NanoGPT's are the ones it always had."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from sealedlore.cli import main as cli_main
from sealedlore.models.config import (
    CHUTES_BASE_URL,
    DEFAULT_BASE_URL,
    DEFAULT_STORY_MODEL,
    KITANI_BASE_URL,
    RECOMMENDED_MODELS,
    SERVICE_MODELS,
    TINFOIL_BASE_URL,
    Config,
    ProviderConfig,
    chutes_tee,
    endpoint_service,
    recommended_models,
    recommended_story_model,
)
from sealedlore.storage.repository import load_config

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.mark.parametrize(
    ("base_url", "api", "service"),
    [
        (DEFAULT_BASE_URL, "auto", "nanogpt"),
        (TINFOIL_BASE_URL, "tinfoil", "tinfoil"),
        (TINFOIL_BASE_URL, "openai", "tinfoil"),
        (CHUTES_BASE_URL, "openai", "chutes"),
        ("https://claude.chutes.ai", "anthropic", "chutes"),
        (KITANI_BASE_URL, "auto", "kitani"),
        ("https://kitani.ai.example.com/v1", "auto", ""),
        ("https://openrouter.ai/api/v1", "auto", ""),
        ("https://api.anthropic.com", "auto", ""),
    ],
)
def test_each_endpoint_is_read_as_its_service(base_url, api, service):
    assert endpoint_service(base_url, api) == service


def test_nanogpts_models_are_the_ones_it_always_had():
    assert recommended_models(DEFAULT_BASE_URL) == RECOMMENDED_MODELS
    assert recommended_story_model(DEFAULT_BASE_URL) == DEFAULT_STORY_MODEL
    assert recommended_models("https://openrouter.ai/api/v1") == {}


def test_every_service_has_a_model_for_every_job():
    for service, models in SERVICE_MODELS.items():
        assert set(models) == {"model", "scene_model", "plot_model", "lore_model"}, service
        assert all(models.values()), service


def test_chutes_models_are_its_private_ones():
    # Every Chutes default is a TEE model, sent end to end encrypted.
    assert all(chutes_tee(model, CHUTES_BASE_URL) for model in SERVICE_MODELS["chutes"].values())


def test_tinfoil_keeps_the_private_profiles_models():
    from sealedlore.engine.model_profiles import NANOGPT_PRIVATE_MODELS, TINFOIL_MODELS

    assert TINFOIL_MODELS["story"] == SERVICE_MODELS["tinfoil"]["model"]
    # The same models as NanoGPT's Private Mode, under Tinfoil's names: DeepSeek's by
    # its build there, as NanoGPT refuses a reply under another name than it was asked for.
    assert {
        k: v.removeprefix("private/").removesuffix("-1214")
        for k, v in NANOGPT_PRIVATE_MODELS.items()
    } == TINFOIL_MODELS


@pytest.mark.parametrize("service", ["tinfoil", "kitani"])
def test_configure_starts_a_service_on_its_own_models(tmp_path: Path, service):
    base = {"tinfoil": TINFOIL_BASE_URL, "kitani": KITANI_BASE_URL}[service]
    cli_main(["--data-dir", str(tmp_path), "configure", "--base-url", base, "--api-key", "k"])
    config = load_config(root=tmp_path)
    models = SERVICE_MODELS[service]
    assert config.active_provider().model == models["model"]
    assert (config.scene_model, config.plot_model, config.lore_model) == (
        models["scene_model"],
        models["plot_model"],
        models["lore_model"],
    )


pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from sealedlore.gui.settings_dialog import SettingsDialog  # noqa: E402


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _saved(*providers: ProviderConfig) -> Config:
    return Config(providers=list(providers), active_provider_name=providers[0].name)


def test_use_recommended_fills_in_the_default_endpoints_services_models(app):
    config = _saved(
        ProviderConfig(name="Tinfoil", base_url=TINFOIL_BASE_URL, api="tinfoil", api_key="t"),
        ProviderConfig(name="NanoGPT", base_url=DEFAULT_BASE_URL, api_key="n"),
    )
    dialog = SettingsDialog(config, None)
    dialog._fill_recommended()
    tinfoil = SERVICE_MODELS["tinfoil"]
    assert dialog.scene_model.text() == tinfoil["scene_model"]
    assert dialog.plot_model.text() == tinfoil["plot_model"]
    assert dialog.lore_model.text() == tinfoil["lore_model"]


def test_use_recommended_names_the_endpoint_when_it_isnt_the_default(app):
    config = _saved(
        ProviderConfig(name="Local", base_url="https://llm.example.com/v1", api_key="l"),
        ProviderConfig(name="Kitani", base_url=KITANI_BASE_URL, api_key="k"),
    )
    dialog = SettingsDialog(config, None)
    dialog._fill_recommended()
    assert dialog.scene_model.text() == f"Kitani::{SERVICE_MODELS['kitani']['scene_model']}"


@pytest.mark.parametrize(
    ("button", "service"),
    [("add_tinfoil", "tinfoil"), ("add_chutes", "chutes"), ("add_kitani", "kitani")],
)
def test_an_added_service_endpoint_starts_on_its_story_model(app, button, service):
    dialog = SettingsDialog(Config(), None)
    getattr(dialog, button).click()
    added = dialog._endpoints[dialog._selected]
    assert added.model == SERVICE_MODELS[service]["model"]
    assert SERVICE_MODELS[service]["model"] in dialog.endpoints_note.text()


def test_a_new_setup_on_another_service_drops_nanogpts_ids(app):
    """A fresh setup's fields start with NanoGPT's ids; moved to Tinfoil before
    Save, they would fail on every turn there, so they are left blank."""
    config = Config()
    dialog = SettingsDialog(config, None)
    assert dialog.scene_model.text() == RECOMMENDED_MODELS["scene_model"]
    dialog.base_url.setText(TINFOIL_BASE_URL)
    dialog.api_key.setText("t")
    dialog.model.setText(SERVICE_MODELS["tinfoil"]["model"])
    dialog._save()
    assert not config.scene_model and not config.plot_model and not config.lore_model


def test_a_saved_service_endpoint_with_no_model_starts_on_its_own(app):
    """A Tinfoil default endpoint with no story model yet: the field holds
    Tinfoil's, not NanoGPT's Claude id (which would fail there)."""
    config = _saved(
        ProviderConfig(name="Tinfoil", base_url=TINFOIL_BASE_URL, api="tinfoil", api_key="t")
    )
    dialog = SettingsDialog(config, None)
    assert dialog.model.text() == SERVICE_MODELS["tinfoil"]["model"]
    assert SettingsDialog(_saved(ProviderConfig(name="n", api_key="k")), None).model.text() == (
        DEFAULT_STORY_MODEL
    )


def test_a_preset_endpoint_asks_only_for_its_key(app):
    dialog = SettingsDialog(Config(), None)
    dialog.add_tinfoil.click()
    assert "Give it its key" in dialog.endpoints_note.text()
    dialog.add_endpoint.click()
    assert "a name, its address and its key" in dialog.endpoints_note.text()


def test_use_recommended_says_whose_models_it_fills_in(app):
    """The line over the button names the default endpoint and its service,
    and follows Make default."""
    config = _saved(
        ProviderConfig(name="Main", base_url=DEFAULT_BASE_URL, api_key="n"),
        ProviderConfig(name="Kit", base_url=KITANI_BASE_URL, api_key="k"),
    )
    dialog = SettingsDialog(config, None)
    assert "default endpoint, Main (NanoGPT)" in dialog.recommended_for.text()
    dialog.endpoint_list.setCurrentRow(1)
    dialog._make_default()
    assert "default endpoint, Kit (Kitani)" in dialog.recommended_for.text()
    dialog._fill_recommended()
    assert dialog.recommended_note.text().startswith(
        "Filled in Kitani's recommended models, for Kit:"
    )


def test_with_no_service_of_its_own_the_line_says_whose_it_uses(app):
    config = _saved(
        ProviderConfig(name="Local", base_url="https://llm.example.com/v1", api_key="l"),
        ProviderConfig(name="Main", base_url=DEFAULT_BASE_URL, api_key="n"),
    )
    dialog = SettingsDialog(config, None)
    assert "Local, has no recommended models" in dialog.recommended_for.text()
    assert "NanoGPT's, on Main" in dialog.recommended_for.text()
    alone = SettingsDialog(
        _saved(ProviderConfig(name="Local", base_url="https://llm.example.com/v1")), None
    )
    assert "has nothing for the default endpoint, Local" in alone.recommended_for.text()


def test_an_endpoint_named_for_its_service_is_named_once(app):
    config = _saved(
        ProviderConfig(name="Tinfoil", base_url=TINFOIL_BASE_URL, api="tinfoil", api_key="t")
    )
    dialog = SettingsDialog(config, None)
    assert dialog.recommended_for.text().endswith("the default endpoint, Tinfoil.")
    dialog._fill_recommended()
    assert dialog.recommended_note.text().startswith("Filled in Tinfoil's recommended models:")
