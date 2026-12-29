"""What the review of 3.6.0rc2 found in the network code (Dec 2026), where it
takes the window: each fails on 676fa5c but where it says it is a guard."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QMessageBox

from sealedlore.models.config import ProviderConfig
from sealedlore.providers.base import StreamCancelled
from sealedlore.providers.chutes_provider import ChutesE2EEProvider
from sealedlore.storage.repository import StoryBundle, save_story_bundle
from tests.conftest import make_exchange
from tests.test_chat_gui import app, make_chat, wait_for  # noqa: F401 - app is a fixture
from tests.test_chutes_wiring import MODEL, NANO, chutes, chutes_record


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
