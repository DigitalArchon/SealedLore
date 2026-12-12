"""After Start, before anything is written of them: whom the story made up for
the parts the player left to it (gui/window_swap.py `_make_up_parts`; the
author, Dec 12 2026: "Let players review, edit, or retry a generated
character before the opening … keep a good description while correcting a
name or backstory without restarting setup").

Each made-up character in a box: their name, whether they are a man or a
woman, a line on who they are and their description, all editable, and
**Make up another** to have the AI try again. Nothing is in the story yet:
they take their parts when the dialog closes, as they stand, so a name
changed here is the name the story's words take. Closing it any way keeps
what the boxes hold. A part the plot keeps hidden isn't shown (made up all
the same), unless spoilers are shown.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from PySide6.QtCore import QSize
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from sealedlore.gui.sizing import GrowingText, enter_only_on_buttons, size_to_screen
from sealedlore.models.character import Character

TITLE = "Whom the story made up"
LEAD = (
    "You left these parts to the story, and the AI made someone up for each. Change anything "
    "you like, or have it make up someone else. They take their parts when you go on: a name "
    "changed here is the one the story uses."
)
ANOTHER = "Make up another"
GO_ON = "Go on"
GENDERS = (("Not said", None), ("A man", "male"), ("A woman", "female"))


@dataclass
class MadeUp:
    """One part and whom the story made up for it."""

    part_id: str
    heading: str
    card: Character


class _MadeUpBox(QFrame):
    def __init__(self, made: MadeUp, remake: Callable[[str], Character | None] | None) -> None:
        super().__init__()
        self.setObjectName("swapPart")
        self.made = made
        self._remake = remake
        heading = QLabel(made.heading)
        heading.setObjectName("peopleHeading")
        heading.setWordWrap(True)
        self.name = QLineEdit()
        self.gender = QComboBox()
        for label, value in GENDERS:
            self.gender.addItem(label, value)
        self.summary = QLineEdit()
        self.description = GrowingText(lines=5, most=14)
        form = QFormLayout()
        form.addRow("Name", self.name)
        form.addRow("They are", self.gender)
        form.addRow("Who they are", self.summary)
        form.addRow("Description", self.description)
        self.another = QPushButton(ANOTHER)
        self.another.setToolTip("The AI makes up someone else for this part")
        self.another.setEnabled(remake is not None)
        self.another.clicked.connect(self._again)
        row = QHBoxLayout()
        row.addWidget(self.another)
        row.addStretch(1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 6, 0, 6)
        layout.addWidget(heading)
        layout.addLayout(form)
        layout.addLayout(row)
        self._show(made.card)

    def _show(self, card: Character) -> None:
        self.name.setText(card.name)
        self.gender.setCurrentIndex(max(self.gender.findData(card.gender), 0))
        self.summary.setText(card.summary or "")
        self.description.setPlainText(card.full_description or "")

    def _again(self) -> None:
        if self._remake is None:
            return
        card = self._remake(self.made.part_id)
        if card is not None:
            self.made.card = card
            self._show(card)

    def card(self) -> Character:
        """Whom the box holds now: the card made up, with what was changed."""
        card = self.made.card.model_copy(deep=True)
        card.name = self.name.text().strip() or card.name
        card.gender = self.gender.currentData()
        card.summary = self.summary.text().strip() or None
        card.full_description = self.description.toPlainText().strip() or None
        return card


class MadeUpDialog(QDialog):
    """`made`: each part shown, with whom the story made up. `remake(part
    id)`: someone else for that part, or None (stopped, or failed and said
    why). `characters()`: part id → the character as the boxes hold them."""

    def __init__(
        self,
        made: Sequence[MadeUp],
        remake: Callable[[str], Character | None] | None,
        parent: QWidget | None = None,
        *,
        reserved: Sequence[tuple[str, str]] = (),
    ) -> None:
        super().__init__(parent)
        self._reserved = [(i, name.strip().casefold()) for i, name in reserved]
        self.setWindowTitle(TITLE)
        size_to_screen(self, 0.42, 0.66, at_least=QSize(600, 460))
        lead = QLabel(LEAD)
        lead.setWordWrap(True)
        body = QWidget()
        column = QVBoxLayout(body)
        self.boxes = [_MadeUpBox(entry, remake) for entry in made]
        for box in self.boxes:
            column.addWidget(box)
        column.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(body)
        self.buttons = QDialogButtonBox()
        self.go_on = self.buttons.addButton(GO_ON, QDialogButtonBox.AcceptRole)
        self.go_on.setDefault(True)
        self.buttons.accepted.connect(self.accept)
        layout = QVBoxLayout(self)
        layout.addWidget(lead)
        layout.addWidget(scroll, 1)
        self.name_problem = QLabel()
        self.name_problem.setWordWrap(True)
        layout.addWidget(self.name_problem)
        layout.addWidget(self.buttons)
        for box in self.boxes:
            box.name.textChanged.connect(self._check_names)
        self._check_names()

    def _check_names(self) -> None:
        seen: set[str] = set()
        problem = ""
        for box in self.boxes:
            name = box.name.text().strip().casefold()
            if not name:
                problem = f"Give {box.made.heading} a name."
                break
            if name in seen or any(
                key == name and i != box.made.part_id for i, key in self._reserved
            ):
                problem = (
                    f"Choose a different name for {box.made.heading}. That name is already in use."
                )
                break
            seen.add(name)
        self.name_problem.setText(problem)
        self.name_problem.setVisible(bool(problem))
        self.go_on.setEnabled(not problem)

    def accept(self) -> None:
        if self.go_on.isEnabled():
            super().accept()

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt naming
        if not enter_only_on_buttons(self, event):
            super().keyPressEvent(event)

    def reject(self) -> None:
        """Esc or the close box: Start was pressed already, and what the
        boxes hold is kept, as Go on keeps it."""
        self.accept()

    def characters(self) -> dict[str, Character]:
        return {box.made.part_id: box.card() for box in self.boxes}
