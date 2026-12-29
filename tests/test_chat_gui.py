"""A simple chat in the window: made from File → New simple chat…, shown with
only what a chat has, kept in memory only when asked. Offscreen, mocks only."""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import ANY

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

import sealedlore.gui.window_chat as window_chat  # noqa: E402
from sealedlore.engine.prompt import TurnRequest  # noqa: E402
from sealedlore.gui.main_window import MainWindow  # noqa: E402
from sealedlore.gui.setup_dialog import SetupDialog  # noqa: E402
from sealedlore.models.node import CHAT_USER_ID  # noqa: E402
from sealedlore.storage.repository import (  # noqa: E402
    StoryBundle,
    load_story_bundle,
    save_story_bundle,
)
from tests.conftest import make_exchange  # noqa: E402


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, tmp_path: Path, story, cast):
    bundle = StoryBundle(story=story, cast=cast, nodes=make_exchange(2))
    bundle.story.active_leaf_id = "a1"
    bundle.story.held_character_id = "char-serrik"
    save_story_bundle(bundle, root=tmp_path)
    window = MainWindow(root=tmp_path, use_mock=True)
    window.resize(1366, 768)
    window.show()
    window.open_story(story.id)
    yield window
    # A memory chat still open would ask before going, with no one to answer
    # (the test's own patches are undone by now): a failed test hung the run.
    window._chat_allows_close = lambda: True
    window.close()


def make_chat(
    window,
    monkeypatch,
    *,
    model="anthropic/claude-sonnet-4.6",
    keep="disk",
):
    class Dialog(window_chat.NewChatDialog):
        def exec(self):  # noqa: A003 - Qt naming
            self.title.setText("Tutor")
            self.model.setText(model)
            self.prompt.setPlainText("You are a patient tutor.")
            self.tail.setPlainText("Answer in one paragraph.")
            self.keep.setCurrentIndex(self.keep.findData(keep))
            return window_chat.NewChatDialog.Accepted

    monkeypatch.setattr(window_chat, "NewChatDialog", Dialog)
    window.new_chat()


def wait_for(app: QApplication, condition, timeout: float = 20.0) -> None:
    import time

    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("timed out")
        app.processEvents()
        time.sleep(0.005)


def send(app, window, text: str) -> None:
    window.composer.input.setPlainText(text)
    window.send_turn()
    wait_for(app, lambda: not window._busy)


def listing(root: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def test_a_new_chat_shows_only_what_a_chat_has(app, window, monkeypatch):
    make_chat(window, monkeypatch)
    session = window.session
    assert session.story.chat and session.story.chat_prompt == "You are a patient tutor."
    # The tail is set with the chat, not only afterwards in Setup.
    assert session.story.chat_tail == "Answer in one paragraph."
    # Of a story's controls a chat keeps one: a part of it can be held in
    # private, as a scene of a story can.
    composer = window.composer
    assert not composer.controls_host.isHidden()
    for control in (composer.held, composer.speaker, composer.scope, composer.length):
        assert control.isHidden()
    for control in (composer.agency, composer.skill, composer.ooc_toggle):
        assert control.isHidden()
    assert not composer.private_toggle.isHidden() and not composer.private_keep.isHidden()
    tabs = window.right_tabs
    for page in (window.scene_panel, window.lore_panel, window.style_panel):
        assert not tabs.isTabVisible(tabs.indexOf(page))
    assert tabs.isTabVisible(tabs.indexOf(window.summaries_panel))
    # People stays: a chat's characters, for their pictures (Nov 7 2026).
    assert tabs.isTabVisible(tabs.indexOf(window.people_page))
    assert not window.review_action.isEnabled() and not window.start_action.isEnabled()
    assert window.image_action.isEnabled(), "pictures work in a chat kept on disk"
    assert window._current_turn("Hello").speaker_id == CHAT_USER_ID

    # A story opened afterwards has everything back.
    window.open_story(window.stories.list.item(0).data(0x0100))  # Qt.UserRole
    if window.session.story.chat:  # the list's first entry may be the chat itself
        window.open_story(window.stories.list.item(1).data(0x0100))
    assert not window.composer.controls_host.isHidden()
    assert tabs.isTabVisible(tabs.indexOf(window.scene_panel))


def test_a_first_message_is_kept_in_full_and_can_be_let_go(app, window, monkeypatch):
    make_chat(window, monkeypatch)
    session = window.session
    session.provider.responses = ["Hello there."]
    list(session.send(TurnRequest(speaker_id=CHAT_USER_ID, user_text="Hi, I'm Ada.")))
    window.reload_transcript()
    first = session.path()[0]
    widget = window.transcript.message_widget(first.id)
    assert "You" in widget.header.text() and "kept in full" in widget.header.text()
    action = widget.actions_["keep_full"]
    assert action.isChecked()
    action.trigger()
    assert not first.meta.keep_full
    assert "kept in full" not in window.transcript.message_widget(first.id).header.text()
    reply = window.transcript.message_widget(session.path()[1].id)
    assert reply.header.text().startswith("Assistant")


def test_editing_a_chat_message_offers_no_ooc_note(app, window, monkeypatch):
    """The author (Oct 29 2026): editing an earlier message of a chat showed a
    story's OOC field, and what was typed there went nowhere: a chat's model
    is sent each message as written. A note left by such an edit isn't shown,
    in the window or on the phone."""
    from sealedlore.gui.window_phone import _entries

    make_chat(window, monkeypatch)
    session = window.session
    session.provider.responses = ["Hello there."]
    list(session.send(TurnRequest(speaker_id=CHAT_USER_ID, user_text="Hi, I'm Ada.")))
    mine = session.path()[0]
    mine.ooc = "Left by an older edit."
    window.reload_transcript()
    widget = window.transcript.message_widget(mine.id)
    assert widget.ooc is None
    assert all(entry["ooc"] is None for entry in _entries(window)[0])
    for rewrite in (False, True):
        widget.begin_edit(rewrite=rewrite)
        assert widget._editor is not None and widget._ooc_editor is None
        widget.cancel_edit()
    widget.begin_edit()
    widget._editor.setPlainText("Hi, I'm Ada Lovelace.")
    widget._commit_edit()
    assert mine.content == "Hi, I'm Ada Lovelace." and mine.ooc == "Left by an older edit."


def test_a_story_opened_after_a_chat_speaks_as_the_character_held(app, window, monkeypatch, story):
    """The mode audit (Oct 29 2026): the composer kept the speaker it had if
    the next story's list had it, so a chat's hidden Narration opened the
    story as "Playing Serrik / Speaking as Narration": an in-character turn
    went in as prose and dice never rolled."""
    assert window.composer.speaker.currentData() == "char-serrik"
    make_chat(window, monkeypatch)
    assert window.composer.speaker.currentData() != "char-serrik"
    window.open_story(story.id)
    assert window.composer.speaker.currentData() == "char-serrik"
    assert window.composer.held.currentData() == "char-serrik"


def test_a_chat_takes_back_and_branches_without_an_old_note(app, window, monkeypatch):
    """A chat message can still carry an OOC note an edit left before chats
    lost the field: Take back put it in a box whose toggle a chat hides, and
    New branch from here showed it and copied it onto the new message."""
    from sealedlore.providers.mock import MockChatProvider

    make_chat(window, monkeypatch)
    session = window.session
    session.provider.responses = ["Hello there.", "Hello again."]
    list(session.send(TurnRequest(speaker_id=CHAT_USER_ID, user_text="Hi.", ooc="Sent?")))
    mine = session.path()[0]
    assert mine.ooc is None, "a chat's turn keeps no note"
    mine.ooc = "Left by an older edit."
    window.reload_transcript()
    window._return_turn(mine)
    composer = window.composer
    assert composer.text() == "Hi."
    assert not composer.ooc_toggle.isChecked() and composer.ooc.isHidden()
    assert composer.ooc.toPlainText() == ""
    composer.input.clear()
    list(session.send(TurnRequest(speaker_id=CHAT_USER_ID, user_text="Hi.")))
    first = session.path()[0]
    first.ooc = "Left by an older edit."
    session.provider = MockChatProvider(["Another way."])
    list(session.rewrite_from(first.id, "Hello, another way."))
    assert session.path()[0].content == "Hello, another way."
    assert session.path()[0].ooc is None


def test_a_chat_s_menus_and_status_name_no_story_settings(app, window, monkeypatch):
    """An empty chat has no Start story… (it was there, greyed), the View
    menu's toggle speaks of the model, and Regenerate names no Length or
    Outcome: a chat's retake is the same message again."""
    window.statusBar().showMessage("Scene: public scene, situation updated", 60000)
    make_chat(window, monkeypatch)
    assert window.statusBar().currentMessage() == "", "the story's notice went with it"
    assert not window.start_action.isVisible()
    assert window.storyteller_view_action.text().replace("&", "") == "What the model sees"
    assert window._shape_summary() == "Regenerating"
    window.close_story()
    assert window.storyteller_view_action.text().replace("&", "") == "What the storyteller sees"


def test_a_story_opened_from_a_chat_opens_on_its_people(app, window, monkeypatch, story):
    """People was still hidden from the chat when the first page was chosen,
    and the pages refuse a hidden one: the story opened on Story so far."""
    make_chat(window, monkeypatch)
    assert window.right_tabs.currentWidget() is window.summaries_panel
    window.open_story(story.id)
    assert window.right_tabs.currentWidget() is window.people_page


def test_a_chat_shows_none_of_a_story_s_own_menu_items_or_card_pictures(app, window, monkeypatch):
    """Greyed in a chat, the review, the plot and the cards' pictures were one
    more thing to read past; and "Use as a place's picture…" was offered on a
    chat's pictures, and did nothing (a character's is wanted since a chat
    keeps characters for their pictures, Nov 7 2026)."""
    from sealedlore.gui.transcript import ImageMessageWidget
    from sealedlore.models.image import GeneratedImage

    story_only = (
        window.review_action,
        window.import_plot_action,
        window.last_review_action,
        window.undo_review_action,
    )
    assert all(action.isVisible() for action in story_only)
    picture = GeneratedImage(file="images/p.png", prompt="p", model="m", size="1k")
    texts = lambda w: [a.text() for a in w.more_button.menu().actions()]  # noqa: E731
    assert "Use as a place's picture…" in texts(ImageMessageWidget(picture, None))
    make_chat(window, monkeypatch)
    assert not any(action.isVisible() for action in story_only)
    # A chat's characters have pictures drawn as a story's do (Nov 7 2026).
    assert window.portraits_action.isVisible()
    in_chat = texts(ImageMessageWidget(picture, None, chat=True))
    assert "Open full size" in in_chat
    # A chat's characters take pictures (Nov 7 2026); a chat has no places.
    assert "Use as a character's picture…" in in_chat
    assert "Use as a place's picture…" not in in_chat
    window.close_story()
    assert all(action.isVisible() for action in story_only)


def test_a_chat_s_messages_speak_of_a_chat(app, window, monkeypatch):
    """⋯ said "Take back this turn", "Regenerate this passage"; the private
    part's summary was a "Private scene"."""
    make_chat(window, monkeypatch)
    session = window.session
    session.provider.responses = ["Hello there."]
    list(session.send(TurnRequest(speaker_id=CHAT_USER_ID, user_text="Hi.")))
    window.reload_transcript()
    mine, reply = (window.transcript.message_widget(n.id) for n in session.path())
    assert mine.actions_["take_back"].text() == "Take back this message"
    assert reply.actions_["regenerate"].text() == "Regenerate this reply"
    assert reply.actions_["illustrate"].text() == "Illustrate this reply…"
    assert window.view_toggle.written.text() == "Full chat"
    assert window.find_action.text().replace("&", "") == "Find in chat…"


def test_close_story_takes_the_over_budget_banner_away(app, window):
    """Only refresh_summaries hid it, and with no story it returns early: it
    stood over the start page, its Archive now doing nothing."""
    window.over_budget.show_over(full_total=70_000, budget=60_000, left_out=4)
    assert not window.over_budget.isHidden()
    window.close_story()
    assert window.over_budget.isHidden()


def test_each_story_and_chat_keeps_its_own_draft(app, window, monkeypatch, story):
    """What was typed carried into the next story or chat, where Enter sent
    it (the author, Oct 29 2026: separate per story)."""
    composer = window.composer
    composer.input.setPlainText("Serrik draws his blade.")
    composer.ooc_toggle.setChecked(True)
    composer.ooc.setPlainText("He is left-handed.")
    make_chat(window, monkeypatch)
    chat_id = window.session.story.id
    assert composer.draft() == ("", None)
    composer.input.setPlainText("What is a undercroft?")
    window.open_story(story.id)
    assert composer.draft() == ("Serrik draws his blade.", "He is left-handed.")
    assert not composer.ooc.isHidden()
    window.open_story(chat_id)
    assert composer.draft() == ("What is a undercroft?", None)
    window.close_story()
    assert composer.draft() == ("", None)


def test_setup_for_a_chat_is_its_name_and_system_prompt(app, window, monkeypatch):
    make_chat(window, monkeypatch)
    dialog = SetupDialog(window.session.story, window.session.cast)
    names = [dialog.tabs.tabText(i) for i in range(dialog.tabs.count())]
    assert names == ["About", "System prompt"]
    dialog.chat_prompt.setPlainText("Answer in French.")
    dialog.chat_tail.setPlainText("Two sentences at most.")
    dialog._save()
    assert window.session.story.chat_prompt == "Answer in French."
    assert window.session.story.chat_tail == "Two sentences at most."
    dialog.deleteLater()


def test_a_memory_only_chat_is_never_written_and_asks_before_it_goes(
    app, window, monkeypatch, tmp_path
):
    before = listing(tmp_path)
    attested: list[str] = []
    monkeypatch.setattr(window, "_attest_chat", lambda: attested.append("asked"))
    make_chat(window, monkeypatch, model="TEE/gemma-3-27b", keep="memory")
    session = window.session
    assert session.memory_only and session.tee_chat
    assert "(in memory only)" in window.windowTitle()
    assert attested == ["asked"], "a TEE chat is attested when it opens"
    session.provider.responses = ["Understood."]
    list(session.send(TurnRequest(speaker_id=CHAT_USER_ID, user_text="Keep this secret.")))
    window.reload_transcript()
    window._refresh_story_cost()
    assert listing(tmp_path) == before, "a memory-only chat wrote to disk"
    # Pictures work, kept in memory with the chat (storage.picture_store);
    # every way in reaches the dialog.
    assert window.image_action.isEnabled() and window.composer.image_button.isEnabled()
    opened: list = []

    class NoDialog:
        def __init__(self, *args, **kwargs):
            opened.append(1)

        def exec(self):  # noqa: A003 - Qt naming
            return 0

        def writer_model(self):
            return None

        def deleteLater(self):  # noqa: N802 - Qt naming
            pass

    monkeypatch.setattr("sealedlore.gui.window_images.ImageDialog", NoDialog)
    from sealedlore.models.config import ProviderConfig

    window.config.providers = [ProviderConfig(name="nano", base_url="https://nano-gpt.com/api/v1")]
    window.config.active_provider_name = "nano"
    window.generate_image()
    window.generate_image(anchor_id=session.path()[-1].id)
    assert opened == [1, 1]
    assert listing(tmp_path) == before

    # Leaving asks; Cancel stays.
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Cancel)
    other = window.stories.list.item(0).data(0x0100)
    window.open_story(other)
    assert window.session is session
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    window.open_story(other)
    assert window.session is not session


def test_a_tee_chat_refuses_a_model_that_isnt(app, window, monkeypatch):
    monkeypatch.setattr(window, "_attest_chat", lambda: None)
    make_chat(window, monkeypatch, model="TEE/gemma-3-27b")
    told: list[str] = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: told.append(a[2]))
    monkeypatch.setattr(
        window, "_browse_models", lambda _current, **_limits: "anthropic/claude-sonnet-4.6"
    )
    window.choose_story_model()
    assert window.session.model == "TEE/gemma-3-27b" and told
    monkeypatch.setattr(window, "_browse_models", lambda _current, **_limits: "TEE/deepseek-v3")
    window.choose_story_model()
    assert window.session.model == "TEE/deepseek-v3"


def test_a_memory_chat_keeps_its_private_part_in_memory_with_no_choice_shown(
    app, window, monkeypatch, tmp_path
):
    """The author: a chat started in memory only still offers Private, but
    asking In memory or On disk makes no sense there."""
    from sealedlore.models.config import ProviderConfig
    from sealedlore.providers.mock import MockChatProvider

    make_chat(window, monkeypatch, model="z-ai/glm-5.3", keep="memory")
    composer = window.composer
    app.processEvents()
    assert composer.private_toggle.isVisible()
    assert not composer.private_keep.isVisible()

    window.config.private_keep = "disk"
    composer.private_keep.setCurrentIndex(composer.private_keep.findData("disk"))
    window.private_provider_factory = lambda settings: MockChatProvider(["Quietly."])
    window.config.private_provider = ProviderConfig(
        name="private", base_url="http://localhost:11434/v1", model="local/model"
    )
    window.config.private_intro_seen = True
    before = listing(tmp_path)
    window.begin_private()
    assert window.session.in_private
    assert window.session.open_span.keep == "memory"
    assert window.config.private_keep == "disk", "a memory chat changed the setting"
    assert listing(tmp_path) == before

    # A chat kept on disk offers the choice again.
    window.session.discard_private()
    window._sync_private_ui()
    window._chat_allows_close = lambda: True
    make_chat(window, monkeypatch, keep="disk")
    app.processEvents()
    assert composer.private_keep.isVisible()


def test_a_chat_can_hold_a_part_in_private_and_take_back_a_summary(app, window, monkeypatch):
    """A beta tester asked for it: switch to private mid-chat, as a story
    can. The Private button is all of a story's controls a chat shows."""
    from PySide6.QtWidgets import QMessageBox

    from sealedlore.gui.private_dialogs import PrivateSummaryDialog
    from sealedlore.models.config import ProviderConfig
    from sealedlore.providers.mock import MockChatProvider

    make_chat(window, monkeypatch)
    composer = window.composer
    window.show()
    app.processEvents()
    assert composer.private_toggle.isVisible() and composer.private_keep.isVisible()
    assert not composer.held.isVisible() and not composer.length.isVisible()
    assert not composer.ooc_toggle.isVisible() and not composer.skill.isVisible()
    assert "chat" in composer.private_toggle.toolTip()
    assert "story" not in composer.private_toggle.toolTip()

    send(app, window, "What is a torus?")
    private = MockChatProvider(["Between us, then: MARKER-IN-PRIVATE."])
    window.private_provider_factory = lambda settings: private
    window.config.private_provider = ProviderConfig(
        name="private", base_url="http://localhost:11434/v1", model="local/model"
    )
    window.config.private_intro_seen = True
    composer.private_keep.setCurrentIndex(composer.private_keep.findData("disk"))
    window.begin_private()
    assert window.session.in_private
    assert composer.private_toggle.text() == "End private scene"
    assert composer.input.property("private") == "true"
    assert "chat's own model" in window.statusBar().currentMessage()
    assert not window.stories.isEnabled()

    main_calls = len(window.session.provider.requests)
    send(app, window, "Something for the private model only.")
    assert len(private.requests) == 1
    assert len(window.session.provider.requests) == main_calls

    # Ending it: the private model writes the summary, the author approves.
    private.responses = ["They talked something over in private and settled it."]
    seen: list[str] = []

    def approve(dialog):
        # Its title as shown: the dialog is freed once it is read.
        seen.append(dialog.windowTitle())
        dialog.choice = PrivateSummaryDialog.APPROVE
        return PrivateSummaryDialog.Accepted

    monkeypatch.setattr(PrivateSummaryDialog, "exec", approve)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    window.end_private()
    wait_for(app, lambda: not window._busy and not window.session.in_private)
    assert seen == ["Private scene summary"]
    assert not window.session.in_private
    assert composer.private_toggle.text() == "Private scene"
    assert composer.input.property("private") == "false"
    last = window.session.path()[-1]
    assert last.meta.private_summary_of and "settled it" in last.content

    send(app, window, "And a sphere?")
    sent = str(window.session.provider.payloads[-1])
    assert "MARKER-IN-PRIVATE" not in sent and "for the private model only" not in sent
    assert "settled it" in sent and "held in private" in sent


def test_a_tee_chat_offers_no_private_part(app, window, monkeypatch):
    make_chat(window, monkeypatch, model="TEE/glm-5.3-flash")
    window.show()
    app.processEvents()
    assert not window.composer.private_toggle.isVisible()
    assert window.composer.input.property("private") == "true"  # private throughout
    # A story opened afterwards has its Private button back, under More.
    window.composer.set_chat_mode(False)
    window.composer.set_more(True)
    app.processEvents()
    assert window.composer.private_toggle.isVisible() and window.composer.held.isVisible()


def test_the_picture_dialog_lets_a_chat_add_a_picture_from_disk(app, window, monkeypatch):
    from sealedlore.gui.image_dialog import ImageDialog

    make_chat(window, monkeypatch)
    dialog = ImageDialog(window.session, catalog=window.image_catalog)
    dialog._fill_add_menu()
    labels = [action.text() for action in dialog.add_ref.menu().actions()]
    assert "Add a picture from disk…" in labels
    dialog.deleteLater()


def test_the_view_toggle_speaks_of_the_model_in_a_chat(app, window, monkeypatch):
    assert window.view_toggle.sent.text() == "What the storyteller sees"
    make_chat(window, monkeypatch)
    assert window.view_toggle.sent.text() == "What the model sees"


def test_an_encrypted_chat_is_sent_only_through_the_sealing_client(app, window, monkeypatch):
    from sealedlore.models.config import ProviderConfig
    from sealedlore.providers.openai_compat import OpenAICompatibleProvider
    from sealedlore.providers.private_mode import PrivateModeProvider, attestation_record

    monkeypatch.setattr(window, "_attest_chat", lambda: None)
    # Closing a memory-only chat asks first; the fixture's close says yes.
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    make_chat(window, monkeypatch, model="private/glm-5-3", keep="memory")
    assert window.session.tee_chat and window.session.memory_only
    window.use_mock = False  # the real providers, built but never called
    monkeypatch.setattr(
        window.config,
        "providers",
        [ProviderConfig(name="n", base_url="https://nano-gpt.com/api/v1", api_key="k")],
    )
    monkeypatch.setattr(window.config, "active_provider_name", "n")
    window._discard_provider()  # the mock built for the chat; the real one now
    # The session's provider routes by endpoint (providers/endpoints.py); the
    # chat's model, a private/ one, gets that endpoint's sealing client, once.
    provider = window._current_provider()
    sealed = window._sealed_chat_provider()
    assert isinstance(sealed, PrivateModeProvider) and window._sealed_chat_provider() is sealed
    assert provider.provider_for(window.session.model) is sealed
    private = window._make_private_provider(
        ProviderConfig(name="p", base_url="https://nano-gpt.com/api/v1", model="private/kimi-k3")
    )
    assert isinstance(private, PrivateModeProvider)
    assert (
        type(window._make_private_provider(ProviderConfig(name="p", model="TEE/glm-5.3")))
        is OpenAICompatibleProvider
    )

    # An attestation that came back: the badge and the record.
    attestation = attestation_record(
        enclave="router-0.tinfoil.sh",
        hardware="AMD SEV-SNP",
        measurement="m",
        release_digest="d" * 64,
        release_tag="v1",
        latest_release="",
        latest_checked=True,
        hpke_public_key="aa",
    )
    window._on_attested(None, None, [attestation], [])
    assert window.session.story.chat_attestation.encrypted
    assert "end-to-end encrypted" in window._private_model_text()
    assert "TEE" not in window._private_model_text()
    window.use_mock = True
    window._discard_provider()
    window.open_story(window.stories.list.item(0).data(0x0100))  # leave the memory chat


def test_a_tee_chats_picture_leaves_the_prompt_writer_setting_alone(app, window, monkeypatch):
    import sealedlore.gui.window_images as window_images

    monkeypatch.setattr(window, "_attest_chat", lambda: None)
    make_chat(window, monkeypatch, model="TEE/gemma-3-27b")
    from sealedlore.models.config import ProviderConfig

    monkeypatch.setattr(window.config, "providers", [ProviderConfig(name="n", api_key="k")])
    monkeypatch.setattr(window.config, "active_provider_name", "n")
    window.config.image_prompt_model = "deepseek/deepseek-v4.1-flash"

    class Dialog:
        request = None

        def __init__(self, *args, **kwargs):
            pass

        def exec(self):
            return 0

        def deleteLater(self):  # noqa: N802 - Qt naming
            pass

        def writer_model(self):
            return None  # a TEE chat's own model writes

    monkeypatch.setattr(window_images, "ImageDialog", Dialog)
    window.generate_image()
    assert window.config.image_prompt_model == "deepseek/deepseek-v4.1-flash"


def test_a_tee_chats_model_button_lists_only_what_it_may_move_to(app, window, monkeypatch):
    monkeypatch.setattr(window, "_attest_chat", lambda: None)
    assert window._chat_model_limits() == {}, "a story: every model"
    make_chat(window, monkeypatch, model="TEE/gemma-3-27b")
    limits = window._chat_model_limits()
    allowed = limits["allowed"]
    assert allowed("TEE/glm-5.3") and allowed("private/glm-5-3")
    assert not allowed("anthropic/claude-sonnet-4.6")
    asked: list[dict] = []
    monkeypatch.setattr(window, "_browse_models", lambda _current, **kw: asked.append(kw) or None)
    window.choose_story_model()
    assert asked and asked[0]["allowed"]("private/kimi-k3")
    assert not asked[0]["allowed"]("anthropic/claude-sonnet-4.6")


def test_a_refused_tee_chat_sends_nothing_until_attested_again(app, window, monkeypatch):
    """The refuse policy (providers/tee.TeeClient.attest): nothing reaches a
    model whose enclave is being attested or was refused."""
    from sealedlore.models.private import Attestation
    from sealedlore.providers.tee import TeeRefused

    monkeypatch.setattr(window, "_attest_chat", lambda: None)
    make_chat(window, monkeypatch, model="TEE/gemma-3-27b")
    session = window.session
    session.provider.responses = ["Should never be sent."]

    # Refused: the session refuses whatever calls it, and the window offers a retry.
    offered: list[str] = []
    monkeypatch.setattr(window, "_offer_reattest", lambda reason, for_chat: offered.append(reason))
    window._on_attested(None, _FakeTee(), [], ["TEE/gemma-3-27b offers no attestation"])
    assert offered == ["TEE/gemma-3-27b offers no attestation"]
    assert "refused" in window._tee_state and "offers no attestation" in session.tee_block
    with pytest.raises(TeeRefused, match="nothing was sent"):
        list(session.send(window._chat_turn("Hello")))
    assert session.provider.requests == [] and session.path() == []
    window.composer.input.setPlainText("Hello")
    window.send_turn()
    assert len(offered) == 2 and session.provider.requests == []

    # Still being attested: sending waits.
    session.tee_block = "TEE/gemma-3-27b's enclave is still being attested"
    window._tee_thread = object()
    window.send_turn()
    assert session.provider.requests == []
    window._tee_thread = None

    # Attested, partially: sending goes ahead and the reason is on the model button.
    # As nano-gpt's RedPill models attest (Nov 2026): the button names both,
    # its tooltip says what they cost, and the window grows no wider for it.
    from sealedlore.providers.tee import RECEIPT_KEYS_LOOSE

    widest = window.minimumSizeHint().width()
    partial = Attestation(
        verified=True,
        level="partial",
        shortfalls=["no GPU evidence", RECEIPT_KEYS_LOOSE],
        signing_address="0xab",
    )
    window._on_attested(None, _FakeTee(), [partial], [])
    assert session.tee_block is None
    assert f"partial: no GPU evidence, {RECEIPT_KEYS_LOOSE}" in window._private_model_text()
    assert "rests on NanoGPT's relay" in window.model_button.toolTip()
    assert "no GPU was checked" in window.model_button.toolTip()
    assert window.minimumSizeHint().width() <= max(widest, 1920)
    list(session.send(window._chat_turn("Hello")))
    assert session.provider.requests


def test_a_refused_tee_chat_is_not_archived_or_rebuilt_by_hand(app, window, monkeypatch):
    """Send waited for the attestation or offered to try again; Archive now
    (the Story so far page's and the banner's) and Rebuild sent the oldest
    messages to the refused model all the same."""
    monkeypatch.setattr(window, "_attest_chat", lambda: None)
    make_chat(window, monkeypatch, model="TEE/gemma-3-27b")
    session = window.session
    session.private_tee = _FakeTee()
    session.provider.responses = [f"Reply {i}." for i in range(6)] + ["They talked."]
    for i in range(4):
        list(session.send(window._chat_turn(f"Question {i}")))
    summary = session.archive(session.next_chunk(allow_partial=True))
    sent = len(session.provider.requests)
    offered: list[str] = []
    monkeypatch.setattr(window, "_offer_reattest", lambda reason, for_chat: offered.append(reason))
    started: list[object] = []
    monkeypatch.setattr(window, "_start", lambda *args, **kwargs: started.append(args))

    session.tee_block = "The attestation was refused: TEE/gemma-3-27b offers no attestation"
    window.archive_now()
    window.archive_to_target()
    window._rebuild_summary(summary.id)
    assert len(offered) == 3 and started == []
    assert len(session.provider.requests) == sent


def test_a_tee_chat_attested_again_before_a_message_says_what_it_found(app, window, monkeypatch):
    """Once a TEE chat's attestation is fifteen minutes old, the message that
    finds it so attests the model again first, on the job's thread (engine
    `_tee_guard`); the model button then says what that found, as after the
    first, and a refusal holds every later message back until Try again."""
    from sealedlore.providers.tee import REATTEST_SECONDS, TeeRefused
    from tests.test_private import AttestedTee, _attestation

    monkeypatch.setattr(window, "_attest_chat", lambda: None)
    make_chat(window, monkeypatch, model="TEE/gemma-3-27b")
    session = window.session
    session.provider.responses = ["Hi.", "Again."]
    clock = [1000.0]
    unbound = TeeRefused("TEE/x's attestation didn't bind its signing key to our nonce")
    tee = AttestedTee(session, clock, [_attestation(), _attestation("no GPU evidence"), unbound])
    window._on_attested(None, tee.client, [tee.attested[0]], [])
    assert window._tee_state == "attested"
    send(app, window, "Hello")
    clock[0] += REATTEST_SECONDS
    send(app, window, "Hello again")
    assert len(tee.attested) == 2 and len(session.provider.requests) == 2
    assert window._tee_state == "attested (⚠ partial: no GPU evidence)"
    assert "partial: no GPU evidence" in window._private_model_text()
    assert session.story.chat_attestation.shortfalls == ["no GPU evidence"]

    warned: list[str] = []
    monkeypatch.setattr(window, "_warn_plain", lambda title, text: warned.append(text))
    clock[0] += REATTEST_SECONDS
    send(app, window, "A third")
    assert len(tee.attested) == 3 and len(session.provider.requests) == 2
    assert window._tee_state == "⚠ refused"
    assert "The attestation was refused: TEE/x's attestation didn't bind" in warned[0]
    assert "nothing was sent" in warned[0]
    offered: list[str] = []
    monkeypatch.setattr(window, "_offer_reattest", lambda reason, for_chat: offered.append(reason))
    send(app, window, "A fourth")
    assert offered and "didn't bind" in offered[0] and len(session.provider.requests) == 2


class _FakeTee:
    model = ANY  # whichever model the chat is on

    def close(self):
        pass

    def check_reply(self, _response_id, **_record):
        return "verified"


def test_the_authors_messages_say_how_they_were_sent(app, window, monkeypatch):
    monkeypatch.setattr(window, "_attest_chat", lambda: None)
    make_chat(window, monkeypatch, model="TEE/gemma-3-27b")
    session = window.session
    session.private_tee = _FakeTee()
    session.provider.responses = ["Hi."]
    list(session.send(window._chat_turn("Hello")))
    window.reload_transcript()
    mine, reply = session.path()
    assert "received by the attested TEE" in window.transcript.message_widget(mine.id).header.text()
    assert "TEE verified" in window.transcript.message_widget(reply.id).header.text()
    assert "signed" not in window.transcript.message_widget(mine.id).header.text()


def test_a_reply_says_who_ran_its_model_when_settings_ask(app, window, monkeypatch):
    from sealedlore.models.private import TeeUpstream
    from sealedlore.providers.tee import ReplyCheck

    class Naming(_FakeTee):
        def check(self, _response_id, *, name_upstream=False, **_record):
            found = TeeUpstream(name="tinfoil", scope="router", gpus="unknown")
            return ReplyCheck("signed", found if name_upstream else None)

    monkeypatch.setattr(window, "_attest_chat", lambda: None)
    make_chat(window, monkeypatch, model="TEE/gemma-4-31b-it")
    session = window.session
    session.private_tee = Naming()
    session.config.tee_name_upstreams = True
    session.provider.responses = ["Hi."]
    list(session.send(window._chat_turn("Hello")))
    window.reload_transcript()
    reply = session.path()[-1]
    widget = window.transcript.message_widget(reply.id)
    assert widget.header.text().endswith("TEE signed, text not compared  ·  run by Tinfoil")
    assert "its router, which passes requests on to the model" in widget.toolTip()
    assert "fetched from api.redpill.ai" in widget.toolTip()


def test_an_older_sent_mark_is_read_by_the_reply_shown_with_it(app, window, monkeypatch):
    """Before Nov 11 2026 the author's message read "sent to the attested TEE"
    whatever its reply showed: a saved story's is read by its reply now."""
    monkeypatch.setattr(window, "_attest_chat", lambda: None)
    make_chat(window, monkeypatch, model="TEE/gemma-3-27b")
    session = window.session
    session.private_tee = _FakeTee()
    session.provider.responses = ["Hi.", "Again."]
    list(session.send(window._chat_turn("Hello")))
    list(session.send(window._chat_turn("More")))
    first, first_reply, second, second_reply = session.path()
    first.meta.tee = second.meta.tee = "attested"
    second_reply.meta.tee = "unchecked"  # a provider that signs no replies
    window.reload_transcript()

    def header(node):
        return window.transcript.message_widget(node.id).header.text()

    assert "received by the attested TEE" in header(first)
    assert "not shown to reach the attested enclave" in header(second)
    assert "sent to the attested TEE" not in header(first) + header(second)
    tip = window.transcript.message_widget(second.id).toolTip()
    assert "no reply's signed record and receipt show the attested enclave received it" in tip


def test_the_model_button_says_what_was_attested(app, window, monkeypatch):
    """RedPill's gateway is what is attested for a model it serves, not the
    machine that runs the model: the button says so, and what it leaves to
    the gateway's word (the author, Nov 11 2026)."""
    from sealedlore.models.private import Attestation

    monkeypatch.setattr(window, "_attest_chat", lambda: None)
    make_chat(window, monkeypatch, model="TEE/glm-5.3-flash")
    attestation = Attestation(
        verified=True,
        level="partial",
        shortfalls=["GPUs not tied to the quote"],
        gpus=8,
        attested="gateway",
    )
    window.session.story.chat_attestation = attestation
    window._tee_state = window._attested_state(attestation)
    window._refresh_model_button()
    assert "TEE gateway attested (⚠ partial: GPUs not tied to the quote)" in (
        window.model_button.text()
    )
    tip = window.model_button.toolTip()
    assert "Attested: RedPill's TEE gateway" in tip
    assert "That machine isn't attested by this app" in tip
    assert "may be another machine's" in tip, "the shortfall said plainly"


def test_a_tee_chat_with_checking_off_says_so_on_the_model_button(app, window, monkeypatch):
    """ "Check TEE models" off in Settings is easy to forget: an unchecked TEE
    chat says so where the attestation would otherwise show."""
    from sealedlore.models.config import ProviderConfig

    window.config.providers = [
        ProviderConfig(name="p", base_url="https://nano-gpt.com/api/v1", api_key="k")
    ]
    window.config.active_provider_name = "p"
    window.config.private_verify_tee = False
    monkeypatch.setattr(window, "use_mock", False)
    make_chat(window, monkeypatch, model="TEE/gemma-3-27b")
    assert window.session.tee_chat and window.session.tee_block is None
    assert "not checked" in window._tee_state
    assert "Check TEE models" in window._private_model_text()


def test_the_story_list_opens_a_story_s_folder(app, window, monkeypatch, tmp_path):
    from sealedlore.gui import user_launch

    story_id = window.stories.list.item(0).data(0x0100)
    opened: list[str] = []
    monkeypatch.setattr(
        user_launch, "open_for_user", lambda url: opened.append(url.toLocalFile()) or True
    )
    menu = window.stories.menu_for(story_id)
    next(action for action in menu.actions() if action.text() == "Open folder").trigger()
    # A URL's path has "/" on Windows too.
    assert [Path(p) for p in opened] == [tmp_path / "stories" / story_id]


def test_close_story_goes_back_to_the_start_page(app, window, tmp_path):
    before = listing(tmp_path)
    assert window.close_story_action.isEnabled()
    window.close_story()
    assert window.session is None
    assert not window.close_story_action.isEnabled()
    assert listing(tmp_path) == before, "closing a story changed its files"
    # Nothing of the story is left showing: its branch or who was played.
    assert window.branch_bar.button.text().startswith("—")
    assert not window.branch_bar.map_button.isEnabled()
    assert window.composer.held.count() == 0 and window.composer.speaker.count() == 0

    # Opened again, you speak as the character you play, not as the narrator.
    window.open_story(window.stories.list.item(0).data(0x0100))
    assert window.composer.speaker.currentData() == window.composer.held.currentData()


def test_close_story_asks_before_a_memory_chat_goes(app, window, monkeypatch, tmp_path):
    before = listing(tmp_path)
    monkeypatch.setattr(window, "_attest_chat", lambda: None)
    make_chat(window, monkeypatch, model="TEE/gemma-3-27b", keep="memory")
    session = window.session
    session.provider.responses = ["Understood."]
    list(session.send(TurnRequest(speaker_id=CHAT_USER_ID, user_text="Keep this secret.")))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Cancel)
    window.close_story()
    assert window.session is session
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    window.close_story()
    assert window.session is None
    assert listing(tmp_path) == before, "a memory-only chat reached the disk"


def test_close_story_waits_while_a_job_runs(app, window):
    window._busy = True
    window._update_controls()
    assert not window.close_story_action.isEnabled()
    window.close_story()
    assert window.session is not None
    window._busy = False
    window._update_controls()


def test_any_chat_may_be_kept_in_memory_and_says_what_that_means(app):
    dialog = window_chat.NewChatDialog(model="z-ai/glm-5.3")
    assert not dialog.keep.isHidden()
    dialog.keep.setCurrentIndex(dialog.keep.findData("memory"))
    assert dialog.keep_choice() == "memory"
    assert "provider still receives every message" in dialog.keep_hint.text()
    dialog.model.setText("TEE/gemma-3-27b")
    assert "Attested" in dialog.keep_hint.text()
    dialog.deleteLater()


def test_a_memory_chat_on_a_plain_model_stays_off_the_disk_and_out_of_the_config(
    app, window, monkeypatch, tmp_path
):
    before = listing(tmp_path)
    # The fixture's close asks before a memory chat goes.
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    make_chat(window, monkeypatch, model="z-ai/glm-5.3", keep="memory")
    session = window.session
    assert session.memory_only and not session.tee_chat
    assert "(in memory only)" in window.windowTitle()
    session.provider.responses = ["Understood."]
    list(session.send(TurnRequest(speaker_id=CHAT_USER_ID, user_text="Keep this quiet.")))
    window.reload_transcript()
    window._refresh_story_cost()
    # The model button changes the chat's model, never the endpoint's default:
    # that would carry the chat's choice into config.json.
    from sealedlore.models.config import ProviderConfig

    window.config.providers = [
        ProviderConfig(name="nano", base_url="https://nano-gpt.com/api/v1", model="z-ai/glm-5.3")
    ]
    window.config.active_provider_name = "nano"
    config_before = window.config.model_dump_json()
    monkeypatch.setattr(
        window, "_browse_models", lambda _current, **_limits: "moonshotai/kimi-k2.6"
    )
    window.choose_story_model()
    assert session.model == "moonshotai/kimi-k2.6"
    assert window.config.model_dump_json() == config_before
    assert listing(tmp_path) == before, "a memory-only chat wrote to disk"
    # Left before the test ends: the fixture's close would ask, unanswered.
    window.close_story()
    assert window.session is None


def test_a_new_chat_takes_its_own_route(app, window, monkeypatch, tmp_path):
    """A chat chooses its model in the New chat dialog, so its route is there
    too, and belongs to the chat: never the settings, memory chat or not."""
    from sealedlore.engine.catalog import ModelInfo
    from sealedlore.models.config import ProviderConfig
    from sealedlore.models.route import ModelRoute

    nano = ProviderConfig(name="nano", base_url="https://nano-gpt.com/api/v1", model="z-ai/glm-5.3")
    dialog = window_chat.NewChatDialog(model="z-ai/glm-5.3", endpoint=nano)
    assert not dialog.model.route_button.isHidden()
    dialog.model.setText("TEE/glm-5.3")
    assert dialog.model.route_button.isHidden(), "a TEE chat has no route"
    dialog.deleteLater()
    assert window_chat.NewChatDialog(model="z-ai/glm-5.3").model.route_button.isHidden(), (
        "no endpoint (mock): no route"
    )

    window.catalog.models = {"z-ai/glm-5.3": ModelInfo(id="z-ai/glm-5.3", hosts=("a", "b"))}
    config_before = window.config.model_dump_json()

    class Dialog(window_chat.NewChatDialog):
        def exec(self):  # noqa: A003 - Qt naming
            self._endpoint = nano
            self.title.setText("Quick")
            self.model.setText("z-ai/glm-5.3")
            self.model.set_route(ModelRoute(priority="latency"))
            self.keep.setCurrentIndex(self.keep.findData("memory"))
            return window_chat.NewChatDialog.Accepted

    monkeypatch.setattr(window_chat, "NewChatDialog", Dialog)
    before = listing(tmp_path)
    window.new_chat()
    session = window.session
    assert session.story.defaults.main_route == ModelRoute(priority="latency")
    assert window.config.model_dump_json() == config_before, "the chat's route reached the settings"
    assert listing(tmp_path) == before
    window.catalog.models = None
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    window.close_story()


def test_the_storytellers_route_can_be_changed_beside_its_model(app, window, monkeypatch, tmp_path):
    """A route chosen only in New chat or Settings couldn't be swapped when a
    host let the storyteller down. The route button beside the model button
    changes it: a story following the settings has the storyteller's there, a
    chat's is its own and never the settings'."""
    import sealedlore.gui.main_window as main_window_module
    from sealedlore.engine.catalog import ModelInfo
    from sealedlore.models.config import ProviderConfig
    from sealedlore.models.route import ModelRoute

    nano = ProviderConfig(name="nano", base_url="https://nano-gpt.com/api/v1", model="z-ai/glm-5.3")
    window.config.providers = [nano]
    window.config.active_provider_name = "nano"
    monkeypatch.setattr(window, "use_mock", False)
    monkeypatch.setattr(window, "_fetch_host_prices", lambda: None)  # no network
    hosts = {"z-ai/glm-5.3": ModelInfo(id="z-ai/glm-5.3", hosts=("a", "b"))}
    monkeypatch.setattr(window.catalog, "models", hosts)
    seen: list[ModelRoute | None] = []
    chosen: list[ModelRoute | None] = []

    class Dialog:  # the real one fetches the model's hosts
        def __init__(self, endpoint, model, route, parent):
            seen.append(route)

        def exec(self):  # noqa: A003 - Qt naming
            return main_window_module.QDialog.Accepted

        def route(self):
            return chosen[-1]

        def deleteLater(self):  # noqa: N802 - Qt naming
            pass

    monkeypatch.setattr(main_window_module, "RouteDialog", Dialog)

    # An ordinary story on the settings' model: the storyteller's route there.
    window.session.story.defaults.main_model = None
    window._update_controls()
    assert not window.route_button.isHidden() and window.route_button.text() == "Route…"
    chosen.append(ModelRoute(priority="latency"))
    window.choose_story_route()
    assert seen == [None]
    assert window.config.model_routes["story"] == ModelRoute(priority="latency")
    assert window.session.route_for("story")["provider"]["sort"] == "latency"
    assert window.route_button.text() == "⚡ Fastest start"
    chosen.append(None)
    window.choose_story_route()
    assert "story" not in window.config.model_routes

    # A chat: its own route, never the settings.
    make_chat(window, monkeypatch, model="z-ai/glm-5.3")
    session = window.session
    window._update_controls()
    assert window.route_button.text() == "Route…"
    config_before = window.config.model_dump_json()
    chosen.append(ModelRoute(priority="host", host="b", host_model="z-ai/glm-5.3"))
    window.choose_story_route()
    assert session.story.defaults.main_route == chosen[-1]
    assert window.route_button.text() == "⚡ b"
    assert session.route_for("story")["provider"]["order"] == ["b"]
    assert window.config.model_dump_json() == config_before, "the chat's route reached the settings"
    reloaded = load_story_bundle(session.story.id, root=tmp_path)
    assert reloaded.story.defaults.main_route == chosen[-1]

    # A model with one host, or a TEE model: no route to change.
    hosts["z-ai/glm-5.3"] = ModelInfo(id="z-ai/glm-5.3", hosts=("a",))
    window._update_controls()
    assert window.route_button.isHidden()


def test_an_encrypted_chat_on_a_retired_model_says_to_choose_another(app, window, monkeypatch):
    monkeypatch.setattr(window, "_attest_chat", lambda: None)
    make_chat(window, monkeypatch, model="private/glm-5-3-flash")
    session = window.session
    session.provider.responses = ["Should never be sent."]
    warned: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _p, title, text, *a: warned.append(text))
    reattest: list[str] = []
    monkeypatch.setattr(window, "_offer_reattest", lambda reason, chat: reattest.append(reason))

    from sealedlore.providers.private_mode import ModelRetired

    window._on_attested(None, None, [], [], [ModelRetired("private/glm-5-3-flash")])
    assert len(warned) == 1
    assert "no longer offered" in warned[0] and "model button" in warned[0]
    assert "no longer offered" in window._private_model_text()

    window.composer.input.setPlainText("Hello")
    window.send_turn()
    assert len(warned) == 2 and reattest == []
    assert session.provider.requests == [] and session.path() == []

    # Another model: its own attestation decides, and the warning is gone.
    window._chat_model_changed()
    assert session.tee_block is None and window._retired_model is None


# --- the review of Oct 20 2026 ---------------------------------------------------


def _no_start_dialog(monkeypatch) -> list[str]:
    """Setup saved as it is; a Start dialog recorded, never shown."""
    from sealedlore.gui.start_dialog import StartDialog

    starts: list[str] = []
    monkeypatch.setattr(SetupDialog, "exec", lambda self: SetupDialog.Accepted)
    monkeypatch.setattr(
        StartDialog, "exec", lambda self: starts.append(self.windowTitle()) or StartDialog.Accepted
    )
    return starts


def test_restart_and_import_of_a_chat_make_a_chat_and_open_no_start_dialog(
    app, window, monkeypatch, tmp_path
):
    """Restart on a chat (and File → Import of a chat scenario) opened the
    story's Start dialog ("Play as: Nobody"), and Start raised: a chat has
    no opening. Now a chat is opened as a chat, fresh, with the same settings."""
    from sealedlore.storage.scenario import scenario_from_bundle, write_scenario

    make_chat(window, monkeypatch)
    send(app, window, "What is 1 + 1?")
    chat_id = window.session.story.id
    starts = _no_start_dialog(monkeypatch)

    window.restart_story(review=True)
    fresh = window.session.story
    assert fresh.chat and fresh.id != chat_id and not window.session.nodes
    assert fresh.title.endswith("(new chat)"), fresh.title
    assert fresh.chat_prompt == "You are a patient tutor." and fresh.chat_tail
    assert starts == [] and not window._busy and window.composer.input.isEnabled()
    assert "first message" in window.statusBar().currentMessage()
    window.start_story()
    assert starts == [], "a chat has no Start"

    path = tmp_path / "tutor.sealedlore-scenario.json"
    write_scenario(path, scenario_from_bundle(window.session.bundle, {}))
    window._import_scenario(path)
    assert window.session.story.chat and window.session.story.id != fresh.id
    assert window.session.story.chat_prompt == "You are a patient tutor."
    assert starts == [] and not window._busy


def test_a_memory_chats_title_keeps_its_suffix_after_setup(app, window, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    make_chat(window, monkeypatch, model="z-ai/glm-5.3", keep="memory")
    assert window.windowTitle().endswith(window_chat.MEMORY_TITLE)
    monkeypatch.setattr(SetupDialog, "exec", lambda self: SetupDialog.Accepted)
    assert window.open_setup()
    assert window.windowTitle().endswith(window_chat.MEMORY_TITLE)
    send(app, window, "Hello")
    assert window.windowTitle().endswith(window_chat.MEMORY_TITLE)
    window.close_story()


def test_a_chats_reply_streams_under_its_own_label_and_offers_no_review_mark(
    app, window, monkeypatch
):
    transcript = window.transcript
    # A story: "Story" while streaming, and a reply can be a review's evidence.
    transcript.begin_streaming()
    assert transcript._streaming.header.text() == "Story"
    transcript.end_streaming()
    window.reload_transcript()
    story_reply = window.session.path()[-1]
    assert "review_mark" in transcript.message_widget(story_reply.id).actions_

    make_chat(window, monkeypatch)
    transcript.begin_streaming()
    assert transcript._streaming.header.text() == "Assistant"
    transcript.end_streaming()
    send(app, window, "What is 1 + 1?")
    reply = window.session.path()[-1]
    actions = transcript.message_widget(reply.id).actions_
    assert "review_mark" not in actions, "a chat has no review to be evidence in"
    assert "illustrate" in actions, "pictures are a chat's too"


def test_duplicate_settings_of_a_chat_says_how_it_begins(app, window, monkeypatch):
    make_chat(window, monkeypatch)
    window.duplicate_story_settings(window.session.story.id)
    assert window.session.story.chat and not window.session.nodes
    message = window.statusBar().currentMessage()
    assert "Type the first message" in message and "Start story" not in message


def test_close_the_chat_after_a_refused_enclave_asks_as_any_close_does(app, window, monkeypatch):
    """The refused-enclave dialog's "Close the chat" went straight to the
    no-story state: a memory-only chat was lost without the question every
    other way out asks."""
    monkeypatch.setattr(window, "_attest_chat", lambda: None)
    make_chat(window, monkeypatch, model="TEE/gemma-3-27b", keep="memory")
    session = window.session
    monkeypatch.setattr(QMessageBox, "exec", lambda self: 0)
    monkeypatch.setattr(
        QMessageBox,
        "clickedButton",
        lambda self: next(
            b for b in self.buttons() if self.buttonRole(b) == QMessageBox.DestructiveRole
        ),
    )
    asked: list[bool] = []
    answers = [False, True]
    monkeypatch.setattr(
        window, "_chat_allows_close", lambda: asked.append(True) or answers[len(asked) - 1]
    )
    window._offer_reattest("offers no attestation", True)
    assert asked == [True] and window.session is session, "Cancel keeps the chat"
    window._offer_reattest("offers no attestation", True)
    assert asked == [True, True] and window.session is None


def test_the_model_button_leaves_the_default_model_alone_in_a_chat(
    app, window, monkeypatch, tmp_path
):
    """A chat on disk moved to another model by its button made that model
    the endpoint's default (Settings → Models → Story model, and every new
    story's); New simple chat never did. A chat's model is the chat's."""
    from sealedlore.models.config import ProviderConfig

    window.config.providers = [
        ProviderConfig(name="nano", base_url="https://nano-gpt.com/api/v1", model="z-ai/glm-5.3")
    ]
    window.config.active_provider_name = "nano"
    monkeypatch.setattr(window, "_browse_models", lambda _current, **_limits: "TEE/gemma-3-27b")
    monkeypatch.setattr(window, "_attest_chat", lambda: None)
    make_chat(window, monkeypatch, model="anthropic/claude-sonnet-4.6")
    window.choose_story_model()
    assert window.session.model == "TEE/gemma-3-27b"
    assert window.config.active_provider().model == "z-ai/glm-5.3"
    assert load_story_bundle(window.session.story.id, root=tmp_path).story.defaults.main_model == (
        "TEE/gemma-3-27b"
    )
    # Nor does a story's: it is that story's own (Story → Setup → Models).
    window.open_story("story-1")
    window.choose_story_model()
    assert window.session.model == "TEE/gemma-3-27b"
    assert window.config.active_provider().model == "z-ai/glm-5.3"


def test_a_chats_characters_are_for_their_pictures_alone(app, window, monkeypatch):
    """The author (Nov 7 2026): a People page in a chat, empty at the start,
    characters brought in by hand, each shown with the picture chosen for
    them; nothing of them reaches the chat's model."""
    from sealedlore.gui.people_page import BRING_BACK_LABEL, SET_ASIDE_LABEL
    from sealedlore.gui.story_cast_page import CHAT_SCOPE_WORDS

    make_chat(window, monkeypatch)
    page = window.people_page
    window.right_tabs.setCurrentWidget(page)
    window._build_people()
    assert page.bring_button.isVisibleTo(page) and not page.cards
    # A new character: their card on the board, with only what drawing reads.
    page.add_requested.emit()
    assert window.board_shown()
    panel = window.cast_panel
    assert [c.name for c in window.session.cast] == ["New character"]
    for field in (panel._skills_box, panel.voice_notes, panel.played_by, panel.canon):
        assert not field.isVisibleTo(panel)
    for field in (panel.name, panel.full_description, panel.chat_hint):
        assert field.isVisibleTo(panel)
    assert not panel.suggestions_box.isVisibleTo(panel)
    assert window.cast_page.scope.text().startswith(CHAT_SCOPE_WORDS[:30])
    window.show_cast_board(False)
    # Nobody to speak as: a chat's turn is the user's.
    assert window._current_turn("Hello").speaker_id == CHAT_USER_ID
    # Here now, then set aside, then back.
    window.right_tabs.setCurrentWidget(page)
    window._build_people()
    card_id = window.session.cast[0].id
    card = page.cards[card_id]
    assert SET_ASIDE_LABEL in [label for label, _act in card.menu_actions()]
    card.presence_requested.emit(card_id, False)
    assert window.session.story.chat_away == [card_id]
    assert BRING_BACK_LABEL in [label for label, _act in page.cards[card_id].menu_actions()]
    assert not any(label.startswith("Play as") for label, _act in card.menu_actions())
    # A look chosen before any message.
    session = window.session
    session.pictures.write("images/refs/x.png", b"picture")
    session.pictures.write("images/refs/y.png", b"picture")
    from sealedlore.models.image import ImageRef

    session.cast[0].reference_images = [
        ImageRef(id="x", file="images/refs/x.png", look="coat"),
        ImageRef(id="y", file="images/refs/y.png", look="armour"),
    ]
    window._build_people()
    looks = page.cards[card_id].look_actions()
    assert [words for words, _shown, _act in looks][1] == "armour"
    looks[1][2]()
    assert session.story.chat_looks == {card_id: "y"}
    window.close_story()
