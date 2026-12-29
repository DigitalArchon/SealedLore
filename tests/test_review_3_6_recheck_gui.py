"""What a third review found in the fixes of the second, in the window: each
fails on 99031681 but where it says it is a guard."""

from __future__ import annotations

import os
import shutil
import threading

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QMessageBox

from sealedlore.gui.main_window import MainWindow
from sealedlore.gui.settings_dialog import SettingsDialog
from sealedlore.models.config import Config, ProviderConfig
from sealedlore.models.image import GeneratedImage
from sealedlore.models.story import Story
from sealedlore.models.video import GeneratedVideo
from sealedlore.storage import keychain, repository
from sealedlore.storage.first_turn import FIRST_TURN_FILE
from sealedlore.storage.paths import story_dir
from sealedlore.storage.repository import (
    StoryBundle,
    copy_config,
    delete_story,
    keep_refilled,
    load_config,
    load_config_or_recover,
    load_story_bundle,
    refill_keys,
    save_config,
    save_story_bundle,
)
from tests.test_chat_gui import app, wait_for  # noqa: F401 - app is a fixture
from tests.test_keychain_unlock import KEY, ring  # noqa: F401 - ring is a fixture
from tests.test_review_3_6_plots_gui import starting_from_text

# --- the settings, changed while another thread is saving them ----------------------------


def test_settings_saved_behind_a_save_under_way_leave_the_old_pair_until_its_own(
    app,  # noqa: F811
    tmp_path,
    monkeypatch,
    memory_keychain,
):
    monkeypatch.setattr(keychain, "ANSWER_SECONDS", 20.0)
    config = Config(
        providers=[ProviderConfig(name="one", base_url="https://a.example.org/v1", api_key="OLD")],
        active_provider_name="one",
        key_storage="file",
    )
    save_config(config, tmp_path)
    window = MainWindow(root=tmp_path, use_mock=True)
    store = memory_keychain.set_password
    began, release = threading.Event(), threading.Event()

    def slow(*args) -> None:
        began.set()
        release.wait(10)
        store(*args)

    monkeypatch.setattr(memory_keychain, "set_password", slow)
    window.config.key_storage = "keychain"
    behind = threading.Thread(target=save_config, args=(window.config, tmp_path), daemon=True)
    behind.start()
    try:
        assert began.wait(5)
        dialog = SettingsDialog(window.config, None, root=tmp_path)
        dialog.base_url.setText("https://b.example.org/v1")
        dialog.api_key.setText("NEW")
        assert dialog._write()
        dialog.close()
        release.set()
        behind.join(10)
        known = dict(keychain._known)
        keychain.forget()
        (found,) = load_config(tmp_path).providers  # quit here, and started again
        assert (found.base_url, found.sendable().api_key) == ("https://a.example.org/v1", "OLD")
        keychain._known.update(known)
        assert window._save_config()
        keychain.forget()
        (found,) = load_config(tmp_path).providers
        assert (found.base_url, found.sendable().api_key) == ("https://b.example.org/v1", "NEW")
    finally:
        release.set()
        window.close()


def test_a_key_read_while_save_asks_its_question_is_kept(
    app,  # noqa: F811
    ring,  # noqa: F811
    tmp_path,
    monkeypatch,
):
    """Unlock's password given while the box is up: the keys were read into the
    settings in use, and Save went on with what it had read before."""
    config, _notice = load_config_or_recover(root=tmp_path)
    dialog = SettingsDialog(config, None, root=tmp_path, unlock=lambda: None)
    dialog.image_url.setText("http://192.168.1.9:8080/v1")
    dialog.image_key.setText("home")
    asked: list[str] = []

    def answered(*_args, **_how):
        asked.append(_args[1])
        ring.locked = False
        refilled, _note = refill_keys(copy_config(config), tmp_path)
        keep_refilled(config, refilled, tmp_path)
        dialog.keys_read()
        return QMessageBox.Yes

    monkeypatch.setattr(QMessageBox, "question", answered)
    assert dialog._write() and asked
    dialog.close()
    assert config.active_provider().api_key == KEY
    save_config(config, tmp_path)
    assert ring.inner.store[("SealedLore", keychain.account("provider:default", tmp_path))] == KEY


def test_nothing_in_the_window_waits_with_the_settings_held(app, tmp_path, monkeypatch):  # noqa: F811
    """A guard: a save's copy waits for whoever holds them, so nothing asks
    the keychain, the disk or the author inside."""
    config = Config(
        providers=[ProviderConfig(name="one", base_url="https://a.example.org/v1", api_key="OLD")],
        active_provider_name="one",
    )
    save_config(config, tmp_path)
    held = [0]
    real = repository.changing_config

    class Held:
        def __enter__(self):
            self.inner = real()
            self.inner.__enter__()
            held[0] += 1

        def __exit__(self, *exc):
            held[0] -= 1
            return self.inner.__exit__(*exc)

    def never_held(real):
        def checked(*args, **how):
            assert not held[0]
            return real(*args, **how)

        return checked

    monkeypatch.setattr(repository, "changing_config", Held)
    monkeypatch.setattr(keychain, "_ask", never_held(keychain._ask))
    monkeypatch.setattr(repository, "atomic_write_json", never_held(repository.atomic_write_json))
    dialog = SettingsDialog(config, None, root=tmp_path)
    dialog.api_key.setText("NEW")
    assert dialog._write()
    dialog.close()
    assert save_config(config, tmp_path) and not held[0]
    refilled, _note = refill_keys(copy_config(config), tmp_path)
    keep_refilled(config, refilled, tmp_path)


def test_a_new_phone_address_behind_a_slow_save_leaves_no_old_key(
    app,  # noqa: F811
    tmp_path,
    monkeypatch,
    memory_keychain,
):
    """The window's own save of it couldn't wait for the one under way, which
    was then the one to leave the old address out, and nothing removed its key."""
    monkeypatch.setattr(keychain, "ANSWER_SECONDS", 20.0)
    monkeypatch.setattr("sealedlore.gui.window_saves.SAVE_WAIT_SECONDS", 0.05)
    config = Config(
        providers=[ProviderConfig(name="one", base_url="https://a.example.org/v1", api_key="K1")],
        active_provider_name="one",
    )
    config.phone.onion.api_key, config.phone.service_id = "OLD-ONION", "old"
    save_config(config, tmp_path)
    window = MainWindow(root=tmp_path, use_mock=True)
    store = memory_keychain.set_password
    began, release = threading.Event(), threading.Event()

    def slow(*args) -> None:
        began.set()
        release.wait(10)
        store(*args)

    monkeypatch.setattr(memory_keychain, "set_password", slow)
    window.config.providers[0].api_key = "K2"
    under_way = threading.Thread(target=save_config, args=(window.config, tmp_path))
    under_way.start()
    assert began.wait(5)
    assert window.phone_new_address() is None
    release.set()
    under_way.join(10)
    window._try_saving()
    assert not window._unsaved
    assert set(memory_keychain.store.values()) == {"K2"}
    assert load_config(tmp_path).phone.service_id == ""
    window.close()


# --- a story's folder taken away while it is open ----------------------------------------------


@pytest.mark.parametrize("what", ["a video", "a picture"])
def test_what_is_paid_for_waits_for_an_open_storys_folder(app, tmp_path, what):  # noqa: F811
    """Taken away from outside (a sync, a file manager), not deleted here: the
    story is written again from memory, and what came meanwhile with it."""
    bundle = StoryBundle(story=Story(title="The Farm"))
    save_story_bundle(bundle, root=tmp_path)
    story_id = bundle.story.id
    window = MainWindow(root=tmp_path, use_mock=True)
    window.open_story(story_id)
    store = window.session.pictures
    shutil.rmtree(story_dir(story_id, tmp_path))
    assert store.alive()
    if what == "a video":
        record = GeneratedVideo(
            id="v1", prompt="snow", model="wan", status="pending", api="nanogpt", base_url="x"
        )
        window._on_video_accepted(story_id, record, store)
    else:
        store.keep("images/one.png", b"x")
        record = GeneratedImage(file="images/one.png", prompt="snow", model="hidream", size="")
        window._on_image_finished("job-1", story_id, [record], store)
    assert "picture or video just made" in window._whats_unsaved()
    window._try_saving()
    assert not window._unsaved
    kept = store.videos() if what == "a video" else store.images()
    assert [one.id for one in kept] == [record.id]
    assert load_story_bundle(story_id, root=tmp_path).story.title == "The Farm"
    window._close_story()
    delete_story(story_id, root=tmp_path)
    assert not store.alive()  # closed, then deleted: nothing waits for it
    window.close()


# --- an opening turn whose file couldn't be taken away ----------------------------------------


def test_an_opening_turn_answered_while_its_file_was_held_never_comes_back(
    app,  # noqa: F811
    tmp_path,
    monkeypatch,
):
    from pathlib import Path

    window = MainWindow(root=tmp_path, use_mock=True)
    starting_from_text(app, monkeypatch, window)
    story_id = window.session.story.id
    unlink = Path.unlink

    def held(path: Path, *args, **how) -> None:
        if path.name == FIRST_TURN_FILE:
            raise PermissionError(13, "in use")
        unlink(path, *args, **how)

    with monkeypatch.context() as in_use:
        in_use.setattr(Path, "unlink", held)
        window.composer.set_draft("I say something else.", None)
        window.send_turn()
        wait_for(app, lambda: not window._busy)
        window.session.delete_from(window.session.nodes[0].id)
        assert not window._unsaved
        window.close()
        assert (story_dir(story_id, tmp_path) / FIRST_TURN_FILE).exists()
        window = MainWindow(root=tmp_path, use_mock=True)
        window.open_story(story_id)
        assert window.session.nodes == [] and window.composer.draft()[0] == ""
        window.close()
