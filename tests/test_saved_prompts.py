"""Saved prompts for simple chats: the one that comes with the app, and
saving a prompt again under the name it was opened by."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QInputDialog,
    QMessageBox,
    QPlainTextEdit,
    QTabWidget,
)

from sealedlore.engine.prompt_texts import DEFAULT_TEXTS  # noqa: E402
from sealedlore.gui.saved_prompts import (  # noqa: E402
    BUILT_IN_NAME,
    BUILT_IN_SUFFIX,
    KEEP_PROMPT_LABEL,
    SavedPrompts,
    SavedPromptsButton,
)
from sealedlore.models.config import Config, SavedPrompt  # noqa: E402
from sealedlore.models.prompt_edit import PromptEdit  # noqa: E402
from sealedlore.models.story import Story  # noqa: E402


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


@pytest.fixture
def kept(app):
    """The settings' list, with how often it was saved."""
    config = Config()
    saves: list[int] = []
    return config, SavedPrompts(config, lambda: saves.append(1)), saves


def boxes(prompt: str = "", tail: str = "") -> tuple[QPlainTextEdit, QPlainTextEdit]:
    return QPlainTextEdit(prompt), QPlainTextEdit(tail)


def entries(button: SavedPromptsButton) -> list[str]:
    button._fill()
    return [action.text() for action in button._menu.actions() if not action.isSeparator()]


def asked_names(monkeypatch, answer: str | None) -> list[str]:
    """Answers the name question with `answer` (None: with what it offers),
    and gives back the names it offered."""
    offered: list[str] = []

    def get_text(*args, **kwargs):
        offered.append(kwargs["text"])
        return (offered[-1] if answer is None else answer), True

    monkeypatch.setattr(QInputDialog, "getText", get_text)
    return offered


def test_a_roleplay_prompt_comes_with_the_app_and_is_never_stored(kept):
    config, saved, saves = kept
    prompt, tail = boxes()
    button = SavedPromptsButton(saved, prompt, tail)
    assert entries(button)[0] == BUILT_IN_NAME + BUILT_IN_SUFFIX
    assert "None saved yet" not in entries(button)
    button.use(saved.built_in())
    assert prompt.toPlainText() == DEFAULT_TEXTS["chat.roleplay.system"]
    assert tail.toPlainText() == DEFAULT_TEXTS["chat.roleplay.tail"]
    # What the author asked it to say, and what the tail says again last.
    assert "never speak or act for the user" in prompt.toPlainText()
    assert 'address me as "you"' in tail.toPlainText()
    assert "two concise paragraphs" in tail.toPlainText()
    assert config.chat_prompts == [] and saves == []


def test_the_prompt_that_comes_with_the_app_follows_an_edit_made_for_every_story(kept):
    config, saved, _saves = kept
    config.prompt_edits["chat.roleplay.tail"] = PromptEdit(text="Three sentences at most.")
    assert saved.built_in().tail == "Three sentences at most."
    assert saved.built_in().text == DEFAULT_TEXTS["chat.roleplay.system"]


def test_saving_offers_the_name_of_the_prompt_that_was_opened(kept, monkeypatch):
    config, saved, _saves = kept
    saved.keep("Tutor", "You are a patient tutor.", "One question at a time.")
    prompt, tail = boxes()
    button = SavedPromptsButton(saved, prompt, tail)
    button.use(config.chat_prompts[0])
    prompt.setPlainText("You are a patient tutor of mathematics.")
    offered = asked_names(monkeypatch, None)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    button.keep_current()
    assert offered == ["Tutor"]
    assert [(p.name, p.text) for p in config.chat_prompts] == [
        ("Tutor", "You are a patient tutor of mathematics.")
    ]


def test_a_prompt_nobody_opened_is_offered_its_own_first_words(kept, monkeypatch):
    _config, saved, _saves = kept
    prompt, tail = boxes("Answer only in rhyming couplets, however odd the question may be.")
    button = SavedPromptsButton(saved, prompt, tail)
    offered = asked_names(monkeypatch, "Rhymes")
    button.keep_current()
    assert offered == ["Answer only in rhyming couplets, however…"]


def test_another_name_makes_a_new_prompt_and_is_the_one_offered_next(kept, monkeypatch):
    config, saved, _saves = kept
    saved.keep("Tutor", "You are a patient tutor.", "")
    prompt, tail = boxes()
    button = SavedPromptsButton(saved, prompt, tail)
    button.use(config.chat_prompts[0])
    prompt.setPlainText("You are a stern examiner.")
    offered = asked_names(monkeypatch, "Examiner")
    button.keep_current()  # no question: nothing is replaced
    assert sorted(p.name for p in config.chat_prompts) == ["Examiner", "Tutor"]
    assert (
        next(p for p in config.chat_prompts if p.name == "Tutor").text == "You are a patient tutor."
    )
    offered.clear()
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    button.keep_current()
    assert offered == ["Examiner"]


def test_a_changed_roleplay_prompt_is_kept_in_place_of_the_one_that_comes_with_the_app(
    kept, monkeypatch
):
    config, saved, _saves = kept
    prompt, tail = boxes()
    button = SavedPromptsButton(saved, prompt, tail)
    button.use(saved.built_in())
    prompt.appendPlainText("Write in British English.")
    offered = asked_names(monkeypatch, None)
    # Nothing of the author's is replaced, so nothing is asked (an unanswered
    # question fails the test).
    button.keep_current()
    assert offered == [BUILT_IN_NAME]
    assert [p.name for p in config.chat_prompts] == [BUILT_IN_NAME]
    assert config.chat_prompts[0].text.endswith("Write in British English.")
    # Theirs stands where the app's own did, once.
    assert saved.built_in() is None
    assert entries(button).count(BUILT_IN_NAME) == 1
    assert BUILT_IN_NAME + BUILT_IN_SUFFIX not in entries(button)

    questions: list[str] = []

    def question(_parent, _title, text, *args):
        questions.append(text)
        return QMessageBox.Yes

    monkeypatch.setattr(QMessageBox, "question", question)
    button._forget(BUILT_IN_NAME)
    assert "comes with SealedLore" in questions[0]
    assert config.chat_prompts == []
    assert saved.built_in().text == DEFAULT_TEXTS["chat.roleplay.system"]


def test_forgetting_one_of_the_authors_own_says_nothing_of_the_apps(kept, monkeypatch):
    config, saved, _saves = kept
    saved.keep("Tutor", "You are a patient tutor.", "")
    button = SavedPromptsButton(saved, *boxes())
    questions: list[str] = []

    def question(_parent, _title, text, *args):
        questions.append(text)
        return QMessageBox.Yes

    monkeypatch.setattr(QMessageBox, "question", question)
    button._forget("Tutor")
    assert questions == ["Forget “Tutor”?"]
    assert config.chat_prompts == []


def test_a_chats_setup_knows_which_saved_prompt_the_chat_was_made_with(kept, monkeypatch):
    from sealedlore.gui.setup_dialog import SetupDialog

    _config, saved, _saves = kept
    saved.keep("Tutor", "You are a patient tutor.", "One question at a time.")
    chat = Story(
        title="Sums",
        mode="chat",
        chat_prompt="You are a patient tutor.",
        chat_tail="One question at a time.",
    )
    setup = SetupDialog(chat, [], saved_prompts=saved)
    button = setup.saved_prompts_button
    setup.show()
    # The author goes to the System prompt tab, where the boxes and the button are.
    tabs = setup.findChild(QTabWidget)
    page = next(i for i in range(tabs.count()) if tabs.widget(i).isAncestorOf(button))
    tabs.setCurrentIndex(page)
    QApplication.processEvents()
    setup.chat_prompt.setPlainText("You are a patient tutor. Show every step.")
    offered = asked_names(monkeypatch, None)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    button.keep_current()
    assert offered == ["Tutor"]
    setup.close()
    setup.deleteLater()


def test_a_prompt_that_matches_none_saved_is_nobodys(kept):
    _config, saved, _saves = kept
    saved.keep("Tutor", "You are a patient tutor.", "One question at a time.")
    # The same system prompt with another tail is not that saved pair.
    button = SavedPromptsButton(saved, *boxes("You are a patient tutor.", "Be brief."))
    assert button._standing() is None
    assert SavedPromptsButton(saved, *boxes())._standing() is None
    same = SavedPromptsButton(saved, *boxes("You are a patient tutor.", "One question at a time."))
    assert same._standing() == "Tutor"


def test_the_name_asked_for_is_titled_as_the_menu_item(kept, monkeypatch):
    _config, saved, _saves = kept
    button = SavedPromptsButton(saved, *boxes("Be brief."))
    titles: list[str] = []

    def get_text(_parent, title, *args, **kwargs):
        titles.append(title)
        return "", False

    monkeypatch.setattr(QInputDialog, "getText", get_text)
    button.keep_current()
    assert titles == [KEEP_PROMPT_LABEL]
    assert SavedPrompt(name="x", text="y").tail is None
