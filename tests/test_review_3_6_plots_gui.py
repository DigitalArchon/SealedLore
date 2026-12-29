"""Plot files, swapped parts and starting a story, in the window: what the
review of 3.6 found, each held here (gui/plot_editor.py, gui/start_dialog.py,
gui/main_window.py…)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from sealedlore.gui.main_window import MainWindow  # noqa: E402
from sealedlore.gui.plot_editor import PlotEditorWindow  # noqa: E402


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


# --- a file larger than a plot file can be -------------------------------------------


def test_a_file_too_large_for_a_plot_is_refused_in_words(app, tmp_path: Path, monkeypatch):
    path = tmp_path / "huge.md"
    path.write_text("# World\n" + "The valley is wide. " * 110_000, encoding="utf-8")
    said: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _p, title, text, *_: said.append(text))
    monkeypatch.setattr(MainWindow, "_warn_plain", lambda _w, title, text: said.append(text))
    window = MainWindow(root=tmp_path / "data", use_mock=True)
    assert window._read_plot_file(path) is None
    editor = PlotEditorWindow()
    assert not editor.open_path(path)
    assert len(said) == 2 and all("larger than any file of its kind" in text for text in said)
    editor.close()
    window.close()


# --- a location that begins "One of" ---------------------------------------------------


def test_the_opening_page_shows_a_location_that_begins_one_of_as_a_location(app):
    from sealedlore.gui.plot_editor_pages import OpeningPage
    from sealedlore.models.plot_file import EntryDoc, PlotDocument

    document = PlotDocument(places=[EntryDoc(name="The mill"), EntryDoc(name="The barn")])
    document.opening.location = "One of the outlying farms, at dusk"
    page = OpeningPage()
    page.load(document, document)
    assert not page.choose_start.isChecked()
    assert page.location.text() == "One of the outlying farms, at dusk"
    # Typed there it is a location, whatever it says; ticked, a choice.
    page.location.setText("One of the sheds behind, The mill")
    page._store()
    assert document.opening.location == "\\One of the sheds behind, The mill"
    again = OpeningPage()
    again.load(document, document)
    assert not again.choose_start.isChecked()
    assert again.location.text() == "One of the sheds behind, The mill"


# --- rows alike ------------------------------------------------------------------------


@pytest.mark.parametrize("line", ["requires", "sets"])
def test_taking_away_one_of_two_rows_alike_leaves_the_others_to_the_file(app, line):
    from sealedlore.engine.plot_file import render_plot_markdown
    from sealedlore.gui.plot_editor_pages import WayPage
    from sealedlore.models.plot_file import EventDoc, FactDoc, PlotDocument

    facts = [FactDoc(name="door", initial="open"), FactDoc(name="lamp", initial="lit")]
    document = PlotDocument(facts=facts, events=[EventDoc(title="A knock")])
    page = WayPage(is_event=True)
    page.load_way(document.events[0], None, document)
    editor = getattr(page, line)
    editor._add()
    editor._add()
    first, second = (editor.rows.itemAt(index).widget() for index in range(2))
    editor._remove(second)
    fact, value = (first.first, first.second) if line == "requires" else (first.fact, first.value)
    fact.setCurrentIndex(1)
    value.setEditText("out")
    assert f"- {line}: lamp = out\n" in render_plot_markdown(document).text


# --- the Start dialog ------------------------------------------------------------------


@pytest.mark.parametrize("count", [1, 6, 40])
def test_the_start_dialog_fits_the_smallest_screen_whoever_is_in_the_story(app, count):
    from PySide6.QtCore import QPoint

    from sealedlore.gui import text_size
    from sealedlore.gui.start_dialog import StartDialog
    from sealedlore.models.character import Character
    from sealedlore.models.story import Story

    text_size.apply(app, 1.0)
    story = Story(title="The Harbour")
    story.setup.description = "A town by the sea, and what came out of it. " * 20
    cast = [Character(name=f"Person {index}", part="a sailor") for index in range(count)]
    dialog = StartDialog(
        story,
        cast,
        without_pictures=(cast, ()),
        swappable=[(card, card.name) for card in cast],
        choose_swap=lambda *_: None,
    )
    dialog.show()
    app.processEvents()
    least = dialog.minimumSizeHint()
    # A full screen of 1280 x 800, less the desktop's panel and the title bar.
    assert least.width() <= 1000 and least.height() <= 400
    assert dialog.height() <= dialog.screen().availableGeometry().height()
    bottom = dialog.start_button.mapTo(dialog, QPoint(0, dialog.start_button.height())).y()
    assert bottom <= dialog.height()
    # Everything on the page can be reached.
    bar = dialog._scroll.verticalScrollBar()
    assert dialog._page.height() - dialog._scroll.viewport().height() <= bar.maximum()
    assert dialog.pictures.height() >= dialog.pictures.sizeHint().height()
    dialog.close()
    dialog.deleteLater()


# --- Start with no endpoint -------------------------------------------------------------

PARTS = """---
title: Two parts
---
# World
The valley.
# Opening
- location: The cabin
You wake.
# Characters
## John
- role: player
- choose: start
A soldier.
## Jane
- role: player
- choose: start
A farmer.
## The medic
- role: storyteller
- swap: ask
- part: the town's medic
A medic.
"""


def story_of_parts(root: Path):
    from sealedlore.engine.plot_md import parse_plot_markdown
    from sealedlore.storage.repository import save_story_bundle
    from sealedlore.storage.scenario import bundle_from_scenario

    parsed = parse_plot_markdown(PARTS)
    assert parsed.ok, [problem.describe() for problem in parsed.problems]
    bundle = bundle_from_scenario(parsed.scenario)
    save_story_bundle(bundle, root=root)
    return bundle


def test_start_with_no_endpoint_changes_nothing(app, tmp_path: Path, monkeypatch):
    from sealedlore.gui.start_dialog import StartDialog
    from sealedlore.storage.repository import load_story_bundle

    bundle = story_of_parts(tmp_path)
    said: list[str] = []
    monkeypatch.setattr(QMessageBox, "information", lambda _p, title, *_: said.append(title))
    monkeypatch.setattr(StartDialog, "exec", lambda _d: StartDialog.Accepted)
    window = MainWindow(root=tmp_path, use_mock=False)
    window.open_story(bundle.story.id)
    window.start_story()
    assert said == ["No endpoint set up"]
    saved = load_story_bundle(bundle.story.id, root=tmp_path)
    assert not saved.story.setup.set_aside and len(saved.story.setup.choose_one_of) == 2
    assert [card.name for card in saved.cast] == ["John", "Jane", "The medic"]
    window.close()


# --- whoever is described in the Start dialog ------------------------------------------


def describing(monkeypatch, name: str, *, choose: bool = True) -> list[list[str]]:
    """The chooser with someone described in it; whom each one offered."""
    from PySide6.QtWidgets import QDialog

    from sealedlore.gui.describe_character import DescribeCharacterDialog
    from sealedlore.gui.swap_chooser import SwapChooser

    offered: list[list[str]] = []

    def write(dialog):
        dialog.name.setText(name)
        dialog.description.setPlainText("Three paragraphs, typed by hand.")
        return QDialog.Accepted

    def pick(chooser):
        offered.append([chooser.list.item(i).text() for i in range(chooser.list.count())])
        if len(offered) == 1:
            chooser.describe_button.click()
            return QDialog.Accepted if choose else QDialog.Rejected
        chooser.list.setCurrentRow(0)
        return QDialog.Accepted

    monkeypatch.setattr(DescribeCharacterDialog, "exec", write)
    monkeypatch.setattr(SwapChooser, "exec", pick)
    return offered


@pytest.mark.parametrize("choose", [True, False])
def test_someone_described_at_start_can_be_chosen_again_and_is_asked_about(
    app, tmp_path: Path, monkeypatch, choose
):
    from PySide6.QtWidgets import QDialog

    from sealedlore.gui.start_dialog import StartDialog

    bundle = story_of_parts(tmp_path)
    ids = {card.name: card.id for card in (*bundle.cast, *bundle.supporting.characters)}
    offered = describing(monkeypatch, "Dax Holloway", choose=choose)
    asked: list[str] = []
    answers = [QMessageBox.Cancel, QMessageBox.Cancel, QMessageBox.Discard]
    monkeypatch.setattr(
        QMessageBox, "question", lambda _p, title, *_: asked.append(title) or answers.pop(0)
    )
    window = MainWindow(root=tmp_path, use_mock=True)
    window.open_story(bundle.story.id)

    def start(dialog):
        dialog.play_as.setCurrentIndex(dialog.play_as.findData(ids["John"]))
        dialog._swap_rows[ids["John"]][1].click()
        assert [c.name for c in dialog.swaps().values()] == (["Dax Holloway"] if choose else [])
        # Playing Jane sets John's part aside, and Dax with it.
        dialog.play_as.setCurrentIndex(dialog.play_as.findData(ids["Jane"]))
        assert not dialog.swaps()
        dialog.accept()
        assert asked == ["Start without them?"] and dialog.result() != QDialog.Accepted
        dialog.reject()
        assert asked[1:] == ["Discard what you wrote?"]
        # Still there, for any part.
        dialog._swap_rows[ids["The medic"]][1].click()
        assert offered[1] == ["Dax Holloway (described here)"]
        (chosen,) = dialog.swaps().values()
        assert chosen.full_description == "Three paragraphs, typed by hand."
        dialog.reject()
        assert len(asked) == 3
        return dialog.result()

    monkeypatch.setattr(StartDialog, "exec", start)
    window.start_story()
    assert len(asked) == 3 and not window.session.nodes
    window.close()


def test_a_start_dialog_nobody_was_described_in_closes_without_a_question(app):
    from PySide6.QtWidgets import QDialog

    from sealedlore.gui.start_dialog import StartDialog
    from sealedlore.models.character import Character
    from sealedlore.models.story import Story

    dialog = StartDialog(Story(title="The Harbour"), [Character(name="John")])
    dialog.reject()
    dialog.accept()
    assert dialog.result() == QDialog.Accepted
    dialog.deleteLater()


# --- the opening turn of a story of the author's own text -------------------------------


def starting_from_text(app, monkeypatch, window: MainWindow) -> str:
    """Start from your own text, sorted and started; the opening turn in it."""
    import json

    from sealedlore.engine.paste_start import paragraphs
    from sealedlore.gui import main_window
    from sealedlore.providers.mock import MockChatProvider
    from tests.test_paste_start import PASTE, REPLY, wait_until

    def start(dialog):
        dialog.provider = MockChatProvider([json.dumps(REPLY)])
        dialog.paste.setPlainText(PASTE)
        dialog.sort_button.click()
        wait_until(app, lambda: dialog._thread is None and dialog.pages.currentIndex() == 1)
        dialog.start_button.click()
        return main_window.PasteStartDialog.Accepted

    monkeypatch.setattr(main_window.PasteStartDialog, "exec", start)
    window.start_from_text()
    return paragraphs(PASTE)[6]


def test_the_opening_turn_of_ones_own_text_is_there_until_it_is_sent(
    app, tmp_path: Path, monkeypatch
):
    from tests.test_paste_start import wait_until

    window = MainWindow(root=tmp_path, use_mock=True)
    turn = starting_from_text(app, monkeypatch, window)
    story_id = window.session.story.id
    assert window.composer.draft()[0] == turn
    window.close()

    window = MainWindow(root=tmp_path, use_mock=True)
    window.open_story(story_id)
    assert window.composer.draft()[0] == turn
    window.send_turn()
    wait_until(app, lambda: not window._busy)
    assert window.session.nodes[0].content == turn
    window.close()

    window = MainWindow(root=tmp_path, use_mock=True)
    window.open_story(story_id)
    assert window.composer.draft()[0] == ""
    window.close()


def test_a_story_made_while_a_memory_chat_is_kept_open_has_its_opening_turn(
    app, tmp_path: Path, monkeypatch
):
    from sealedlore.models.story import Story
    from sealedlore.storage.library import story_listings
    from sealedlore.storage.repository import StoryBundle

    window = MainWindow(root=tmp_path, use_mock=True)
    window.open_memory_chat(
        StoryBundle(story=Story(title="A chat", mode="chat", chat_keep="memory"))
    )
    monkeypatch.setattr(window, "_private_may_close", lambda: False)
    turn = starting_from_text(app, monkeypatch, window)
    assert window.session.story.title == "A chat" and window.composer.draft()[0] == ""
    (made,) = story_listings(tmp_path)
    monkeypatch.setattr(window, "_private_may_close", lambda: True)
    window.open_story(made.id)
    assert window.session.story.id == made.id and window.composer.draft()[0] == turn
    window.close()
