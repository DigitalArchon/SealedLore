"""System prompts the author keeps for simple chats (`Config.chat_prompts`),
chosen where one is written: New simple chat, Chat with them… (Your
characters), and a chat's Setup. The author (Nov 4 2026): "For Simple Chats
we should also be able to save a list of favorite system prompts to quickly
select."
Each keeps the tail beside its system prompt (the author, Nov 30 2026: the
tail wasn't saved), and the button sits under both boxes, saying so.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QToolButton,
    QWidget,
)

from sealedlore.models.config import Config, SavedPrompt

SAVED_LABEL = "Saved prompts"
KEEP_PROMPT_LABEL = "Save this prompt and tail…"
SAVED_HINT = "Each keeps a system prompt and its tail together, and puts both back."
# A tooltip shows this much of each box.
SHOWN_CHARS = 300


class SavedPrompts:
    """The config's list, and how it is kept."""

    def __init__(self, config: Config, save: Callable[[], None]) -> None:
        self._config = config
        self._save = save

    @property
    def prompts(self) -> list[SavedPrompt]:
        return list(self._config.chat_prompts)

    def keep(self, name: str, text: str, tail: str = "") -> None:
        """Kept under `name`, in place of one of that name."""
        name = name.strip()
        prompts = [p for p in self._config.chat_prompts if p.name.casefold() != name.casefold()]
        prompts.append(SavedPrompt(name=name, text=text, tail=tail))
        self._config.chat_prompts = sorted(prompts, key=lambda p: p.name.casefold())
        self._save()

    def forget(self, name: str) -> None:
        self._config.chat_prompts = [p for p in self._config.chat_prompts if p.name != name]
        self._save()


def _suggested_name(text: str) -> str:
    words = text.split()
    return " ".join(words[:6]) + ("…" if len(words) > 6 else "")


def _shown(text: str) -> str:
    return text[:SHOWN_CHARS] + ("…" if len(text) > SHOWN_CHARS else "")


def describe(prompt: SavedPrompt) -> str:
    """What a saved prompt puts back, for its menu entry's tooltip."""
    system = _shown(prompt.text) if prompt.text else "(none)"
    if prompt.tail is None:
        tail = "(saved without one: the tail is left as it is)"
    else:
        tail = _shown(prompt.tail) if prompt.tail else "(none: the tail is emptied)"
    return f"System prompt: {system}\n\nTail: {tail}"


class SavedPromptsButton(QToolButton):
    """Under a chat's system prompt and tail: a saved pair put in their
    place, these kept, or one forgotten."""

    def __init__(
        self,
        saved: SavedPrompts,
        target: QPlainTextEdit,
        tail: QPlainTextEdit | None = None,
        in_memory: Callable[[], bool] | None = None,
    ) -> None:
        """`target` the system prompt's box, `tail` the tail's. `in_memory`:
        whether the chat they are for is kept in memory only, when keeping
        them in the settings is asked first."""
        super().__init__()
        self._saved = saved
        self._target = target
        self._tail = tail
        self._in_memory = in_memory or (lambda: False)
        self.setText(SAVED_LABEL)
        self.setToolTip(
            "System prompts you keep for chats, each with its tail: put one here, or keep these"
        )
        self.setPopupMode(QToolButton.InstantPopup)
        self._menu = QMenu(self)
        self._menu.aboutToShow.connect(self._fill)
        self.setMenu(self._menu)

    def _fill(self) -> None:
        menu = self._menu
        menu.clear()
        prompts = self._saved.prompts
        if not prompts:
            menu.addAction("None saved yet").setEnabled(False)
        for prompt in prompts:
            action = menu.addAction(prompt.name)
            action.setToolTip(describe(prompt))
            action.triggered.connect(lambda _checked=False, p=prompt: self.use(p))
        menu.setToolTipsVisible(True)
        menu.addSeparator()
        keep = menu.addAction(KEEP_PROMPT_LABEL)
        prompt_text, tail_text = self._texts()
        keep.setEnabled(bool(prompt_text or tail_text))
        keep.triggered.connect(self.keep_current)
        if prompts:
            forget = menu.addMenu("Forget one")
            for prompt in prompts:
                forget.addAction(prompt.name).triggered.connect(
                    lambda _checked=False, name=prompt.name: self._forget(name)
                )

    def _texts(self) -> tuple[str, str]:
        tail = self._tail.toPlainText().strip() if self._tail is not None else ""
        return self._target.toPlainText().strip(), tail

    def use(self, prompt: SavedPrompt) -> None:
        """In place of what the boxes have, Ctrl+Z in each bringing it back.
        One saved before tails were kept leaves the tail as it is."""
        _replace(self._target, prompt.text)
        if self._tail is not None and prompt.tail is not None:
            _replace(self._tail, prompt.tail)

    def keep_current(self) -> None:
        text, tail = self._texts()
        if not (text or tail):
            return
        name, ok = QInputDialog.getText(
            self,
            KEEP_PROMPT_LABEL,
            "A name for this system prompt and its tail:",
            text=_suggested_name(text or tail),
        )
        if not ok or not name.strip():
            return
        if self._in_memory() and (
            QMessageBox.question(
                self,
                KEEP_PROMPT_LABEL,
                "This chat is kept in memory only, and nothing of it is written to disk. "
                "Saving its system prompt and tail keeps them in SealedLore's settings on "
                "this computer. Save them anyway?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return
        taken = any(p.name.casefold() == name.strip().casefold() for p in self._saved.prompts)
        if taken and (
            QMessageBox.question(
                self,
                KEEP_PROMPT_LABEL,
                f"Replace the one named “{name}”?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return
        self._saved.keep(name, text, tail)

    def _forget(self, name: str) -> None:
        answer = QMessageBox.question(
            self,
            "Forget a saved prompt",
            f"Forget “{name}”?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer == QMessageBox.Yes:
            self._saved.forget(name)


def _replace(box: QPlainTextEdit, text: str) -> None:
    """The whole box, as one step Ctrl+Z takes back."""
    cursor = box.textCursor()
    cursor.select(QTextCursor.Document)
    cursor.insertText(text)
    box.setTextCursor(cursor)


def saved_prompts_row(button: SavedPromptsButton) -> QWidget:
    """The button, with what it keeps said beside it."""
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(button)
    hint = QLabel(SAVED_HINT)
    hint.setObjectName("hintLabel")
    hint.setWordWrap(True)
    layout.addWidget(hint, 1)
    return row
