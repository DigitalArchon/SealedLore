"""Text shown as text, never as HTML, wherever it came from.

Qt draws a label's, a message box's and a tooltip's text as HTML when its
first line looks as if it holds a tag (`Qt.mightBeRichText`, Qt's AutoText).
Names and words from imported cards, from models and from endpoints reach
all three, so a card named `<img src="/a/local/file">` drew that file, and
`<a href=…>` a link. The rules, installed once where the application is made
(`app.build_app`, the tests' conftest), hold everywhere rather than site by
site:

* **Labels are plain text** unless made rich on purpose: every QLabel still
  on AutoText as it is polished is set to PlainText (`plain_label`, from the
  app's proxy style, gui/fields.py). That takes in every message box, the
  static ones (QMessageBox.question and the rest) too, QInputDialog's and
  QProgressDialog's labels, and Qt's own dialogs. A label meant to show
  markup says so with `setTextFormat(Qt.RichText)`, and escapes whatever it
  holds from outside (`html.escape`).
* **Tooltips are shown as given**: they have no format of their own, so
  every way the app sets one (`TIP_SETTERS`) goes through `plain_tip`, which
  hands Qt a text that might be taken for HTML as HTML that shows exactly
  those characters. A tooltip meant as markup is wrapped in `Rich`.
* **A label's long word can break**: a label that wraps is never narrower
  than its longest word, and a name or a scream without a space, two hundred
  characters of it, made the window wider than the screen, or every message
  of the story run past its edge. Every text a label is given goes through
  `breakable`, which marks where such a word may be broken.
"""

from __future__ import annotations

import html
import re
import unicodedata
from collections.abc import Sequence

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QStandardItem
from PySide6.QtGui import Qt as GuiQt
from PySide6.QtWidgets import (
    QLabel,
    QListWidgetItem,
    QMessageBox,
    QTabBar,
    QTableWidgetItem,
    QTabWidget,
    QToolBox,
    QTreeWidgetItem,
    QWidget,
)


class Rich(str):
    """A tooltip that is markup on purpose (anything from outside in it
    escaped): `plain_tip` lets it through as it is."""


_SHOWN = ("<p style='white-space:pre-wrap'>", "</p>")


def plain_tip(text: str) -> str:
    """`text` as a tooltip shows it, character for character. Qt takes a
    tooltip for HTML by its first line; one that would be, is made HTML that
    shows the text itself (its spaces and lines kept). Anything else is
    left as it is, and so is a tooltip read back from a widget and set again
    (what this made, holding no tag of its own)."""
    if isinstance(text, Rich) or not isinstance(text, str) or not GuiQt.mightBeRichText(text):
        return text
    start, end = _SHOWN
    inner = text[len(start) : -len(end)]
    if text.startswith(start) and text.endswith(end) and "<" not in inner and ">" not in inner:
        return text
    return f"{start}{html.escape(text, quote=False)}{end}"


# The longest word a label keeps in one piece (as Qt breaks lines: a space,
# a slash and a hyphen end one), and the pieces a longer one is marked into.
# A key's fingerprint, 64 digits to be copied and compared, stays whole.
WORD_MOST = 72
_PIECE = 20
# A place a line may be broken that shows nothing. Find looks past it, and
# copying from a message leaves it out (find_bar, transcript.TextBody).
BREAK = "\u200b"
# Chinese and Japanese are written without spaces, and Qt breaks a line
# between any two of their characters: they are never part of a long word.
_BROKEN_ANYWHERE = "\u2e80-\ua4cf\uf900-\ufaff\ufe30-\ufe4f\uff00-\uffef\U00020000-\U0003ffff"
_LONG_WORD = re.compile(rf"[^\s/\-{BREAK}{_BROKEN_ANYWHERE}]{{{WORD_MOST + 1},}}")


def _one_with(char: str, before: str) -> bool:
    """Whether `char` is drawn as one with what is before it: an accent or a
    vowel sign, an emoji's skin tone, or the next of a joined emoji."""
    return (
        before == "\u200d"
        or char in "\u200c\u200d"
        or "\U0001f3fb" <= char <= "\U0001f3ff"
        or unicodedata.category(char).startswith("M")
    )


def _marked(word: str) -> str:
    pieces, start = [], 0
    for at in range(len(word)):
        if at - start >= _PIECE and not _one_with(word[at], word[at - 1]):
            pieces.append(word[start:at])
            start = at
    return BREAK.join([*pieces, word[start:]])


def breakable(text: str) -> str:
    """`text` with a place to break in every word longer than `WORD_MOST`;
    anything else exactly as it is."""
    return _LONG_WORD.sub(lambda word: _marked(word[0]), text)


def short(text: str, most: int = 60) -> str:
    """`text` on one line no longer than `most` characters, for a button, a
    heading or a list that never wraps: what is cut off ends in "…"."""
    return text if len(text) <= most else text[: most - 1].rstrip() + "…"


def literal(text: str) -> str:
    """`text` as a button, a menu entry, a tab, a tick box or a label that
    names a field shows it, character for character. Qt takes an "&" there
    for the mark before a shortcut's letter: "Hale & Marlow" was shown as
    "Hale  Marlow" with Alt+Space pressing it. For words from a story, a
    model, a file or an endpoint, last thing before the label is given them
    (never the app's own words, whose "&" is meant); a list, a box to choose
    from and a plain label take their text as it is."""
    return text.replace("&", "&&")


# As many notes as a message box lists: with one for each of sixty files its
# button was below the bottom of the screen.
LISTED_MOST = 8


def list_in(box: QMessageBox, notes: Sequence[str]) -> None:
    """`notes` listed in a message box under what it says, a line each: the
    first few and how many more, with all of them under its Show Details…"""
    if not notes:
        return
    lines = [f"• {note}" for note in notes[:LISTED_MOST]]
    if len(notes) > LISTED_MOST:
        lines.append(f"…and {len(notes) - LISTED_MOST} more")
        box.setDetailedText("\n".join(notes))
    box.setInformativeText("\n".join(lines))


def _label_text(label: QLabel, text: str) -> str:
    """What `label` is given to show. Markup is left as it is: marked inside
    a tag, it would be another tag (whoever makes it marks its words). Text
    a label not yet polished may take for markup waits for that."""
    if _LONG_WORD.search(text) is None or label.textFormat() == Qt.RichText:
        return text
    if label.textFormat() == Qt.AutoText and GuiQt.mightBeRichText(text):
        return text
    return breakable(text)


def plain_label(widget: object) -> None:
    """As a widget is polished: a label still on AutoText becomes plain
    text, and its long words breakable (Qt's own message boxes set their
    labels' text themselves). Qt's own tooltip label sets its format on every
    tooltip, and tooltips go through `plain_tip`."""
    if not isinstance(widget, QLabel) or widget.metaObject().className() == "QTipLabel":
        return
    if widget.textFormat() == Qt.AutoText:
        widget.setTextFormat(Qt.PlainText)
    if widget.textFormat() == Qt.PlainText and _LONG_WORD.search(widget.text()):
        widget.setText(breakable(widget.text()))


# (class, method, which argument is the tooltip)
TIP_SETTERS = (
    (QWidget, "setToolTip", 0),
    (QAction, "setToolTip", 0),
    (QListWidgetItem, "setToolTip", 0),
    (QTableWidgetItem, "setToolTip", 0),
    (QStandardItem, "setToolTip", 0),
    (QTreeWidgetItem, "setToolTip", 1),
    (QTabBar, "setTabToolTip", 1),
    (QTabWidget, "setTabToolTip", 1),
    (QToolBox, "setItemToolTip", 1),
)

_installed: dict[tuple[type, str], object] = {}


def _wrapped(original, position: int):
    def set_tip(self, *args, **kwargs):
        if len(args) > position:
            args = (*args[:position], plain_tip(args[position]), *args[position + 1 :])
        return original(self, *args, **kwargs)

    set_tip.plain_tip = True
    set_tip.__name__ = getattr(original, "__name__", "setToolTip")
    set_tip.__doc__ = getattr(original, "__doc__", None)
    return set_tip


def _breaking(original):
    def set_text(self, text):
        return original(self, _label_text(self, text) if isinstance(text, str) else text)

    set_text.breaks_words = True
    set_text.__name__ = getattr(original, "__name__", "setText")
    set_text.__doc__ = getattr(original, "__doc__", None)
    return set_text


def install() -> None:
    """Once, as the application is made: every tooltip the app sets goes
    through `plain_tip`, and every label's text through `breakable` (a label
    is made plain, and one given its text as it is made broken, by
    `plain_label`, from the style)."""
    current = QLabel.setText
    if not getattr(current, "breaks_words", False):
        _installed[(QLabel, "setText")] = current
        QLabel.setText = _breaking(current)
    for cls, name, position in TIP_SETTERS:
        current = cls.__dict__.get(name)
        if current is None or getattr(current, "plain_tip", False):
            continue
        _installed[(cls, name)] = current
        setattr(cls, name, _wrapped(current, position))
