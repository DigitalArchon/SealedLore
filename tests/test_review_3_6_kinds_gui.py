"""What a review by kind of fault found (Dec 30 2026), in the window: each
fails on 80d55912 but where it says it is a guard."""

from __future__ import annotations

import json
import os
import struct
import threading
import zipfile

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QThread
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QMessageBox

import sealedlore.gui.main_window as window_module
import sealedlore.gui.ref_images as ref_images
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
from tests.test_characters_fixes import kept_id, kept_window  # noqa: F401 - a fixture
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


# --- what a reader of the fixes found: a damaged list of pictures, with nothing drawn --------

CUT_SHORT = b'[{"id": "img1", "file": "images/a.png", "prompt": "p", "mo'


def test_a_damaged_list_of_pictures_doesnt_stop_the_end_of_a_job(app, tmp_path, story, cast):  # noqa: F811
    """images.json that can't be read was set aside only when a picture was
    next paid for. Until then the end of every job stopped at it: the cost
    not counted, the pages not brought up to date, and a turn that waited
    for the reads neither sent nor given back."""
    window = _window(tmp_path, story, cast, ["The yard is quiet.", "{}", "Up.", "{}"])
    window.show()
    reads = hold_replies(window._provider)
    _send(window, "I go up.")
    wait_for(app, lambda: window._background)
    _send(window, QUEUED)
    folder = tmp_path / "stories" / story.id
    (folder / "images.json").write_bytes(CUT_SHORT)  # damaged while the story is open
    reads.set()
    wait_for(app, lambda: not window._busy and len(window.session.path()) == 4)
    assert QUEUED in [node.content for node in window.session.path()]
    window.close()


def test_a_damaged_list_of_pictures_is_put_right_as_the_story_opens(app, tmp_path, story, cast):  # noqa: F811
    """And every open said "Part of this story couldn't be shown", with no
    way offered to put it right; a backup made meanwhile couldn't be read back."""
    window = _window(tmp_path, story, cast, ["The yard is quiet.", "{}"])
    folder = tmp_path / "stories" / story.id
    window._close_story()
    (folder / "images.json").write_bytes(CUT_SHORT)
    window.open_story(story.id)
    assert (folder / "images.json.broken").read_bytes() == CUT_SHORT
    assert json.loads((folder / "images.json").read_text(encoding="utf-8")) == []
    said = " ".join(window.session.bundle.notices)
    assert "images.json.broken" in said and "just made" not in said
    assert window.session.pictures.images() == []
    window.close()


# --- what a reader of the fixes found: pictures larger than their headers say ----------------


def _gif(screen: int, frame: int = 1) -> bytes:
    """A GIF of one `frame`-sized frame on a `screen`-sized screen, 35 bytes."""
    out = b"GIF89a" + struct.pack("<HHBBB", screen, screen, 0x80, 0, 0) + bytes(6)
    out += b"\x2c" + struct.pack("<HHHHB", 0, 0, frame, frame, 0) + b"\x02\x02\x4c\x01\x00"
    return out + b"\x3b"


def _top_down_bmp(side: int) -> bytes:
    """A one-bit BMP written top-down (a negative height)."""
    start = 14 + 40 + 8
    rows = bytes(((side + 31) // 32) * 4 * side)
    info = struct.pack("<IiiHHIIiiII", 40, side, -side, 1, 1, 0, 0, 2835, 2835, 2, 0)
    return b"BM" + struct.pack("<IHHI", start + len(rows), 0, 0, start) + info + bytes(8) + rows


@pytest.mark.parametrize("picture", [_gif(2100), _top_down_bmp(1100)], ids=["gif", "bmp"])
def test_a_picture_larger_than_its_header_says_is_made_smaller_too(app, monkeypatch, picture):  # noqa: F811
    """The pixel limit went by a picture's header. For a GIF whose screen is
    far larger than its first frame Qt gives the frame's size and draws the
    screen's (35 bytes read as one pixel and were drawn, and kept, at 8000
    by 8000), and for a BMP written top-down it gives none: both passed the
    limit and were kept at full size."""
    monkeypatch.setattr(ref_images, "PIXELS_MOST", 1_000_000)
    drawn = ref_images.image_of(picture)
    assert drawn.width() * drawn.height() > 1_000_000  # what Qt draws of it
    assert ref_images._pixels(picture) <= 1  # and what its header says
    said: list[str] = []
    kept = ref_images.image_of(ref_images.clean_incoming({"a": picture}, said)["a"])
    assert 0 < kept.width() * kept.height() <= 1_000_000
    assert kept.width() == kept.height()
    assert said == ["A picture in it had more than 1 million pixels and was made smaller."]


def _png(side: int) -> bytes:
    image = QImage(side, side, QImage.Format_RGB32)
    image.fill(0x336699)
    return ref_images._encoded(image, "PNG")


def test_one_picture_left_out_for_its_size_is_not_kept_as_it_came(app, scene, monkeypatch):  # noqa: F811
    """Where one picture is cleaned at a time, one the cleaner left out was
    kept as it came. That was right while only pictures nothing can read
    were left out; a picture past the most pixels read is left out too, so
    a card's portrait or expression just past it was kept whole."""
    monkeypatch.setattr(ref_images, "PIXELS_MOST", 10_000)
    monkeypatch.setattr(ref_images, "PIXELS_READ_MOST", 20_000)
    large, small = _png(200), _png(50)
    assert scene._clean_picture(large) == b""
    assert ref_images.image_of(scene._clean_picture(small)).width() == 50
    before = set(scene.session.pictures.all_files())
    refs, skipped = scene._keep_expressions([("joy", large), ("sad", small)])
    assert [ref.expression for ref in refs] == ["sad"] and skipped == 1
    assert len(set(scene.session.pictures.all_files()) - before) == 1


def test_an_expression_pack_keeps_no_picture_left_out_for_its_size(  # noqa: PLR0913
    app,  # noqa: F811
    kept_window,  # noqa: F811
    tmp_path,
    monkeypatch,
):
    """The same in Your characters: the picture was stored as it came, under
    the ending it came with."""
    monkeypatch.setattr(ref_images, "PIXELS_MOST", 10_000)
    monkeypatch.setattr(ref_images, "PIXELS_READ_MOST", 20_000)
    pack = tmp_path / "ben.zip"
    with zipfile.ZipFile(pack, "w") as archive:
        archive.writestr("joy.png", _png(200))
        archive.writestr("sad.png", _png(50))
    monkeypatch.setattr(
        "sealedlore.gui.file_dialogs.open_file_name", lambda *args, **kwargs: (str(pack), "")
    )
    window = kept_window
    told: list[str] = []
    monkeypatch.setattr(window, "_say_left_out", lambda *args: told.append(" ".join(args[2])))
    monkeypatch.setattr(window.statusBar(), "showMessage", lambda text, *_args: told.append(text))
    window._collection_expressions(kept_id(window, "Ben"))
    ben = next(c for c in window._kept() if c.name == "Ben")
    assert [ref.expression for ref in ben.reference_images] == ["sad"]
    kept = window._collection_store().read(ben.reference_images[0].file)
    assert ref_images.image_of(kept).width() == 50


# --- what a second reader found beside those fixes -------------------------------------------


@pytest.mark.parametrize("name", ["images.json", "videos.json"])
def test_a_list_damaged_while_the_story_is_open_is_put_right_where_it_is_read(  # noqa: PLR0913
    app,  # noqa: F811
    tmp_path,
    story,
    cast,
    name,
):
    """Put right as the story opens, a list damaged after that (or one there
    was no room to set aside) still raised out of the Media page, every
    refresh of the pictures, a picture's or a video's menu, Save all… and
    the videos asked after; and the end of a job passed it in silence."""
    window = _window(tmp_path, story, cast, ["The yard is quiet.", "{}"])
    folder = tmp_path / "stories" / story.id
    (folder / name).write_bytes(CUT_SHORT)
    said: list[str] = []
    window.statusBar().showMessage = lambda text, *_args: said.append(text)
    window.refresh_images()
    window._resume_videos()
    assert window._image("x") is None and window._video("x") is None
    assert window._video_counts(story.id) == 0
    assert (folder / f"{name}.broken").read_bytes() == CUT_SHORT
    assert json.loads((folder / name).read_text(encoding="utf-8")) == []
    assert sum(f"{name}.broken" in text for text in said) == 1  # said, and once
    window.close()


def test_your_characters_list_of_drawn_pictures_is_put_right_as_they_open(app, tmp_path):  # noqa: F811
    """The same for Your characters, whose list a backup of them all reads."""
    from sealedlore.storage import collection
    from sealedlore.storage.paths import collection_dir
    from sealedlore.storage.repository import save_story_bundle

    root = tmp_path / "data"
    bundle = collection.load_collection(root)
    bundle.cast.append(collection.kept("Ben"))
    save_story_bundle(bundle, root=root)
    (collection_dir(root) / "images.json").write_bytes(CUT_SHORT)
    window = window_module.MainWindow(root=root, use_mock=True)
    session = window._collection_session()
    assert (collection_dir(root) / "images.json.broken").read_bytes() == CUT_SHORT
    assert session.pictures.images() == []
    window.close()


def test_a_cards_portrait_left_out_for_its_size_is_said_as_that(app, scene, monkeypatch):  # noqa: F811
    """A card's portrait past the most pixels read isn't kept; the card
    still joins the story, and the author is told why in the cleaner's own
    words (it was called "a format SealedLore doesn't keep")."""
    from sealedlore.storage.tavern_cards import TavernCard

    monkeypatch.setattr(ref_images, "PIXELS_MOST", 10_000)
    monkeypatch.setattr(ref_images, "PIXELS_READ_MOST", 20_000)
    card = TavernCard(fields={"name": "Marcus Hale", "description": "A farmer."}, picture=_png(200))
    monkeypatch.setattr(scene, "_ask_where_card_goes", lambda *_args: (True, False))
    told: list[list[str]] = []
    monkeypatch.setattr(scene, "_say_left_out", lambda _title, _lead, notes: told.append(notes))
    before = set(scene.session.pictures.all_files())
    scene._card_into_story(card)
    marcus = next(c for c in scene.session.cast if c.name == "Marcus Hale")
    assert marcus.reference_images == []
    assert set(scene.session.pictures.all_files()) == before  # and no file, empty or not
    [notes] = told
    assert any("far larger than any SealedLore shows" in note for note in notes)
    assert not any("format SealedLore doesn't keep" in note for note in notes)


def test_a_card_kept_with_a_picture_left_out_for_its_size_says_why(  # noqa: PLR0913
    app,  # noqa: F811
    kept_window,  # noqa: F811
    tmp_path,
    monkeypatch,
):
    """The same in Your characters, and for a file added on the Files tab."""
    from sealedlore.gui.window_collection import LEFT_OUT_BY_CLEANER
    from sealedlore.storage.tavern_cards import TavernCard

    monkeypatch.setattr(ref_images, "PIXELS_MOST", 10_000)
    monkeypatch.setattr(ref_images, "PIXELS_READ_MOST", 20_000)
    card = TavernCard(fields={"name": "Marcus Hale"}, picture=_png(200))
    character, notes = kept_window._kept_from_card(card, "a file")
    assert character.reference_images == []
    assert any("far larger than any SealedLore shows" in note for note in notes)
    assert kept_window._card_file_from(tmp_path / "big.png", _png(200)) == LEFT_OUT_BY_CLEANER
    kept = kept_window._card_file_from(tmp_path / "small.png", _png(50))
    assert isinstance(kept, tuple) and ref_images.image_of(kept[0]).width() == 50


# --- what a reader of the replies' fixes found: a review's notes took the dialog -------------


def test_a_reviews_many_notes_leave_its_changes_their_room(app):  # noqa: F811
    """What a review couldn't change stood in the dialog as one label, a line
    a note, outside anything that scrolls. A review of a large lorebook
    brings a note for each change it couldn't make: with fifty, the list of
    changes to tick was one row high and the notes past the thirty-sixth
    couldn't be reached. They scroll in a part of their own."""
    from sealedlore.engine.authoring import parse_review
    from sealedlore.gui.review_dialog import NOTES_MOST, ReviewResultDialog
    from sealedlore.models.lore import LoreEntry
    from tests.test_ui_tidy import needs_real_fonts

    needs_real_fonts()  # heights of wrapped text
    lore = [LoreEntry(title=f"Entry {i}", content=f"What happens in year {i}.") for i in range(80)]
    bundle = StoryBundle(story=Story(title="T"), cast=[Character(name="Jane Moss")], lore=lore)

    def shown(unknown: int) -> ReviewResultDialog:
        changes = [
            {
                "kind": "lore_disable",
                "target": f"Entry {i}" if i >= unknown else f"The year {i}",
                "reason": "Not yet.",
            }
            for i in range(80)
        ]
        review = parse_review(json.dumps({"summary": "Switched off.", "changes": changes}), bundle)
        dialog = ReviewResultDialog(review, bundle)
        dialog.resize(1000, 900)
        dialog.show()
        for _ in range(5):
            app.processEvents()
        return dialog

    many = shown(60)
    assert many.notes.isVisible() and many.notes.height() <= NOTES_MOST
    assert many.notes.verticalScrollBar().maximum() > 0  # the rest are reached by scrolling
    assert many.changes_scroll.height() >= 300  # it was 69 px
    many.close()
    # A guard: with none there is no such part, and a few take only their own height.
    none, few = shown(0), shown(2)
    assert not none.notes.isVisible()
    assert few.notes.isVisible() and few.notes.verticalScrollBar().maximum() == 0
    assert few.notes.height() < NOTES_MOST
    none.close()
    few.close()


# --- what a reader of the video stripper's rework found --------------------------------------


def test_a_clip_added_to_a_card_whose_tracks_cant_be_followed_loses_the_rest(  # noqa: PLR0913
    app,  # noqa: F811
    kept_window,  # noqa: F811
    tmp_path,
):
    """A clip with a track that can't be followed for certain was added as it
    came, where it was shot and when with it, for that one track. All its
    other hidden data is removed, and the Files tab says what stayed."""
    from tests.test_review_3_6_kinds_fixfiles import MDAT_AT, _camera_clip, _mp4_box

    where = b"+52.5200+013.4050/"
    shot = _mp4_box(b"udta", _mp4_box(b"\xa9xyz", b"\x00\x12\x15\xc7" + where))
    video = _camera_clip(subtitles_at=MDAT_AT + 4) + shot
    said: list[str] = []
    kept = kept_window._card_file_from(tmp_path / "clip.mp4", video, said)
    assert isinstance(kept, tuple) and len(kept[0]) == len(video)
    assert where in video and where not in kept[0]
    [words] = said
    assert "neither pictures nor sound" in words and "added as it came" not in words


def test_a_song_that_needs_its_buyers_name_is_added_and_the_files_tab_says_so(
    app,  # noqa: F811
    kept_window,  # noqa: F811
    tmp_path,
):
    """Its lock is opened by the name in it, so it stays: said by itself, not
    as something among its pictures that couldn't be told apart."""
    from sealedlore.gui.window_collection import VIDEO_BUYER_KEPT
    from tests.test_review_3_6_video_notes import _box, _locked

    song = _locked(_box(b"name", b"Jane Example Buyer"))
    said: list[str] = []
    kept, ext = kept_window._card_file_from(tmp_path / "song.m4p", song, said)
    assert (ext, len(kept)) == ("m4p", len(song)) and b"Buyer" in kept
    assert said == [VIDEO_BUYER_KEPT]
