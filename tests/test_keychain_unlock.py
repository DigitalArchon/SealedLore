"""Unlock (storage/keychain.unlock; the window's Unlock keychain…, Settings' Unlock…).

A locked keychain is never asked for its password by the start (its prompt would
stay on the screen until answered, after the app had gone too), so the keys it
holds stay unread until the author asks: Unlock raises the prompt once, nothing
waits for it on the window's thread, and once the password is given the keys are
read with no restart. Never the real keychain: a backend of the test's own, and
keychain._state standing in for the collection's Locked property."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest
from keyring.errors import KeyringLocked

from sealedlore.models.config import Config, ProviderConfig
from sealedlore.storage import keychain
from sealedlore.storage.repository import (
    copy_config,
    keep_refilled,
    keys_held_back,
    load_config_or_recover,
    refill_keys,
    save_config,
)

KEY = "sk-glass-harbor-0001"


class LockedKeychain:
    """keyring's Secret Service backend over a collection that is `locked`:
    unlocking it raises the desktop's prompt (`prompts`), which waits for its
    password (`answer`), or is cancelled (`cancel`)."""

    priority = 5

    def __init__(self, inner) -> None:
        self.inner = inner
        self.locked = False
        self.cancel = False
        self.prompts: list[str] = []
        self.answer = threading.Event()

    def _unlock(self, what: str) -> None:
        if self.locked:
            self.prompts.append(what)
            self.answer.wait(30)
            if self.cancel:
                raise KeyringLocked("Failed to unlock the collection!")
            self.locked = False

    def get_preferred_collection(self):
        self._unlock("unlock")
        return SimpleNamespace(connection=SimpleNamespace(close=lambda: None))

    def get_password(self, service, name):
        self._unlock("get")
        return self.inner.get_password(service, name)

    def set_password(self, service, name, value):
        self._unlock("set")
        self.inner.set_password(service, name, value)

    def delete_password(self, service, name):
        self._unlock("delete")
        self.inner.delete_password(service, name)


@pytest.fixture
def ring(memory_keychain, monkeypatch, tmp_path):
    """The keys saved while it was open, then the keychain locked, as at a
    start after login with the wallet closed."""
    monkeypatch.setattr(keychain, "ANSWER_SECONDS", 0.3)
    ring = LockedKeychain(memory_keychain)
    keychain.use_backend(ring)
    monkeypatch.setattr(
        keychain,
        "_state",
        lambda b: (
            (keychain.LOCKED if b.locked else keychain.OPEN) if b is ring else keychain.UNKNOWN
        ),
    )
    save_config(
        Config(
            providers=[
                ProviderConfig(name="default", base_url="https://nano-gpt.com/api/v1", api_key=KEY)
            ],
            active_provider_name="default",
        ),
        root=tmp_path,
    )
    keychain.forget()
    ring.locked = True
    yield ring
    ring.cancel = False
    ring.answer.set()
    deadline = time.monotonic() + 5
    while keychain._asker is not None and time.monotonic() < deadline:
        time.sleep(0.01)


def _until(done, seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + seconds
    while not done() and time.monotonic() < deadline:
        time.sleep(0.01)
    return done()


def test_unlock_asks_once_waits_for_nothing_and_the_keys_are_read_then(ring, tmp_path):
    config, notice = load_config_or_recover(root=tmp_path)
    assert ring.prompts == [] and config.active_provider().api_key == ""
    assert "which is locked, so they couldn't be read: Unlock keychain… asks" in notice
    assert keys_held_back(config, tmp_path)

    told: list[bool] = []
    began = time.monotonic()
    assert keychain.unlock(told.append) == keychain.ASKED
    assert time.monotonic() - began < 0.1, "nothing waits for the prompt"
    assert _until(lambda: ring.prompts == ["unlock"])
    # Pressed again, and a read meanwhile: no second prompt.
    assert keychain.unlock(told.append) == keychain.WAITING
    with pytest.raises(keychain.Unlocking):
        keychain.read("provider:default", tmp_path)
    assert ring.prompts == ["unlock"]

    ring.answer.set()  # its password given
    assert _until(lambda: told == [True, True])
    refilled, note = refill_keys(copy_config(config), tmp_path)
    assert note is None
    assert keep_refilled(config, refilled, tmp_path) == ["provider:default"]
    assert config.active_provider().api_key == KEY and not keys_held_back(config, tmp_path)


def test_a_prompt_cancelled_is_said_and_unlock_asks_again(ring):
    told: list[bool] = []
    ring.cancel = True
    keychain._seen[0] = keychain.LOCKED  # as the start's read found it
    assert keychain.unlock(told.append) == keychain.ASKED
    ring.answer.set()
    assert _until(lambda: told == [False]) and ring.locked
    ring.cancel = False
    assert keychain.unlock(told.append) == keychain.ASKED
    assert _until(lambda: told == [False, True]) and not ring.locked
    assert ring.prompts == ["unlock", "unlock"]
    assert keychain.unlock(told.append) == keychain.OPEN_ALREADY


def test_a_key_typed_meanwhile_stands(ring, tmp_path):
    config, _notice = load_config_or_recover(root=tmp_path)
    ring.locked = False
    copy = copy_config(config)
    config.active_provider().api_key = "sk-typed-meanwhile"
    refilled, _note = refill_keys(copy, tmp_path)
    assert keep_refilled(config, refilled, tmp_path) == []
    assert config.active_provider().api_key == "sk-typed-meanwhile"


def _pump(done, seconds: float = 5.0) -> bool:
    from PySide6.QtCore import QCoreApplication

    deadline = time.monotonic() + seconds
    while not done() and time.monotonic() < deadline:
        QCoreApplication.processEvents()
        time.sleep(0.01)
    return done()


def test_the_window_offers_unlock_and_reads_the_keys_without_a_restart(ring, tmp_path):
    pytest.importorskip("PySide6")
    from sealedlore.gui.main_window import MainWindow

    window = MainWindow(root=tmp_path, use_mock=True)
    shown: list[str] = []
    window.statusBar().messageChanged.connect(shown.append)
    assert ring.prompts == [] and window.unlock_button.isVisibleTo(window)
    assert window.config.active_provider().api_key == ""
    began = time.monotonic()
    window.unlock_keychain()
    assert time.monotonic() - began < 0.2, "the window's thread waits for nothing"
    assert "asks for its password" in window.statusBar().currentMessage()
    assert _until(lambda: ring.prompts == ["unlock"])
    window.unlock_keychain()  # pressed again (from Settings): no second prompt
    ring.answer.set()
    assert _pump(lambda: window.config.active_provider().api_key == KEY)
    assert _pump(lambda: not window.unlock_button.isVisibleTo(window))
    assert "are read" in window.statusBar().currentMessage()
    assert shown.count("The API keys kept in the keychain are read.") == 1, "read once"
    assert ring.prompts == ["unlock"]
    window.close()


def test_settings_offers_unlock_and_a_save_after_it_keeps_the_key(ring, tmp_path):
    """Read meanwhile into the config in use, a key whose field still showed it
    blank was taken as emptied by Save, and deleted."""
    pytest.importorskip("PySide6")
    from sealedlore.gui.settings_dialog import SettingsDialog

    config, _notice = load_config_or_recover(root=tmp_path)
    asked = []
    dialog = SettingsDialog(config, None, root=tmp_path, unlock=lambda: asked.append(1))
    assert dialog.unlock_button.isVisibleTo(dialog) and "is locked" in dialog.unlock_note.text()
    dialog.unlock_button.click()
    assert asked == [1] and not dialog.unlock_button.isEnabled()
    dialog.keychain_answered(False)
    assert dialog.unlock_button.isEnabled() and "stayed locked" in dialog.unlock_note.text()

    # Unlocked, and the keys read into the config while the dialog is open.
    ring.locked = False
    refilled, _note = refill_keys(copy_config(config), tmp_path)
    keep_refilled(config, refilled, tmp_path)
    dialog._save()  # its field as it opened: blank
    account = keychain.account("provider:default", tmp_path)
    assert ring.inner.store[("SealedLore", account)] == KEY, "kept, not deleted"
    assert config.active_provider().api_key == KEY
    dialog.close()

    # Open again on the locked keychain: once read, the field shows the key.
    keychain.forget()
    ring.locked = True
    config, _notice = load_config_or_recover(root=tmp_path)
    dialog = SettingsDialog(config, None, root=tmp_path, unlock=lambda: None)
    assert dialog.api_key.text() == ""
    ring.locked = False
    refilled, _note = refill_keys(copy_config(config), tmp_path)
    keep_refilled(config, refilled, tmp_path)
    dialog.keys_read()
    assert dialog.api_key.text() == KEY and not dialog.unlock_button.isVisibleTo(dialog)
    dialog.close()
