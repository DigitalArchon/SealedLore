"""Where a story begins, in the window: the plot editor's Opening page and the
Start dialog's Begin at (gui/plot_editor_pages.py, gui/start_dialog.py)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from sealedlore.engine.plot_file import read_plot_document  # noqa: E402
from sealedlore.engine.plot_md import parse_plot_markdown  # noqa: E402
from sealedlore.gui.main_window import MainWindow  # noqa: E402
from sealedlore.gui.plot_editor_pages import OpeningPage  # noqa: E402
from sealedlore.gui.start_dialog import StartDialog  # noqa: E402
from sealedlore.storage.repository import save_story_bundle  # noqa: E402
from sealedlore.storage.scenario import bundle_from_scenario  # noqa: E402
from tests.test_start_places import PLOT  # noqa: E402


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def ticked(page: OpeningPage) -> list[str]:
    items = [page.starts.item(i) for i in range(page.starts.count())]
    return [i.data(Qt.UserRole) for i in items if i.checkState() == Qt.Checked]


def test_the_opening_page_offers_the_places_ticked_as_the_file_says(app):
    document = read_plot_document(PLOT).document
    page = OpeningPage()
    page.load(document, document)
    assert page.choose_start.isChecked() and not page.location.isEnabled()
    assert page._form.isRowVisible(page.starts)
    assert sorted(ticked(page)) == ["The cabin", "The camp", "The farmhouse"]
    # A hidden place is nowhere the story can begin.
    names = [page.starts.item(i).data(Qt.UserRole) for i in range(page.starts.count())]
    assert "The bandit camp" not in names
    farm = next(
        page.starts.item(i)
        for i in range(page.starts.count())
        if page.starts.item(i).data(Qt.UserRole) == "The farmhouse"
    )
    farm.setCheckState(Qt.Unchecked)
    page._store()
    assert document.opening.location == "one of The cabin, The camp"
    page.choose_start.setChecked(False)
    page.location.setText("A crossroads")
    page._store()
    assert document.opening.location == "A crossroads"
    assert not page._form.isRowVisible(page.starts)


def test_start_offers_where_to_begin_with_what_each_place_is(app):
    bundle = bundle_from_scenario(parse_plot_markdown(PLOT).scenario)
    entries = {e.id: e for e in bundle.lore}
    starts = [entries[i] for i in bundle.story.setup.start_places]
    dialog = StartDialog(bundle.story, bundle.cast, start_places=starts)
    try:
        assert dialog.begin_at is not None and dialog.begin_at.count() == 3
        assert dialog.begin_about.text().startswith("A log cabin up a mountain")
        dialog.begin_at.setCurrentIndex(1)
        assert dialog.begin_about.text() == "Tonight's camp: every night a new one."
        assert entries[dialog.start_place()].title == "The camp"
    finally:
        dialog.deleteLater()


def test_a_story_with_no_choice_asks_nothing(app):
    bundle = bundle_from_scenario(
        parse_plot_markdown(PLOT.replace(", The camp or The farmhouse", "")).scenario
    )
    dialog = StartDialog(bundle.story, bundle.cast)
    try:
        assert dialog.begin_at is None and dialog.start_place() is None
    finally:
        dialog.deleteLater()


def test_starting_begins_where_chosen(app, tmp_path: Path, monkeypatch):
    bundle = bundle_from_scenario(parse_plot_markdown(PLOT).scenario)
    save_story_bundle(bundle, root=tmp_path)
    window = MainWindow(root=tmp_path, use_mock=True)
    try:
        window.open_story(bundle.story.id)
        session = window.session

        def start(dialog) -> int:
            dialog.begin_at.setCurrentIndex(dialog.begin_at.findText("The farmhouse"))
            return StartDialog.Accepted

        monkeypatch.setattr(StartDialog, "exec", start)
        monkeypatch.setattr(session, "begin", lambda held: iter(()))
        window.start_story()
        assert session.story.setup.starting_scene.location == "The farmhouse"
        assert session.story.plot.start_place == "The farmhouse"
        assert "The cabin" not in [e.title for e in session.visible_lore()]
    finally:
        window.close()


def test_changing_opening_notes_keeps_the_authors_default_and_choice_order(app):
    location = "one of the FARMHOUSE or The cabin"
    document = read_plot_document(
        PLOT.replace("one of The cabin, The camp or The farmhouse", location)
    ).document
    page = OpeningPage()
    page.load(document, document)
    page.notes.setPlainText("Morning comes.")
    assert document.opening.location == location
    assert set(ticked(page)) == {"The farmhouse", "The cabin"}
    camp = next(
        page.starts.item(i)
        for i in range(page.starts.count())
        if page.starts.item(i).data(Qt.UserRole) == "The camp"
    )
    camp.setCheckState(Qt.Checked)
    assert document.opening.location == "one of The farmhouse, The cabin, The camp"


def test_picture_offer_follows_the_selected_start(app):
    bundle = bundle_from_scenario(parse_plot_markdown(PLOT).scenario)
    places = [e for e in bundle.lore if e.id in bundle.story.setup.start_places]
    dialog = StartDialog(
        bundle.story,
        bundle.cast,
        start_places=places,
        without_pictures=([], [places[0], places[2]]),
    )
    assert places[0].title in dialog.pictures.toolTip()
    assert places[2].title not in dialog.pictures.toolTip()
    dialog.begin_at.setCurrentIndex(1)
    assert dialog.pictures.isHidden()
    dialog.begin_at.setCurrentIndex(2)
    assert places[2].title in dialog.pictures.toolTip()
