"""What a review by kind of fault found (Dec 30 2026), the part about replies
that come in a shape or a size nobody expects, in the window: each fails on
80d55912 but where it says it is a guard."""

from __future__ import annotations

import os
from datetime import UTC, datetime

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from sealedlore.engine import session as session_module
from sealedlore.engine.catalog import ModelInfo
from sealedlore.gui import window_saves
from sealedlore.gui.model_picker import COLUMNS, ModelCatalog, ModelPickerDialog
from sealedlore.gui.video_dialog import VideoDialog
from sealedlore.gui.video_jobs import model_entry
from sealedlore.ids import utc_now_iso
from sealedlore.providers.videos import VideoModelInfo, VideoParam
from tests.test_videos_gui import window, with_key  # noqa: F401

CONTEXT = COLUMNS.index("Context")


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _catalog(*models: ModelInfo) -> ModelCatalog:
    catalog = ModelCatalog()
    catalog.models = {info.id: info for info in models}
    catalog._endpoint, catalog._fetched_at = "e", datetime.now(UTC)
    return catalog


# --- a listing's numbers --------------------------------------------------------------------


@pytest.mark.parametrize("odd", [2**64 - 1, 10**400, 2**63, -7], ids=lambda odd: repr(odd)[:22])
def test_the_model_list_opens_whatever_number_a_model_is_listed_with(app, odd):
    """One model listed with a context length of 18446744073709551615 (a
    server's "no limit"), or of 400 digits, and Browse… and the model button
    did nothing: the list couldn't be made, for every endpoint's models."""
    odd_one = ModelInfo(id="local/odd", name="Odd", context_length=odd, max_output_tokens=odd)
    good = ModelInfo(id="z-ai/glm-5.3", name="GLM", context_length=200_000, max_output_tokens=8192)
    dialog = ModelPickerDialog(_catalog(odd_one, good), lambda: (None, "e", False))
    table = dialog.table
    rows = {table.topLevelItem(i).text(0): table.topLevelItem(i) for i in range(2)}
    assert set(rows) == {"local/odd", "z-ai/glm-5.3"}
    # No context length is shown for it, as for one that states none.
    assert rows["local/odd"].text(CONTEXT) == ""
    assert rows["local/odd"].data(CONTEXT, Qt.UserRole) is None
    assert "Writes up to" not in rows["local/odd"].toolTip(0)
    assert rows["z-ai/glm-5.3"].text(CONTEXT) == "200k"
    assert rows["z-ai/glm-5.3"].data(CONTEXT, Qt.UserRole) == 200_000
    assert "Writes up to 8,192 tokens" in rows["z-ai/glm-5.3"].toolTip(0)
    # And the list still sorts by that column, either way.
    for order in (Qt.DescendingOrder, Qt.AscendingOrder):
        table.sortItems(CONTEXT, order)
        assert {table.topLevelItem(i).text(0) for i in range(2)} == set(rows)
    dialog.deleteLater()


# --- a video model's listing ----------------------------------------------------------------

DURATION = VideoParam("duration", "Duration", "select", (("5", "5 seconds"),), default="5")
RESOLUTION = VideoParam("resolution", "Resolution", "select", (("480p", "480p"),), default="480p")


def _video_dialog(window, model: VideoModelInfo) -> VideoDialog:  # noqa: F811
    """The dialog on a listing kept as the app keeps the day's."""
    with_key(window)
    window.config.video_models = [model_entry(model)]
    window.config.video_models_fetched_at = utc_now_iso()
    window.config.video_model = model.id
    return VideoDialog(window.session, catalog=window.video_catalog, parent=window)


@pytest.mark.parametrize(
    "default",
    [10**400, float("nan"), float("inf"), "five", [5], {"a": 1}, 10**300],
    ids=lambda default: repr(default)[:14],
)
def test_the_video_dialog_opens_whatever_a_number_settings_default_is(
    app,
    window,  # noqa: F811
    default,
):
    """A number setting whose default has 400 digits, in the listing kept
    for the day, and the video dialog couldn't be opened for that model."""
    cfg = VideoParam("cfg", "Cfg", "number", default=default, minimum=0.0, maximum=1.0)
    steps = VideoParam("steps", "Steps", "number", default=0.5, minimum=0.0, maximum=1.0)
    model = VideoModelInfo(id="odd-video", name="Odd", api="nanogpt", params=(DURATION, cfg, steps))
    dialog = _video_dialog(window, model)
    # Not set, as a setting with no default: the model's own goes. In what
    # is sent, not only in what the boxes say: the request starts from the
    # listing's defaults, and carried this one all the same.
    assert "cfg" not in dialog.settings() and "cfg" not in dialog.sent_settings()
    assert dialog.settings()["steps"] == 0.5 and dialog.sent_settings()["steps"] == 0.5
    dialog.deleteLater()


@pytest.mark.parametrize(
    "pricing",
    [
        {"per_second": -0.5, "default_duration": 5},
        {"per_video": 1e300},
        {"per_video": float("nan")},
        {"per_second_by_resolution": {"480p": 0.18}, "default_duration": 5},
    ],
    ids=["below zero", "1e300", "not a number", "an ordinary price"],
)
def test_the_video_dialog_never_shows_a_price_that_can_be_none(
    app,
    window,  # noqa: F811
    pricing,
):
    """A video listed at $-0.50 a second was offered as "Generate video
    ($-2.50)", to be accepted at that; one at 1e300 a video made a button of
    322 characters and a dialog 2,333 pixels wide."""
    params = (DURATION, RESOLUTION)
    model = VideoModelInfo(id="odd-video", name="Odd", api="nanogpt", params=params)
    dialog = _video_dialog(window, VideoModelInfo(**{**vars(model), "pricing": pricing}))
    shown = [dialog.cost_banner.text(), dialog.price.text(), dialog.accept_cost.text()]
    shown.append(dialog.generate_button.text())
    assert not any("$-" in text or "nan" in text or "e+" in text for text in shown), shown
    if "per_second_by_resolution" in pricing:
        assert dialog.generate_button.text() == "Generate video ($0.90)"
        assert "about $0.90, as much as ~10 pictures" in dialog.cost_banner.text()
    else:
        assert dialog.generate_button.text() == "Generate video (price unknown)"
        assert "Price unknown" in dialog.price.text()
        assert dialog.accept_cost.text().startswith("I accept sending this without knowing")
    dialog.deleteLater()


def test_the_video_dialog_holds_a_services_own_price_to_the_same(
    app,
    window,  # noqa: F811
    monkeypatch,
):
    """WaveSpeed prices each request itself, and what it answers is shown
    only if it can be a price."""
    # Nothing is asked: the answers are given here.
    monkeypatch.setattr(window.video_catalog, "price", lambda *args, **kwargs: None)
    model = VideoModelInfo(id="odd-video", name="Odd", api="wavespeed", params=(DURATION,))
    dialog = _video_dialog(window, model)
    for amount, button in (
        (-2.5, "price unknown"),
        (float("inf"), "price unknown"),
        (1.25, "$1.25"),
    ):
        dialog._remote_quotes.clear()
        dialog._on_priced("odd-video", dialog.sent_settings(), amount, "WaveSpeed's own price")
        assert dialog.generate_button.text() == f"Generate video ({button})"
    dialog.deleteLater()


# --- the settings' lock on the window's thread ----------------------------------------------


def test_the_session_waits_for_a_save_of_the_settings_as_long_as_the_window_does():
    """A guard: one limit, said in two places (the engine imports nothing of
    the window's)."""
    assert session_module.WINDOW_SAVE_SECONDS == window_saves.SAVE_WAIT_SECONDS
