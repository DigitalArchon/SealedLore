"""What a review by kind of fault found (Dec 30 2026), in the window: each
fails on 80d55912 but where it says it is a guard."""

from __future__ import annotations

import json
import os
import threading

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QMessageBox

import sealedlore.gui.window_private as window_private
from tests.conftest import hold_replies
from tests.test_private_gui import MARKER, app, wait_for  # noqa: F401 - app is a fixture
from tests.test_private_gui import send as private_send
from tests.test_private_gui import window as scene  # noqa: F401 - a fixture

# --- Ctrl+S never saves beside a job that has the story ------------------------------------


def test_ctrl_s_waits_for_the_job_that_has_the_story(app, scene, monkeypatch):  # noqa: F811
    """Every other save in the window waits while a job has the story; Ctrl+S
    saved beside it. On the first turn of a memory-only scene that put the
    turn on the disk (tests/test_review_3_6_kinds.py has the save's own half)."""
    window = scene
    let_go = hold_replies(window._provider, starting="The")
    here = threading.get_ident()
    beside: list[bool] = []
    after: list[bool] = []
    real = window.session.save

    def save():
        if threading.get_ident() == here:
            (beside if window._story_in_use() else after).append(True)
        return real()

    monkeypatch.setattr(window.session, "save", save)
    window.composer.input.setPlainText("I look around.")
    window.send_turn()
    wait_for(app, lambda: window._busy)
    window.save_story()
    assert not beside
    was = len(after)
    let_go.set()
    wait_for(app, lambda: not window._busy)
    # What Ctrl+S asked for is done once the job has given the story back.
    wait_for(app, lambda: len(after) > was)
    assert not beside


# --- what a private scene's model offered goes with the scene ------------------------------

OPTIONS = [f"I whisper {MARKER} once more.", "I say nothing, and listen."]


class Approve:
    """The summary dialog, answered: approved as written."""

    APPROVE, AGAIN, BACK, DISCARD = "approve", "again", "back", "discard"

    def __init__(self, summary, parent=None, *, note=None, chat=False):
        self.choice = self.APPROVE

    def exec(self):
        return 1

    def text(self):
        return "They spoke in private and agreed to meet at dawn."

    def deleteLater(self):  # noqa: N802 - the window frees its dialogs
        pass


def test_choices_offered_in_a_private_scene_go_when_it_ends(app, scene, monkeypatch):  # noqa: F811
    """With Offer choices on, the choices a private scene's model wrote stayed
    over the box after the scene: a click and Send took its words to the
    story's own model and, from a memory-only scene, to the disk."""
    window = scene
    window.session.story.defaults.offer_choices = True
    window.composer.private_toggle.click()
    window.private_mock.responses = ["A private reply.", json.dumps(OPTIONS)]
    private_send(app, window, "I lean close.")
    wait_for(app, lambda: window.composer.choices.options() == OPTIONS and not window._busy)
    monkeypatch.setattr(window_private, "PrivateSummaryDialog", Approve)
    window.private_mock.responses = ["They spoke in private."]
    window.composer.private_toggle.click()  # end the scene: the summary job runs
    wait_for(app, lambda: not window._busy and not window.session.in_private)
    # (What the scene leaves goes once its summary is in, a moment after.)
    wait_for(app, lambda: window.composer.choices.options() == [], timeout=5)
    assert window.composer.choices.isHidden()


def test_choices_asked_in_a_scene_that_has_ended_are_not_shown(app, scene, monkeypatch):  # noqa: F811
    """A scene ended with nothing carried over leaves the story on the same
    message, which was all that was looked at before the choices were shown."""
    window = scene
    window.session.story.defaults.offer_choices = True
    window.composer.private_toggle.click()
    window.private_mock.responses = ["A private reply."]
    asked: list = []
    monkeypatch.setattr(window, "_choices_due", lambda result: False)
    private_send(app, window, "I lean close.")
    monkeypatch.setattr(window, "_start_suggesting", lambda done, **how: asked.append(done))
    window._offer_choices()  # asked in the scene ...
    assert len(asked) == 1
    leaf = window.session.story.active_leaf_id
    for _event in window.session.close_private(""):  # ... which ends with no summary
        pass
    assert window.session.story.active_leaf_id == leaf and not window.session.in_private
    asked[0](OPTIONS)
    assert window.composer.choices.options() == []


# --- a private scene begun in a story that is already on the phones ------------------------


@pytest.mark.parametrize(
    ("answer", "begun", "shared"),
    [
        (QMessageBox.Yes, True, True),
        (QMessageBox.No, True, False),
        (QMessageBox.Cancel, False, True),
    ],
)
def test_a_private_scene_in_a_story_on_the_phones_is_asked_about_first(  # noqa: PLR0913
    app,  # noqa: F811
    scene,  # noqa: F811
    monkeypatch,
    answer,
    begun,
    shared,
):
    """ "Share something private?" was asked only when a story that already
    held something private was shared. Shared first, a story's first private
    scene, a memory-only one too, went to every phone as it was written."""
    window = scene
    story_id = window.session.story.id
    window.phone_share(story_id, True)
    asked: list[str] = []

    def question(_parent, title, text, *_buttons):
        asked.append(f"{title} {text}")
        return answer

    monkeypatch.setattr(QMessageBox, "question", question)
    window.composer.private_toggle.click()
    assert len(asked) == 1 and "phones" in asked[0]
    assert window.session.in_private is begun
    assert window.phone_shared(story_id) is shared
    assert window.composer.private_toggle.isChecked() is begun


def test_a_story_not_on_the_phones_or_asked_about_before_begins_its_scene_unasked(
    app,  # noqa: F811
    scene,  # noqa: F811
):
    """A guard: no question where there is nothing new to ask. (An unanswered
    box fails a test: conftest.)"""
    window = scene
    window.composer.private_toggle.click()  # not shared
    assert window.session.in_private
    private_send(app, window, "I lean close.")
    for _event in window.session.close_private("They spoke in private."):
        pass
    window._after_private_ended("ended")
    # Shared now, holding a scene: that is when it was asked about.
    window.config.phone.shared_stories = [window.session.story.id]
    window.composer.private_toggle.click()
    assert window.session.in_private
