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
