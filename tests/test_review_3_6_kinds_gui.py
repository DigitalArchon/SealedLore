"""What a review by kind of fault found (Dec 30 2026), in the window: each
fails on 80d55912 but where it says it is a guard."""

from __future__ import annotations

import json
import os
import threading

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QThread
from PySide6.QtWidgets import QMessageBox

import sealedlore.gui.main_window as window_module
import sealedlore.gui.window_private as window_private
from sealedlore.gui.setup_dialog import STILL_WORKING, SetupDialog
from sealedlore.gui.story_suggestions_dialog import STORY_BUSY, StorySuggestionsDialog
from sealedlore.models.character import Character
from sealedlore.models.image import ImageRef
from sealedlore.models.route import ModelRoute
from sealedlore.models.story import Story
from sealedlore.models.story_suggestion import StorySuggestion
from sealedlore.storage.repository import StoryBundle, load_story_bundle
from tests.conftest import hold_replies
from tests.test_background_queue import _send, _window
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


# --- closing: what waits behind a question never goes behind it ----------------------------

QUEUED = "The turn that waits."
CHOICES = ['"Who else knows?" I ask.', "I go down the first three steps."]


def with_a_turn_waiting(app, tmp_path, story, cast):  # noqa: F811
    """A window whose turn waits behind the reads of the one before; the reads, held."""
    window = _window(tmp_path, story, cast, ["The yard is quiet.", "{}", "Up.", "{}"])
    window.show()
    reads = hold_replies(window._provider)
    _send(window, "I go up.")
    wait_for(app, lambda: window._background)
    _send(window, QUEUED)
    assert window._queued is not None
    return window, reads


def reads_end(app, window, reads) -> None:  # noqa: F811
    """Inside a question's own event loop: the reads end, and whatever
    waited for them has had its chance to go."""
    reads.set()
    wait_for(app, lambda: not window._busy)
    for _ in range(20):
        app.processEvents()


def answers(monkeypatch, asked: list[str], wanted: str) -> None:
    """The window's own boxes, answered with the button that says `wanted`."""

    def exec_(box) -> int:
        asked.append(box.text())
        next(b for b in box.buttons() if wanted in b.text()).click()
        return 0

    monkeypatch.setattr(QMessageBox, "exec", exec_)


def test_the_plot_editors_question_at_closing_holds_the_turn_that_waits(
    app,  # noqa: F811
    tmp_path,
    story,
    cast,
    monkeypatch,
):
    """Closing with the plot editor changed, its "Save the changes first?"
    came before the window knew it was being closed: the turn that waited was
    sent behind it, paid for and saved, and "A turn is still waiting. Close
    anyway and lose it?" was never asked."""
    window, reads = with_a_turn_waiting(app, tmp_path, story, cast)
    window._show_plot_editor()
    window._plot_editor.document.title = "A plot being written"
    window._plot_editor._set_modified(True)
    asked: list[str] = []

    def editors_question(_parent, title, *_rest):
        asked.append(title)
        reads_end(app, window, reads)
        return QMessageBox.Discard

    monkeypatch.setattr(QMessageBox, "question", editors_question)
    answers(monkeypatch, asked, "lose it")
    provider = window._provider
    window.close()
    wait_for(app, lambda: not window.isVisible())
    assert asked == [
        "Unsaved changes",
        "A turn is still waiting to be sent. Close anyway and lose it?",
    ]
    assert len(provider.requests) == 2
    saved = load_story_bundle(story.id, root=tmp_path)
    assert [node.content for node in saved.nodes] == ["I go up.", "The yard is quiet."]


def test_a_turn_agreed_lost_is_back_in_the_box_when_the_window_stays_after_all(
    app,  # noqa: F811
    tmp_path,
    story,
    cast,
    monkeypatch,
):
    """ "Close and lose it", then a later question called the close off. With
    the reads over by then, the turn the author had just agreed to lose was
    sent, and paid for."""
    window, reads = with_a_turn_waiting(app, tmp_path, story, cast)
    asked: list[str] = []

    def exec_(box) -> int:
        asked.append(box.text())
        reads_end(app, window, reads)
        next(b for b in box.buttons() if "lose it" in b.text()).click()
        return 0

    monkeypatch.setattr(QMessageBox, "exec", exec_)
    monkeypatch.setattr(window, "_private_may_close", lambda: False)  # a later one: stay
    window.close()
    assert window.isVisible() and len(asked) == 1
    for _ in range(20):
        app.processEvents()
    assert window._queued is None and not window._busy
    assert window.composer.input.toPlainText() == QUEUED
    assert len(window._provider.requests) == 2
    monkeypatch.undo()
    window.composer.input.clear()
    window.close()


def test_a_turn_agreed_lost_is_not_gone_when_the_job_stops_and_the_window_stays(
    app,  # noqa: F811
    tmp_path,
    story,
    cast,
    monkeypatch,
):
    """With the reads still running, the turn was thrown away before the job
    was stopped: when what couldn't be saved then kept the window open, it
    was in neither the story nor the box."""
    window, _reads = with_a_turn_waiting(app, tmp_path, story, cast)
    asked: list[str] = []
    answers(monkeypatch, asked, "lose it")
    monkeypatch.setattr(window, "_unsaved_allows_close", lambda: False)  # then: stay
    window.close()
    wait_for(app, lambda: not window._busy)
    for _ in range(20):
        app.processEvents()
    assert window.isVisible() and len(asked) == 1
    assert window._queued is None
    assert window.composer.input.toPlainText() == QUEUED
    monkeypatch.undo()
    window.composer.input.clear()
    window.close()


@pytest.mark.parametrize("stay", [True, False])
def test_choices_arent_asked_for_behind_a_question_of_closing(
    app,  # noqa: F811
    tmp_path,
    story,
    cast,
    monkeypatch,
    stay,
):
    """With Offer choices on, the reads ending under a question of closing
    set the choices going: the story's whole prompt sent, and paid for, for
    choices the author answering "close" never saw."""
    window = _window(tmp_path, story, cast, ["The door gives.", "{}", json.dumps(CHOICES)])
    window.session.story.defaults.offer_choices = True
    window.show()
    reads = hold_replies(window._provider)
    _send(window, "I put my shoulder to the door.")
    wait_for(app, lambda: window._background)
    sent: list[int] = []

    def a_question() -> bool:
        reads_end(app, window, reads)
        sent.append(len(window._provider.requests))
        return not stay

    monkeypatch.setattr(window, "_private_may_close", a_question)
    provider = window._provider
    window.close()
    assert sent == [2]  # the turn and its read: nothing more behind the question
    if stay:
        # The window stays: they come now.
        wait_for(app, lambda: window.composer.choices.options() == CHOICES and not window._busy)
        monkeypatch.undo()
        window.close()
    else:
        wait_for(app, lambda: not window.isVisible())
        assert len(provider.requests) == 2


def test_the_wait_to_let_go_of_a_stopping_job_is_for_that_job_alone(
    app,  # noqa: F811
    tmp_path,
    story,
    cast,
):
    """The timer set as a close stops a job read whatever job was running
    when it fired: the close called off and another turn sent and closed on
    within three seconds, the first timer let go of the second job at once."""
    window = _window(tmp_path, story, cast, ["The yard is quiet.", "{}"])
    window.show()
    reads = hold_replies(window._provider)
    _send(window, "I go up.")
    wait_for(app, lambda: window._background)
    window._close_when_idle = True  # as a close that is waiting for this job
    window._let_go_of_job(QThread())  # the timer of an earlier job, firing now
    assert not window._job_let_go
    window._close_when_idle = False
    reads.set()
    wait_for(app, lambda: not window._busy)
    window.close()


# --- smaller things under a dialog -----------------------------------------------------------


def test_keys_read_after_unlock_wait_for_a_dialogs_own_call(app, scene, monkeypatch):  # noqa: F811
    """Once the keychain's keys were read, the provider was made again as
    soon as no job ran: under a dialog whose own thread was using it (a
    picture's prompt, a draft), whose call was cut off and may have been paid."""
    window = scene
    before = window._provider
    later: list = []
    monkeypatch.setattr(
        window_module.QTimer, "singleShot", lambda _ms, _owner, call: later.append(call)
    )
    monkeypatch.setattr(window, "_story_in_use", lambda session=None: True)
    window._keys_renewed()
    assert window._provider is before and len(later) == 1  # looked at again shortly
    monkeypatch.setattr(window, "_story_in_use", lambda session=None: False)
    window._keys_renewed()
    assert window._provider is not before


def test_a_suggestion_clicked_while_the_story_is_busy_says_so(app, scene):  # noqa: F811
    """The dialog can stand open over a job. Apply then did nothing without a
    word, and Not this said "Turned down" of a suggestion still waiting."""
    window = scene
    waiting = StorySuggestion(kind="lore_new", title="The Ford", content="Shallow.")
    window.session.story.story_suggestions.append(waiting)
    window._busy = True
    try:
        assert window._apply_story_suggestion(waiting, {}) == STORY_BUSY
        assert window._decline_story_suggestion(waiting) is False
    finally:
        window._busy = False
    assert window.session.story.story_suggestions == [waiting]
    assert window._decline_story_suggestion(waiting) is True
    assert window.session.story.story_suggestions == []

    dialog = StorySuggestionsDialog(
        lambda: [waiting],
        current=lambda s: "",
        apply=lambda s, v: STORY_BUSY,
        decline=lambda s: False,
        look_over=None,
    )
    dialog.set_busy(True)
    dialog.refresh()  # as after a job's end: the cards are made anew
    assert not dialog.cards[0].apply_button.isEnabled()
    dialog.set_busy(False)
    dialog.cards[0].decline_button.click()
    assert dialog.said.text() == STORY_BUSY
    dialog.deleteLater()


def test_what_follows_a_job_waits_for_its_failure_to_be_answered(app, scene, monkeypatch):  # noqa: F811
    """What a job's starter wanted done afterwards ran under that job's
    failure box: the Start dialog came up over "Writing the plot failed"."""
    window = scene
    ran: list[bool] = []
    seen: list[bool] = []

    def box(_title, _text) -> None:
        window._after_said(lambda: ran.append(True))  # what the starter wanted next
        for _ in range(40):  # the box is up, and its own loop runs
            app.processEvents()
        seen.append(bool(ran))

    monkeypatch.setattr(window, "_warn_plain", box)
    window._failed = "the endpoint said no"
    window._say_failed(False)
    assert seen == [False]
    wait_for(app, lambda: ran == [True], timeout=5)


def test_setup_saves_nothing_while_a_thread_still_has_the_story(app, scene, monkeypatch):  # noqa: F811
    """A job started from Setup that a Stop hasn't ended has its progress put
    away after three seconds: Save was live again, and wrote into the story
    the job's thread was still working on."""
    story = scene.session.story
    title = story.title
    in_use = [True]
    dialog = SetupDialog(story, scene.session.cast, texts=scene.session.texts, in_use=in_use.pop)
    dialog.title.setText("Another title")
    said: list[str] = []
    monkeypatch.setattr(QMessageBox, "information", lambda _p, _t, text: said.append(text))
    dialog._save()
    assert said == [STILL_WORKING] and story.title == title
    assert dialog.result() != SetupDialog.Accepted
    in_use.append(False)
    dialog._save()
    assert story.title == "Another title" and dialog.result() == SetupDialog.Accepted
    dialog.deleteLater()


# --- what an import leaves out, nothing points at -------------------------------------------

UNREADABLE_GIF = b"GIF89a" + bytes(40)  # a picture by its first bytes, and nothing Qt can draw


def test_a_picture_an_import_leaves_out_is_named_by_nothing_and_said(app, scene):  # noqa: F811
    """A picture nothing can clean of its hidden data is left out of an
    imported scenario or backup. The card, the background and the record
    that named it went on naming a file that wasn't there, and nothing was
    said."""
    story = Story(title="Imported", background_image="images/background.gif")
    owner = Character(
        name="Marcus Hale", reference_images=[ImageRef(id="r1", file="images/refs/marcus.gif")]
    )
    bundle = StoryBundle(story=story, cast=[owner])
    bundle.pending_files = {
        "images/refs/marcus.gif": UNREADABLE_GIF,
        "images/background.gif": UNREADABLE_GIF,
    }
    said = scene._cleaned_of_hidden_data(bundle)
    assert bundle.pending_files == {}
    assert owner.reference_images == [] and story.background_image is None
    assert said == ["2 pictures in it couldn't have their hidden data removed and were left out."]


def test_a_video_list_that_cant_be_read_raises_nothing_as_a_poster_arrives(app, scene):  # noqa: F811
    """A guard for a slot: with videos.json damaged, a video's first frame
    arriving raised out of the window's handler."""

    class Unreadable:
        def videos(self):
            raise ValueError("videos.json can't be read")

    scene._on_frames(scene.session.story.id, Unreadable(), "v1", b"first", b"last", 2.0)


# --- what readers of the fixes found, in the window -----------------------------------------


def test_a_route_chosen_for_the_storys_own_model_waits_for_a_job_too(app, scene, monkeypatch):  # noqa: F811
    """Ctrl+S was made to wait for a job that has the story, and a host
    chosen in Help → Model trouble for a side model with it; for the
    storyteller's own model it still saved beside the job."""
    window = scene
    window.session.story.defaults.main_model = "some/model-of-its-own"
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
    route = ModelRoute(priority="host", host="hostx", host_model="some/model-of-its-own")
    window._set_story_route(route)
    assert not beside and window.session.story.defaults.model_routes["story"] == route
    was = len(after)
    let_go.set()
    wait_for(app, lambda: not window._busy)
    wait_for(app, lambda: len(after) > was)
    assert not beside


def test_a_story_on_private_models_is_still_asked_about_its_first_scene(app, scene, monkeypatch):  # noqa: F811
    """Two fixes by different hands: one asked before a first private scene
    unless the story "holds something private" already, the other made that
    true of any story whose models are all encrypted. Such a story's first
    scene, a memory-only one too, went to the phones unasked."""
    window = scene
    story_id = window.session.story.id
    window.phone_share(story_id, True)
    monkeypatch.setattr(window, "_holds_private", lambda _story_id: True)  # by its models
    asked: list[str] = []

    def question(_parent, title, *_rest):
        asked.append(title)
        return QMessageBox.Yes

    monkeypatch.setattr(QMessageBox, "question", question)
    window.composer.private_toggle.click()
    assert len(asked) == 1 and window.session.in_private
