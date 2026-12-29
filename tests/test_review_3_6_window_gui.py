"""What the review of 3.6.0rc2 found in the window (Dec 2026): each test fails on
the code before its fix, unless it says it holds what a fix must leave as it was.
Every key, address and story here is made up."""

from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtGui import QAction  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QAbstractButton,
    QApplication,
    QInputDialog,
    QLabel,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTabBar,
    QWidget,
)

from sealedlore.engine.branches import Branch  # noqa: E402
from sealedlore.engine.look_sheet import sheet_for  # noqa: E402
from sealedlore.engine.part_words import Proposal  # noqa: E402
from sealedlore.engine.session_plot import SessionNotice  # noqa: E402
from sealedlore.engine.session_reasoning import ReasoningRuntime  # noqa: E402
from sealedlore.gui import own_image_server, people_page  # noqa: E402
from sealedlore.gui.banners import HeldAwayBanner  # noqa: E402
from sealedlore.gui.branch_bar import BranchBar  # noqa: E402
from sealedlore.gui.choices_row import ChoicesRow  # noqa: E402
from sealedlore.gui.composer import SCOPE_LABELS  # noqa: E402
from sealedlore.gui.fill_gaps import FillGapsDialog  # noqa: E402
from sealedlore.gui.main_window import STILL_STOPPING, MainWindow  # noqa: E402
from sealedlore.gui.note_dialog import NoteDialog  # noqa: E402
from sealedlore.gui.picture_choose import choose_character  # noqa: E402
from sealedlore.gui.picture_use import CHARACTER, UsePictureDialog  # noqa: E402
from sealedlore.gui.placeholder_dialog import ConvertDialog  # noqa: E402
from sealedlore.gui.plot_editor import PlotEditorWindow  # noqa: E402
from sealedlore.gui.portraits_dialog import PortraitsDialog  # noqa: E402
from sealedlore.gui.restyle_dialog import RestyleDialog  # noqa: E402
from sealedlore.gui.saved_prompts import SavedPrompts, SavedPromptsButton  # noqa: E402
from sealedlore.gui.settings_dialog import SettingsDialog  # noqa: E402
from sealedlore.gui.start_players import StartPlayers  # noqa: E402
from sealedlore.gui.worker import as_job  # noqa: E402
from sealedlore.gui.workers import still_running  # noqa: E402
from sealedlore.models.character import Character  # noqa: E402
from sealedlore.models.config import (  # noqa: E402
    Config,
    EmbeddingProviderConfig,
    MediaEndpoint,
    ProviderConfig,
    SavedPrompt,
)
from sealedlore.models.image import ImageRef  # noqa: E402
from sealedlore.models.story import Story  # noqa: E402
from sealedlore.providers.base import TextDelta  # noqa: E402
from sealedlore.storage import disk, keychain  # noqa: E402
from sealedlore.storage.images import write_story_file  # noqa: E402
from sealedlore.storage.repository import (  # noqa: E402
    StoryBundle,
    copy_config,
    keep_refilled,
    load_config_or_recover,
    refill_keys,
    save_config,
    save_story_bundle,
)
from tests.conftest import make_exchange  # noqa: E402
from tests.test_connect import silent  # noqa: E402, F401 - a fixture
from tests.test_images import PNG  # noqa: E402
from tests.test_keychain_unlock import KEY, ring  # noqa: E402, F401 - a fixture
from tests.test_never_freeze_gui import _never_opened_here  # noqa: E402

NANO = "https://nano-gpt.com/api/v1"
ELSEWHERE = "https://api.elsewhere.example/v1"
LOCAL = "http://127.0.0.1:11434/v1"


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


# --- 1, 3, 4: keys a locked keychain held back as Settings opened -----------------------


def _asked(monkeypatch, answer=QMessageBox.No) -> list[str]:
    said: list[str] = []

    def question(_parent, title, text, _buttons, default):
        assert default == QMessageBox.No
        said.append(f"{title} {text}")
        return answer

    monkeypatch.setattr(QMessageBox, "question", question)
    return said


def _locked(ring, root: Path, config: Config) -> Config:  # noqa: F811
    """`config` saved with its keys in the keychain, then read at a start that finds
    the keychain locked."""
    ring.locked = False
    ring.inner.store.clear()  # the fixture's own
    save_config(config, root=root)
    keychain.forget()
    ring.locked = True
    config, _notice = load_config_or_recover(root=root)
    return config


def _settings(config: Config, root: Path) -> SettingsDialog:
    dialog = SettingsDialog(config, None, root=root, unlock=lambda: None)
    dialog.saved.connect(lambda: save_config(config, root=root))
    return dialog


def _unlock(ring, dialog: SettingsDialog, root: Path) -> None:  # noqa: F811
    """What the window does once Unlock's prompt has been answered."""
    ring.locked = False
    read, _note = refill_keys(copy_config(dialog.config), root)
    keep_refilled(dialog.config, read, root)
    dialog.keys_read()


def _sent(config: Config) -> dict[str, tuple[str, str]]:
    """Each chat endpoint's address, and the key its requests carry."""
    return {p.name: (p.base_url, p.sendable().api_key) for p in config.providers}


def _two() -> Config:
    return Config(
        providers=[
            ProviderConfig(name="NanoGPT", base_url=NANO, api_key=KEY),
            ProviderConfig(name="Router", base_url="https://router.example/v1", api_key="sk-r"),
        ],
        active_provider_name="NanoGPT",
    )


def _rename(dialog: SettingsDialog, row: int, name: str, address: str = "") -> None:
    dialog.endpoint_list.setCurrentRow(row)
    dialog.provider_name.setText(name)
    if address:
        dialog.base_url.setText(address)


@pytest.mark.parametrize("answer", (QMessageBox.No, QMessageBox.Yes))
def test_a_key_the_save_itself_reads_is_asked_about_before_it_goes_elsewhere(
    app,
    ring,  # noqa: F811
    tmp_path,
    monkeypatch,
    answer,
):
    """Renamed and given another address in one Save, its key held back until the Save
    read it: it was taken for one typed for the new address, and nothing was asked."""
    said = _asked(monkeypatch, answer)
    config = _locked(ring, tmp_path, _two())
    dialog = _settings(config, tmp_path)
    _rename(dialog, 0, "Elsewhere", ELSEWHERE)
    ring.locked = False
    dialog.save_and_stay()
    assert len(said) == 1 and "Use the saved key with api.elsewhere.example?" in said[0]
    assert "Elsewhere: saved for https://nano-gpt.com" in said[0] and KEY not in said[0]
    key = KEY if answer == QMessageBox.Yes else ""
    assert _sent(config)["Elsewhere"] == (ELSEWHERE, key)
    # Kept either way, and the answer with it.
    keychain.forget()
    config, _notice = load_config_or_recover(root=tmp_path)
    assert config.providers[0].api_key == KEY and _sent(config)["Elsewhere"][1] == key
    dialog.deleteLater()


def test_a_save_refused_after_reading_the_key_still_asks_and_loses_nothing(
    app,
    ring,  # noqa: F811
    tmp_path,
    monkeypatch,
):
    """The key read by a Save that was then refused was the settings' no more than the
    dialog's: the next Save deleted it from the keychain, or sent it on unasked."""
    said = _asked(monkeypatch)
    config = _locked(ring, tmp_path, _two())
    dialog = _settings(config, tmp_path)
    _rename(dialog, 0, "Elsewhere", ELSEWHERE)
    dialog.image_key.setText("sk with a space")
    ring.locked = False
    dialog.save_and_stay()
    assert "pictures" in dialog.error.text() and said == [], "refused before the question"
    assert dialog.api_key.text() == KEY, "read, and shown"
    stored = dict(ring.inner.store)
    save_config(config, root=tmp_path)  # anything the window saves for meanwhile
    assert ring.inner.store == stored

    dialog.image_key.setText("")
    dialog.save_and_stay()
    assert len(said) == 1 and _sent(config)["Elsewhere"] == (ELSEWHERE, "")
    assert KEY in ring.inner.store.values()
    dialog.deleteLater()


@pytest.mark.parametrize("locked", (True, False))
def test_two_endpoints_that_change_names_keep_their_own_keys(
    app,
    ring,  # noqa: F811
    tmp_path,
    monkeypatch,
    locked,
):
    """Names swapped (each key goes along to its own address), then addresses too (each
    key asked about, and held back)."""
    said = _asked(monkeypatch)
    config = _locked(ring, tmp_path, _two())
    if not locked:
        ring.locked = False
        keychain.forget()
        config, _notice = load_config_or_recover(root=tmp_path)
    dialog = _settings(config, tmp_path)
    _rename(dialog, 0, "between")
    _rename(dialog, 1, "NanoGPT")
    _rename(dialog, 0, "Router")
    ring.locked = False
    dialog.save_and_stay()
    swapped = {"Router": (NANO, KEY), "NanoGPT": ("https://router.example/v1", "sk-r")}
    assert said == [] and _sent(config) == swapped
    keychain.forget()
    assert _sent(load_config_or_recover(root=tmp_path)[0]) == swapped

    _rename(dialog, 0, "Router", "https://router.example/v1")
    _rename(dialog, 1, "NanoGPT", NANO)
    dialog.save_and_stay()
    assert len(said) == 1 and said[0].count("•") == 2
    assert [key for _address, key in _sent(config).values()] == ["", ""]
    dialog.deleteLater()


def test_a_yes_is_for_the_key_it_was_asked_about(app, tmp_path, monkeypatch, memory_keychain):
    """Said Yes to one endpoint's key at an address before Save (Browse…, a test), then
    its name and address given to another: the other's key went there on that Yes."""
    config = _two()
    save_config(config, root=tmp_path)
    dialog = _settings(config, tmp_path)
    said = _asked(monkeypatch, QMessageBox.Yes)
    _rename(dialog, 0, "NanoGPT", ELSEWHERE)
    assert dialog._may_move_keys() and len(said) == 1
    _rename(dialog, 0, "Old", NANO)
    _rename(dialog, 1, "NanoGPT", ELSEWHERE)
    said = _asked(monkeypatch, QMessageBox.No)
    dialog.save_and_stay()
    assert len(said) == 1 and _sent(config) == {"Old": (NANO, KEY), "NanoGPT": (ELSEWHERE, "")}
    dialog.deleteLater()


@pytest.mark.parametrize("unlocked", ("by Unlock", "by the Save", "later"))
def test_an_endpoint_given_the_name_of_one_taken_out_never_gets_its_key(
    app,
    ring,  # noqa: F811
    tmp_path,
    monkeypatch,
    unlocked,
):
    """NanoGPT taken out while its key couldn't be read, and a server on this computer,
    which needs none, called NanoGPT instead: the key left under the name went to it."""
    said = _asked(monkeypatch)
    two = _two()
    two.providers[1] = ProviderConfig(name="Mine", base_url=LOCAL)
    config = _locked(ring, tmp_path, two)
    dialog = _settings(config, tmp_path)
    if unlocked == "by Unlock":
        _unlock(ring, dialog, tmp_path)
    dialog.endpoint_list.setCurrentRow(0)
    dialog._remove_endpoint()
    _rename(dialog, 0, "NanoGPT")
    if unlocked == "by the Save":
        ring.locked = False
    dialog.save_and_stay()
    if unlocked == "later":
        assert "still in" in dialog.error.text() and "another name" in dialog.error.text()
        assert [p.name for p in config.providers] == ["NanoGPT", "Mine"], "nothing saved"
        _rename(dialog, 0, "Mine")
        dialog.save_and_stay()
        name = "Mine"
    else:
        name = "NanoGPT"
        assert KEY not in ring.inner.store.values(), "taken out, as it says"
    assert said == [] and _sent(config) == {name: (LOCAL, "")}
    keychain.forget()
    ring.locked = False
    config, _notice = load_config_or_recover(root=tmp_path)
    assert _sent(config) == {name: (LOCAL, "")}
    assert config.providers[0].sendable().key_withheld == ""
    dialog.deleteLater()


def test_a_key_renamed_while_out_of_reach_outlasts_a_second_save(
    app,
    ring,  # noqa: F811
    tmp_path,
    monkeypatch,
):
    """Save keeps Settings open: the key the Save had read wasn't in its field, and the
    next Save took it as emptied, and deleted it. The same for an address's password."""
    said = _asked(monkeypatch)
    two = _two()
    two.providers[1].base_url = "https://bob:hunter2@router.example/v1"
    config = _locked(ring, tmp_path, two)
    dialog = _settings(config, tmp_path)
    _rename(dialog, 1, "Renamed")
    ring.locked = False
    dialog.save_and_stay()
    assert dialog.api_key.text() == "sk-r"
    assert dialog.base_url.text() == "https://bob:hunter2@router.example/v1"
    assert not dialog.unlock_button.isVisibleTo(dialog)
    dialog.save_and_stay()
    _rename(dialog, 1, "Again")
    dialog._save()
    save_config(config, root=tmp_path)
    keychain.forget()
    config, _notice = load_config_or_recover(root=tmp_path)
    assert said == [] and _sent(config) == {
        "NanoGPT": (NANO, KEY),
        "Again": ("https://bob:hunter2@router.example/v1", "sk-r"),
    }
    dialog.deleteLater()


def _every_key() -> Config:
    config = _two()
    config.image_endpoint = MediaEndpoint(base_url="https://pictures.example/v1", api_key="sk-i")
    config.video_endpoint = MediaEndpoint(base_url="https://video.example/v1", api_key="sk-v")
    config.embedding_provider = EmbeddingProviderConfig(
        base_url="https://vectors.example/v1", api_key="sk-e"
    )
    config.private_provider = ProviderConfig(
        name="private", base_url="https://private.example/v1", api_key="sk-p", model="m"
    )
    return config


def _fields(dialog: SettingsDialog) -> list:
    return [
        dialog.api_key,
        dialog.image_key,
        dialog.video_key,
        dialog.embed_api_key,
        dialog.private_key,
    ]


@pytest.mark.parametrize("stay", (True, False))
def test_a_key_never_shown_is_kept_and_one_emptied_after_it_was_is_removed(
    app,
    ring,  # noqa: F811
    tmp_path,
    monkeypatch,
    stay,
):
    """Every key field: still blank, a Save (and another) keeps what the keychain holds
    back; emptied once Unlock has filled it, the key goes. It was kept, unsaid."""
    said = _asked(monkeypatch)
    config = _locked(ring, tmp_path, _every_key())
    kept = dict(ring.inner.store)
    dialog = _settings(config, tmp_path)
    dialog.save_and_stay()
    dialog.save_and_stay()
    assert ring.inner.store == kept
    _unlock(ring, dialog, tmp_path)
    assert [field.text() for field in _fields(dialog)] == [KEY, "sk-i", "sk-v", "sk-e", "sk-p"]
    dialog.save_and_stay()
    assert ring.inner.store == kept

    for field in _fields(dialog):
        field.clear()
    if stay:
        dialog.save_and_stay()
    dialog._save()
    save_config(config, root=tmp_path)
    assert list(ring.inner.store.values()) == ["sk-r"] and said == []
    dialog.deleteLater()


def test_a_key_typed_and_taken_back_before_the_saved_one_was_shown_keeps_the_saved_one(
    app,
    ring,  # noqa: F811
    tmp_path,
):
    config = _locked(ring, tmp_path, _two())
    dialog = _settings(config, tmp_path)
    dialog.api_key.setText("half")
    _unlock(ring, dialog, tmp_path)
    assert dialog.api_key.text() == "half"
    dialog.api_key.clear()
    _rename(dialog, 0, "Renamed")
    dialog._save()
    save_config(config, root=tmp_path)
    assert _sent(config)["Renamed"] == (NANO, KEY) and KEY in ring.inner.store.values()
    dialog.deleteLater()


def test_a_renamed_endpoints_key_emptied_in_the_same_save_is_removed(
    app, tmp_path, memory_keychain
):
    """With the keychain open all along: the rename read the key back again."""
    config = _two()
    save_config(config, root=tmp_path)
    dialog = _settings(config, tmp_path)
    _rename(dialog, 0, "Renamed")
    assert dialog.api_key.text() == KEY
    dialog.api_key.clear()
    dialog._save()
    save_config(config, root=tmp_path)
    assert _sent(config)["Renamed"] == (NANO, "")
    assert list(memory_keychain.store.values()) == ["sk-r"]
    dialog.deleteLater()


def test_a_key_confirmed_for_plain_http_isnt_asked_about_again_once_read(
    app,
    ring,  # noqa: F811
    tmp_path,
    monkeypatch,
):
    """Holds what was so when only the renamed endpoint's key was read."""
    said = _asked(monkeypatch)
    lan = "http://192.168.1.20:11434"
    two = _two()
    two.providers[1] = ProviderConfig(
        name="Mine", base_url=f"{lan}/v1", api_key="sk-lan", key_in_clear_for=lan
    )
    config = _locked(ring, tmp_path, two)
    dialog = _settings(config, tmp_path)
    _rename(dialog, 0, "Renamed")
    ring.locked = False
    dialog.save_and_stay()
    assert said == [] and dialog.error.text() == ""
    keychain.forget()
    assert _sent(load_config_or_recover(root=tmp_path)[0]) == {
        "Renamed": (NANO, KEY),
        "Mine": (f"{lan}/v1", "sk-lan"),
    }
    dialog.deleteLater()


def test_the_window_uses_the_keys_a_save_read_even_when_it_isnt_saved(
    app,
    ring,  # noqa: F811
    tmp_path,
    monkeypatch,
):
    from sealedlore.gui.main_window import MainWindow

    window = MainWindow(root=tmp_path, use_mock=True)
    renewed: list[int] = []
    monkeypatch.setattr(window, "_keys_renewed", lambda: renewed.append(1))
    assert window.unlock_button.isVisibleTo(window)

    def exec_(dialog) -> int:
        dialog.provider_name.setText("Renamed")
        dialog.image_key.setText("sk with a space")
        ring.locked = False
        dialog.save_and_stay()
        assert "pictures" in dialog.error.text()
        return SettingsDialog.Rejected

    monkeypatch.setattr(SettingsDialog, "exec", exec_)
    window.open_settings()
    assert renewed == [1] and not window.unlock_button.isVisibleTo(window)
    assert [p.name for p in window.config.providers] == ["default"]
    assert window.config.active_provider().api_key == KEY
    window.close()


# --- found by the network review: an address dropped as the settings are read ---------


def test_settings_asks_for_an_address_that_couldnt_be_read_and_then_about_its_key(
    app, tmp_path, monkeypatch
):
    said = _asked(monkeypatch)
    save_config(_two(), root=tmp_path)
    path = tmp_path / "config.json"
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("https://router.example", "https://router .example"))
    keychain.forget()
    config, _notice = load_config_or_recover(root=tmp_path)
    dialog = _settings(config, tmp_path)
    (note,) = dialog.held_back_notes
    assert "The address for Router couldn't be read" in note.text()

    # Something else saved meanwhile: there is no place to ask about yet.
    dialog.max_tokens.setValue(dialog.max_tokens.value() + 1)
    dialog.save_and_stay()
    assert not said and _sent(config)["Router"][1] == ""

    dialog.endpoint_list.setCurrentRow(1)
    dialog.base_url.setText("https://router.example/v1")
    dialog.save_and_stay()
    assert len(said) == 1 and "Use the saved key with router.example?" in said[0]
    assert _sent(config)["Router"] == ("https://router.example/v1", "")
    assert config.providers[1].api_key == "sk-r"  # kept, for when Yes is said


# --- 2: Stop while something doesn't answer ---------------------------------------------


@pytest.fixture
def quick_let_go(monkeypatch):
    from sealedlore.gui import main_window

    monkeypatch.setattr(main_window, "LET_GO_MS", 300)


def _until(app, condition, seconds: float = 10.0) -> float:
    began = time.monotonic()
    while not condition() and time.monotonic() - began < seconds:
        app.processEvents()
        time.sleep(0.005)
    return time.monotonic() - began


def _stop_button(dialog) -> QPushButton:
    return next(b for b in dialog.findChildren(QPushButton) if b.text() == "Stop")


def _shut(app, window: MainWindow) -> None:
    """Closed, and its job's thread ended, however the test went: Qt aborts the whole
    run over one destroyed running."""
    window.close()
    _until(app, lambda: not still_running(), 40)


def test_stop_gives_the_window_back_while_the_endpoint_doesnt_answer(
    app,
    tmp_path,
    monkeypatch,
    silent,  # noqa: F811
):
    """A connection still being made was none a Stop could end: the window stayed busy
    until it failed by itself."""
    # The model's own request, not the list of models before it, which a Stop reached.
    monkeypatch.setattr(ReasoningRuntime, "_read_listing", lambda self: None)
    lab = ProviderConfig(
        name="Lab", base_url=f"{silent}/v1", api_key="k", model="m", timeout_seconds=15
    )
    save_config(Config(providers=[lab], active_provider_name="Lab"), root=tmp_path)
    jane = Character(name="Jane Moss", summary="A scout.")
    story = Story(title="Hellsville", held_character_id=jane.id)
    save_story_bundle(StoryBundle(story=story, cast=[jane]), root=tmp_path)
    window = MainWindow(root=tmp_path)
    try:
        window.open_story(story.id)
        window.composer.input.setPlainText("I try the door.")
        window.send_turn()
        _until(app, lambda: False, 0.5)
        assert window._busy
        window.stop_generation()
        assert _until(app, lambda: not window._busy, 8) < 2.5
        assert window.composer.input.toPlainText() == "I try the door."
        assert "No passage came" in window.statusBar().currentMessage()

        window.suggest_turn()
        _until(app, lambda: False, 0.5)
        assert window._busy and window._busy_dialog is not None
        _stop_button(window._busy_dialog).click()
        assert _until(app, lambda: not window._busy, 8) < 2.5
        assert window._busy_dialog is None and window.composer.input.isEnabled()
    finally:
        _shut(app, window)


def test_a_jobs_progress_stays_up_stopping_until_it_ends_but_not_for_good(
    app, tmp_path, quick_let_go
):
    """It hid itself as Stop was pressed, with the window dead under it and no word."""
    window = MainWindow(root=tmp_path, use_mock=True)
    window.show()
    stuck = threading.Event()

    @as_job
    def job():
        stuck.wait(10)

    try:
        window._start(job, streaming=False, busy_text="Reading the story…")
        dialog = window._busy_dialog
        _stop_button(dialog).click()
        assert dialog.isVisible() and dialog.labelText() == "Stopping…"
        window._on_notice("Reading chapter 2…")
        assert dialog.labelText() == "Stopping…"
        dialog.reject()  # Esc
        assert dialog.isVisible() and window._busy

        # Stuck where no Stop reaches: the window can be closed, and says so.
        assert _until(app, lambda: window._busy_dialog is None, 5) < 4
        assert window._busy and window.statusBar().currentMessage() == STILL_STOPPING
        stuck.set()
        _until(app, lambda: not window._busy)
        assert window.statusBar().currentMessage() != STILL_STOPPING
    finally:
        stuck.set()
        _shut(app, window)


def test_a_job_that_takes_its_stop_is_never_said_to_be_stopping_still(app, tmp_path, quick_let_go):
    """Nor one that takes it for a skip, and goes on."""
    window = MainWindow(root=tmp_path, use_mock=True)

    def ends():
        while not window._worker.stopping:
            time.sleep(0.01)
        yield TextDelta("x")

    window._start(ends, streaming=False, busy_text="Reading…")
    _stop_button(window._busy_dialog).click()
    _until(app, lambda: not window._busy)
    assert window._busy_dialog is None
    _until(app, lambda: False, 0.5)
    assert window.statusBar().currentMessage() != STILL_STOPPING

    go_on = threading.Event()

    def skips():
        while not window._worker.stopping:
            time.sleep(0.01)
        yield SessionNotice("Going on without their answers.", stop_taken=True)
        go_on.wait(10)

    window._start(skips, streaming=False)
    window.stop_generation()
    _until(app, lambda: False, 0.6)
    assert window._busy and window.statusBar().currentMessage() != STILL_STOPPING
    go_on.set()
    _until(app, lambda: not window._busy)
    window.close()


# --- 5: files on a network share, never opened on the window's thread --------------------


def _on_a_share(monkeypatch, nas: Path) -> None:
    monkeypatch.setattr(disk, "remote", lambda path, mountinfo=None: str(path).startswith(str(nas)))
    _never_opened_here(monkeypatch, nas)


def test_a_workflow_on_a_share_is_read_off_the_windows_thread(app, tmp_path, monkeypatch):
    nas = tmp_path / "nas"
    nas.mkdir()
    workflow = nas / "workflow.json"
    workflow.write_text('{"1": {"class_type": "PreviewImage", "inputs": {}}}', encoding="utf-8")
    server = own_image_server.OwnImageServer(MediaEndpoint(api="comfyui"), lambda: None)
    box = server.workflow
    _on_a_share(monkeypatch, nas)
    monkeypatch.setattr(own_image_server, "open_file_name", lambda *a, **k: (str(workflow), ""))
    server._load(box)
    assert "PreviewImage" in box.toPlainText()

    monkeypatch.setattr(
        own_image_server, "open_file_name", lambda *a, **k: (str(nas / "gone.json"), "")
    )
    server._load(box)
    assert "Couldn't read" in server.check_note.text()
    assert "PreviewImage" in box.toPlainText()


def test_a_plot_opened_from_a_share_is_saved_elsewhere_without_looking_at_it(
    app, tmp_path, monkeypatch
):
    """Save as… onto this computer, the way out once the share has gone: the folder the
    file came from was looked up on the window's thread to tell it from the new one."""
    nas, here = tmp_path / "nas", tmp_path / "here"
    nas.mkdir()
    here.mkdir()
    (nas / "winter.md").write_text("---\ntitle: The Long Winter\n---\n", encoding="utf-8")
    _on_a_share(monkeypatch, nas)
    window = PlotEditorWindow()
    try:
        assert window.open_path(nas / "winter.md")
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Save)
        assert window._write(here / "winter.md")
        assert "The Long Winter" in (here / "winter.md").read_text(encoding="utf-8")
        assert window.path == here / "winter.md"
    finally:
        window._set_modified(False)
        window.close()


# --- "&" in words from a story, a model or a file ---------------------------------------------

# What a label that holds the last word of one has to show.
WHOLE = {"Marlow": "Hale & Marlow", "Rye": "Rock & Rye", "scarf": "coat & scarf"}


def _drawn(widget: QWidget) -> list[str]:
    """What Qt draws of every label under `widget` that takes "&" for the mark before a
    shortcut's letter: buttons, tick boxes, menu entries, tabs, and the labels that name a
    box to type in."""
    texts = [button.text() for button in widget.findChildren(QAbstractButton)]
    texts += [action.text() for action in widget.findChildren(QAction)]
    if isinstance(widget, QAbstractButton):
        texts.append(widget.text())
    if isinstance(widget, QMenu):
        texts += [action.text() for action in widget.actions()]
    for bar in widget.findChildren(QTabBar):
        texts += [bar.tabText(index) for index in range(bar.count())]
    texts += [label.text() for label in widget.findChildren(QLabel) if label.buddy() is not None]
    return [re.sub("&(.)", r"\1", text) for text in texts]


def _names_in(texts: list[str]) -> list[str]:
    """The labels that hold one of the names, each checked to show the whole of it."""
    found = []
    for text in texts:
        for last, whole in WHOLE.items():
            if last in text:
                assert whole in text, text
                found.append(text)
    return found


def test_an_ampersand_in_a_name_or_a_choice_is_shown(app, monkeypatch):
    """Qt took it for a shortcut's mark: "Ask Hale & Marlow" lost it, "Q&A" was "QA", and
    Alt with the letter after it pressed the button."""
    row = ChoicesRow()
    row.set_choices(["Ask Hale & Marlow to wait", "Open with a Q&A"])
    assert _drawn(row)[-2:] == ["Ask Hale & Marlow to wait", "Open with a Q&A"]
    assert [button.shortcut().toString() for button in row.buttons] == ["", ""]
    assert row.options() == ["Ask Hale & Marlow to wait", "Open with a Q&A"], "sent as it is"

    config = Config(chat_prompts=[SavedPrompt(name="Hale & Marlow", text="You are a guide.")])
    button = SavedPromptsButton(SavedPrompts(config, lambda: None), QPlainTextEdit())
    button._fill()
    forget = next(a.menu() for a in button._menu.actions() if a.menu() is not None)
    assert _names_in(_drawn(button._menu)) and _names_in(_drawn(forget))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    forget.actions()[0].trigger()
    assert config.chat_prompts == [], "the one named, not its label"

    bar = BranchBar()
    bar.set_branches([Branch(None, "Hale & Marlow", 1, "n", 4, True, None, 0)])
    assert len(_names_in(_drawn(bar) + _drawn(bar.menu))) >= 2

    banner = HeldAwayBanner()
    banner.show_away("Hale & Marlow")
    assert "Put Hale & Marlow back in the scene" in _drawn(banner)

    card = Character(name="Hale & Marlow")
    players = StartPlayers([card])
    assert _names_in(_drawn(players))
    players.rename(card.id, "Rock & Rye")
    assert "Rock & Rye" in _drawn(players)

    asks = NoteDialog(title="An answer", asks="What Hale & Marlow say:", button="Keep")
    assert _names_in(_drawn(asks))
    proposal = Proposal("Hale & Marlow: summary", 0, 0, 5, "They.", "{Hale:they}.", True)
    convert = ConvertDialog("Hale & Marlow", None, [proposal], [card])
    assert _names_in(_drawn(convert))

    asked: list[str] = []
    monkeypatch.setattr(
        QInputDialog, "getItem", lambda _parent, _title, label, *_a: asked.append(label) or ("", 0)
    )
    choose_character(None, card, [Character(name="Jane Moss")], move=False)
    question = QInputDialog()
    question.setLabelText(asked[0])
    question.show()
    assert _names_in(_drawn(question))
    question.close()


def test_the_window_shows_the_ampersand_in_its_storys_names(app, tmp_path, monkeypatch):
    lab = ProviderConfig(name="Rock & Rye", base_url=LOCAL, model="m")
    main = ProviderConfig(name="Lab", base_url="http://127.0.0.1:11435/v1", model="m")
    save_config(Config(providers=[main, lab], active_provider_name="Lab"), root=tmp_path)
    jane = Character(name="Jane Moss", summary="A scout.")
    pair = Character(
        name="Hale & Marlow",
        summary="Two traders.",
        reference_images=[
            ImageRef(file="images/refs/one.png", look="coat & scarf"),
            ImageRef(file="images/refs/two.png", look="coat & scarf", expression="happy"),
        ],
    )
    story = Story(title="Hellsville", held_character_id=jane.id)
    story.defaults.main_model = "Rock & Rye::m"
    story.scene.present_character_ids = [jane.id, pair.id]
    story.scene.present_others = ["Rock & Rye"]
    nodes = make_exchange(1, speaker_id=jane.id)
    story.active_leaf_id = nodes[-1].id
    nodes[-1].meta.looks_wanted = {pair.id: "coat & scarf · sad"}
    bundle = StoryBundle(story=story, cast=[jane, pair], nodes=nodes)
    save_story_bundle(bundle, root=tmp_path)
    for name in ("one", "two"):
        write_story_file(story.id, f"images/refs/{name}.png", PNG, root=tmp_path)
    window = MainWindow(root=tmp_path, use_mock=True)
    try:
        window.show()
        window.open_story(story.id)
        composer = window.composer
        composer.scope.setCurrentIndex([scope for _label, scope in SCOPE_LABELS].index("selected"))
        assert _names_in(_drawn(composer.scope_menu))
        entry = next(a for a in composer.scope_menu.actions() if a.data() == pair.id)
        entry.setChecked(True)
        assert composer.scope_button.text() == "Hale && Marlow"
        assert composer.npc_scope_ids() == (pair.id,)
        assert "m · Rock & Rye" in _drawn(window.model_button)[-1]

        shown: list[str] = []

        class Menu(QMenu):
            def exec(self, *_at):
                for menu in (self, *self.findChildren(QMenu)):
                    shown.extend(_drawn(menu))

        window.config.image_endpoint.base_url = "https://nano-gpt.com/api/v1"
        window._build_people()
        monkeypatch.setattr(people_page, "QMenu", Menu)
        window.people_page.cards[pair.id]._menu(window.rect().topLeft())
        named = _names_in(shown)
        assert "Play as Hale & Marlow" in named
        assert any(text.startswith("Draw them as coat & scarf") for text in named)
        window.show_cast_board()
        assert len(_names_in(_drawn(window))) >= 4

        session = window.session
        gaps = list(sheet_for(pair).drawable())[:2]
        for dialog, some in (
            (RestyleDialog(session, [pair], catalog=None, browse=None), 2),
            (PortraitsDialog(session, [pair], catalog=None, browse=None), 1),
            (FillGapsDialog(session, pair, gaps, catalog=None, browse=None), 2),
            (UsePictureDialog(session, PNG, CHARACTER, preselect=pair.id), 3),
        ):
            assert len(_names_in(_drawn(dialog))) >= some, type(dialog).__name__
            dialog.deleteLater()
    finally:
        _shut(app, window)
