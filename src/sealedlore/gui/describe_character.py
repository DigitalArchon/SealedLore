"""Describe a character of one's own to play a part (the Swap chooser's
Describe them yourself…; the author, Dec 11 2026: a player with no
characters kept "could write a brief back story and description for their
character", and for a partner the story has them meet). A name, whether they
are a man or a woman, and who they are: their backstory for this story comes
after Start, as for anyone swapped in (gui/swap_backstory_dialog.py), typed
or drafted by the AI. Kept for this story only unless the player ticks Keep
in Your characters."""

from __future__ import annotations

from PySide6.QtCore import QSize
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from sealedlore.gui.sizing import (
    GrowingText,
    enter_only_on_buttons,
    may_discard,
    size_to_screen,
    typed_texts,
)
from sealedlore.models.character import Character

LEAD = (
    "Who plays {part}? Give them a name and say who they are: how they look, what they are "
    "like, what they can do. How they came to be here in this story comes next, once you "
    "press Start, written by you or drafted by the AI."
)
DESCRIPTION_HINT = "How they look, what they are like, what they are good at."
KEEP = "Keep them in Your characters too"
KEEP_HINT = (
    "Unticked, they are this story's alone. Ticked, they are also kept in Your characters, "
    "to play in other stories."
)
GENDERS = (("Not said", None), ("A man", "male"), ("A woman", "female"))


class DescribeCharacterDialog(QDialog):
    """`character()`: the character described, a new card for this story;
    `keep()`: whether to keep them in Your characters too."""

    def __init__(self, part: str, parent: QWidget | None = None, *, gender: str | None = None):
        super().__init__(parent)
        self.setWindowTitle(f"Describe who plays {part}")
        size_to_screen(self, 0.32, 0.5, at_least=QSize(480, 420))
        lead = QLabel(LEAD.format(part=part))
        lead.setWordWrap(True)
        self.name = QLineEdit()
        self.name.setPlaceholderText("Their name")
        self.name.textChanged.connect(lambda _text: self._sync())
        self.gender = QComboBox()
        for label, value in GENDERS:
            self.gender.addItem(label, value)
        self.gender.setCurrentIndex(max(self.gender.findData(gender), 0))
        self.gender.setToolTip("The story speaks of them as “he” or “she” as you say here.")
        self.description = GrowingText(lines=6, fill=True)
        self.description.setPlaceholderText(DESCRIPTION_HINT)
        self.keep_box = QCheckBox(KEEP)
        self.keep_box.setToolTip(KEEP_HINT)
        form = QFormLayout()
        form.addRow("Name", self.name)
        form.addRow("They are", self.gender)
        form.addRow("Who they are", self.description)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.ok = self.buttons.addButton("Use them", QDialogButtonBox.AcceptRole)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(lead)
        layout.addLayout(form, 1)
        layout.addWidget(self.keep_box)
        layout.addWidget(self.buttons)
        self._before = typed_texts(self)
        self._sync()

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt naming
        if not enter_only_on_buttons(self, event):
            super().keyPressEvent(event)

    def reject(self) -> None:
        if may_discard(self, self._before):
            super().reject()

    def _sync(self) -> None:
        self.ok.setEnabled(bool(self.name.text().strip()))

    def keep(self) -> bool:
        return self.keep_box.isChecked()

    def character(self) -> Character:
        description = self.description.toPlainText().strip()
        first = description.split("\n", 1)[0].strip()
        return Character(
            name=self.name.text().strip(),
            gender=self.gender.currentData(),
            full_description=description or None,
            summary=first[:200] if first and len(first) <= 200 else None,
        )
