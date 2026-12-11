"""Links to a character in a plot's words (the author, Dec 11 2026: "the plot
says "Your" or "The player" many times … the author could make a link of
"your" to the player character card so it automatically fills in the
correct details in game").

A link is a placeholder (engine/part_words.py): `{The survivor}` for their
name, `{The survivor:their}` for a pronoun, filled with whoever plays the
part once the story starts. Typed by hand they were easy to get wrong and
hard to see; here they are made from a selection (**Link to a character…**
on any long text box of the plot editor, gui/plot_editor_pages.py), shown
as links (`PlaceholderHighlighter`), and taken out again (**Unlink**).

The dialog shows the sentence as it will read for whoever plays the part,
as a man and as a woman: linking "you" to a name needs the verb changed
with it ("you have" → "Dax has"), which nothing can do for the author.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass

from PySide6.QtCore import QPoint, QSize
from PySide6.QtGui import QSyntaxHighlighter, QTextCharFormat, QTextCursor, QTextDocument
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from sealedlore.engine.part_words import PLACEHOLDER, ROLES, Player, fill, keys_of
from sealedlore.gui import theme
from sealedlore.gui.sizing import enter_only_on_buttons, size_to_screen
from sealedlore.models.character import Character
from sealedlore.models.plot_file import PlotDocument

LINK = "Link to a character…"
UNLINK = "Unlink"
TITLE = "Link to a character"
LEAD = (
    "Linked words are filled in for whoever plays the part when the story starts: the "
    "character the player chose, described or left to the story to make up."
)
YOU_NOTE = (
    "“{word}” takes its own form of the verb: change the verb to go with a name or “he” or "
    "“she” (“you have” → “has”, “you are” → “is”)."
)
NO_PARTS = (
    "No character in this plot can be swapped or filled by the player, so a link would always "
    "read as written. Tick “Players may swap in a character of their own” on one first."
)
# Who plays the part in the preview: someone the plot can't have in it.
SAMPLE = "Sam Ward"

# The pronoun roles, as the dialog names them.
ROLE_LABELS = {
    "they": "he or she (they)",
    "them": "him or her (them)",
    "their": "his or her (their)",
    "theirs": "his or hers (theirs)",
    "themselves": "himself or herself (themselves)",
}
# What a selected word most likely wants: a pronoun's role, or the name.
_GUESS = {
    "your": "their",
    "yours": "theirs",
    "yourself": "themselves",
    "he": "they",
    "she": "they",
    "they": "they",
    "him": "them",
    "them": "them",
    "his": "their",
    "her": "their",
    "their": "their",
    "hers": "theirs",
    "theirs": "theirs",
    "himself": "themselves",
    "herself": "themselves",
    "themselves": "themselves",
}
# Only "you" takes a verb of its own ("you have"); "your" is a "his" or "her".
_YOU = {"you"}
_SENTENCE_END = re.compile(r"(?<=[.!?…])[\"”’)]*\s+")


def placeholder(key: str, role: str | None, like: str) -> str:
    """The placeholder for `key` (and a pronoun `role`), capitalised as the
    words it replaces are."""
    if role is None:
        return "{" + key + "}"
    word = role[:1].upper() + role[1:] if like[:1].isupper() else role
    return "{" + key + ":" + word + "}"


def unlinked(found: str) -> str:
    """A placeholder taken out: its name, or its pronoun as "they" says it."""
    match = PLACEHOLDER.fullmatch(found)
    if match is None:
        return found
    key, role = match.group(1).strip(), match.group(2)
    return role if role is not None else key


def sentence_around(text: str, start: int, end: int) -> tuple[int, int]:
    """The sentence holding text[start:end], as offsets into `text`."""
    begin = 0
    for match in _SENTENCE_END.finditer(text):
        if match.end() <= start:
            begin = match.end()
        elif match.start() >= end:
            return begin, match.start()
    return begin, len(text)


def reads_as(
    sentence: str, part: Character, gender: str | None, cast: Sequence[Character] = ()
) -> str:
    """The sentence, its placeholders for `part` filled for someone else
    playing it (the others as written)."""
    others = [Player(card, card.name, card.gender) for card in cast if card.id != part.id]
    return fill(sentence, [*others, Player(part, SAMPLE, gender)])


@dataclass(frozen=True)
class Choice:
    """One way to link: a name the part goes by, or a pronoun role."""

    label: str
    key: str
    role: str | None


def choices(part: Character, cast: Sequence[Character] = ()) -> list[Choice]:
    """A part's names (whole first), then its pronouns."""
    whole = part.name.strip()
    shared = {key.casefold() for other in cast if other.id != part.id for key in keys_of(other)}
    found = [
        Choice(f"Their name: {key}", key, None)
        for key in keys_of(part)
        if key == whole or key.casefold() not in shared
    ]
    found.sort(key=lambda choice: choice.key != whole)
    found += [Choice(label, whole, role) for role, label in ROLE_LABELS.items()]
    return found


def guess(
    selected: str, parts: Sequence[Character], cast: Sequence[Character] = ()
) -> tuple[int, int]:
    """(part, choice) indices a selection most likely means: a name one of
    them goes by, else a pronoun's role for the part the player plays (the
    first that is a player's), else their name."""
    words = selected.strip()
    for index, part in enumerate(parts):
        for at, choice in enumerate(choices(part, cast)):
            if choice.role is None and choice.key.casefold() == words.casefold():
                return index, at
    index = next((i for i, part in enumerate(parts) if part.is_player_available), 0)
    role = _GUESS.get(words.casefold())
    if role is not None and parts:
        return index, next(
            at for at, choice in enumerate(choices(parts[index], cast)) if choice.role == role
        )
    return index, 0


def link_characters(document: PlotDocument) -> list[Character]:
    """The document's characters as a link knows them: names, gender, and
    whether the player may swap or fill the part, as its role and `swap:`
    say (a supporting part only when marked)."""
    found = []
    for index, doc in enumerate(document.characters):
        if not doc.name.strip():
            continue
        playable = doc.role in ("player", "author")
        swaps = doc.swap == "ask" or doc.swap is True or (doc.swap is None and playable)
        found.append(
            Character(
                id=str(index),
                name=doc.name,
                aliases=list(doc.aliases),
                gender=doc.gender,
                is_player_available=playable,
                swappable=swaps,
                player_fills=doc.swap == "ask",
            )
        )
    return found


class LinkDialog(QDialog):
    """Choose whom a selection is linked to and as what, seeing the sentence
    as it will read. `link()`: the placeholder to put in its place."""

    def __init__(
        self,
        selected: str,
        sentence: tuple[str, int, int],
        parts: Sequence[Character],
        parent: QWidget | None = None,
        *,
        cast: Sequence[Character] | None = None,
    ) -> None:
        """`sentence`: the sentence and where the selection is in it."""
        super().__init__(parent)
        self.setWindowTitle(TITLE)
        size_to_screen(self, 0.34, 0.36, at_least=QSize(480, 300))
        self._selected = selected
        self._sentence = sentence
        self._parts = list(parts)
        self._cast = list(cast) if cast is not None else self._parts
        lead = QLabel(LEAD)
        lead.setWordWrap(True)
        self.who = QComboBox()
        for part in self._parts:
            self.who.addItem(part.name, part.id)
        self.what = QComboBox()
        self.preview = QLabel()
        self.preview.setObjectName("hintLabel")
        self.preview.setWordWrap(True)
        self.you = QLabel(YOU_NOTE.format(word=selected.strip()))
        self.you.setObjectName("hintLabel")
        self.you.setWordWrap(True)
        self.you.setVisible(selected.strip().casefold() in _YOU)
        form = QFormLayout()
        form.addRow("Linked to", self.who)
        form.addRow("As", self.what)
        form.addRow("Reads as", self.preview)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.ok = self.buttons.addButton("Link", QDialogButtonBox.AcceptRole)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(lead)
        layout.addLayout(form)
        layout.addWidget(self.you)
        layout.addStretch(1)
        layout.addWidget(self.buttons)
        part_at, choice_at = guess(selected, self._parts, self._cast)
        self.who.currentIndexChanged.connect(self._fill_what)
        self.what.currentIndexChanged.connect(self._sync)
        self.who.setCurrentIndex(part_at)
        self._fill_what()
        self.what.setCurrentIndex(choice_at)
        self._sync()

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt naming
        if not enter_only_on_buttons(self, event):
            super().keyPressEvent(event)

    def _part(self) -> Character | None:
        at = self.who.currentIndex()
        return self._parts[at] if 0 <= at < len(self._parts) else None

    def _fill_what(self) -> None:
        part = self._part()
        self.what.blockSignals(True)
        self.what.clear()
        for choice in choices(part, self._cast) if part is not None else []:
            self.what.addItem(choice.label, choice)
        self.what.blockSignals(False)
        self._sync()

    def link(self) -> str:
        choice: Choice | None = self.what.currentData()
        if choice is None:
            return ""
        return placeholder(choice.key, choice.role, self._selected.strip())

    def _sync(self) -> None:
        part, link = self._part(), self.link()
        self.ok.setEnabled(bool(link))
        if part is None or not link:
            self.preview.setText("")
            return
        text, start, end = self._sentence
        linked = text[:start] + link + text[end:]
        choice: Choice = self.what.currentData()
        if choice.role is None:
            self.preview.setText(reads_as(linked, part, part.gender, self._cast))
            return
        lines = [f"As a man: {reads_as(linked, part, 'male', self._cast)}"]
        lines.append(f"As a woman: {reads_as(linked, part, 'female', self._cast)}")
        self.preview.setText("\n".join(lines))


def _qt_length(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _link_spans(text: str) -> Iterator[tuple[int, int, re.Match[str]]]:
    """Placeholder ranges in Qt's UTF-16 cursor coordinates, local to a block."""
    previous = position = 0
    for match in PLACEHOLDER.finditer(text):
        start = position + _qt_length(text[previous : match.start()])
        position = start + _qt_length(match.group())
        yield start, position, match
        previous = match.end()


class PlaceholderHighlighter(QSyntaxHighlighter):
    """Placeholders shown as links: underlined in the accent colour when they
    name a character of the plot, in the error colour when they don't."""

    def __init__(self, document: QTextDocument, keys: Callable[[], set[str]]) -> None:
        super().__init__(document)
        self._keys = keys

    def highlightBlock(self, text: str) -> None:  # noqa: N802 - Qt naming
        if "{" not in text:
            return
        keys = self._keys()
        for start, end, match in _link_spans(text):
            key, role = match.group(1).strip(), match.group(2)
            known = key.casefold() in keys and (role is None or role.casefold() in ROLES)
            shown = QTextCharFormat()
            shown.setForeground(theme.colour("accent" if known else "error"))
            shown.setFontUnderline(True)
            if not known:
                shown.setUnderlineStyle(QTextCharFormat.WaveUnderline)
            self.setFormat(start, end - start, shown)


def placeholder_at(edit: QPlainTextEdit, position: int) -> tuple[int, int] | None:
    """Where the placeholder at `position` of the box is, if one is."""
    block = edit.document().findBlock(position)
    at = position - block.position()
    for start, end, _ in _link_spans(block.text()):
        if start <= at < end:
            return block.position() + start, block.position() + end
    return None


class Links:
    """Link to a character… and Unlink on a long text box of the plot
    editor, and its placeholders shown as links. `characters` gives the
    plot's characters as the placeholders know them, at the time of asking."""

    def __init__(self, edit: QPlainTextEdit, characters: Callable[[], list[Character]]) -> None:
        self.edit = edit
        self.characters = characters
        self.highlighter = PlaceholderHighlighter(
            edit.document(),
            lambda: {key.casefold() for card in characters() for key in keys_of(card)},
        )

    def parts(self) -> list[Character]:
        """Whom a link can follow: the characters a player may swap or fill."""
        return [card for card in self.characters() if card.swaps()]

    def _selection(self) -> QTextCursor | None:
        """The selected words, including only whole links and leaving whitespace in place."""
        if self.edit.isReadOnly():
            return None
        cursor = self.edit.textCursor()
        selected = cursor.selectedText()
        words = selected.strip()
        if not words:
            return None
        leading = selected[: len(selected) - len(selected.lstrip())]
        start = cursor.selectionStart() + _qt_length(leading)
        end = start + _qt_length(words)
        for position in (start, end):
            span = placeholder_at(self.edit, position)
            if span and span[0] < position < span[1]:
                return None
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.KeepAnchor)
        return cursor

    def add_to(self, menu, at: QPoint) -> None:
        """This box's two actions, at the end of its context menu."""
        menu.addSeparator()
        link = menu.addAction(LINK)
        link.setEnabled(self._selection() is not None)
        link.triggered.connect(self.link_selection)
        position = self.edit.cursorForPosition(at).position()
        found = placeholder_at(self.edit, position)
        if found is not None and not self.edit.isReadOnly():
            unlink = menu.addAction(UNLINK)
            unlink.triggered.connect(lambda: self.unlink(*found))

    def link_selection(self) -> None:
        cursor = self._selection()
        if cursor is None:
            return
        selected = cursor.selectedText()
        parts = self.parts()
        if not parts:
            from PySide6.QtWidgets import QMessageBox

            QMessageBox.information(self.edit, TITLE, NO_PARTS)
            return
        text = self.edit.toPlainText()
        prefix = QTextCursor(cursor.document())
        prefix.setPosition(cursor.selectionStart(), QTextCursor.KeepAnchor)
        start = len(prefix.selectedText())
        end = start + len(selected)
        begin, finish = sentence_around(text, start, end)
        dialog = LinkDialog(
            selected,
            (text[begin:finish], start - begin, end - begin),
            parts,
            self.edit,
            cast=self.characters(),
        )
        try:
            if dialog.exec() != QDialog.Accepted or not dialog.link():
                return
            link = dialog.link()
        finally:
            dialog.deleteLater()
        cursor.insertText(link)

    def unlink(self, start: int, end: int) -> None:
        cursor = QTextCursor(self.edit.document())
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.KeepAnchor)
        cursor.insertText(unlinked(cursor.selectedText()))
