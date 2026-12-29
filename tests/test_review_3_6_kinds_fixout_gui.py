"""What a review by kind of fault found in phone access (Dec 30 2026), on the
real window over its unix socket: each fails on 80d55912 but where it says it
is a guard."""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

# Phone access is Linux's for now (phone/torrc.py).
pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="phone access is Linux only for now"
)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from sealedlore.gui import window_phone  # noqa: E402
from sealedlore.models.config import ProviderConfig  # noqa: E402
from sealedlore.models.node import NARRATOR_SPEAKER_ID  # noqa: E402
from sealedlore.providers.mock import MockChatProvider  # noqa: E402
from sealedlore.storage.repository import StoryBundle, save_story_bundle  # noqa: E402
from tests.test_phone_window import open_window, wait_for  # noqa: E402


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


@pytest.fixture
def sockets():
    # Short: a unix socket's path is at most 107 bytes.
    folder = Path(tempfile.mkdtemp(prefix="slk"))
    yield folder
    shutil.rmtree(folder, ignore_errors=True)


def _had_its_chance(app) -> None:
    """Whatever the window put off to the event loop's next turn has run: a
    call of our own queued after it has."""
    done: list[bool] = []
    QTimer.singleShot(0, app, lambda: done.append(True))
    wait_for(app, lambda: bool(done))
    app.processEvents()


def _another_story(tmp_path, story, cast):
    other = story.model_copy(
        update={"id": "story-2", "title": "Another shared story", "active_leaf_id": None}
    )
    save_story_bundle(StoryBundle(story=other, cast=cast), root=tmp_path)
    return other


# --- a phone opening a story ---------------------------------------------------------------


def test_a_phone_tapping_the_story_already_open_leaves_the_desktop_as_it_is(
    app, tmp_path, sockets, story, cast
):
    """The phone's menu lists the open story as a button like the others:
    tapped, the desktop read the story again from disk, and what it held only
    in memory for it (an ended memory-only scene's messages, kept on the page
    for the author to read) was gone without a question."""
    window, phone = open_window(tmp_path, sockets, story, cast, ["The hall falls quiet."])
    phone.ask("POST", "/api/turn", {"text": "I push.", "speaker": NARRATOR_SPEAKER_ID})
    wait_for(app, lambda: not window._busy and window._phone.entries)
    private = MockChatProvider(["A quiet reply.", "They agreed to leave at dawn."])
    window.session.enter_private(keep="memory", provider=private, model="local/model")
    window._sync_private_ui()
    turn = window._current_turn("I whisper it.")
    window._submit_turn("I whisper it.", turn, origin="desktop")
    wait_for(app, lambda: not window._busy)
    for _ in window.session.close_private(window.session.summarise_private()):
        pass
    window.reload_transcript()
    session = window.session
    on_the_page = [node.id for node in session.full_path()]
    assert any(node.meta.private_span for node in session.full_path())

    status, state = phone.ask("POST", f"/api/stories/{story.id}/open", {})
    _had_its_chance(app)
    assert status == 200 and state["story"]["id"] == story.id
    assert window.session is session, "the story was opened again from disk"
    assert [node.id for node in window.session.full_path()] == on_the_page
    window.close()


@pytest.mark.parametrize("keep", ["disk", "memory"])
def test_a_phone_cant_leave_a_story_whose_private_scene_is_open(
    app, tmp_path, sockets, story, cast, keep
):
    """The desktop's own Stories list is paused while a private scene is open;
    a phone could open another story all the same when the scene was kept on
    disk, leaving the scene behind half open."""
    _another_story(tmp_path, story, cast)
    window, phone = open_window(tmp_path, sockets, story, cast, ["The hall falls quiet."])
    window.config.phone.shared_stories = [story.id, "story-2"]
    phone.ask("POST", "/api/turn", {"text": "I push.", "speaker": NARRATOR_SPEAKER_ID})
    wait_for(app, lambda: not window._busy and window._phone.entries)
    private = MockChatProvider(["A quiet reply."])
    window.session.enter_private(keep=keep, provider=private, model="local/model")
    window._sync_private_ui()
    session = window.session

    answer = phone.ask("POST", "/api/stories/story-2/open", {})
    _had_its_chance(app)
    assert answer == (409, {"error": window_phone.SCENE_OPEN})
    assert "Paused during a private scene" in window_phone.SCENE_OPEN
    assert window.session is session and session.in_private

    # Its own story's button does nothing, in a scene too.
    status, state = phone.ask("POST", f"/api/stories/{story.id}/open", {})
    _had_its_chance(app)
    assert status == 200 and state["private"] == ("memory" if keep == "memory" else "scene")
    assert window.session is session and session.in_private

    # A guard: once the scene has ended the phone opens the other story.
    session.discard_private()
    window._sync_private_ui()
    assert phone.ask("POST", "/api/stories/story-2/open", {})[0] == 200
    wait_for(app, lambda: window.session.story.id == "story-2")
    window.close()


# --- a story whose every model is end-to-end encrypted ----------------------------------------

SEALED = "private/glm-5-3"


def _all_sealed(window) -> None:
    """Every model the story sends to is NanoGPT's encrypted one, as the
    Private profile sets them."""
    config = window.config
    config.providers = [
        ProviderConfig(
            name="default", base_url="https://nano-gpt.com/api/v1", api_key="k", model=SEALED
        )
    ]
    config.active_provider_name = "default"
    for role in (
        "summarization_model",
        "scene_model",
        "plot_model",
        "lore_model",
        "authoring_model",
        "image_prompt_model",
        "record_model",
    ):
        setattr(config, role, SEALED)
    config.lore_selector = "similarity"
    window.session.story.defaults.main_model = SEALED


def test_a_story_wholly_on_encrypted_models_is_private_for_the_phones(
    app, tmp_path, sockets, story, cast, monkeypatch
):
    """A story, as opposed to a chat, whose passages the desktop marks
    "encrypted" went on the phones with no "Share something private?", and the
    phone showed it with no "Before this is shown": a chat on the same model
    was asked about and held back."""
    asked: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "question", lambda _p, title, *_a, **_k: asked.append(title) or QMessageBox.No
    )
    other = story.model_copy(update={"id": "other-sealed", "title": "Another sealed story"})
    other.defaults = other.defaults.model_copy(update={"main_model": SEALED})
    save_story_bundle(StoryBundle(story=other, cast=cast), root=tmp_path)
    plain = story.model_copy(update={"id": "plain", "title": "A plain story"})
    plain.defaults = plain.defaults.model_copy(update={"main_model": "glm-plain"})
    save_story_bundle(StoryBundle(story=plain, cast=cast), root=tmp_path)
    window, phone = open_window(tmp_path, sockets, story, cast, ["A sealed reply."], shared=False)
    _all_sealed(window)
    assert window.session.story_sealed()

    # Open on the desktop, and in the Stories list: asked first.
    assert window.phone_confirm_share(story.id, memory=False) is False
    assert window.phone_confirm_share("other-sealed", memory=False) is False
    assert asked == ["Share something private?"] * 2
    # A guard: a story on a model that isn't private is shared unasked.
    assert window.phone_confirm_share("plain", memory=False) is True
    assert len(asked) == 2

    # On the phones, it is held back as a chat on a private model is.
    window.phone_share(story.id, True)
    assert phone.ask("GET", "/api/state")[1]["private"] == "tee"
    phone.ask("POST", "/api/turn", {"text": "I push.", "speaker": NARRATOR_SPEAKER_ID})
    wait_for(app, lambda: not window._busy and window._phone.entries)
    messages = phone.ask("GET", "/api/transcript")[1]["messages"]
    assert messages and {message["private"] for message in messages} == {"tee"}

    # A guard: with one job on a model that isn't sealed the story's passages
    # aren't marked encrypted, and it is a story like any other again.
    window.config.scene_model = "glm-plain"
    window._phone_settled()
    assert not window.session.story_sealed()
    assert phone.ask("GET", "/api/state")[1]["private"] is None
    assert {m["private"] for m in phone.ask("GET", "/api/transcript")[1]["messages"]} == {None}
    assert window.phone_confirm_share(story.id, memory=False) is True
    window.close()


# --- which private scene is open, for the page --------------------------------------------------


def test_the_phones_are_told_which_private_scene_is_open(app, tmp_path, sockets, story, cast):
    """The page lets go of what it holds of a private scene when the scene is
    left (suggestions its model wrote, a returned turn, what was typed): it
    is told which scene is open, since a memory-only chat's own tag is the
    same in a scene and out of it."""
    window, phone = open_window(tmp_path, sockets, story, cast, ["The hall falls quiet."])
    phone.ask("POST", "/api/turn", {"text": "I push.", "speaker": NARRATOR_SPEAKER_ID})
    wait_for(app, lambda: not window._busy and window._phone.entries)
    assert phone.ask("GET", "/api/state")[1]["scene"] is None
    private = MockChatProvider(["A quiet reply."])
    span = window.session.enter_private(keep="memory", provider=private, model="local/model")
    window._sync_private_ui()
    events = phone.stream()
    events.wait_for("hello")
    state = phone.ask("GET", "/api/state")[1]
    assert (state["private"], state["scene"]) == ("memory", span.id)
    window.session.discard_private()
    window.reload_transcript()
    wait_for(app, lambda: [data for name, data in events.events() if name == "state"])
    told = [data for name, data in events.events() if name == "state"][-1]
    assert (told["private"], told["scene"]) == (None, None)
    window.close()
