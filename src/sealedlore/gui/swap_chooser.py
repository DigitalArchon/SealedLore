"""Who of the player's own characters plays a part (gui/start_dialog.py's
Swap…): one of Your characters, a card brought in now, from a file or a
link, which is kept in Your characters as an import would keep it, or one
described there and then (gui/describe_character.py); and,
where the story keeps placeholders for the part, whether they are a man or a
woman, for its pronouns (engine/part_words.py)."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from sealedlore.engine.part_words import guess_gender
from sealedlore.gui.sizing import enter_only_on_buttons, size_to_screen
from sealedlore.models.character import Character

CARD = Qt.UserRole + 1
LEAD = (
    "Choose one of your characters to play this part. Their card takes the part's place "
    "in this story: their name, looks and voice, with what the story has in store for the "
    "part. Your card in Your characters stays as it is."
)
NONE_YET = (
    "You have no characters kept yet: describe one yourself, or bring one in from a card "
    "file or a link."
)
DESCRIBE = "Describe them yourself…"
GENDER_LABEL = "In this story they are"
GENDER_HINT = (
    "The story speaks of this part in placeholders: they become your character's name, and "
    "“he” or “she” as you say here. Guessed from their card."
)

# Brings in a card now: the character kept in Your characters, or None (said why).
BringCard = Callable[[QWidget], "Character | None"]


def card_label(card: Character) -> str:
    if card.collection is None:
        return f"{card.name} (described here)"
    version = card.collection.version
    return f"{card.name} — {version}" if version else card.name


class SwapChooser(QDialog):
    """`chosen()`: the character chosen, or None. `kept`: those of Your
    characters, and whoever was described here for another part."""

    def __init__(
        self,
        part: str,
        kept: Sequence[Character],
        parent: QWidget | None = None,
        *,
        from_file: BringCard | None = None,
        from_link: BringCard | None = None,
        describe: BringCard | None = None,
        gender: str | None = None,
        asks_gender: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Who plays {part}?")
        size_to_screen(self, 0.3, 0.55, at_least=QSize(460, 420))
        lead = QLabel(LEAD)
        lead.setWordWrap(True)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find by name")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _text: self._filter())
        self.list = QListWidget()
        self.list.itemActivated.connect(lambda _item: self.accept())
        self.list.currentItemChanged.connect(lambda *_: self._sync())
        self.empty = QLabel(NONE_YET)
        self.empty.setObjectName("hintLabel")
        self.empty.setWordWrap(True)
        for card in sorted(kept, key=lambda c: card_label(c).casefold()):
            self._add(card)

        self.file_button = QPushButton("Import a card file…")
        self.file_button.setToolTip(
            "A SillyTavern card (PNG, JSON or CHARX), kept in Your characters"
        )
        self.link_button = QPushButton("From a link…")
        self.link_button.setToolTip("A card's page or file on a card site, kept in Your characters")
        self.describe_button = QPushButton(DESCRIBE)
        self.describe_button.setToolTip(
            "A name and a few lines on who they are: for this story, or kept in Your characters "
            "too if you like"
        )
        self._from_file, self._from_link, self._describe = from_file, from_link, describe
        self.file_button.clicked.connect(lambda: self._bring(self._from_file))
        self.link_button.clicked.connect(lambda: self._bring(self._from_link))
        self.describe_button.clicked.connect(lambda: self._bring(self._describe))
        self.file_button.setVisible(from_file is not None)
        self.link_button.setVisible(from_link is not None)
        self.describe_button.setVisible(describe is not None)
        bring = QHBoxLayout()
        bring.addWidget(self.describe_button)
        bring.addWidget(self.file_button)
        bring.addWidget(self.link_button)
        bring.addStretch(1)

        # Whose pronouns: shown only where the story has placeholders for
        # the part, set from each card chosen, else the part's.
        self._part_gender = gender
        self.gender = QComboBox()
        self.gender.addItem("A man", "male")
        self.gender.addItem("A woman", "female")
        self.gender.setToolTip(GENDER_HINT)
        gender_row = QWidget()
        row = QHBoxLayout(gender_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(QLabel(GENDER_LABEL))
        row.addWidget(self.gender)
        row.addStretch(1)
        gender_row.setVisible(asks_gender)
        self.gender_row = gender_row
        self.list.currentItemChanged.connect(lambda *_: self._guess())

        self.buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.ok = self.buttons.addButton("Swap in", QDialogButtonBox.AcceptRole)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(lead)
        layout.addWidget(self.search)
        layout.addWidget(self.list, 1)
        layout.addWidget(self.empty)
        layout.addLayout(bring)
        layout.addWidget(gender_row)
        layout.addWidget(self.buttons)
        self._sync()

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt naming
        if not enter_only_on_buttons(self, event):
            super().keyPressEvent(event)

    def _add(self, card: Character) -> QListWidgetItem:
        item = QListWidgetItem(card_label(card))
        item.setData(CARD, card)
        summary = (card.summary or card.full_description or "").strip().split("\n", 1)[0]
        if summary:
            item.setToolTip(summary[:300])
        self.list.addItem(item)
        return item

    def _bring(self, bring: BringCard | None) -> None:
        card = bring(self) if bring is not None else None
        if card is None:
            return
        self.search.clear()
        self.list.setCurrentItem(self._add(card))

    def _filter(self) -> None:
        words = self.search.text().strip().casefold()
        for row in range(self.list.count()):
            item = self.list.item(row)
            item.setHidden(bool(words) and words not in item.text().casefold())

    def _sync(self) -> None:
        self.empty.setVisible(self.list.count() == 0)
        self.ok.setEnabled(self.chosen() is not None)

    def _guess(self) -> None:
        card = self.chosen()
        said = (guess_gender(card) if card is not None else None) or self._part_gender
        if said:
            self.gender.setCurrentIndex(max(self.gender.findData(said), 0))

    def chosen_gender(self) -> str | None:
        """The gender said, where it was asked; None where it wasn't."""
        return self.gender.currentData() if not self.gender_row.isHidden() else None

    def chosen(self) -> Character | None:
        item = self.list.currentItem()
        return item.data(CARD) if item is not None and not item.isHidden() else None
