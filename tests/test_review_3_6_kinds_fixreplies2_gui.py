"""What a reading of the fixes for replies, listings and streams found (Dec 30
2026), in the window: each fails on d0c968b8 but where it says it is a
guard."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication

from sealedlore.gui.video_dialog import VideoDialog
from sealedlore.gui.video_jobs import model_entry
from sealedlore.ids import utc_now_iso
from sealedlore.providers.videos import FrameInputs, VideoModelInfo, VideoParam, build_video_payload
from tests.test_videos_gui import window, with_key  # noqa: F401


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


# --- a video model's number settings --------------------------------------------------------

DURATION = VideoParam("duration", "Duration", "select", (("5", "5 seconds"),), default="5")


def _video_dialog(window, *params: VideoParam) -> VideoDialog:  # noqa: F811
    """The dialog on a listing kept as the app keeps the day's: read back
    as it was kept, by no parser."""
    model = VideoModelInfo(id="odd-video", name="Odd", api="nanogpt", params=(DURATION, *params))
    with_key(window)
    window.config.video_models = [model_entry(model)]
    window.config.video_models_fetched_at = utc_now_iso()
    window.config.video_model = model.id
    return VideoDialog(window.session, catalog=window.video_catalog, parent=window)


def _request(dialog: VideoDialog) -> dict:
    """The request's settings as they would go out."""
    payload = build_video_payload(dialog._info(), "p", dialog.sent_settings(), FrameInputs())
    return {key: value for key, value in payload.items() if key not in ("model", "prompt")}


@pytest.mark.parametrize(
    "default",
    [10**400, float("nan"), float("inf"), "five", [5], {"a": 1}, -3, 7],
    ids=lambda default: repr(default)[:14],
)
def test_a_setting_the_video_dialog_shows_as_not_set_is_not_sent(app, window, default):  # noqa: F811
    """A number setting whose default, in the listing kept for the day, is
    no number or is outside the setting's own lowest and highest: its box
    said "—", not set, the price and the tick were for a request without it,
    and the request carried it all the same."""
    cfg = VideoParam("cfg", "Cfg", "number", default=default, minimum=0.0, maximum=1.0)
    steps = VideoParam("steps", "Steps", "number", default=0.5, minimum=0.0, maximum=1.0)
    dialog = _video_dialog(window, cfg, steps)
    assert dialog._controls["cfg"].text() == "—"
    assert dialog.settings() == {"duration": "5", "steps": 0.5}
    # What is shown is what is sent.
    assert dialog.sent_settings() == {"duration": "5", "steps": 0.5}
    assert _request(dialog) == {"duration": "5", "steps": 0.5}
    dialog.deleteLater()


@pytest.mark.parametrize(
    "default", [10**400, float("inf"), "five", True], ids=lambda default: repr(default)[:14]
)
def test_nor_is_one_for_a_setting_with_no_lowest_and_highest(app, window, default):  # noqa: F811
    """The same for a setting that lists no limits."""
    dialog = _video_dialog(window, VideoParam("shift", "Shift", "number", default=default))
    assert dialog._controls["shift"].text() == "—"
    assert dialog.sent_settings() == {"duration": "5"}
    dialog.deleteLater()


@pytest.mark.parametrize(("default", "shown"), [("0.5", 0.5), (0.25, 0.25), ("1", 1.0)], ids=repr)
def test_a_default_kept_as_text_is_shown_and_sent_as_its_number(app, window, default, shown):  # noqa: F811
    """A guard: a listing that wrote its number as text, kept by an earlier
    version, is shown in the box as it was, and the number is what is sent."""
    cfg = VideoParam("cfg", "Cfg", "number", default=default, minimum=0.0, maximum=1.0)
    dialog = _video_dialog(window, cfg)
    assert dialog._controls["cfg"].value() == shown
    assert dialog.sent_settings() == {"duration": "5", "cfg": shown}
    # Put back to "—" by the author, the model's listed default goes: a number.
    dialog._controls["cfg"].setValue(dialog._controls["cfg"].minimum())
    assert dialog.sent_settings() == {"duration": "5", "cfg": shown}
    assert not isinstance(dialog.sent_settings()["cfg"], str)
    dialog.deleteLater()
