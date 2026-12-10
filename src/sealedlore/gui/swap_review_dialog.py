"""Before a story with a swapped part starts: what about the player's
character may not fit the part, said without spoilers, each with its change
ticked to make; Show why (spoiler) shows what in the story it clashes with
and the change itself, to word it otherwise (engine/swap_review.py; the
author, Dec 10 2026: choose "to view a spoiler to do it manually or just
accept the change and play")."""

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
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from sealedlore.engine.swap_review import Edit, Finding, SwapReview
from sealedlore.gui.sizing import enter_only_on_buttons, size_to_screen

TITLE = "Before the story starts"
LEAD = (
    "What about your characters may not fit their parts, each with a change ticked to make "
    "for this story (their cards in Your characters stay as they are). Untick what you'd "
    "rather keep. Show why gives away something of the story: what it clashes with, and the "
    "change itself, to word it your way."
)
NOTHING = "Nothing about {name} seems to clash with the part."
SHOW = "Show why (spoiler)"
HIDE = "Hide why"
WHERE = {"your character": "Their card for this story", "the story": "The story's words"}


class _FindingRow(QFrame):
    def __init__(self, finding: Finding) -> None:
        super().__init__()
        self.setObjectName("swapFinding")
        self.finding = finding
        self.take = QCheckBox("Make this change")
        self.take.setChecked(True)
        about = QLabel(finding.about)
        about.setWordWrap(True)
        self.show_button = QPushButton(SHOW)
        self.show_button.clicked.connect(self._toggle)
        self.behind = QWidget()
        behind = QVBoxLayout(self.behind)
        behind.setContentsMargins(16, 0, 0, 0)
        why = QLabel(finding.why or "(no reason given)")
        why.setObjectName("hintLabel")
        why.setWordWrap(True)
        behind.addWidget(why)
        behind.addWidget(QLabel(WHERE.get(finding.fix, "")))
        self.boxes: list[tuple[Edit, QPlainTextEdit]] = []
        for edit in finding.edits:
            said = QLabel(
                f"{edit.where}: rewritten"
                if edit.whole
                else f"{edit.where}: in place of “{edit.old}”"
                if edit.old
                else f"{edit.where}: added"
            )
            said.setObjectName("hintLabel")
            said.setWordWrap(True)
            box = QPlainTextEdit(edit.new)
            box.setFixedHeight(
                max(54, min(160, 18 * (edit.new.count("\n") + len(edit.new) // 80 + 2)))
            )
            behind.addWidget(said)
            behind.addWidget(box)
            self.boxes.append((edit, box))
        self.behind.hide()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 6, 0, 6)
        layout.addWidget(about)
        row = QHBoxLayout()
        row.addWidget(self.take)
        row.addWidget(self.show_button)
        row.addStretch(1)
        layout.addLayout(row)
        layout.addWidget(self.behind)

    def _toggle(self) -> None:
        showing = self.behind.isHidden()
        self.behind.setVisible(showing)
        self.show_button.setText(HIDE if showing else SHOW)

    def taken(self) -> Finding | None:
        """The finding as the player left it: its changes worded as the
        boxes now say; None when unticked."""
        if not self.take.isChecked():
            return None
        # A field rewritten and then emptied stays as it was; words replaced
        # by nothing are taken out.
        edits = [
            Edit(where=edit.where, old=edit.old, new=box.toPlainText(), whole=edit.whole)
            for edit, box in self.boxes
            if box.toPlainText().strip() or (edit.old and not edit.whole)
        ]
        return Finding(
            about=self.finding.about, why=self.finding.why, fix=self.finding.fix, edits=edits
        )


class SwapReviewDialog(QDialog):
    """`reviews`: (who, the review), who as the player may be told it ("Merrin
    Vale in John's part"; for a part the plot keeps hidden, the part alone).
    `taken()`: each review with the findings to make, as the player left them."""

    def __init__(
        self, reviews: Sequence[tuple[str, SwapReview]], parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(TITLE)
        size_to_screen(self, 0.45, 0.7, at_least=QSize(620, 480))
        self._rows: list[tuple[SwapReview, list[_FindingRow]]] = []
        lead = QLabel(LEAD)
        lead.setWordWrap(True)
        body = QWidget()
        column = QVBoxLayout(body)
        for who, review in reviews:
            heading = QLabel(who)
            heading.setObjectName("peopleHeading")
            column.addWidget(heading)
            rows = []
            if not review.findings:
                nothing = QLabel(NOTHING.format(name=review.name))
                nothing.setObjectName("hintLabel")
                column.addWidget(nothing)
            for finding in review.findings:
                row = _FindingRow(finding)
                column.addWidget(row)
                rows.append(row)
            self._rows.append((review, rows))
        column.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(body)

        self.buttons = QDialogButtonBox()
        self.start = self.buttons.addButton("Start the story", QDialogButtonBox.AcceptRole)
        self.start.setDefault(True)
        self.without = self.buttons.addButton(
            "Start without any changes", QDialogButtonBox.RejectRole
        )
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(lead)
        layout.addWidget(scroll, 1)
        layout.addWidget(self.buttons)

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt naming
        if not enter_only_on_buttons(self, event):
            super().keyPressEvent(event)

    def taken(self) -> list[tuple[SwapReview, list[Finding]]]:
        """Each review with its findings ticked (empty after Start without
        any changes, which rejects)."""
        if self.result() != QDialog.Accepted:
            return []
        taken = []
        for review, rows in self._rows:
            findings = [finding for row in rows if (finding := row.taken()) is not None]
            if findings:
                taken.append((review, findings))
        return taken
