"""What the review of 3.6.0rc2 found in the network code (Dec 2026), where it
takes the window: each fails on 676fa5c but where it says it is a guard."""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QLabel, QMessageBox

from sealedlore.models.config import ProviderConfig
from sealedlore.providers import images as images_module
from sealedlore.providers.base import StreamCancelled
from sealedlore.providers.chutes_provider import ChutesE2EEProvider
from sealedlore.storage.images import load_generated_images
from sealedlore.storage.repository import StoryBundle, read_api_log, save_story_bundle
from tests.conftest import make_exchange
from tests.test_chat_gui import app, make_chat, wait_for  # noqa: F401 - app is a fixture
from tests.test_chutes_wiring import MODEL, NANO, chutes, chutes_record
from tests.test_images_gui import duellist_request, failed_widgets
from tests.test_images_gui import window as story_window  # noqa: F401 - a fixture
from tests.test_review_3_6_network import LINKS, Service
from tests.test_review_3_6_storage_gui import disk_  # noqa: F401 - a fixture


def test_a_stop_pressed_for_a_turn_isnt_the_windows_own_check(
    app,  # noqa: F811
    tmp_path,
    monkeypatch,
    story,
    cast,
):
    """An end-to-end encrypted model is attested as its chat opens, by the
    client its turns go through: a Stop pressed for a turn meanwhile ended the
    check too, and a dialog said the enclave couldn't be attested; and Try
    again could only say the same, the Stop standing until the next turn."""
    from sealedlore.gui.main_window import MainWindow

    bundle = StoryBundle(story=story, cast=cast, nodes=make_exchange(2))
    bundle.story.active_leaf_id = "a1"
    bundle.story.held_character_id = "char-serrik"
    save_story_bundle(bundle, root=tmp_path)
    window = MainWindow(root=tmp_path, use_mock=True)
    window.show()
    window.open_story(story.id)
    try:
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
        endpoints = [ProviderConfig(name="n", base_url=NANO, api_key="k"), chutes()]
        monkeypatch.setattr(window.config, "providers", endpoints)
        monkeypatch.setattr(window.config, "active_provider_name", "n")
        monkeypatch.setattr(window, "_attest_chat", lambda: None)
        make_chat(window, monkeypatch, model=f"Chutes::{MODEL}", keep="memory")

        def attest(self, model):
            if self._cancelled:
                raise StreamCancelled()
            return chutes_record()

        monkeypatch.setattr(ChutesE2EEProvider, "check_offered", lambda self, model: None)
        monkeypatch.setattr(ChutesE2EEProvider, "attest", attest)
        window.use_mock = False
        window._discard_provider()
        window._sealed_chat_provider().cancel()
        settings = window.config.endpoint_for(window.session.model)
        window._start_attestation(settings.model_copy(update={"model": MODEL}))
        wait_for(app, lambda: window._tee_state != "checking…")
        assert "Chutes" in window._tee_state
        window.use_mock = True
        window._discard_provider()
    finally:
        window._chat_allows_close = lambda: True
        window.close()


def test_what_a_tee_mark_says_of_a_receipt_is_true():
    """The tooltips said a receipt was read whatever the check had read."""
    from sealedlore.gui.transcript import TEE_MARK_TIPS

    assert "receipt says it was served after this request was sent" in TEE_MARK_TIPS["verified"]
    assert "its receipt was read" in TEE_MARK_TIPS["signed"]
    assert "came with no receipt this app could check" in TEE_MARK_TIPS["unchecked"]
    # A mark saved by an earlier version may stand for a reply without one.
    for mark in ("verified", "signed", "received"):
        assert "before SealedLore 3.6.0, the receipt may have been missing" in TEE_MARK_TIPS[mark]


def test_a_chutes_messages_tooltip_says_how_the_reply_came():
    """It said the reply was "sent whole", as before replies were streamed."""
    from sealedlore.gui.transcript import tee_tip

    tip = tee_tip("encrypted", None, "chutes", "ab12cd34")
    assert "whole" not in tip and "each sealed piece in its place" in tip


# --- N7: a picture made, whose download dropped -------------------------------------------


def lost_link(monkeypatch) -> Service:
    """A service whose picture comes as a link that can't be fetched."""
    monkeypatch.setattr(images_module, "AGAIN_SECONDS", 0.0)
    monkeypatch.setattr(images_module, "PATIENCE_SECONDS", 0.0)
    return Service({"cost": 0.04, "data": [{"url": LINKS + "a.png"}]}, drops=10_000)


def test_retry_fetches_a_picture_that_was_made(app, story_window, monkeypatch):  # noqa: F811
    """It sent the request again, and paid for another."""
    window, service = story_window, lost_link(monkeypatch)
    monkeypatch.setattr(window.session, "image_client", service.client)
    window.image_jobs.start(duellist_request(window), service.client())
    wait_for(app, lambda: not window.image_jobs.pending())
    (widget,) = failed_widgets(app, window)
    said = " ".join(label.text() for label in widget.findChildren(QLabel))
    assert "was made, but couldn't be fetched" in said
    assert "nothing more is drawn, or charged" in said
    service.drops = 0
    window.transcript.failed_picture_action.emit(widget.job_id, "retry")
    wait_for(app, lambda: not window.image_jobs.pending())
    assert service.paid == 1 and not failed_widgets(app, window)
    (record,) = load_generated_images(window.session.story.id, window.root)
    assert record.cost == 0.04 and record.anchor_node_id == "a0"


def test_a_card_or_background_picture_not_fetched_is_asked_about(
    app,  # noqa: F811
    story_window,  # noqa: F811
    monkeypatch,
):
    """It has no place in the story for a Retry: it was a notice, and gone."""
    window, service = story_window, lost_link(monkeypatch)
    monkeypatch.setattr(window.session, "image_client", service.client)
    request = duellist_request(window, anchor_node_id=None, background=True)
    for _ in range(2):
        window.image_jobs.start(request, service.client())
    wait_for(app, lambda: not window.image_jobs.pending())
    (box,) = window.findChildren(QMessageBox)
    assert box.isVisible() and box.text() == "2 pictures were asked for, but couldn't be fetched."
    service.drops = 0
    next(b for b in box.buttons() if b.text() == "Fetch again").click()
    wait_for(app, lambda: not window.image_jobs.pending())
    assert service.paid == 2, "once each, and never again"
    assert len(load_generated_images(window.session.story.id, window.root)) == 2
    assert not window._unfetched
    wait_for(app, lambda: not window.findChildren(QMessageBox))
    # A chat kept in memory only takes its pictures with it: nothing to ask.
    window._unfetched = [SimpleNamespace(store=SimpleNamespace(alive=lambda: False))]
    window._ask_to_fetch()
    assert not window._unfetched and not window.findChildren(QMessageBox)


def test_a_picture_paid_for_as_the_disk_fills_is_filed_once_there_is_room(
    app,  # noqa: F811
    story_window,  # noqa: F811
    disk_,  # noqa: F811
    monkeypatch,
):
    """Its file couldn't be written, so the picture went, and Retry paid for
    another; the window's own wait for room had only its record to file."""
    window = story_window
    service = Service({"cost": 0.04, "data": [{"url": LINKS + "a.png"}]})
    handle = service.handle

    def filling(request):
        disk_.full = True
        return handle(request)

    monkeypatch.setattr(service, "handle", filling)
    window.image_jobs.start(duellist_request(window), service.client())
    wait_for(app, lambda: not window.image_jobs.pending())
    assert not failed_widgets(app, window) and window._unsaved
    story_id = window.session.story.id
    assert load_generated_images(story_id, window.root) == []
    disk_.full = False
    window._save_again()
    (record,) = load_generated_images(story_id, window.root)
    assert window.session.pictures.read(record.file) and not window._unsaved
    assert service.paid == 1
    costs = [e["usage"]["cost"] for e in read_api_log(story_id, window.root) if "usage" in e]
    assert costs == [0.04]


def test_a_fetch_stopped_by_closing_isnt_asked_about(app, story_window, monkeypatch):  # noqa: F811
    """The author has just agreed to go without it: no box over a window
    that is closing."""
    window, service = story_window, lost_link(monkeypatch)
    monkeypatch.setattr(window.session, "image_client", service.client)
    request = duellist_request(window, anchor_node_id=None, background=True)
    window.image_jobs.start(request, service.client())
    wait_for(app, lambda: not window.image_jobs.pending())
    (box,) = window.findChildren(QMessageBox)
    monkeypatch.setattr(images_module, "AGAIN_SECONDS", 0.05)
    monkeypatch.setattr(images_module, "PATIENCE_SECONDS", 60.0)
    next(b for b in box.buttons() if b.text() == "Fetch again").click()
    asked = len(service.asked)
    wait_for(app, lambda: len(service.asked) > asked)
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.Yes)
    assert window._images_allow_close()
    wait_for(app, lambda: not window.image_jobs.pending())
    wait_for(app, lambda: not window.findChildren(QMessageBox))
    assert not window._unfetched
