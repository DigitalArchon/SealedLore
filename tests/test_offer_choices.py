"""Choices after each passage (Setup → About): a story's own, off by default;
fetched in the background once a passage is in, shown over the box, one
click into the box, nothing sent for the author."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from sealedlore.gui.choices_row import SHOWN_CHARS, ChoicesRow  # noqa: E402
from sealedlore.gui.main_window import MainWindow  # noqa: E402
from sealedlore.gui.setup_dialog import OFFER_CHOICES_LABEL, SetupDialog  # noqa: E402
from sealedlore.models.story import StoryDefaults  # noqa: E402
from tests.test_background_queue import _send, _window, wait_for  # noqa: E402

OPTIONS = [
    '"Who else knows about this door?" I ask.',
    "I lift the lantern and go down the first three steps.",
    "I say nothing, and listen.",
]


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def offering(tmp_path: Path, story, cast, replies: list[str]) -> MainWindow:
    window = _window(tmp_path, story, cast, replies)
    window.session.story.defaults.offer_choices = True
    return window


def test_it_is_off_unless_a_story_asks_for_it():
    assert StoryDefaults().offer_choices is False


def test_after_a_passage_the_choices_come_and_one_goes_into_the_box_unsent(
    app, tmp_path: Path, story, cast
):
    window = offering(tmp_path, story, cast, ["The door gives.", "{}", json.dumps(OPTIONS)])
    session, composer = window.session, window.composer
    _send(window, "I put my shoulder to the door.")
    wait_for(app, lambda: composer.choices.options() == OPTIONS and not window._busy)
    assert not composer.choices.isHidden()
    # Asked of the story model: the turn, its scene read, then the choices.
    assert len(window._provider.requests) == 3
    nodes = len(session.nodes)
    composer.choices.buttons[1].click()
    assert composer.input.toPlainText() == OPTIONS[1]
    # Another choice over one just taken: replaced, nothing asked.
    composer.choices.buttons[2].click()
    assert composer.input.toPlainText() == OPTIONS[2]
    assert len(session.nodes) == nodes and len(window._provider.requests) == 3
    # Sending clears them: the next passage brings its own.
    window.send_turn()
    assert composer.choices.isHidden() and composer.choices.options() == []
    wait_for(app, lambda: not window._busy)
    window.close()


def test_the_box_stays_open_while_they_are_fetched(app, tmp_path: Path, story, cast, monkeypatch):
    window = offering(tmp_path, story, cast, ["The door gives.", "{}", json.dumps(OPTIONS)])
    started: list[bool] = []
    real = window._offer_choices

    seen: list[tuple] = []

    def offer() -> None:
        real()
        started.append(window._busy)
        seen.append((window._background, window.composer.input.isEnabled(), window._can_queue()))

    monkeypatch.setattr(window, "_offer_choices", offer)
    _send(window, "I put my shoulder to the door.")
    wait_for(app, lambda: started and not window._busy)
    assert started == [True]
    # The author may type while the choices are fetched, and a turn sent
    # then waits for them as for a passage's reads.
    assert seen == [(True, True, True)]
    window.close()


def test_a_story_that_doesnt_offer_them_asks_nothing_more(app, tmp_path: Path, story, cast):
    window = _window(tmp_path, story, cast, ["The door gives.", "{}", json.dumps(OPTIONS)])
    _send(window, "I put my shoulder to the door.")
    wait_for(app, lambda: not window._busy)
    app.processEvents()
    assert len(window._provider.requests) == 2
    assert window.composer.choices.isHidden()
    window.close()


def test_a_reply_that_cant_be_read_shows_nothing_and_opens_no_dialog(
    app, tmp_path: Path, story, cast, monkeypatch
):
    window = offering(tmp_path, story, cast, ["The door gives.", "{}", "I'd rather not."])
    warned: list[str] = []
    monkeypatch.setattr(window, "_warn_plain", lambda title, text: warned.append(title))
    _send(window, "I put my shoulder to the door.")
    wait_for(app, lambda: len(window._provider.requests) == 3 and not window._busy)
    app.processEvents()
    assert window.composer.choices.isHidden() and warned == []
    assert "Offering choices failed" in window.statusBar().currentMessage()
    window.close()


def test_setup_turns_it_on_for_the_story(app, tmp_path: Path, story, cast):
    window = _window(tmp_path, story, cast, [])
    dialog = SetupDialog(window.session.story, window.session.cast)
    assert (
        dialog.offer_choices.text() == OFFER_CHOICES_LABEL and not dialog.offer_choices.isChecked()
    )
    dialog.offer_choices.setChecked(True)
    edited = window.session.story.model_copy(deep=True)
    dialog._write(edited)
    assert edited.defaults.offer_choices is True
    dialog.deleteLater()
    window.close()


def test_a_long_choice_shows_its_start_and_is_taken_whole(app):
    row = ChoicesRow()
    long = "I " + "walk on, " * 40 + "and stop."
    row.set_choices([long, "  ", "I wait."])
    assert row.options() == [long, "I wait."]
    shown = row.buttons[0].text()
    assert len(shown) <= SHOWN_CHARS and shown.endswith("…") and row.buttons[0].toolTip() == long
    taken: list[str] = []
    row.chosen.connect(taken.append)
    row.buttons[0].click()
    assert taken == [long]
    row.dismiss.click()
    assert row.isHidden() and row.options() == []
