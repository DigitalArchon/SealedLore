"""After Start, for each part the player swapped for one of their own
characters: how that character came to be in this world and in the part,
typed by the player or drafted by the AI and edited, added to their card in
this story as "In this story: …" (engine/swap_backstory.py; the author, Dec
10 2026: "The user can type it themselves, use AI to make it up and then edit
it or not")."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from PySide6.QtCore import QSize
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from sealedlore.gui.sizing import (
    GrowingText,
    enter_only_on_buttons,
    may_discard,
    size_to_screen,
)

TITLE = "Your characters in their parts"
LEAD = (
    "How did they come to be here? Give each a backstory for this story: how they came to be "
    "in this world, and in the part as the story begins. Write it yourself, or have the AI "
    "draft one and change what you like. It goes on their card in this story only (their card "
    "in Your characters stays as it is). Leave it blank to start without one."
)
WRITE = "Write one with AI"
WRITE_AGAIN = "Write another with AI"
HIDDEN_NOTE = (
    "The story keeps this part out until it brings them in. An AI draft reads the part as the "
    "story was written for it, so it may tell you who they are to the story."
)
START = "Start the story"
WITHOUT = "Start without them"


@dataclass
class Part:
    """One swapped part: who plays it, as the player may be told it, whose
    card the backstory goes on, the name the box speaks of, and whether the
    plot keeps the part hidden."""

    heading: str
    character_id: str
    name: str
    hidden: bool = False


class _PartBox(QFrame):
    def __init__(self, part: Part, write: Callable[[str], str | None] | None) -> None:
        super().__init__()
        self.setObjectName("swapPart")
        self.part = part
        self._write = write
        heading = QLabel(part.heading)
        heading.setObjectName("peopleHeading")
        heading.setWordWrap(True)
        self.box = GrowingText(lines=4, most=12)
        self.box.setPlaceholderText(
            f"How {part.name} came to be in this world, and where the story finds them…"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 6, 0, 6)
        layout.addWidget(heading)
        if part.hidden:
            note = QLabel(HIDDEN_NOTE)
            note.setObjectName("hintLabel")
            note.setWordWrap(True)
            layout.addWidget(note)
        layout.addWidget(self.box)
        self.write_button = QPushButton(WRITE)
        self.write_button.setEnabled(write is not None)
        self.write_button.clicked.connect(self._draft)
        row = QHBoxLayout()
        row.addWidget(self.write_button)
        row.addStretch(1)
        layout.addLayout(row)

    def _draft(self) -> None:
        """The AI's draft in the box, in place of what it held (a single undo
        brings that back)."""
        if self._write is None:
            return
        draft = self._write(self.part.character_id)
        if not draft:
            return
        cursor = self.box.textCursor()
        cursor.select(cursor.SelectionType.Document)
        cursor.insertText(draft)
        self.write_button.setText(WRITE_AGAIN)

    def text(self) -> str:
        return self.box.toPlainText().strip()


class SwapBackstoryDialog(QDialog):
    """`parts`: each swapped part. `write(character_id)`: the AI's draft for
    that part, or None (it said why itself); None for no drafting at all.
    `backstories()`: character id → backstory, for those left with one."""

    def __init__(
        self,
        parts: Sequence[Part],
        write: Callable[[str], str | None] | None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(TITLE)
        size_to_screen(self, 0.42, 0.6, at_least=QSize(600, 420))
        lead = QLabel(LEAD)
        lead.setWordWrap(True)
        body = QWidget()
        column = QVBoxLayout(body)
        self.boxes = [_PartBox(part, write) for part in parts]
        for box in self.boxes:
            column.addWidget(box)
        column.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(body)
        self.buttons = QDialogButtonBox()
        self.start = self.buttons.addButton(START, QDialogButtonBox.AcceptRole)
        self.start.setDefault(True)
        self.without = self.buttons.addButton(WITHOUT, QDialogButtonBox.RejectRole)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(lead)
        layout.addWidget(scroll, 1)
        layout.addWidget(self.buttons)

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt naming
        if not enter_only_on_buttons(self, event):
            super().keyPressEvent(event)

    def reject(self) -> None:
        """Start without them, or Esc: a backstory written here is asked
        about before it is dropped."""
        if may_discard(self, [""] * len(self.boxes), [box.text() for box in self.boxes]):
            super().reject()

    def backstories(self) -> dict[str, str]:
        if self.result() != QDialog.Accepted:
            return {}
        return {box.part.character_id: box.text() for box in self.boxes if box.text()}
