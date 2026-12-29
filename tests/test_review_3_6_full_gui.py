"""What a full review of the branch found (Dec 29 2026), in the window: each
fails on 4698cf82 but where it says it is a guard."""

from __future__ import annotations

import os
import threading

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

import sealedlore.gui.window_private as window_private
from sealedlore.models.config import ProviderConfig
from sealedlore.models.private import Attestation
from sealedlore.providers.tee import TeeRefused
from tests.test_chat_gui import app, make_chat, send, wait_for, window  # noqa: F401 - fixtures

# --- a TEE chat moved to another model while the first is still being attested ------------


class Enclaves:
    """Stand-in attestations, each held back until its model is let through."""

    def __init__(self, refused: str) -> None:
        self.gates = {"TEE/first": threading.Event(), "TEE/second": threading.Event()}
        self.refused = refused
        self.checked: list[str] = []

    def client(self):
        gates, refused, checked = self.gates, self.refused, self.checked

        class Tee:
            def __init__(self, _base, _key, model):
                self.model = model

            def attest(self):
                gates[self.model].wait(20)
                if self.model == refused:
                    raise TeeRefused(f"{self.model} offers no attestation")
                return Attestation(verified=True, level="full", signing_address="0xaa")

            def due(self):
                return False

            def check_reply(self, *_args, **_kwargs):
                checked.append(self.model)
                return "verified"

            def close(self):
                pass

        return Tee


@pytest.fixture
def moved(app, window, monkeypatch):  # noqa: F811
    """A chat begun on TEE/first and moved to TEE/second before that answered."""

    def make(refused: str):
        enclaves = Enclaves(refused)
        monkeypatch.setattr(window_private, "TeeClient", enclaves.client())
        offered: list[str] = []
        monkeypatch.setattr(window, "_offer_reattest", lambda why, for_chat: offered.append(why))
        real = window._attest_chat

        def attest() -> None:
            window.use_mock = False
            try:
                real()
            finally:
                window.use_mock = True

        monkeypatch.setattr(window, "_attest_chat", attest)
        endpoint = ProviderConfig(name="n", base_url="https://nano-gpt.com/api/v1", api_key="k")
        monkeypatch.setattr(window.config, "providers", [endpoint])
        monkeypatch.setattr(window.config, "active_provider_name", "n")
        make_chat(window, monkeypatch, model="TEE/first")
        window.session.provider.responses = ["Hi.", "Again."]
        monkeypatch.setattr(window, "_browse_models", lambda *_a, **_k: "TEE/second")
        window.choose_story_model()
        assert window.session.model == "TEE/second"
        return enclaves, offered

    return make


def answered(app, window, enclaves, model: str) -> None:  # noqa: F811
    out = len(window._attesting)
    enclaves.gates[model].set()
    wait_for(app, lambda: len(window._attesting) < out)


def test_one_models_attestation_never_opens_the_chat_for_another(app, window, moved):  # noqa: F811
    enclaves, offered = moved("TEE/second")
    session = window.session
    answered(app, window, enclaves, "TEE/second")
    assert offered and session.tee_block
    answered(app, window, enclaves, "TEE/first")
    assert session.tee_block and "TEE/second" in session.tee_block
    assert session.private_tee is None and session.story.chat_attestation is None
    assert "refused" in window._tee_state
    asked = len(session.provider.requests)
    send(app, window, "My secret")
    assert len(session.provider.requests) == asked, "nothing goes to a refused enclave"


def test_nor_while_the_others_is_still_out(app, window, moved):  # noqa: F811
    enclaves, _offered = moved("TEE/none")
    session = window.session
    answered(app, window, enclaves, "TEE/first")
    assert session.tee_block and session.private_tee is None
    assert window._tee_thread is not None, "its own is still waited for"
    answered(app, window, enclaves, "TEE/second")
    assert session.tee_block is None and session.private_tee.model == "TEE/second"
    send(app, window, "Hello")
    assert set(enclaves.checked) == {"TEE/second"}


def test_a_late_refusal_is_not_the_other_models(app, window, moved):  # noqa: F811
    enclaves, offered = moved("TEE/first")
    session = window.session
    answered(app, window, enclaves, "TEE/second")
    assert session.tee_block is None
    answered(app, window, enclaves, "TEE/first")
    assert session.tee_block is None and not offered
    assert "refused" not in window._tee_state
