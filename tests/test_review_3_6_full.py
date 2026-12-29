"""What a full review of the branch found (Dec 29 2026): each fails on
4698cf82 but where it says it is a guard."""

from __future__ import annotations

import pytest

from sealedlore import cli
from sealedlore.engine.attestation_check import check_attestation
from sealedlore.models.config import ProviderConfig
from sealedlore.providers.base import ProviderError
from sealedlore.providers.private_mode import PrivateModeProvider
from sealedlore.providers.tee import OUT_OF_REACH, TeeClient, TeeRefused
from sealedlore.storage.repository import load_config

# --- the network -------------------------------------------------------------------------


def test_the_session_never_sends_on_another_models_attestation(tmp_path, story, cast):
    from sealedlore.engine.session import StorySession
    from sealedlore.models.config import Config
    from sealedlore.providers.mock import MockChatProvider
    from sealedlore.storage.repository import StoryBundle

    story.mode = "chat"
    story.defaults.main_model = "TEE/second"
    session = StorySession(
        StoryBundle(story=story, cast=cast), Config(), MockChatProvider(), root=tmp_path
    )
    tee = TeeClient("https://nano-gpt.com/api/v1", "k", "TEE/first")
    tee.due = lambda: False
    session.private_tee = tee
    assert session._tee_waits()
    with pytest.raises(TeeRefused, match="TEE/second's enclave hasn't been attested"):
        session._tee_guard()
    tee.model = "TEE/second"  # a guard: its own opens it
    session._tee_guard()
    assert not session._tee_waits()


def test_configure_takes_the_same_key_for_a_new_address(tmp_path, capsys):
    def configure(*args: str) -> str:
        assert cli.main(["--data-dir", str(tmp_path), "configure", *args]) == 0
        return capsys.readouterr().err

    configure("--key-storage", "file", "--base-url", "https://one.example/v1", "--api-key", "sk")
    said = configure("--base-url", "https://two.example/v1")
    assert "isn't sent to https://two.example" in said, "a guard: a kept key stays where it was for"
    assert load_config(tmp_path).active_provider().sendable().key_withheld
    said = configure("--base-url", "https://two.example/v1", "--api-key", "sk")
    assert "isn't sent" not in said
    assert not load_config(tmp_path).active_provider().sendable().key_withheld
    # And over plain http to another machine, where it says it is sent.
    said = configure("--base-url", "http://192.168.7.9:8080/v1", "--api-key", "sk")
    assert "it is sent there" in said and "isn't sent" not in said
    assert not load_config(tmp_path).active_provider().sendable().key_withheld


def test_a_private_models_check_that_never_ran_is_no_refusal(monkeypatch):
    def out_of_reach(_self, *_args):
        failure = ProviderError("no address for nano-gpt.com")
        failure.unreached = OUT_OF_REACH
        raise failure

    monkeypatch.setattr(PrivateModeProvider, "still_offered", lambda _self, _model: None)
    monkeypatch.setattr(PrivateModeProvider, "attest", out_of_reach)
    endpoint = ProviderConfig(
        name="n", base_url="https://nano-gpt.com/api/v1", api_key="k", model="private/glm-5-3"
    )
    check = check_attestation(endpoint)
    assert check.outcome == "error" and "Refused" not in check.headline
