"""Links to a character in the plot editor's words (gui/plot_links.py): a
selection made a placeholder for whoever plays the part, shown as a link,
taken out again, and the sentence shown as it will read."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QTextCursor  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QMenu  # noqa: E402

from sealedlore.engine.part_words import placeholder_problems  # noqa: E402
from sealedlore.engine.plot_file import read_plot_document  # noqa: E402
from sealedlore.gui import plot_links  # noqa: E402
from sealedlore.gui.plot_editor_pages import WayPage  # noqa: E402
from sealedlore.gui.plot_links import (  # noqa: E402
    LINK,
    UNLINK,
    LinkDialog,
    Links,
    guess,
    link_characters,
    placeholder,
    reads_as,
    sentence_around,
    unlinked,
)
from sealedlore.gui.sizing import GrowingText  # noqa: E402
from tests.test_part_fills import PLOT  # noqa: E402


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def parts():
    return [c for c in link_characters(read_plot_document(PLOT).document) if c.swaps()]


def test_only_the_parts_a_player_swaps_or_fills_take_links():
    names = {c.name: c.swaps() for c in link_characters(read_plot_document(PLOT).document)}
    assert names == {"The survivor": True, "Your partner": True, "The warlord": False}


def test_a_placeholder_is_capitalised_as_the_words_it_replaces():
    assert placeholder("The survivor", None, "you") == "{The survivor}"
    assert placeholder("The survivor", "their", "Your") == "{The survivor:Their}"
    assert placeholder("The survivor", "their", "your") == "{The survivor:their}"
    assert unlinked("{The survivor:Their}") == "Their" and unlinked("{Your partner}") == (
        "Your partner"
    )


@pytest.mark.parametrize(
    ("selected", "who", "role"),
    [
        ("your", "The survivor", "their"),
        ("Yourself", "The survivor", "themselves"),
        ("you", "The survivor", None),
        ("the player", "The survivor", None),
        ("Your partner", "Your partner", None),
    ],
)
def test_a_selection_is_guessed_as_what_it_most_likely_means(selected, who, role):
    found = parts()
    part_at, choice_at = guess(selected, found)
    choice = plot_links.choices(found[part_at])[choice_at]
    assert found[part_at].name == who and choice.role == role


def test_the_sentence_is_found_around_the_selection():
    text = "It snowed. Now you have claimed it. Nobody comes."
    start = text.index("you")
    begin, end = sentence_around(text, start, start + 3)
    assert text[begin:end] == "Now you have claimed it."


def test_the_preview_reads_for_whoever_plays_the_part():
    partner = next(c for c in parts() if c.name == "Your partner")
    assert reads_as("{Your partner} keeps {Your partner:their} knife.", partner, "female") == (
        "Sam Ward keeps her knife."
    )
    assert reads_as("{Your partner:Their} knife.", partner, "male") == "His knife."


def test_the_dialog_shows_the_sentence_and_warns_about_the_verb(app):
    dialog = LinkDialog("you", ("Now you have claimed it.", 4, 7), parts())
    try:
        assert dialog.link() == "{The survivor}"
        assert dialog.preview.text() == "Now Sam Ward have claimed it."
        assert not dialog.you.isHidden(), "the verb needs changing with it"
        dialog.what.setCurrentIndex(dialog.what.findText("he or she (they)"))
        assert dialog.link() == "{The survivor:they}"
        assert "As a man: Now he have claimed it." in dialog.preview.text()
        assert "As a woman: Now she have claimed it." in dialog.preview.text()
    finally:
        dialog.deleteLater()


def test_linking_and_unlinking_in_a_text_box(app, monkeypatch):
    document = read_plot_document(PLOT).document
    edit = GrowingText("Now you have claimed your cabin.")
    links = Links(edit, lambda: link_characters(document))
    cursor = edit.textCursor()
    start = edit.toPlainText().index("your")
    cursor.setPosition(start)
    cursor.setPosition(start + 4, QTextCursor.KeepAnchor)
    edit.setTextCursor(cursor)
    monkeypatch.setattr(LinkDialog, "exec", lambda self: QDialog.Accepted)
    links.link_selection()
    assert edit.toPlainText() == "Now you have claimed {The survivor:their} cabin."
    # What the importer would make of it: a placeholder for a character it has.
    names = link_characters(document)
    assert placeholder_problems(edit.toPlainText(), names) == []
    at = edit.toPlainText().index("{")
    links.unlink(at, edit.toPlainText().index("}") + 1)
    assert edit.toPlainText() == "Now you have claimed their cabin."
    edit.undo()
    assert edit.toPlainText() == "Now you have claimed {The survivor:their} cabin."


def test_the_menu_offers_link_with_a_selection_and_unlink_on_a_link(app):
    document = read_plot_document(PLOT).document
    edit = GrowingText("{The survivor:Their} cabin is warm.")
    edit.resize(400, 100)
    links = Links(edit, lambda: link_characters(document))
    menu = QMenu()
    at = edit.cursorRect(edit.textCursor()).center()
    links.add_to(menu, at)
    labels = {a.text(): a.isEnabled() for a in menu.actions() if a.text()}
    assert labels == {LINK: False, UNLINK: True}
    menu.deleteLater()


def test_a_link_is_drawn_as_one_and_a_broken_one_as_a_problem(app):
    document = read_plot_document(PLOT).document
    edit = GrowingText("{The survivor} meets {Nobody}.")
    Links(edit, lambda: link_characters(document)).highlighter.rehighlight()
    block = edit.document().firstBlock()
    spans = {
        block.text()[r.start : r.start + r.length]: r.format.underlineStyle()
        for r in block.layout().formats()
    }
    assert spans["{The survivor}"] != spans["{Nobody}"]


def test_every_long_box_of_the_editor_can_link(app):
    document = read_plot_document(PLOT).document
    page = WayPage(is_event=True)
    page.load(document.events[0], document)
    for box in (page.tell, page.trigger, page.aftermath):
        assert box in page._links
        assert box.contextMenuPolicy() == Qt.CustomContextMenu


def test_unicode_link_preview_highlight_and_unlink_use_the_same_words(app, monkeypatch):
    edit = GrowingText("🌲 Night.\n🌒 Your cabin.")
    links = Links(edit, parts)
    cursor = edit.document().find("Your ")
    edit.setTextCursor(cursor)

    def accept(dialog):
        assert "As a woman: 🌒 Her cabin." in dialog.preview.text()
        return QDialog.Accepted

    monkeypatch.setattr(LinkDialog, "exec", accept)
    links.link_selection()
    assert edit.toPlainText() == "🌲 Night.\n🌒 {The survivor:Their} cabin."
    links.highlighter.rehighlight()
    actual = edit.document().find("{The survivor:Their}")
    span = plot_links.placeholder_at(edit, actual.selectionStart() + 1)
    assert span == (actual.selectionStart(), actual.selectionEnd())
    block = actual.block()
    (fmt,) = block.layout().formats()
    assert fmt.start + block.position() == span[0]
    assert fmt.length == span[1] - span[0]
    links.unlink(*span)
    assert edit.toPlainText() == "🌲 Night.\n🌒 Their cabin."


def test_selecting_part_of_a_link_cannot_create_nested_braces(app):
    edit = GrowingText("{The survivor:Their} cabin.")
    links = Links(edit, parts)
    cursor = edit.document().find("Their")
    edit.setTextCursor(cursor)
    menu = QMenu()
    links.add_to(menu, edit.cursorRect(cursor).center())
    assert not next(action for action in menu.actions() if action.text() == LINK).isEnabled()
    links.link_selection()
    assert edit.toPlainText() == "{The survivor:Their} cabin."


def test_a_link_never_offers_a_surname_shared_with_a_fixed_character(app):
    from sealedlore.engine.part_words import Player, fill
    from sealedlore.models.character import Character

    one = Character(name="Robin West")
    two = Character(name="West", swappable=False)
    dialog = LinkDialog("West", ("West leaves.", 0, 4), [one], cast=[one, two])
    assert dialog.what.findText("Their name: West") == -1
    assert dialog.link() == "{Robin West}"
    players = [Player(two, "Alex", None), Player(one, "Sam Ward", None)]
    assert fill("{West} meets {Robin West}.", players) == "Alex meets Sam Ward."


def test_sentence_preview_resolves_the_other_characters_links_as_written(app):
    cast = parts()
    sentence = "You meet {Your partner} at {Your partner:their} door."
    dialog = LinkDialog("You", (sentence, 0, 3), cast)
    assert dialog.preview.text() == "Sam Ward meet Your partner at her door."
