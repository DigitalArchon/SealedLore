"""What a story that begins at one of its offered starts can no longer reach
(engine/start_reach.py): the chains play leaves out, the notes the importer
and the plot editor give per start."""

from __future__ import annotations

import os

import pytest

from sealedlore.engine.chronicle import initial_chronicle, waiting_on_events
from sealedlore.engine.plot_md import parse_plot_markdown, start_lines
from sealedlore.engine.start_reach import reach, start_reports, without_start_places
from sealedlore.storage.scenario import bundle_from_scenario
from tests.test_start_places import PLOT as BASE

PLOT = (
    BASE.replace(
        "## The survivor\n- role: player\n",
        "## The survivor\n- role: player\n\n## Kess\n- role: storyteller\n- hidden: yes\n\n"
        "A farmhand.\n",
    ).replace("- warned: no (yes, no)", "- warned: no (yes, no)\n- barn: standing (standing, ash)")
    + """
## The barn burns
- at: The farmhouse
- brings: Kess
- sets: barn = ash
- tell: The old barn catches fire.

## A stranger at the door
- tell: Someone knocks.

### At the cabin
- at: The cabin
- tell: Snow falls from the knocker.

### At the farmhouse
- at: The farmhouse
- tell: The dog barks.

## Ashes
- requires: barn = ash
- tell: Ash drifts on the wind.

# Timeline

## Smoke on the horizon
- when: day 2 to 3
- must happen: yes
- requires: The barn burns happened
- tell: Smoke rises in the north.
"""
)


def scenario():
    parsed = parse_plot_markdown(PLOT)
    assert parsed.ok, [p.message for p in parsed.problems if p.error]
    return parsed.scenario


def titles(plot):
    return [event.title for event in plot.events]


def test_a_start_set_aside_takes_its_events_and_what_needs_them():
    plot = scenario().plot
    found = reach(plot, {"The farmhouse"})
    lost = {item.title: item.why for item in found.events}
    assert lost == {
        "The barn burns": "happens at The farmhouse",
        "Smoke on the horizon": "needs The barn burns to have happened",
    }
    # Another way it can go is left.
    assert [item.title for item in found.ways] == ["A stranger at the door / At the farmhouse"]


def test_a_fact_only_lost_events_set_is_reported_not_left_out_of_play():
    plot = scenario().plot
    assert "Ashes" not in {i.title for i in reach(plot, {"The farmhouse"}).events}
    found = reach(plot, {"The farmhouse"}, facts=True)
    assert "Ashes" in {i.title for i in found.events}


def test_a_watched_fact_can_still_change():
    text = PLOT.replace(
        "- barn: standing (standing, ash)", "- barn: standing (standing, ash) [watch]"
    )
    plot = parse_plot_markdown(text).scenario.plot
    assert "Ashes" not in {i.title for i in reach(plot, {"The farmhouse"}, facts=True).events}


def test_play_leaves_out_the_whole_chain_so_nothing_waits_for_good():
    story = bundle_from_scenario(scenario())
    cabin = next(e.id for e in story.lore if e.title == "The cabin")
    story.story.setup.start_place_id = cabin
    in_play = without_start_places(story.story.plot, story.story.setup.starts_set_aside())
    assert "The barn burns" not in titles(in_play)
    # It used to stay in play, waiting on an event nothing would ever settle.
    assert "Smoke on the horizon" not in titles(in_play)
    stranger = next(e for e in in_play.events if e.title == "A stranger at the door")
    assert [way.title for way in stranger.variants] == ["At the cabin"]
    chronicle = initial_chronicle(in_play)
    assert not any(waiting_on_events(event.requires, chronicle) for event in in_play.events)


def test_beginning_at_the_place_itself_loses_nothing_of_it():
    story = bundle_from_scenario(scenario())
    farm = next(e.id for e in story.lore if e.title == "The farmhouse")
    story.story.setup.start_place_id = farm
    in_play = without_start_places(story.story.plot, story.story.setup.starts_set_aside())
    assert {"The barn burns", "Smoke on the horizon"} <= set(titles(in_play))


def test_each_start_is_told_what_it_loses():
    found = scenario()
    lore = {e.id: e.title for e in found.lore}
    starts = [(i, lore[i]) for i in found.start_places]
    hidden = {c.id: c.name for c in found.cast if c.plot_hidden}
    reports = {r.title: r.lost for r in start_reports(found.plot, starts, hidden)}
    assert reports["The farmhouse"] == [
        "A stranger at the door / At the cabin can't go that way: it happens at The cabin."
    ]
    assert "Kess is never brought in." in reports["The cabin"]
    assert (
        "Ashes can't happen: it needs barn = ash, which nothing left can set."
        in (reports["The camp"])
    )


def test_the_importer_notes_what_each_start_loses_and_an_opening_that_names_one():
    text = PLOT.replace(
        "- location: one of The cabin, The camp or The farmhouse",
        "- location: one of The cabin, The camp or The farmhouse\n\n"
        "You wake in the cabin, snow at the door.",
    )
    parsed = parse_plot_markdown(text)
    notes = [p.message for p in parsed.problems if not p.error]
    assert any(n.startswith("Beginning at The cabin: The barn burns can't happen") for n in notes)
    assert any(n.startswith("The opening names The cabin") for n in notes)
    assert all(
        p.line == 9 for p in parsed.problems if p.message.startswith(("Beginning", "The op"))
    )


def test_a_story_whose_starts_lose_nothing_says_nothing():
    assert start_lines(parse_plot_markdown(BASE).scenario) == []


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def test_the_opening_page_shows_what_each_start_loses():
    pytest.importorskip("PySide6")
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from sealedlore.engine.plot_file import read_plot_document
    from sealedlore.gui.plot_editor import HEADER, OPENING, PlotEditorWindow

    _app = QApplication.instance() or QApplication([])
    document = read_plot_document(PLOT).document
    editor = PlotEditorWindow()
    editor.load_document(document, path=None)
    editor._select((HEADER, OPENING, -1))
    page = editor.pages.currentWidget()
    shown = page.start_report.text()
    assert "<b>Beginning at The cabin:</b>" in shown
    assert ">The barn burns</a> can't happen: it happens at The farmhouse." in shown
    assert page._form.isRowVisible(page.start_report)
    # Untick the farmhouse: nothing needs a start set aside any more but the stranger's way.
    item = next(
        page.starts.item(i)
        for i in range(page.starts.count())
        if page.starts.item(i).data(Qt.UserRole) == "The farmhouse"
    )
    item.setCheckState(Qt.Unchecked)
    editor.check_now()
    assert "The barn burns" not in page.start_report.text()
    page.choose_start.setChecked(False)
    assert not page._form.isRowVisible(page.start_report)


def test_a_fact_cannot_unlock_itself_after_the_only_other_setter_is_lost():
    text = PLOT.replace("## Ashes\n", "## Ashes\n- sets: barn = ash\n")
    plot = parse_plot_markdown(text).scenario.plot
    assert "Ashes" in {e.title for e in reach(plot, {"The farmhouse"}, facts=True).events}
    assert "Ashes" not in {e.title for e in reach(plot, {"The cabin"}, facts=True).events}


def test_a_lost_item_in_the_opening_report_opens_its_page():
    pytest.importorskip("PySide6")
    import re

    from PySide6.QtWidgets import QApplication

    from sealedlore.engine.plot_file import CHARACTER, EVENT, read_plot_document
    from sealedlore.gui.plot_editor import HEADER, OPENING, PlotEditorWindow

    _app = QApplication.instance() or QApplication([])
    document = read_plot_document(PLOT).document
    editor = PlotEditorWindow()
    editor.load_document(document, path=None)
    editor._select((HEADER, OPENING, -1))
    report = editor.pages.currentWidget().start_report
    links = dict(
        (name, href) for href, name in re.findall(r'<a href="(\d+)">([^<]+)</a>', report.text())
    )
    events = [e.title for e in document.events]
    report.linkActivated.emit(links["Smoke on the horizon"])
    assert editor.current_ref() == (EVENT, events.index("Smoke on the horizon"), -1)
    stranger = events.index("A stranger at the door")
    way = [v.title for v in document.events[stranger].variants].index("At the cabin")
    report.linkActivated.emit(links["A stranger at the door / At the cabin"])
    assert editor.current_ref() == (EVENT, stranger, way)
    report.linkActivated.emit(links["Kess"])
    kess = [c.name for c in document.characters].index("Kess")
    assert editor.current_ref() == (CHARACTER, kess, -1)


def test_words_from_the_plot_are_shown_as_text_in_the_report():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from sealedlore.engine.plot_file import read_plot_document
    from sealedlore.gui.plot_editor import HEADER, OPENING, PlotEditorWindow

    _app = QApplication.instance() or QApplication([])
    text = PLOT.replace("## The barn burns", "## The <b>barn</b> & burns").replace(
        "requires: The barn burns happened", "requires: The <b>barn</b> & burns happened"
    )
    editor = PlotEditorWindow()
    editor.load_document(read_plot_document(text).document, path=None)
    editor._select((HEADER, OPENING, -1))
    shown = editor.pages.currentWidget().start_report.text()
    assert "The &lt;b&gt;barn&lt;/b&gt; &amp; burns</a>" in shown and "<b>barn</b>" not in shown


def test_an_event_lost_every_way_says_it_once():
    found = scenario()
    lore = {e.id: e.title for e in found.lore}
    starts = [(i, lore[i]) for i in found.start_places]
    camp = next(r for r in start_reports(found.plot, starts, {}) if r.title == "The camp")
    assert (
        "A stranger at the door can't happen: it happens at The cabin or The farmhouse."
        in camp.lost
    )


def test_with_an_error_elsewhere_the_report_says_what_was_checked():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from sealedlore.engine.plot_file import read_plot_document
    from sealedlore.gui.plot_editor import (
        HEADER,
        NOTHING_LOST,
        NOTHING_LOST_BUT_ERRORS,
        OPENING,
        PlotEditorWindow,
    )

    _app = QApplication.instance() or QApplication([])
    # Starts that lose nothing, and an error in an event far from them.
    text = BASE + "\n## Broken\n- requires: nonsense here\n- tell: Never.\n"
    editor = PlotEditorWindow()
    editor.load_document(read_plot_document(text).document, path=None)
    assert any(p.error for p in editor.problems)
    editor._select((HEADER, OPENING, -1))
    report = editor.pages.currentWidget().start_report
    assert report.text() == NOTHING_LOST_BUT_ERRORS
    editor.document.events = [e for e in editor.document.events if e.title != "Broken"]
    editor.check_now()
    assert not any(p.error for p in editor.problems)
    assert report.text() == NOTHING_LOST
