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
