"""What a full review of the branch found (Dec 29 2026), in the window: each
fails on 4698cf82 but where it says it is a guard."""

from __future__ import annotations

import contextlib
import dataclasses
import errno
import os
import threading
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QInputDialog, QMessageBox

import sealedlore.gui.window_private as window_private
from sealedlore.engine.plot_draft import PlotWishes
from sealedlore.gui import file_dialogs, window_saves
from sealedlore.gui.card_changes import SAVE, VERSION
from sealedlore.gui.card_fill import CardFillDialog, write_profile
from sealedlore.gui.image_dialog import ImageDialog
from sealedlore.gui.paste_start_dialog import PasteStartDialog
from sealedlore.gui.plot_dialog import PlotDialog
from sealedlore.gui.plot_editor import CHARACTER, PlotEditorWindow
from sealedlore.gui.portraits_dialog import PortraitsDialog
from sealedlore.gui.review_dialog import ReviewRequestDialog, ReviewResultDialog
from sealedlore.gui.video_dialog import VideoDialog
from sealedlore.models.authoring import ReviewRecord, SettingsChange, SettingsReview
from sealedlore.models.character import Character
from sealedlore.models.config import ProviderConfig
from sealedlore.models.image import GeneratedImage, ImageRef
from sealedlore.models.lore import LoreEntry
from sealedlore.models.plot_file import CharacterDoc, PlotDocument
from sealedlore.models.private import Attestation
from sealedlore.providers.base import ProviderError
from sealedlore.providers.mock import MockChatProvider
from sealedlore.providers.tee import TeeRefused
from sealedlore.storage import atomic
from sealedlore.storage.paths import collection_dir
from sealedlore.storage.repository import load_story_bundle
from tests.test_card_link_gui import added_elena, answer_changes
from tests.test_card_link_gui import window as elenas  # noqa: F401 - a fixture
from tests.test_chat_gui import app, make_chat, send, wait_for, window  # noqa: F401 - fixtures
from tests.test_images_gui import PNG
from tests.test_images_gui import window as pictured  # noqa: F401 - a fixture
from tests.test_private_gui import send as private_send
from tests.test_private_gui import window as scene  # noqa: F401 - a fixture
from tests.test_review_3_6_storage_gui import disk_, farm  # noqa: F401 - fixtures
from tests.test_videos_gui import window as filmed  # noqa: F401 - a fixture
from tests.test_videos_gui import with_key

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


# --- a file saved under a name with no ending ---------------------------------------------


@pytest.fixture
def named(monkeypatch):
    """The Save dialog's answers in turn, and each question with the answer to it."""

    class Named:
        answer = QMessageBox.No

    said = Named()
    said.names, said.asked = [], []

    def save(*_args, **_kwargs):
        return str(said.names.pop(0)), ""

    def question(_parent, _title, text, *_args):
        said.asked.append(text)
        return said.answer

    monkeypatch.setattr(file_dialogs, "save_file_name", save)
    monkeypatch.setattr(QMessageBox, "question", question)
    return said


def test_versions_of_a_plot_file_are_files_of_their_own(app, tmp_path, named):  # noqa: F811
    editor = PlotEditorWindow()
    named.names = [tmp_path / "Harbour v1.2", tmp_path / "Harbour v1.3", tmp_path / "Harbour v1.2"]
    editor.document.title = "The second draft"
    assert editor.save_as()
    editor.document.title = "The third draft"
    assert editor.save_as() and named.asked == []
    assert sorted(p.name for p in tmp_path.iterdir()) == ["Harbour v1.2.md", "Harbour v1.3.md"]
    # A name that becomes a file's already there is asked about.
    assert not editor.save_as()
    assert named.asked == ["Harbour v1.2.md is already in that folder. Replace it?"]
    assert "The second draft" in (tmp_path / "Harbour v1.2.md").read_text(encoding="utf-8")
    editor._set_modified(False)
    editor.close()


def test_markdown_is_never_written_over_a_file_unasked_nor_in_part(
    farm,  # noqa: F811
    tmp_path,
    named,
    monkeypatch,
):
    monkeypatch.setattr(farm, "_warn_plain", lambda *_a, **_k: None)
    old = tmp_path / "Harbour.md"
    old.write_text("Edited by hand since.", encoding="utf-8")
    named.names = [tmp_path / "Harbour", tmp_path / "Harbour.md", tmp_path / "Harbour"]
    farm.export_markdown(chapter_only=False)
    assert named.asked and old.read_text(encoding="utf-8") == "Edited by hand since."
    # Named in full, the dialog itself has asked: with room for half of it, the
    # old one stays.
    with monkeypatch.context() as disk:

        def half(path, data, *_args, **_kwargs):
            path.open("wb").write(b"half of it")
            raise OSError(errno.ENOSPC, "No space left on device")

        disk.setattr(Path, "write_bytes", half)
        disk.setattr(Path, "write_text", half)
        farm.export_markdown(chapter_only=False)
    assert old.read_text(encoding="utf-8") == "Edited by hand since."
    named.answer = QMessageBox.Yes
    farm.export_markdown(chapter_only=False)
    assert "Edited by hand" not in old.read_text(encoding="utf-8") and not named.names


# --- Your characters on a full disk -------------------------------------------------------


@pytest.fixture
def no_room(monkeypatch):
    """Your characters' folder alone can't be written, while it is `full`."""

    class Folder:
        full = False
        files = ""  # the one file it has no room for; blank, any

    made = atomic.tempfile.mkstemp

    def mkstemp(*args, **kwargs):
        there = f"{os.sep}characters" in str(kwargs.get("dir", ""))
        if Folder.full and there and str(kwargs.get("prefix", "")).startswith(Folder.files):
            raise OSError(errno.ENOSPC, "No space left on device")
        return made(*args, **kwargs)

    monkeypatch.setattr(atomic.tempfile, "mkstemp", mkstemp)
    return Folder


def test_a_file_a_card_still_names_on_the_disk_is_kept(
    elenas,  # noqa: F811
    no_room,
    tmp_path,
    monkeypatch,
):
    card = elenas._kept()[0]
    song = tmp_path / "song.mp3"
    song.write_bytes(b"x" * 40)
    elenas._add_card_files(card, [str(song)])
    index = next(i for i, a in enumerate(card.tavern.assets) if a.held)
    kept = collection_dir(elenas.root) / card.tavern.assets[index].file
    monkeypatch.setattr(elenas, "_warn_plain", lambda *_a, **_k: None)
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.Yes)
    no_room.full = True
    elenas._collection_file("remove", index, card.id)
    assert kept.is_file(), "the card on the disk still names it"
    no_room.full = False
    elenas._save_again()
    assert not elenas._unsaved
    assert not kept.exists(), "gone with the save that no longer names it"


@pytest.mark.parametrize("pictured", [False, True])
@pytest.mark.parametrize("choice", [SAVE, VERSION])
def test_a_card_that_couldnt_be_saved_is_not_said_to_be_in_step(
    app,  # noqa: F811
    elenas,  # noqa: F811
    no_room,
    monkeypatch,
    tmp_path,
    choice: str,
    pictured: bool,  # noqa: F811
):
    monkeypatch.setattr(elenas, "_warn_plain", lambda *_a, **_k: None)
    monkeypatch.setattr(QInputDialog, "getText", lambda *_a, **_k: ("After the war", True))
    song = tmp_path / "song.mp3"
    song.write_bytes(b"x" * 40)
    elenas._add_card_files(elenas._kept()[0], [str(song)])
    elena = added_elena(elenas, monkeypatch)
    card_id = elena.linked.card_id
    no_room.files = "" if pictured else "cast.json"
    if pictured:
        elenas.session.pictures.write("images/refs/scar.png", PNG)
        elena.reference_images.append(ImageRef(id="scar", file="images/refs/scar.png"))
    elena.personality = "harder now"
    was = elenas._kept_card(card_id).model_copy(deep=True)
    folder = collection_dir(elenas.root)
    files = sorted(p for p in folder.rglob("images/**/*") if p.is_file())
    answer_changes(monkeypatch, choice)
    no_room.full = True
    # One that is raised is said by the window. (A version with a picture is a
    # guard: with no room for the picture, it was never made.)
    with contextlib.suppress(OSError):
        elenas._review_card_changes(elena, elenas._kept_card(card_id))
    no_room.full = False
    assert elena.linked.card_id == card_id and elena.personality == "harder now"
    assert elenas._kept() == [was]
    assert sorted(p for p in folder.rglob("images/**/*") if p.is_file()) == files
    # The story's change is still the story's to save, not the card's to take.
    found = {(change.key, change.side) for change in card_changes_of(elenas, elena)}
    assert ("personality", "story") in found and "card" not in {side for _key, side in found}


def test_of_several_saved_together_none_is_left_there_alone(elenas, no_room, monkeypatch):  # noqa: F811
    """The disk full from the second one's picture on."""
    session = elenas.session
    session.pictures.write("images/refs/scar.png", PNG)
    orla = Character(name="Orla", reference_images=[ImageRef(file="images/refs/scar.png")])
    session.cast.append(orla)
    count = len(elenas._kept())
    no_room.full = True
    with contextlib.suppress(OSError):
        elenas._save_characters([session.cast[0], orla])
    no_room.full = False
    assert len(elenas._kept()) == count
    assert session.cast[0].linked is None and orla.linked is None


def card_changes_of(main, character):
    card = main._kept_card(character.linked.card_id)
    sides = main._sides(character, card)
    sides.in_step(character, card)
    return sides.changes(character, card)


def test_a_character_with_a_sentence_for_a_name_can_be_deleted(app, elenas, monkeypatch):  # noqa: F811
    card = elenas._kept()[0]
    card.name = "転生したら港町の" * 12
    assert len(card.name.encode()) > 255
    elenas._save_collection()
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda *_a, **_k: pytest.fail("not trashed"))
    elenas._collection_action("delete", card.id)
    assert elenas._kept() == []


# --- what was typed is there the next time ------------------------------------------------


def test_what_a_failed_review_was_asked_is_offered_again(app, farm, monkeypatch):  # noqa: F811
    seen: list[str] = []

    def asked(dialog) -> int:
        seen.append(dialog.complaint.toPlainText())
        dialog.complaint.setPlainText("She keeps giving the vault's code away.")
        return QDialog.Accepted if len(seen) == 1 else QDialog.Rejected

    monkeypatch.setattr(ReviewRequestDialog, "exec", asked)
    monkeypatch.setattr(QMessageBox, "exec", lambda _box: QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "critical", lambda *_a, **_k: None)
    farm._current_provider().error = ProviderError("HTTP 503: busy")
    farm.review_settings()
    wait_for(app, lambda: not farm._busy)
    farm.review_settings()
    assert seen == ["", "She keeps giving the vault's code away."]


def test_what_a_failed_profile_was_asked_is_offered_again(app, elenas, monkeypatch):  # noqa: F811
    seen: list[tuple[str, bool, str]] = []

    def asked(dialog) -> int:
        seen.append((dialog.wishes.toPlainText(), dialog.from_world.isChecked()))
        dialog.wishes.setPlainText("Harder, and tired of the war.")
        dialog.from_world.setChecked(False)
        return QDialog.Accepted if len(seen) == 1 else QDialog.Rejected

    monkeypatch.setattr(CardFillDialog, "exec", asked)
    monkeypatch.setattr(QMessageBox, "warning", lambda *_a, **_k: QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "exec", lambda _box: QMessageBox.Ok)
    session = elenas._collection_session()
    session.provider.error = ProviderError("HTTP 503: busy")
    card = elenas._kept()[0]
    for _ in range(2):
        write_profile(elenas, session, card, "expand")
    assert seen[1] == ("Harder, and tired of the war.", False)


def test_what_a_stopped_plot_was_asked_is_offered_again(app, farm, monkeypatch):  # noqa: F811
    wishes = PlotWishes(premise="A smuggler's debt comes due.", events="few")
    seen: list[PlotWishes] = []

    def asked(dialog) -> int:
        seen.append(dialog.wishes())
        dialog.form.set_wishes(wishes)
        return QDialog.Accepted if len(seen) == 1 else QDialog.Rejected

    monkeypatch.setattr(PlotDialog, "exec", asked)
    provider = farm._current_provider()
    provider.responses, provider.delay = ["Not a plot. " * 60], 0.05
    farm.write_plot()
    wait_for(app, lambda: farm._busy_dialog is not None)
    farm._busy_dialog.canceled.emit()
    wait_for(app, lambda: not farm._busy)
    farm.write_plot()
    assert seen[1] == wishes


def test_the_plot_editor_asks_before_it_removes_what_was_written(app, monkeypatch):  # noqa: F811
    asked: list[str] = []
    answers = [QMessageBox.No, QMessageBox.Yes]

    def question(_parent, _title, text, *_args):
        asked.append(text)
        return answers.pop(0)

    monkeypatch.setattr(QMessageBox, "question", question)
    editor = PlotEditorWindow()
    document = PlotDocument(title="The mill debt")
    document.characters += [
        CharacterDoc(name="Ann Vale", description="Three pages of words."),
        CharacterDoc(name="Bo Reed"),
    ]
    editor.load_document(document, path=None)
    editor._select((CHARACTER, 0, -1))
    editor.remove_button.click()
    assert len(editor.document.characters) == 2 and "“Ann Vale”" in asked[0]
    editor.remove_button.click()
    assert [c.name for c in editor.document.characters] == ["Bo Reed"]
    # A guard: with nothing written on it, there is nothing to ask about.
    editor._select((CHARACTER, 0, -1))
    editor.remove_button.click()
    assert editor.document.characters == [] and len(asked) == 2
    editor._set_modified(False)
    editor.close()


def test_the_pasted_text_is_asked_about_while_it_is_sorted(app, monkeypatch):  # noqa: F811
    asked: list[str] = []
    answers = [QMessageBox.Cancel, QMessageBox.Discard]

    def question(_parent, title, *_args):
        asked.append(title)
        return answers.pop(0)

    monkeypatch.setattr(QMessageBox, "question", question)
    provider = MockChatProvider(["{} " * 200])
    provider.delay = 0.05
    dialog = PasteStartDialog(provider, model="", default_model="m")
    dialog.paste.setPlainText("A harbour town.\nI play Mara, a boatwright.")
    dialog.show()
    dialog.sort_button.click()
    wait_for(app, lambda: dialog._thread is not None)
    dialog.close()
    stayed = dialog.isVisible() and dialog._thread is not None
    dialog.close()
    wait_for(app, lambda: not dialog.isVisible() and dialog._thread is None)
    assert stayed and len(asked) == 2


# --- closing the window -------------------------------------------------------------------


def test_a_reply_that_ends_under_the_closing_question_leaves_nothing_to_wait_for(
    app,  # noqa: F811
    farm,  # noqa: F811
    monkeypatch,
):
    provider = farm._current_provider()
    provider.responses, provider.delay = ["The door gives way, slowly, and nobody speaks."], 0.02
    farm.transcript.message_widget(farm.session.nodes[0].id).begin_edit(False)
    farm.transcript.open_editors()[0]._editor.setPlainText("Other words.")
    farm.composer.input.setPlainText("I look around.")
    farm.send_turn()
    assert farm._busy

    def question(*_args):
        wait_for(app, lambda: not farm._busy)
        return QMessageBox.Discard

    monkeypatch.setattr(QMessageBox, "question", question)
    farm.close()
    assert not farm.isVisible() and not farm._close_when_idle


def test_a_close_called_off_offers_what_the_stopped_job_left(app, scene, monkeypatch):  # noqa: F811
    keep = scene.composer.private_keep
    keep.setCurrentIndex(keep.findData("disk"))
    scene.composer.private_toggle.click()
    private_send(app, scene, "We talk in private.")
    scene.private_mock.responses, scene.private_mock.delay = ["They talked. " * 40], 0.05
    asked: list[str] = []
    monkeypatch.setattr(scene, "_ask_no_summary", lambda _why=None: asked.append("now") or "keep")
    scene.show()
    scene.end_private()
    assert scene._busy
    # Something isn't saved, and the author stays to put it right.
    monkeypatch.setattr(scene, "_unsaved_allows_close", lambda: False)
    scene.close()
    wait_for(app, lambda: not scene._busy and not scene._close_when_idle)
    app.processEvents()
    assert scene.isVisible() and scene.session.in_private
    assert asked == ["now"] and not scene._summarising
    assert scene.statusBar().currentMessage().startswith("Not closed.")
    scene.private_mock.responses, scene.private_mock.delay = ["She nods."], 0
    private_send(app, scene, "We talk on.")
    app.processEvents()
    assert asked == ["now"], "and not again after the next turn"
    monkeypatch.setattr(scene, "_unsaved_allows_close", lambda: True)


# --- a chat's privacy, and its enclave's refusal ------------------------------------------


def test_a_chats_new_service_is_on_the_disk_with_its_new_model(app, window, monkeypatch):  # noqa: F811
    endpoints = [
        ProviderConfig(name="NanoGPT", base_url="https://nano-gpt.com/api/v1", api_key="k"),
        ProviderConfig(
            name="Tinfoil", base_url="https://inference.tinfoil.sh/v1", api_key="t", api="tinfoil"
        ),
    ]
    monkeypatch.setattr(window.config, "providers", endpoints)
    monkeypatch.setattr(window.config, "active_provider_name", "NanoGPT")
    make_chat(window, monkeypatch, model="private/glm-5-3")
    story_id = window.session.story.id
    assert window.session.story.chat_privacy.service == "nanogpt-private"
    monkeypatch.setattr(window, "_browse_models", lambda *_a, **_k: "Tinfoil::glm-5-3")
    window.choose_story_model()
    saved = load_story_bundle(story_id, root=window.root).story
    assert saved.defaults.main_model == "Tinfoil::glm-5-3"
    assert saved.chat_privacy.service == "tinfoil"


@pytest.mark.parametrize("when", ["dialog up", "dialog just accepted"])
def test_a_refused_enclave_is_said_once_no_dialog_is_open(app, window, monkeypatch, when):  # noqa: F811
    monkeypatch.setattr(window_private, "DIALOG_OPEN_POLL_MS", 10, raising=False)
    make_chat(window, monkeypatch, model="TEE/first")
    session = window.session
    offered: list[str] = []
    monkeypatch.setattr(window, "_offer_reattest", lambda why, for_chat: offered.append(why))

    class Tee:
        def close(self):
            pass

    def refused_over_a_dialog(then=lambda: None) -> None:
        """As in the app, whose own event loop is the one below a dialog's."""
        dialog, loop = QDialog(window), QEventLoop()
        seen: list[tuple[list[str], str]] = []

        def refused() -> None:
            if when == "dialog just accepted":  # its Save is still to come
                dialog.accept()
            window._on_attested(None, Tee(), [], ["for another nonce"], session=session)
            QTimer.singleShot(60, dialog, dialog.accept)

        def opened() -> None:
            QTimer.singleShot(0, dialog, refused)
            dialog.exec()
            seen.append((list(offered), session.tee_block or ""))
            then()
            loop.quit()

        QTimer.singleShot(0, window, opened)
        loop.exec()
        ((said, block),) = seen
        assert said == [], "the box can close the chat: not over a dialog open on it"
        assert "for another nonce" in block, "nothing is sent meanwhile"

    refused_over_a_dialog()
    wait_for(app, lambda: offered)
    offered.clear()

    def moved() -> None:
        session.tee_block = None  # another model chosen in that dialog, say

    refused_over_a_dialog(moved)
    QTest.qWait(60)
    assert offered == []


def test_a_scene_its_new_model_was_to_end_waits_for_the_dialog_over_it(app, scene, monkeypatch):  # noqa: F811
    """An attestation that ends the scene, under Draw a picture…: what was
    typed there for the scene went to the story's own model."""
    monkeypatch.setattr(window_private, "DIALOG_OPEN_POLL_MS", 10, raising=False)
    scene.composer.private_toggle.click()
    private_send(app, scene, "I whisper.")
    ended: list[bool] = []
    dialog, loop = QDialog(scene), QEventLoop()
    monkeypatch.setattr(scene, "end_private", lambda: ended.append(dialog.isVisible()))
    attested = Attestation(verified=True, detail="attested", encrypted=True)

    def opened() -> None:
        QTimer.singleShot(0, dialog, attest)
        dialog.exec()
        ended.append("closed")
        QTimer.singleShot(200, loop, loop.quit)

    def attest() -> None:
        scene._summarise_after_attest = True
        scene._on_encryption_attested(attested, [], False)
        QTimer.singleShot(80, dialog, dialog.accept)

    QTimer.singleShot(0, scene, opened)
    loop.exec()
    assert ended == ["closed", False], "the scene ends once the dialog has gone, and is not lost"


def test_a_refusal_the_author_has_met_isnt_said_again(app, window, monkeypatch):  # noqa: F811
    monkeypatch.setattr(window_private, "DIALOG_OPEN_POLL_MS", 40, raising=False)
    make_chat(window, monkeypatch, model="TEE/first")
    session, boxes = window.session, []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: (boxes.append(box.windowTitle()), 0)[1])
    dialog = QDialog(window)
    dialog.open()
    tee = Enclaves("TEE/first").client()("", "", "TEE/first")
    window._on_attested(None, tee, [], ["for another nonce"], session=session)
    assert boxes == []
    dialog.accept()
    assert not window._tee_allows_send()  # Send, before the box that waits comes up
    QTest.qWait(150)
    assert boxes == ["Enclave refused"]


def test_the_tooltip_says_nothing_of_the_model_before(app, moved, window):  # noqa: F811
    enclaves, _offered = moved("TEE/none")
    answered(app, window, enclaves, "TEE/second")
    session = window.session
    session.story.chat_attestation = Attestation(
        verified=True, attested="gateway", shortfalls=["no GPU evidence"]
    )
    session.save()
    window._browse_models = lambda *_a, **_k: "TEE/first"
    window.choose_story_model()
    assert session.model == "TEE/first"
    assert session.story.chat_attestation is None and "Attested" not in window._tee_tip()
    # Both of its attestations end now, the one asked for first and this one.
    answered(app, window, enclaves, "TEE/first")
    wait_for(app, lambda: window._tee_thread is None)
    assert session.story.chat_attestation is not None


# --- the picture dialogs ------------------------------------------------------------------


def test_what_was_typed_for_a_scene_stays_with_it_once_it_has_ended(app, scene):  # noqa: F811
    scene.composer.private_toggle.click()
    private_send(app, scene, "I whisper.")
    session = scene.session
    span = session.open_span
    dialog = ImageDialog(session, catalog=scene.image_catalog, parent=scene)
    dialog.direction.setPlainText("The two of them, as the scene left them.")
    list(session.close_private(""))
    assert not session.in_private
    sent = len(session.provider.payloads)
    dialog._write()
    wait_for(app, lambda: dialog._thread is None)
    assert len(session.provider.payloads) == sent, "it never reaches the story's own model"
    assert "has ended" in dialog.status.text()
    dialog.prompt.setPlainText("A quay at night.")
    dialog.size_choice.setCurrentText("1024x1024")
    dialog.model.setText("m")
    dialog._approve()
    assert dialog.request.private_span == span.id
    assert dialog.request.direction_kept is (span.keep != "memory")


def test_and_so_for_a_video(app, scene):  # noqa: F811
    scene.composer.private_toggle.click()
    private_send(app, scene, "I whisper.")
    session = scene.session
    dialog = VideoDialog(session, catalog=scene.video_catalog, parent=scene)
    dialog.direction.setPlainText("The two of them, as the scene left them.")
    list(session.close_private(""))
    sent = len(session.provider.payloads)
    dialog._write()
    wait_for(app, lambda: dialog._thread is None)
    assert len(session.provider.payloads) == sent, "it never reaches the story's own model"
    assert "has ended" in dialog.status.text()


def test_a_pictures_references_wait_for_the_prompt_being_written(app, pictured):  # noqa: F811
    provider = MockChatProvider(['{"references": ["R1"], "prompt": "The man in image 1."}'])
    provider.delay = 0.02
    pictured.session.provider = provider
    dialog = ImageDialog(pictured.session, parent=pictured)
    dialog.model.setText("bytedance/seedream-v5.0-pro")
    assert dialog.add_ref.isEnabled()
    dialog._write()
    meanwhile = dialog.add_ref.isEnabled()
    wait_for(app, lambda: dialog._worker is None)
    assert not meanwhile and dialog.add_ref.isEnabled() and len(dialog._refs) == 1
    dialog.refs.setCurrentRow(0)
    assert dialog.remove_ref.isEnabled()
    dialog.deleteLater()


def test_a_style_isnt_taken_from_a_picture_while_the_prompts_are_written(app, farm, monkeypatch):  # noqa: F811
    held = threading.Event()

    def write(characters, _lore, **_kwargs):
        held.wait(20)
        return {c.id: "A face." for c in characters}, None

    monkeypatch.setattr(farm.session, "write_card_prompts", write)
    dialog = PortraitsDialog(
        farm.session, farm.session.cast, catalog=None, browse=None, describe=lambda: None
    )
    meanwhile = dialog.writing(), dialog.style.from_picture.isEnabled()
    held.set()
    wait_for(app, lambda: not dialog.writing())
    app.processEvents()
    assert meanwhile == (True, False) and dialog.style.from_picture.isEnabled()
    dialog.deleteLater()


def test_a_videos_price_that_changed_under_a_question_is_accepted_anew(app, filmed, monkeypatch):  # noqa: F811
    filmed.config.image_endpoint.api_key = "shared"
    with_key(filmed, "shared")
    dialog = VideoDialog(filmed.session, catalog=filmed.video_catalog, parent=filmed)
    dialog.prompt.setPlainText("A lantern in the rain.")
    dialog.accept_cost.setChecked(True)
    price = [dialog.quote()]
    monkeypatch.setattr(dialog, "quote", lambda: price[-1])

    def warning(*_args):
        price.append(dataclasses.replace(price[0], amount=(price[0].amount or 0) + 5))
        return QMessageBox.Yes

    monkeypatch.setattr(QMessageBox, "warning", warning)
    dialog._approve()
    assert dialog.request is None and not dialog.accept_cost.isChecked()
    monkeypatch.setattr(QMessageBox, "warning", lambda *_a: QMessageBox.Yes)
    dialog.accept_cost.setChecked(True)
    dialog._approve()
    assert dialog.request.quote == price[-1].amount
    dialog.deleteLater()


def test_the_count_of_what_is_drawn_has_the_videos_in_it(app, farm, monkeypatch):  # noqa: F811
    counts: list[int] = []
    with monkeypatch.context() as making:
        making.setattr(farm.status_strip, "set_pictures", counts.append)
        making.setattr(farm.video_jobs, "pending", lambda: [object()])
        farm._on_image_jobs_changed()
        farm._on_video_jobs_changed()
    assert counts == [1, 1]


# --- the rest of the window ---------------------------------------------------------------


@pytest.mark.parametrize("replace", [False, True])
def test_a_reviews_director_turn_asks_before_it_replaces_a_draft(app, farm, monkeypatch, replace):  # noqa: F811
    session = farm.session
    turn = "Let the rain stop."
    change = SettingsChange(kind="character", target="Maela Orr", field="voice", value="Firm.")
    review = SettingsReview(summary="Timid.", changes=[change], director_turn=turn)
    session.bundle.reviews.append(ReviewRecord(model="m", complaint="Timid.", review=review))
    farm._pending_review, farm._review_request = review, ("Timid.", "m")
    asked: list[str] = []
    answer = QMessageBox.Yes if replace else QMessageBox.No
    monkeypatch.setattr(QMessageBox, "question", lambda *a: (asked.append(a[1]), answer)[1])
    monkeypatch.setattr(QMessageBox, "exec", lambda _box: 0)
    monkeypatch.setattr(ReviewResultDialog, "exec", lambda _dialog: QDialog.Accepted)
    farm.composer.input.setPlainText("I was in the middle of")
    farm._offer_pending_review()
    assert asked == ["Replace what you wrote?"]
    assert farm.composer.text() == (turn if replace else "I was in the middle of")
    assert ("director" in session.last_review.applied_ids) is replace
    assert session.cast[1].voice_notes == "Firm.", "the rest is applied either way"


def test_a_full_disk_as_a_story_opens_is_no_damaged_story(farm, disk_, monkeypatch):  # noqa: F811
    warned: list[str] = []
    monkeypatch.setattr(farm, "_warn_plain", lambda _title, text: warned.append(text))
    story_id, serrik = farm.session.story.id, farm.session.cast[0].id
    store = farm.session.pictures
    store.write("images/new.png", PNG)
    store.add_images(
        [
            GeneratedImage(
                file="images/new.png",
                prompt="A man.",
                model="m",
                size="1k",
                card_id=serrik,
                card_first=True,
            )
        ]
    )
    farm.close_story()
    disk_.full = True
    farm.open_story(story_id)
    assert farm.session.story.id == story_id and warned == []
    assert window_saves.PICTURES in farm._unsaved
    disk_.full = False
    farm._save_again()
    assert not farm._unsaved
    card = next(c for c in farm.session.cast if c.id == serrik)
    assert card.reference_images and card.reference_images[0].drawn_as


@pytest.mark.parametrize("how", ["as it lands", "as the story opens"])
def test_a_background_drawn_on_a_full_disk_is_put_up_once_there_is_room(farm, disk_, how):  # noqa: F811
    store, story_id = farm.session.pictures, farm.session.story.id
    store.write("images/bg.png", PNG)
    store.add_images(
        [
            GeneratedImage(
                file="images/bg.png", prompt="A quay.", model="m", size="1k", background=True
            )
        ]
    )
    if how == "as it lands":
        disk_.full = True
        farm._take_card_pictures()
    else:
        farm.close_story()
        disk_.full = True
        farm.open_story(story_id)
    assert farm.session.story.background_image is None
    assert window_saves.PICTURES in farm._unsaved
    disk_.full = False
    farm._save_again()
    assert not farm._unsaved
    assert farm.session.story.background_image
    saved = load_story_bundle(story_id, root=farm.root).story
    assert saved.background_image and len(saved.backgrounds_taken) == 1


@pytest.mark.parametrize("replace", [False, True])
def test_a_turn_left_out_is_not_said_to_be_in_the_box(farm, monkeypatch, replace):  # noqa: F811
    session = farm.session
    review = SettingsReview(
        summary="Timid.", changes=[], director_turn="Let the rain stop.", history_bound=True
    )
    session.bundle.reviews.append(ReviewRecord(model="m", complaint="Timid.", review=review))
    farm._pending_review, farm._review_request = review, ("Timid.", "m")
    said: list[str] = []
    answer = QMessageBox.Yes if replace else QMessageBox.No
    monkeypatch.setattr(QMessageBox, "question", lambda *_a: answer)
    monkeypatch.setattr(QMessageBox, "exec", lambda box: (said.append(box.informativeText()), 0)[1])
    monkeypatch.setattr(ReviewResultDialog, "exec", lambda _dialog: QDialog.Accepted)
    farm.composer.input.setPlainText("I was in the middle of")
    farm._offer_pending_review()
    assert ("The Director turn in the composer" in said[0]) is replace
    assert ("Last review" in farm.statusBar().currentMessage()) is not replace


def test_lore_leaves_a_story_saying_whose_it_is(elenas, tmp_path, monkeypatch):  # noqa: F811
    session = elenas.session
    elena = added_elena(elenas, monkeypatch)
    john = next(c for c in session.cast if c.id != elena.id)
    session.bundle.lore = [
        LoreEntry(title="The mill", content="{{char}} runs it.", of_character=elena.id)
    ]
    named = f"{elena.name} runs it."
    assert [e.content for e in elenas._shown_lore()] == [named]
    assert [e.content for e in elenas._shown_lore(john.id)] == [named]
    assert [e.content for e in elenas._shown_lore(elena.id)] == ["{{char}} runs it."], "her own"
    elenas.story_lore_to_lorebooks()
    (entry,) = elenas._lorebooks()[-1].book["entries"].values()
    assert entry["content"] == named
    assert session.bundle.lore[0].content == "{{char}} runs it.", "a guard: the story's own"


def test_the_people_page_reads_a_cards_names_as_they_are_sent(farm):  # noqa: F811
    maela = farm.session.cast[1]
    maela.summary = "{{char}} runs the ferry and owes {{user}} money."
    view = farm._people_view()
    line = next(p.line for p in (*view.here, *view.away) if p.card_id == maela.id)
    assert line == "Maela Orr runs the ferry and owes Serrik Vaun money."
    assert "{{char}}" in maela.summary
