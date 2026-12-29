"""Choices over the box: a few things the author's character might do next,
fetched after each passage in a story that offers them (Setup → About; the
author, Dec 2026, for players who write a word or two a turn). One click puts
a choice in the box, as Suggest… does; nothing is sent for the author.
"""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QToolButton, QVBoxLayout, QWidget

from sealedlore.gui.plain_text import literal

CAPTION = "What you might do next: click one to put it in the box"
# A choice longer than this shows its start, and the whole in its tooltip.
SHOWN_CHARS = 140


def _shown(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= SHOWN_CHARS else text[: SHOWN_CHARS - 1].rstrip() + "…"


class ChoicesRow(QWidget):
    chosen = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("choicesRow")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        head = QHBoxLayout()
        caption = QLabel(CAPTION)
        caption.setObjectName("hintLabel")
        head.addWidget(caption, 1)
        self.dismiss = QToolButton()
        self.dismiss.setText("×")
        self.dismiss.setObjectName("smallButton")
        self.dismiss.setToolTip("Put these away")
        self.dismiss.clicked.connect(self.clear)
        head.addWidget(self.dismiss, 0, Qt.AlignRight)
        layout.addLayout(head)
        self._buttons_layout = QVBoxLayout()
        self._buttons_layout.setSpacing(4)
        layout.addLayout(self._buttons_layout)
        self.buttons: list[QPushButton] = []
        self.hide()

    def options(self) -> list[str]:
        return [button.property("choice") for button in self.buttons]

    def set_choices(self, options: Sequence[str]) -> None:
        self.clear()
        for text in options:
            text = text.strip()
            if not text:
                continue
            button = QPushButton(literal(_shown(text)))
            button.setObjectName("choiceButton")
            button.setProperty("choice", text)
            button.setToolTip(text)
            button.clicked.connect(lambda _checked=False, t=text: self.chosen.emit(t))
            self._buttons_layout.addWidget(button)
            self.buttons.append(button)
        self.setVisible(bool(self.buttons))

    def clear(self) -> None:
        for button in self.buttons:
            self._buttons_layout.removeWidget(button)
            button.deleteLater()
        self.buttons = []
        self.hide()
