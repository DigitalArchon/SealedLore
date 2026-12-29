"""What a second review found in the fixes of the first, in the window: each
fails on 05309433 but where it says it is a guard."""

from __future__ import annotations

import os
import threading
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QTimer

from sealedlore.gui import window_saves
from sealedlore.gui.main_window import MainWindow
from sealedlore.providers import images as images_module
from sealedlore.storage.images import load_generated_images
from sealedlore.storage.repository import CONFIG_LOCK, load_config, read_api_log
from tests.test_chat_gui import app, wait_for  # noqa: F401 - app is a fixture
from tests.test_images_gui import duellist_request, failed_widgets
from tests.test_images_gui import window as story_window  # noqa: F401 - a fixture
from tests.test_review_3_6_network import LINKS, Service
from tests.test_review_3_6_storage_gui import disk_  # noqa: F401 - a fixture

# --- 5: the settings, while another thread is saving them ---------------------------------


@pytest.mark.parametrize("how", ["again", "timer", "a save"])
def test_the_settings_are_never_waited_for_behind_another_threads_save(
    app,  # noqa: F811
    tmp_path,
    monkeypatch,
    how: str,
):
    monkeypatch.setattr(window_saves, "SAVE_WAIT_SECONDS", 0.1, raising=False)
    window = MainWindow(root=tmp_path, use_mock=True)
    holds, release = threading.Event(), threading.Event()

    def saving() -> None:
        with CONFIG_LOCK:
            holds.set()
            release.wait(5)

    worker = threading.Thread(target=saving, daemon=True)
    try:
        window.config.show_dice_rolls = not window.config.show_dice_rolls
        window._note_unsaved(window_saves.SETTINGS, OSError("no room"))
        worker.start()
        assert holds.wait(5)
        ran: list[bool] = []
        QTimer.singleShot(0, window, lambda: ran.append(release.is_set()))
        began = time.monotonic()
        {"again": window._save_again, "timer": window._try_saving, "a save": window._save_config}[
            how
        ]()
        took = time.monotonic() - began
        app.processEvents()
        assert took < 1.0 and ran == [False]
        assert window_saves.SETTINGS in window._unsaved
        assert not window.saving_banner.isHidden()
        window.config.text_scale = 1.25
        release.set()
        worker.join(5)
        window._try_saving()
        assert not window._unsaved
        after = load_config(tmp_path)
        assert after.text_scale == 1.25
        assert after.show_dice_rolls == window.config.show_dice_rolls
    finally:
        release.set()
        window.close()


# --- 6: a picture paid for that never came, on a full disk ----------------------------------


@pytest.mark.parametrize("card", [False, True])
def test_the_charge_of_a_picture_that_never_came_is_counted_once_there_is_room(
    app,  # noqa: F811
    story_window,  # noqa: F811
    disk_,  # noqa: F811
    monkeypatch,
    card: bool,
):
    monkeypatch.setattr(images_module, "AGAIN_SECONDS", 0.0)
    monkeypatch.setattr(images_module, "PATIENCE_SECONDS", 0.0)
    window = story_window
    service = Service({"cost": 0.04, "data": [{"url": LINKS + "a.png"}]}, status=410)
    handle = service.handle

    def filling(request):
        disk_.full = True
        return handle(request)

    monkeypatch.setattr(service, "handle", filling)
    changes = {"anchor_node_id": None, "background": True} if card else {}
    window.image_jobs.start(duellist_request(window, **changes), service.client())
    wait_for(app, lambda: not window.image_jobs.pending())
    assert window_saves.PICTURES in window._unsaved
    for widget in failed_widgets(app, window):
        window.transcript.failed_picture_action.emit(widget.job_id, "dismiss")
    assert not window.image_jobs.failures and window_saves.PICTURES in window._unsaved
    disk_.full = False
    window._save_again()
    assert not window._unsaved and service.paid == 1
    story_id = window.session.story.id
    log = read_api_log(story_id, window.root)
    assert [entry["kind"] for entry in log][-2:] == ["image_request", "image_response"]
    assert log[-1]["usage"]["cost"] == 0.04
    assert load_generated_images(story_id, window.root) == []
