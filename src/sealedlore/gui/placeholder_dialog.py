"""The plot editor's Convert to placeholders: each sentence that names a
swappable character, or may mean them by a she or he, shown with its
placeholders made, in a box the author can change before ticking it (the
author, Dec 10 2026: names and pronouns "automatically converted to
placeholders" at a button, since the detection "is sometimes wrong"; and
"let the user make a change manually there rather than just tick or untick").
A sentence is ticked when everything found in it is sure."""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QSize
from PySide6.QtWidgets import (
    QCheckBox,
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

from sealedlore.engine.part_words import Proposal, placeholder_problems
from sealedlore.gui.plain_text import literal
from sealedlore.gui.sizing import GrowingText, enter_only_on_buttons, may_discard, size_to_screen
from sealedlore.models.character import Character

TITLE = "Convert to placeholders"
NO_GENDER = "Pronouns aren't looked for until this character's Gender is set."
MAYBE = "May mean someone else: check it before ticking."


def lead(name: str, proposals: Sequence[Proposal], gender: str | None) -> str:
    count = len(proposals)
    unsure = sum(1 for proposal in proposals if not proposal.sure)
    words = [
        f"{count} sentence{'' if count == 1 else 's'} name {name} or may mean them, each "
        "shown with its placeholders made: whoever plays the part fills them with their name "
        "and pronouns. Change anything in a box, then tick it to make it as it reads there."
    ]
    if unsure:
        words.append(
            f"{unsure} may mean someone else and {'is' if unsure == 1 else 'are'} left unticked."
        )
    if gender is None:
        words.append(NO_GENDER)
    return " ".join(words)


class _Row(QFrame):
    def __init__(self, proposal: Proposal, characters: Sequence[Character]) -> None:
        super().__init__()
        self.setObjectName("placeholderRow")
        self.proposal = proposal
        self._characters = characters
        self.take = QCheckBox(literal(proposal.label))
        self.take.setChecked(proposal.sure)
        was = QLabel(f"Now: “{proposal.before.strip()}”")
        was.setObjectName("hintLabel")
        was.setWordWrap(True)
        self.box = GrowingText(proposal.after, lines=1, most=6)
        self.problems = QLabel()
        self.problems.setObjectName("hintLabel")
        self.problems.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 6, 0, 6)
        layout.addWidget(self.take)
        if not proposal.sure:
            maybe = QLabel(MAYBE)
            maybe.setObjectName("hintLabel")
            layout.addWidget(maybe)
        layout.addWidget(was)
        layout.addWidget(self.box)
        layout.addWidget(self.problems)
        self.box.textChanged.connect(self._check)
        self._check()

    def _check(self) -> None:
        problems = placeholder_problems(self.text(), self._characters)
        self.problems.setText("⚠ " + "; ".join(problems) if problems else "")
        self.problems.setVisible(bool(problems))

    def text(self) -> str:
        return self.box.toPlainText()

    def changed(self) -> bool:
        return self.text() != self.proposal.after


class ConvertDialog(QDialog):
    """`proposals`: the sentences to offer. `characters`: the plot's, whom a
    placeholder may name. `taken()`: each sentence ticked, as left."""

    def __init__(
        self,
        name: str,
        gender: str | None,
        proposals: Sequence[Proposal],
        characters: Sequence[Character],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(TITLE)
        size_to_screen(self, 0.5, 0.7, at_least=QSize(640, 480))
        about = QLabel(lead(name, proposals, gender))
        about.setWordWrap(True)
        body = QWidget()
        column = QVBoxLayout(body)
        self.rows = [_Row(proposal, characters) for proposal in proposals]
        for row in self.rows:
            row.take.toggled.connect(self._sync)
            column.addWidget(row)
        column.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(body)
        every = QPushButton("Tick all")
        every.clicked.connect(lambda: self._tick(True))
        none = QPushButton("Untick all")
        none.clicked.connect(lambda: self._tick(False))
        ticks = QHBoxLayout()
        ticks.addWidget(every)
        ticks.addWidget(none)
        ticks.addStretch(1)
        self.buttons = QDialogButtonBox()
        self.make = self.buttons.addButton("Convert the ticked", QDialogButtonBox.AcceptRole)
        self.make.setDefault(True)
        self.buttons.addButton(QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(about)
        layout.addWidget(scroll, 1)
        layout.addLayout(ticks)
        layout.addWidget(self.buttons)
        self._sync()

    def _tick(self, on: bool) -> None:
        for row in self.rows:
            row.take.setChecked(on)

    def _sync(self) -> None:
        self.make.setEnabled(any(row.take.isChecked() for row in self.rows))

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt naming
        if not enter_only_on_buttons(self, event):
            super().keyPressEvent(event)

    def reject(self) -> None:
        """Cancel or Esc: a sentence changed here is asked about first."""
        changed = [row.text() for row in self.rows if row.changed()]
        if may_discard(self, [], changed):
            super().reject()

    def taken(self) -> list[tuple[Proposal, str]]:
        if self.result() != QDialog.Accepted:
            return []
        return [(row.proposal, row.text()) for row in self.rows if row.take.isChecked()]
