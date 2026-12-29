"""Add from… in the plot editor: choose where from (Your characters, a
lorebook, a story), tick what to bring, and the plot gets copies of them
(engine/plot_bring.py)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from sealedlore.engine.plot_bring import GROUPS, Offer, Source
from sealedlore.gui.plain_text import short
from sealedlore.gui.sizing import enter_only_on_buttons, size_to_screen

TITLE = "Add from what you already have"
LEAD = (
    "Copies go into the plot, pictures and all: whatever you change here stays the plot's, "
    "and the plot file holds everything it needs, so it can be shared on its own. Nothing is "
    "brought whose name the plot already has."
)
WITH_LORE = "Bring their own lorebooks too, as lore"
WITH_LORE_TIP = (
    "A character from a SillyTavern card can carry a lorebook of its own: its entries come into "
    "the plot's Lore beside them."
)
OFFER = Qt.UserRole + 1
# Its place among the rows, by which its tick is kept.
ROW = Qt.UserRole + 2


@dataclass(frozen=True)
class SourceChoice:
    """One place to bring things from, read when it is chosen."""

    name: str
    load: Callable[[], Source | None]


class BringDialog(QDialog):
    """`chosen()`: the source and the offers ticked; `with_lore()`."""

    def __init__(self, choices: Sequence[SourceChoice], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(TITLE)
        size_to_screen(self, 0.45, 0.65, at_least=QSize(620, 520))
        self._choices = list(choices)
        self._loaded: dict[int, Source | None] = {}
        self.source: Source | None = None

        lead = QLabel(LEAD)
        lead.setWordWrap(True)
        self.where = QComboBox()
        for choice in self._choices:
            self.where.addItem(short(choice.name))
        self.where.currentIndexChanged.connect(self._show_source)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find by name")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _text: self._filter())
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setTextElideMode(Qt.ElideRight)
        # Which rows are ticked, kept as they change (`_on_changed`).
        self._ticked: set[int] = set()
        self.tree.itemChanged.connect(lambda item, _column: self._on_changed(item))
        self.empty = QLabel()
        self.empty.setObjectName("hintLabel")
        self.empty.setWordWrap(True)
        self.empty.hide()
        self.lore = QCheckBox(WITH_LORE)
        self.lore.setToolTip(WITH_LORE_TIP)
        self.lore.hide()

        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.add_button = self.buttons.button(QDialogButtonBox.Ok)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        form = QFormLayout()
        form.addRow("From", self.where)
        layout = QVBoxLayout(self)
        layout.addWidget(lead)
        layout.addLayout(form)
        layout.addWidget(self.search)
        layout.addWidget(self.tree, 1)
        layout.addWidget(self.empty)
        layout.addWidget(self.lore)
        layout.addWidget(self.buttons)
        self._show_source(self.where.currentIndex())

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt naming
        if not enter_only_on_buttons(self, event):
            super().keyPressEvent(event)

    def _show_source(self, index: int) -> None:
        if index not in self._loaded:
            self._loaded[index] = (
                self._choices[index].load() if 0 <= index < len(self._choices) else None
            )
        self.source = self._loaded[index]
        self.tree.blockSignals(True)
        self.tree.clear()
        self._ticked.clear()
        number = 0
        offers = self.source.offers if self.source is not None else []
        for group in GROUPS:
            mine = [offer for offer in offers if offer.group == group]
            if not mine:
                continue
            top = QTreeWidgetItem([f"{group} ({len(mine)})"])
            top.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable | Qt.ItemIsAutoTristate)
            top.setCheckState(0, Qt.Unchecked)
            for offer in mine:
                row = QTreeWidgetItem([offer.label])
                row.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
                row.setCheckState(0, Qt.Unchecked)
                row.setData(0, OFFER, offer)
                row.setData(0, ROW, number)
                number += 1
                if offer.about:
                    row.setToolTip(0, offer.about)
                top.addChild(row)
            self.tree.addTopLevelItem(top)
            top.setExpanded(True)
        self.tree.blockSignals(False)
        if self.source is None:
            self.empty.setText("This couldn't be read.")
        elif not offers:
            self.empty.setText("Nothing here to bring.")
        self.empty.setVisible(self.source is None or not offers)
        self.lore.setVisible(any(offer.lore for offer in offers))
        self._filter()
        self._sync_count()

    def _rows(self) -> list[QTreeWidgetItem]:
        rows = []
        for top in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(top)
            rows += [group.child(i) for i in range(group.childCount())]
        return rows

    def _filter(self) -> None:
        words = self.search.text().strip().casefold()
        for row in self._rows():
            row.setHidden(bool(words) and words not in row.text(0).casefold())

    def chosen(self) -> list[Offer]:
        return [row.data(0, OFFER) for row in self._rows() if row.checkState(0) == Qt.Checked]

    def with_lore(self) -> bool:
        return not self.lore.isHidden() and self.lore.isChecked()

    def _on_changed(self, item: QTreeWidgetItem) -> None:
        """A tick on a group's line changes each row's in turn: counted by
        what changed. Counting them all at each froze the window (14 seconds
        for a lorebook of 2,000 entries)."""
        number = item.data(0, ROW)
        ticked = item.checkState(0) == Qt.Checked
        if number is None or ticked == (number in self._ticked):
            return
        (self._ticked.add if ticked else self._ticked.discard)(number)
        self._sync_count()

    def _sync_count(self) -> None:
        count = len(self._ticked)
        self.add_button.setText(f"Add {count}" if count else "Add")
        self.add_button.setEnabled(bool(count))
