"""The author's own characters in stories and chats (gui/window_card_link.py,
gui/window_card_start.py): put into a story with their pictures, a story's
changes shown and saved to the card, made a version, kept or taken back; a
chat started from a card; a story drafted around one; saved system prompts."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QDialog, QInputDialog, QMessageBox  # noqa: E402

from sealedlore.engine.authoring import (  # noqa: E402
    build_generation_messages,
    render_own_characters,
)
from sealedlore.engine.drafting import StoryDraft  # noqa: E402
from sealedlore.engine.prompt_texts import DEFAULT_TEXTS  # noqa: E402
from sealedlore.gui import window_card_link, window_card_start  # noqa: E402
from sealedlore.gui import window_collection as window_collection_module  # noqa: E402
from sealedlore.gui.card_changes import KEEP, SAVE, TAKE, VERSION, CardChangesDialog  # noqa: E402
from sealedlore.gui.card_chat_dialog import NO_GREETING, CardChatDialog  # noqa: E402
from sealedlore.gui.collection_picker import CollectionPicker  # noqa: E402
from sealedlore.gui.generate_dialog import GenerateDialog  # noqa: E402
from sealedlore.gui.main_window import MainWindow  # noqa: E402
from sealedlore.gui.saved_prompts import SavedPrompts, SavedPromptsButton  # noqa: E402
from sealedlore.models.character import Character  # noqa: E402
from sealedlore.models.generation import ReasoningConfig  # noqa: E402
from sealedlore.models.image import ImageRef  # noqa: E402
from sealedlore.models.story import Story  # noqa: E402
from sealedlore.providers.mock import MockChatProvider  # noqa: E402
from sealedlore.storage import collection  # noqa: E402
from sealedlore.storage.images import REFS_DIR  # noqa: E402
from sealedlore.storage.paths import COLLECTION_ID  # noqa: E402
from sealedlore.storage.picture_store import DiskPictures  # noqa: E402
from sealedlore.storage.repository import (  # noqa: E402
    StoryBundle,
    load_config,
    load_story_bundle,
    save_story_bundle,
)
from sealedlore.storage.tavern_cards import read_card  # noqa: E402
from tests.test_tavern import ELENA, png_card, tiny_png, v2  # noqa: E402


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def sent(session, character) -> str:
    """A character's description as the storyteller is sent it: the story's
    names in its {{user}} and {{char}} (engine/placeholders.py)."""
    return session.placeholder_names().character(character).full_description or ""


def cast_ids(bundle) -> dict[str, str]:
    return {c.name: c.id for c in (*bundle.cast, *bundle.supporting.characters)}


def keep_elena(root: Path, tmp_path: Path) -> Character:
    """Elena kept in Your characters, from the test card, before any window."""
    bundle = collection.load_collection(root)
    store = DiskPictures(COLLECTION_ID, root)
    elena, _notes = collection.kept_from_card(read_card(png_card(tmp_path, {"chara": v2()})), store)
    bundle.cast.append(elena)
    save_story_bundle(bundle, root=root)
    return elena


@pytest.fixture
def window(app, tmp_path: Path):
    root = tmp_path / "data"
    keep_elena(root, tmp_path)
    john = Character(id="john", name="John")
    story = Story(id="story-1", title="Doomsville", held_character_id="john")
    story.scene.present_character_ids = ["john"]
    save_story_bundle(StoryBundle(story=story, cast=[john]), root=root)
    window = MainWindow(root=root, use_mock=True)
    window.open_story("story-1")
    yield window
    # A memory-only chat left open asks before it is lost: not at teardown.
    window._private_allows_close = window._private_may_close = lambda: True
    window.close()


def choose_elena(monkeypatch, *, to_cast: bool = True, with_lore: bool = False) -> None:
    def exec_(picker: CollectionPicker) -> int:
        picker.list.item(0).setCheckState(picker.list.item(0).checkState().Checked)
        (picker.to_cast if to_cast else picker.to_supporting).setChecked(True)
        assert not picker.with_lore.isChecked(), "a story that exists keeps its own world"
        picker.with_lore.setChecked(with_lore)
        return QDialog.Accepted

    monkeypatch.setattr(CollectionPicker, "exec", exec_)


def added_elena(window, monkeypatch, *, with_lore: bool = False) -> Character:
    choose_elena(monkeypatch, with_lore=with_lore)
    window.cast_panel.collection_button.click()
    return next(c for c in window.session.cast if c.name == "Elena")


def answer_changes(monkeypatch, choice: str, untick: tuple[str, ...] = ()) -> list:
    seen: list = []

    def exec_(dialog: CardChangesDialog) -> int:
        seen.append([change.key for change in dialog._found])
        for section in dialog._ticks.values():
            for tick, change in section:
                if change.key in untick:
                    tick.setChecked(False)
        dialog.choice = choice
        return QDialog.Accepted

    monkeypatch.setattr(CardChangesDialog, "exec", exec_)
    return seen


# --- into a story ------------------------------------------------------------------------


def test_a_kept_character_joins_the_story_with_the_names_in(app, window, monkeypatch):
    elena = added_elena(window, monkeypatch)
    session = window.session
    assert elena.linked is not None and elena.linked.user == "John"
    assert elena.linked.placeholders_kept and "{{user}}" in elena.full_description
    assert "She trusts John slowly." in sent(session, elena)
    assert session.placeholder_names().character(elena).voice_notes.startswith("John: Hello?")
    # Her picture is the story's own file now.
    portrait = elena.reference_images[0]
    assert session.pictures.read(portrait.file) is not None
    assert (window.root / "stories" / "story-1" / portrait.file).is_file()
    # Her card's own lorebook stays out of a story that exists (its world is
    # its own), kept on her card for the link and an export.
    assert session.bundle.lore == []
    assert elena.tavern.book_entries == 1
    assert window.cast_panel.current is elena
    assert "In step with their card" in window.cast_panel.link_words.text()
    assert window.cast_panel.link_button.text() == window_card_link.CARD_LABEL


def test_typing_on_the_card_says_what_changed_a_moment_later(app, window, monkeypatch):
    """The line follows what is typed, not only a choice made: typed edits
    say `edited` (saved a moment after the last key), and the line listened
    for `changed` alone (found by the lab walk, Nov 25 2026)."""
    from PySide6.QtTest import QTest

    from sealedlore.gui.window_card_link import LINK_DELAY_MS
    from sealedlore.gui.window_collection import SAVE_DELAY_MS

    added_elena(window, monkeypatch)
    field = window.cast_panel.full_description
    field.setPlainText(field.toPlainText() + " She keeps a dog.")
    QTest.qWait(max(LINK_DELAY_MS, SAVE_DELAY_MS) + 200)
    app.processEvents()
    assert "Changed in this story: description." in window.cast_panel.link_words.text()


def test_a_storys_change_goes_to_the_card_as_the_card_writes_it(app, window, monkeypatch):
    elena = added_elena(window, monkeypatch)
    elena.full_description = elena.full_description.replace("slowly", "now")
    window._sync_card_link()
    assert "Changed in this story: description." in window.cast_panel.link_words.text()
    seen = answer_changes(monkeypatch, SAVE)
    window.cast_panel.link_button.click()
    assert seen == [["full_description"]]
    card = window._kept_card(elena.linked.card_id)
    assert card.full_description.startswith("{{char}} keeps the farmhouse")
    assert "She trusts {{user}} now." in card.full_description
    kept = collection.load_collection(window.root).cast[0]
    assert "{{user}} now" in kept.full_description
    assert "In step with their card" in window.cast_panel.link_words.text()


def test_a_new_picture_in_the_story_goes_onto_the_card(app, window, monkeypatch):
    elena = added_elena(window, monkeypatch)
    window.session.pictures.write(f"{REFS_DIR}/scar.png", tiny_png() + b"scar")
    elena.reference_images.append(
        ImageRef(id="scar", file=f"{REFS_DIR}/scar.png", look="coat", expression="angry")
    )
    window._sync_card_link()
    assert "1 picture" in window.cast_panel.link_words.text()
    answer_changes(monkeypatch, SAVE)
    window.cast_panel.link_button.click()
    card = window._kept_card(elena.linked.card_id)
    added = card.reference_images[-1]
    assert added.expression == "angry"
    assert window._collection_pictures().read(added.file) == tiny_png() + b"scar"


def test_a_storys_changes_can_be_a_new_version_of_the_card(app, window, monkeypatch):
    elena = added_elena(window, monkeypatch)
    old_card = elena.linked.card_id
    elena.personality = "harder now"
    answer_changes(monkeypatch, VERSION)
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("After the war", True))
    window.cast_panel.link_button.click()
    kept = window._kept()
    assert len(kept) == 2
    version = window._kept_card(elena.linked.card_id)
    assert version.id != old_card and version.personality == "harder now"
    assert version.collection.family == old_card and version.collection.version == "After the war"
    assert "{{char}} keeps" in version.full_description  # the card's names, back
    assert window._kept_card(old_card).personality == ELENA["personality"]
    assert "In step with their card" in window.cast_panel.link_words.text()
    assert "after the war" in window.cast_panel.link_words.text()


def test_changes_kept_in_the_story_are_said_quietly(app, window, monkeypatch):
    elena = added_elena(window, monkeypatch)
    elena.personality = "harder now"
    answer_changes(monkeypatch, KEEP)
    window.cast_panel.link_button.click()
    assert "(kept here)" in window.cast_panel.link_words.text()
    assert window._kept_card(elena.linked.card_id).personality == ELENA["personality"]


def test_the_cards_changes_since_come_into_the_story(app, window, monkeypatch):
    elena = added_elena(window, monkeypatch)
    card = window._kept_card(elena.linked.card_id)
    card.personality = "wary, and fond of {{user}}"
    window._sync_card_link()
    assert "Changed on the card since: personality." in window.cast_panel.link_words.text()
    answer_changes(monkeypatch, TAKE)
    window.cast_panel.link_button.click()
    assert elena.personality == "wary, and fond of {{user}}"  # the card's, as written
    assert window.session.placeholder_names().character(elena).personality == (
        "wary, and fond of John"
    )
    saved = load_story_bundle("story-1", root=window.root)
    assert next(c for c in saved.cast if c.name == "Elena").personality == elena.personality


def test_a_storys_own_character_can_be_kept(app, window, monkeypatch):
    window.cast_panel.select_character("john")
    assert window.cast_panel.link_button.text() == window_card_link.KEEP_LABEL
    window.cast_panel.link_button.click()
    john = window.session.cast[0]
    kept = window._kept_card(john.linked.card_id)
    assert kept.name == "John" and kept.collection.came_from == "the story Doomsville"
    assert "In step with their card" in window.cast_panel.link_words.text()


def test_a_character_with_pictures_is_kept_before_the_page_was_ever_opened(app, window):
    # The window reads nothing of Your characters at start; keeping one must
    # open them for the pictures (the store was None, and Keep crashed).
    window.session.pictures.write(f"{REFS_DIR}/john.png", tiny_png() + b"john")
    john = window.session.cast[0]
    john.reference_images.append(ImageRef(id="john-face", file=f"{REFS_DIR}/john.png"))
    window.cast_panel.select_character("john")
    assert window._collection is None
    window.cast_panel.link_button.click()
    kept = window._kept_card(john.linked.card_id)
    assert window._collection_pictures().read(kept.reference_images[0].file) == (
        tiny_png() + b"john"
    )


def test_the_page_adds_the_character_shown_to_the_open_story(app, window, monkeypatch):
    elena = window._kept()[0]
    window.show_collection(True, elena.id)
    page = window.collection_page
    assert page.add_button.isVisibleTo(page)
    monkeypatch.setattr(window, "_ask_where_card_goes", lambda card, lore: (False, False))
    page.add_button.click()
    assert [c.name for c in window.session.supporting] == ["Elena"]
    assert window.session.bundle.lore == []


def test_nothing_crosses_while_a_private_scene_is_open(app, window, monkeypatch):
    monkeypatch.setattr(type(window.session), "in_private", property(lambda self: True))
    opened: list = []
    monkeypatch.setattr(CollectionPicker, "exec", lambda picker: opened.append(1) or 0)
    window.cast_panel.collection_button.click()
    assert opened == [] and "private scene" in window.statusBar().currentMessage()
    monkeypatch.undo()  # before the window closes, which asks about the scene


# --- a chat with them ----------------------------------------------------------------------


def chat_dialog(monkeypatch, *, greeting: bool = True, keep: str = "disk") -> list:
    seen: list = []

    def exec_(dialog: CardChatDialog) -> int:
        dialog.user.setText("John")
        if not greeting:
            dialog.greeting.setCurrentIndex(dialog.greeting.findText(NO_GREETING))
        dialog.keep.setCurrentIndex(dialog.keep.findData(keep))
        dialog.model.setText("mock-model")
        seen.append(dialog)
        return QDialog.Accepted

    monkeypatch.setattr(CardChatDialog, "exec", exec_)
    return seen


def test_a_chat_starts_from_their_card_and_greeting(app, window, monkeypatch):
    elena = window._kept()[0]
    chat_dialog(monkeypatch)
    window.chat_with_kept(elena.id)
    session = window.session
    assert session.story.chat and session.story.title == "Elena"
    assert session.story.chat_prompt == "You are Elena. Never break character."
    first, greeting = session.full_path()
    assert first.meta.keep_full and first.kind == "user"
    assert "She trusts John slowly." in first.content
    assert "Personality: wary, dry, loyal once won" in first.content
    assert "You are talking with John." in first.content
    assert greeting.kind == "assistant"
    assert greeting.content == 'Elena lowers the rifle an inch. "Who sent you, John?"'
    # She is one of the chat's people, for her pictures (Nov 7 2026): linked
    # to her card, her portrait with her, offered first for a picture.
    assert [c.name for c in session.chat_present()] == ["Elena"]
    copy = session.cast[0]
    assert copy.linked is not None and copy.linked.card_id == elena.id
    assert copy.reference_images and session.pictures.read(copy.reference_images[0].file)
    assert session.story.reference_images == []
    first_choice = session.image_ref_choices()[0]
    assert first_choice.use.owner_name == "Elena" and first_choice.present


def test_with_no_greeting_their_card_is_sent_and_answered(app, window, monkeypatch):
    elena = window._kept()[0]
    chat_dialog(monkeypatch, greeting=False)
    sent: list[str] = []
    monkeypatch.setattr(window, "_submit_turn", lambda text, turn, **k: sent.append(text))
    window.chat_with_kept(elena.id)
    assert window.session.story.chat and window.session.nodes == []
    assert sent and sent[0].startswith("The character you play in this conversation")


def test_a_memory_chat_with_them_writes_nothing(app, window, monkeypatch):
    elena = window._kept()[0]
    chat_dialog(monkeypatch, keep="memory")
    before = sorted(p.name for p in (window.root / "stories").iterdir())
    window.chat_with_kept(elena.id)
    assert window.session.memory_only and len(window.session.full_path()) == 2
    assert sorted(p.name for p in (window.root / "stories").iterdir()) == before


def test_the_card_chat_dialog_follows_your_name_until_a_box_is_changed(app, window):
    elena = window._kept()[0]
    dialog = CardChatDialog(elena, model="m")
    assert "Who sent you, User?" in dialog.greeting_text.toPlainText()
    dialog.prompt.setPlainText("My own prompt for {{char}}.")
    dialog.user.setText("Ann")
    assert "Who sent you, Ann?" in dialog.greeting_text.toPlainText()
    assert "You are talking with Ann." in dialog.first.toPlainText()
    assert dialog.prompt.toPlainText() == "My own prompt for {{char}}."
    dialog.deleteLater()


# --- saved prompts -------------------------------------------------------------------------


def test_system_prompts_are_kept_and_put_back_with_their_tails(app, window, monkeypatch):
    saved = window.saved_prompts()
    from PySide6.QtWidgets import QPlainTextEdit

    box = QPlainTextEdit("You are a patient tutor.")
    tail = QPlainTextEdit("One question at a time.")
    button = SavedPromptsButton(saved, box, tail)
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("Tutor", True))
    button.keep_current()
    assert [(p.name, p.text, p.tail) for p in window.config.chat_prompts] == [
        ("Tutor", "You are a patient tutor.", "One question at a time.")
    ]
    # Kept in the settings on disk, tail and all.
    again = load_config(root=window.root)
    assert again.chat_prompts[0].tail == "One question at a time."
    box.setPlainText("Something else.")
    tail.setPlainText("Another tail.")
    button.use(window.config.chat_prompts[0])
    assert box.toPlainText() == "You are a patient tutor."
    assert tail.toPlainText() == "One question at a time."
    box.undo()
    tail.undo()
    assert (box.toPlainText(), tail.toPlainText()) == ("Something else.", "Another tail.")
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    button._forget("Tutor")
    assert window.config.chat_prompts == []
    assert isinstance(saved, SavedPrompts)


def test_a_prompt_saved_with_no_tail_empties_it_and_an_older_one_leaves_it(app, window):
    from PySide6.QtWidgets import QPlainTextEdit

    from sealedlore.gui.saved_prompts import describe
    from sealedlore.models.config import SavedPrompt

    box, tail = QPlainTextEdit(), QPlainTextEdit("A tail of mine.")
    button = SavedPromptsButton(window.saved_prompts(), box, tail)
    older = SavedPrompt.model_validate({"name": "Old", "text": "Kept before tails."})
    assert older.tail is None
    button.use(older)
    assert (box.toPlainText(), tail.toPlainText()) == ("Kept before tails.", "A tail of mine.")
    assert "left as it is" in describe(older)
    button.use(SavedPrompt(name="Bare", text="No tail here.", tail=""))
    assert (box.toPlainText(), tail.toPlainText()) == ("No tail here.", "")
    assert "emptied" in describe(SavedPrompt(name="Bare", text="x", tail=""))


def test_a_tail_alone_can_be_kept(app, window, monkeypatch):
    from PySide6.QtWidgets import QPlainTextEdit

    box, tail = QPlainTextEdit(), QPlainTextEdit("Reply in British English.")
    button = SavedPromptsButton(window.saved_prompts(), box, tail)
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("British", True))
    button.keep_current()
    assert [(p.text, p.tail) for p in window.config.chat_prompts] == [
        ("", "Reply in British English.")
    ]


def test_new_chat_and_a_chats_setup_offer_them(app, window, monkeypatch):
    seen: list = []

    def exec_(dialog) -> int:
        seen.append(dialog.saved_button is not None)
        return QDialog.Rejected

    from sealedlore.gui import window_chat

    monkeypatch.setattr(window_chat.NewChatDialog, "exec", exec_)
    window.new_chat()
    assert seen == [True]


def test_the_saved_prompts_button_sits_under_the_prompt_and_the_tail(app, window):
    from sealedlore.gui.new_chat_dialog import NewChatDialog
    from sealedlore.gui.setup_dialog import SetupDialog

    dialog = NewChatDialog(model="m", saved=window.saved_prompts())
    form = dialog.form

    def row(widget) -> int:
        while form.getWidgetPosition(widget)[0] < 0:
            widget = widget.parentWidget()
        return form.getWidgetPosition(widget)[0]

    assert row(dialog.prompt) < row(dialog.tail) < row(dialog.saved_button)
    assert dialog.saved_button._tail is dialog.tail
    dialog.deleteLater()

    chat = Story(title="A chat", mode="chat", chat_prompt="P", chat_tail="T")
    setup = SetupDialog(chat, [], saved_prompts=window.saved_prompts())
    button = setup.saved_prompts_button
    assert button._target is setup.chat_prompt and button._tail is setup.chat_tail
    page = setup.chat_tail.parentWidget()
    layout = page.layout()
    order = [layout.itemAt(i).widget() for i in range(layout.count())]
    assert order.index(setup.chat_tail) < order.index(button.parentWidget())
    setup.deleteLater()


# --- a story drafted around them --------------------------------------------------------------

REPLY = {
    "title": "Salt and Iron",
    "description": "A port city.",
    "world": "A steampunk port.",
    "cast": [
        {"name": "Mara", "summary": "A first mate.", "playable": True},
        {
            "name": "Elena",
            "playable": False,
            "in_this_story": "She runs smuggled engines through the harbour.",
        },
    ],
    "supporting": [],
    "lore": [],
    "play_as": "Mara",
    "opening": "The harbour at night.",
    "starting_scene": {"location": "The docks", "present": ["Mara", "Elena"]},
    "style": {},
    "agency_mode": "contested",
}


def test_a_draft_names_their_cards_and_keeps_them_as_they_are(app, window, tmp_path):
    elena = window._kept()[0]
    messages = build_generation_messages("A heist.", characters=[elena])
    request = messages[1].parts[0].text
    assert "## Elena" in request and "She trusts the author's character slowly." in request
    assert "in_this_story" in request

    draft = StoryDraft(
        MockChatProvider(),
        "A heist.",
        "m",
        reasoning=ReasoningConfig(),
        characters=[elena],
    )
    draft.text = json.dumps(REPLY)
    bundle, warnings = draft.build(
        root=tmp_path / "drafts", kept=window._kept(), read=window._collection_pictures().read
    )
    cast = {c.name: c for c in bundle.cast}
    linked = cast["Elena"]
    assert linked.linked.card_id == elena.id and linked.linked.user == "Mara"
    assert not linked.is_player_available
    assert linked.linked.placeholders_kept and "{{user}}" in linked.full_description
    # Mara is the draft's player: its {{user}}.
    assert bundle.story.setup.placeholders.user_id == cast["Mara"].id
    assert linked.full_description.endswith(
        "In this story: She runs smuggled engines through the harbour."
    )
    # Present as the draft placed her, under the id it gave her.
    assert linked.id in bundle.story.setup.starting_scene.present_character_ids
    assert linked.reference_images and warnings == []
    saved = load_story_bundle(bundle.story.id, root=tmp_path / "drafts")
    portrait = next(c for c in saved.cast if c.name == "Elena").reference_images[0]
    assert (tmp_path / "drafts" / "stories" / bundle.story.id / portrait.file).is_file()


def test_a_draft_brings_their_own_lorebook_as_add_to_the_story_does(app, window, tmp_path):
    """Their lorebook was left out of a story drafted around them, though Add
    to the story brings it. The drafter reads it now, so an entry it wrote
    under one of its titles gives way to the card's, and the draft says where
    everything they brought went."""
    elena = window._kept()[0]
    reply = {**REPLY, "lore": [{"title": "The Harbour", "content": "Salt and tar."}]}

    def drafted(lore: list) -> tuple:
        draft = StoryDraft(
            MockChatProvider(), "A heist.", "m", reasoning=ReasoningConfig(), characters=[elena]
        )
        draft.text = json.dumps({**reply, "lore": lore})
        built = draft.build(
            root=tmp_path / "drafts", kept=window._kept(), read=window._collection_pictures().read
        )
        return (*built, draft)

    bundle, warnings, draft = drafted(reply["lore"])
    request = draft.request.messages[1].parts[0].text
    assert "Their lorebook:\n- Hellsville (keywords: Hellsville, the town): " in request
    assert "is walled; the author's character is not welcome there." in request
    assert request.endswith(DEFAULT_TEXTS["authoring.draft.characters.lore"])
    by_title = {entry.title: entry for entry in bundle.lore}
    assert by_title["Hellsville"].content == "Hellsville is walled; {{user}} is not welcome there."
    assert by_title["Hellsville"].of_character == cast_ids(bundle)["Elena"]
    assert by_title["Hellsville"].came_from == "Elena's lorebook"
    assert by_title["The Harbour"].came_from == "" and warnings == []
    assert draft.brought == [
        "Elena: their card as it is, in the cast, with 1 picture; 1 entry of their "
        "lorebook in the story's lore (the Lore page)."
    ]
    bundle, warnings, _draft = drafted([{"title": "Hellsville", "content": "The draft's own."}])
    assert [e.content for e in bundle.lore if e.title == "Hellsville"] == [
        "Hellsville is walled; {{user}} is not welcome there."
    ]
    assert warnings == [
        "the draft's own lore entry “Hellsville” was left out: Elena's lorebook has one by "
        "that name"
    ]


def test_a_draft_around_characters_without_a_lorebook_is_asked_as_before(app, window):
    """The lorebook's words are added only when one comes: every other
    request is byte for byte what it was."""
    elena = window._kept()[0].model_copy(deep=True)
    elena.tavern.character_book = None
    request = build_generation_messages("A heist.", characters=[elena])[1].parts[0].text
    assert "Their lorebook" not in request and "lorebooks come too" not in request
    assert request == "The author's premise:\n\nA heist.\n\n" + DEFAULT_TEXTS.fill(
        "authoring.draft.characters", characters=render_own_characters([elena])
    )


def test_deleting_a_card_says_which_stories_link_to_it(app, window, monkeypatch):
    elena = added_elena(window, monkeypatch)
    window.session.save()
    asked: list[str] = []
    monkeypatch.setattr(window_collection_module, "move_to_trash", lambda path: True)
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda _parent, _title, text, *_a: asked.append(text) or QMessageBox.Cancel,
    )
    window.show_collection(True, elena.linked.card_id)
    window.collection_page.action_requested.emit("delete", elena.linked.card_id)
    assert asked and "Linked to this card in “Doomsville”" in asked[0]


def test_draft_with_them_opens_the_premise_with_them(app, window, monkeypatch):
    elena = window._kept()[0]
    seen: list = []

    def exec_(dialog: GenerateDialog) -> int:
        seen.append(([c.name for c in dialog.characters], dialog.windowTitle()))
        return QDialog.Rejected

    monkeypatch.setattr(GenerateDialog, "exec", exec_)
    window.draft_with_kept(elena.id)
    assert seen == [(["Elena"], "A story with Elena")]
    assert window_card_start.CardStartWindow is not None


def wait_for(app, condition, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("timed out")
        app.processEvents()
        time.sleep(0.005)


# --- private, memory-only and TEE chats ------------------------------------------------------


def test_a_tee_chat_still_attesting_keeps_their_card_in_the_box(app, window, monkeypatch):
    """Nothing can be sent while its enclave is attested: their card waits
    in the box to type in rather than being refused and lost."""
    elena = window._kept()[0]
    chat_dialog(monkeypatch, greeting=False)
    after_open = window._after_open

    def attesting() -> None:
        after_open()
        window.session.tee_block = "The enclave is still being attested."

    monkeypatch.setattr(window, "_after_open", attesting)
    sent: list = []
    monkeypatch.setattr(window, "_submit_turn", lambda *a, **k: sent.append(a))
    window.chat_with_kept(elena.id)
    assert sent == [] and window.session.story.chat
    assert window.composer.input.toPlainText().startswith("The character you play")


def test_leaving_for_a_chat_with_them_is_asked_only_once_it_is_wanted(app, window, monkeypatch):
    elena = window._kept()[0]
    asked: list = []
    monkeypatch.setattr(window, "_private_allows_close", lambda: asked.append(1) or False)
    monkeypatch.setattr(CardChatDialog, "exec", lambda d: QDialog.Rejected)
    window.chat_with_kept(elena.id)
    assert asked == []  # cancelled: nothing asked, nothing lost
    chat_dialog(monkeypatch)
    window.chat_with_kept(elena.id)
    assert asked == [1] and not window.session.story.chat  # asked, and refused


def test_a_memory_chat_with_them_sent_and_answered_writes_nothing(app, window, monkeypatch):
    elena = window._kept()[0]

    def everything() -> dict[str, bytes]:
        return {
            str(path.relative_to(window.root)): path.read_bytes()
            for path in sorted(window.root.rglob("*"))
            if path.is_file()
        }

    before = everything()
    chat_dialog(monkeypatch, greeting=False, keep="memory")
    window.chat_with_kept(elena.id)
    wait_for(app, lambda: not window._busy and len(window.session.full_path()) == 2)
    assert window.session.memory_only
    assert window.session.full_path()[0].meta.keep_full
    assert everything() == before


def test_who_you_are_in_a_chat_with_them_is_offered_next_time(app, window, monkeypatch):
    """You are and About you were typed again for every card; a memory-only
    chat teaches the settings nothing."""
    elena = window._kept()[0]
    offered: list[tuple[str, str]] = []

    def chat(name: str, about: str, keep: str):
        def exec_(dialog: CardChatDialog) -> int:
            offered.append((dialog.user.text(), dialog.about.toPlainText()))
            dialog.user.setText(name)
            dialog.about.setPlainText(about)
            dialog.keep.setCurrentIndex(dialog.keep.findData(keep))
            dialog.model.setText("mock-model")
            return QDialog.Accepted

        monkeypatch.setattr(CardChatDialog, "exec", exec_)
        window.chat_with_kept(elena.id)
        wait_for(app, lambda: not window._busy)

    chat("Mara", "A medic from the coast.", "disk")
    chat("Someone else", "Nobody you know.", "memory")
    window._close_story()
    chat("Mara", "A medic from the coast.", "disk")
    assert offered[1] == ("Mara", "A medic from the coast.")
    assert offered[2] == ("Mara", "A medic from the coast."), "memory taught nothing"
    assert window.config.chat_user_name == "Mara"


def test_a_memory_chats_prompt_is_kept_only_when_said(app, window, monkeypatch):
    from PySide6.QtWidgets import QPlainTextEdit

    box = QPlainTextEdit("A prompt said only in memory.")
    button = SavedPromptsButton(window.saved_prompts(), box, in_memory=lambda: True)
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("Secret", True))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.No)
    button.keep_current()
    assert window.config.chat_prompts == []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    button.keep_current()
    assert [p.name for p in window.config.chat_prompts] == ["Secret"]


def test_a_deleted_card_is_never_made_again_by_a_click_meant_to_open_it(app, window, monkeypatch):
    elena = added_elena(window, monkeypatch)
    assert window.cast_panel.link_button.text() == window_card_link.CARD_LABEL
    collection.forget(window._collection_session().bundle, window._kept_card(elena.linked.card_id))
    window.cast_panel.link_button.click()
    assert window._kept() == []  # not made again
    assert window.cast_panel.link_button.text() == window_card_link.KEEP_LABEL


def test_their_card_from_setup_doesnt_open_the_page_behind_it(app, window, monkeypatch):
    added_elena(window, monkeypatch)
    monkeypatch.setattr(window, "_dialog_parent", lambda: object())
    window.cast_panel.link_button.click()
    assert not window.collection_shown()


def test_a_card_added_before_anyone_is_played_names_them_at_the_start(app, window, monkeypatch):
    """Her {{user}} stays as written, and names whom the author plays once
    they play someone (engine/placeholders.py): nothing to write out."""
    window.session.story.held_character_id = None
    elena = added_elena(window, monkeypatch)
    assert "{{user}}" in elena.full_description and elena.linked.user == ""
    window.session.story.held_character_id = "john"
    window.name_kept_users()
    assert "{{user}}" in elena.full_description
    assert "She trusts John slowly." in sent(window.session, elena)
    window._sync_card_link()
    assert "In step with their card" in window.cast_panel.link_words.text()


def test_a_cards_lore_added_before_anyone_is_played_is_named_at_the_start(app, window, monkeypatch):
    """Their lore kept {{user}} for good: the storyteller read it so, and a
    keyword written so could never match."""
    window.session.story.held_character_id = None
    added_elena(window, monkeypatch, with_lore=True)
    entry = window.session.bundle.lore[0]
    assert "{{user}}" in entry.content
    window.session.story.held_character_id = "john"
    window.name_kept_users()
    # Kept as written, sent and matched with the names in.
    assert "{{user}}" in entry.content
    layout = window.session.lore_layout()
    (sent_entry,) = [*layout.standing, *layout.selectable]
    assert sent_entry.content == "Hellsville is walled; John is not welcome there."


def test_the_same_card_twice_is_asked_about_and_no_is_the_default(app, window, monkeypatch):
    added_elena(window, monkeypatch, with_lore=True)
    asked: list = []

    def question(_parent, title, _text, _buttons, default):
        asked.append((title, default))
        return QMessageBox.No

    monkeypatch.setattr(QMessageBox, "question", question)
    window.cast_panel.collection_button.click()
    assert asked == [("Already in this story", QMessageBox.No)]
    assert [c.name for c in window.session.cast].count("Elena") == 1
    assert len(window.session.bundle.lore) == 1, "her lore isn't added twice either"
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    window.cast_panel.collection_button.click()
    assert [c.name for c in window.session.cast].count("Elena") == 2


def test_what_a_cards_lorebook_leaves_out_is_said_when_they_join(app, window, monkeypatch):
    card = window._kept()[0]
    book_entry = card.tavern.character_book["entries"][0]
    book_entry.update({"secondary_keys": ["the walls"], "selective": True})
    said: list = []
    monkeypatch.setattr(window, "_say_left_out", lambda *args: said.append(args))
    added_elena(window, monkeypatch, with_lore=True)
    assert said and said[0][1] == (
        "Elena joined the cast, with 1 entry of their lorebook in the story's lore (the Lore page)."
    )
    assert any(
        "Elena's lorebook: SealedLore's own rules don't use second keywords" in note
        for note in said[0][2]
    )


def test_saved_to_the_card_the_page_shows_it_and_typing_keeps_it(app, window, monkeypatch):
    """The page's forms held the card's old text, and the next keystroke in
    one wrote it back over what the story had just saved."""
    elena = added_elena(window, monkeypatch)
    card_id = elena.linked.card_id
    window.show_collection(True, card_id)
    form = window.collection_page.card_form
    elena.full_description = elena.full_description.replace("slowly", "now")
    answer_changes(monkeypatch, SAVE)
    window.cast_panel.link_button.click()
    assert "She trusts {{user}} now." in form.full_description.toPlainText()
    form.aliases.setText("Ellie")  # a keystroke in another field: every field is applied
    card = window._kept_card(card_id)
    assert "She trusts {{user}} now." in card.full_description and card.aliases == ["Ellie"]


def test_the_story_suggests_whom_a_card_talks_to_before_anyone_plays(app, window, monkeypatch):
    window.session.story.held_character_id = None
    window.session.story.setup.suggested_character_id = "john"
    elena = added_elena(window, monkeypatch)
    assert "She trusts John slowly." in sent(window.session, elena)


def test_a_name_taken_from_the_card_keeps_their_place_on_the_rosters(app, window, monkeypatch):
    elena = added_elena(window, monkeypatch)
    window.session.story.scene.present_character_ids.append(elena.id)
    card = window._kept_card(elena.linked.card_id)
    card.name = "Elena Ruiz"
    answer_changes(monkeypatch, TAKE)
    window.cast_panel.link_button.click()
    assert elena.name == "Elena Ruiz"
    assert elena.id in window.session.story.scene.present_character_ids


def test_the_greeting_written_over_is_kept_as_the_name_is_typed(app, window):
    elena = window._kept()[0]
    dialog = CardChatDialog(elena, model="m")
    dialog.greeting_text.setPlainText("Hello, stranger.")
    dialog.about.setPlainText("A drifter.")
    dialog.user.setText("Ann")
    assert dialog.greeting_text.toPlainText() == "Hello, stranger."
    # Another greeting chosen is that greeting.
    dialog.greeting.setCurrentIndex(1)
    assert dialog.greeting_text.toPlainText().startswith("The door is barred.")
    dialog.deleteLater()


def test_a_draft_can_go_back_to_nobody(app, window):
    picker = CollectionPicker(
        window._kept(),
        window._collection_pictures,
        title="t",
        lead="l",
        action="Choose",
        placing=False,
    )
    assert picker.ok.isEnabled() and picker.chosen() == []
    picker.deleteLater()


@pytest.mark.parametrize("expressions", [False, True])
def test_a_story_from_their_cards_scenario_has_them_linked_to_their_card(
    app, window, monkeypatch, expressions
):
    """Unlinked, Keep in Your characters… made a second card of them. Pictures
    the dialog left behind count as kept here (the author's call)."""
    from sealedlore.engine.card_link import changes
    from sealedlore.gui.tavern_dialog import CardImportDialog
    from tests.test_collection_backup import png

    elena = window._kept()[0]
    store = window._collection_pictures()
    for shade, (name, label) in enumerate((("joy", "happy"), ("anger", "angry"))):
        # Clean pictures, as every kept one is: cleaned again on the way into
        # the story, they are the same bytes, so the link starts in step.
        store.write(f"{REFS_DIR}/{name}.png", png(100 + shade))
        elena.reference_images.append(
            ImageRef(id=name, file=f"{REFS_DIR}/{name}.png", expression=label)
        )
    window._save_collection()

    def accepted(dialog) -> int:
        dialog.player.setText("John")
        dialog.expressions.setChecked(expressions)
        return QDialog.Accepted

    monkeypatch.setattr(CardImportDialog, "exec", accepted)
    monkeypatch.setattr(window, "open_setup", lambda: False)
    monkeypatch.setattr(window, "_say_left_out", lambda *args: None)
    window._story_from_kept(elena.id)
    session = window.session
    linked = next(c for c in session.cast if c.name == "Elena")
    assert linked.linked is not None and linked.linked.card_id == elena.id
    assert linked.linked.user == "John" and "She trusts John slowly." in sent(session, linked)
    assert len(linked.reference_images) == (3 if expressions else 1)
    assert session.story.setup.starting_scene.present_character_ids.count(linked.id) == 1
    window._sync_card_link()
    window.cast_panel.select_character(linked.id)
    words = window.cast_panel.link_words.text()
    assert "In step with their card" in words or "kept here" in words, words
    if not expressions:
        story_marks, _refs, _unknown = window._marks(
            linked.reference_images, session.pictures, session.story.id
        )
        found = changes(linked, elena, story_marks, linked.linked.pictures)
        assert found and all(change.side == "story" for change in found), "left behind: kept"
