"""Reading a file in, and cleaning what is in it, off the window's thread (Dec
30 2026): a clip's hidden data was looked for all through it on the window's
own, some tenths of a second a megabyte at worst, in a card, a backup, a
scenario, a file for a card, and once more in every card going out."""

from __future__ import annotations

import base64
import io
import json
import os
import threading
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QMessageBox,
    QProgressDialog,
    QPushButton,
)

import sealedlore.gui.window_collection as window_collection  # noqa: E402
import sealedlore.storage.video_meta as video_meta  # noqa: E402
from sealedlore import threads  # noqa: E402
from sealedlore.gui import file_dialogs, user_files  # noqa: E402
from sealedlore.models.scenario import Scenario  # noqa: E402
from sealedlore.models.story import Story  # noqa: E402
from sealedlore.phone.api import Refused  # noqa: E402
from sealedlore.providers.card_links import Fetched  # noqa: E402
from sealedlore.storage import archive, collection_backup, scenario  # noqa: E402
from sealedlore.storage.image_meta import stripped_or_same  # noqa: E402
from sealedlore.storage.repository import StoryBundle  # noqa: E402
from tests.test_card_files import charx_of_files  # noqa: E402
from tests.test_collection_gui import app, kept_elena, window  # noqa: E402, F401 - fixtures
from tests.test_review_3_6_kinds_fixfiles import _camera_clip  # noqa: E402

HIDDEN = b"SUBTITLE-GPS"


@pytest.fixture
def cleaned(monkeypatch) -> list[bool]:
    """For each clip cleaned, whether it was on the window's thread."""
    found: list[bool] = []
    here = threading.get_ident()
    real = video_meta.strip_video_metadata

    def strip(data: bytes) -> bytes:
        found.append(threading.get_ident() == here)
        return real(data)

    monkeypatch.setattr(video_meta, "strip_video_metadata", strip)
    monkeypatch.setattr(window_collection, "strip_video_metadata", strip)
    return found


@pytest.fixture
def slow(monkeypatch):
    """Each clip's cleaning held until `slow.go` is set; `slow.began` once
    one has begun."""

    class Slow:
        began, go = threading.Event(), threading.Event()
        cleaned = 0

    held = Slow()
    real = video_meta.strip_video_metadata

    def strip(data: bytes) -> bytes:
        held.began.set()
        assert held.go.wait(30)
        held.cleaned += 1
        return real(data)

    monkeypatch.setattr(video_meta, "strip_video_metadata", strip)
    monkeypatch.setattr(window_collection, "strip_video_metadata", strip)
    yield held
    held.go.set()


def clip(folder: Path, name: str = "ride.mp4") -> Path:
    path = folder / name
    path.write_bytes(_camera_clip())
    return path


def _progress() -> QProgressDialog | None:
    shown = (w for w in QApplication.topLevelWidgets() if isinstance(w, QProgressDialog))
    return next((w for w in shown if w.isVisible()), None)


def press_cancel_once_it_is_up(window) -> None:  # noqa: F811
    """Cancel, pressed as soon as the dialog is there to press it on."""
    timer = QTimer(window)

    def look() -> None:
        if (progress := _progress()) is not None:
            timer.stop()
            next(b for b in progress.findChildren(QPushButton) if b.text() == "Cancel").click()

    timer.timeout.connect(look)
    timer.start(20)


# --- every way a clip comes in, or goes out ------------------------------------------------


def test_every_clip_of_a_card_is_cleaned_off_the_windows_thread(
    app,  # noqa: F811
    window,  # noqa: F811
    tmp_path,
    monkeypatch,
    cleaned,
):
    card = charx_of_files(tmp_path, {"ride.mp4": _camera_clip()})
    elena = kept_elena(window, tmp_path, monkeypatch)
    monkeypatch.setattr(window, "_say_left_out", lambda *args: None)

    def off_it(what: str) -> None:
        assert cleaned and not any(cleaned), what
        cleaned.clear()

    window._import_to_collection([str(card)])
    off_it("cards into Your characters")
    window._import_file_at(str(card))
    off_it("File → Import…")
    store = window._collection_store()
    for kept in window._kept()[-2:]:
        (asset,) = [a for a in kept.tavern.assets if a.held]
        assert HIDDEN not in store.read(asset.file)
    window._import_file_at(str(card), card.read_bytes())
    off_it("a card read from a share")
    window._add_card_files(elena, [str(clip(tmp_path))])
    off_it("a file for a card")
    index = next(i for i, a in enumerate(elena.tavern.assets) if a.name == "ride")
    monkeypatch.setattr(
        file_dialogs, "open_file_name", lambda *a, **k: (str(tmp_path / "ride.mp4"), "")
    )
    window._replace_card_file(elena, index)
    off_it("Replace…")

    assert HIDDEN not in window._kept_bytes(elena, "charx")
    off_it("an export")
    monkeypatch.setattr(file_dialogs, "existing_directory", lambda *a, **k: str(tmp_path / "out"))
    (tmp_path / "out").mkdir()
    window._export_chosen([elena], "charx")
    off_it("several exported")
    assert HIDDEN not in next((tmp_path / "out").iterdir()).read_bytes()
    trashed: list[Path] = []
    monkeypatch.setattr(window_collection, "move_to_trash", lambda path: trashed.append(path) or 1)
    assert window._to_trash(elena) and trashed
    off_it("the Trash's copy")
    made: list[str] = []
    monkeypatch.setattr(window, "_story_from_card", lambda card, kept=None: made.append(card.name))
    window._story_from_kept(elena.id)
    assert made == [elena.name]
    off_it("a story from the card")

    backup = tmp_path / "mine.sealedlore-characters.zip"
    collection_backup.write_backup(backup, window._kept(), store, images=[])
    window._collection_session().bundle.cast.clear()
    window.restore_collection(backup)
    assert elena.id in [kept.id for kept in window._kept()]
    off_it("a backup of characters")


def test_a_clip_in_a_link_a_scenario_or_a_story_backup_is_cleaned_off_it_too(
    app,  # noqa: F811
    window,  # noqa: F811
    tmp_path,
    monkeypatch,
    cleaned,
):
    card = charx_of_files(tmp_path, {"ride.mp4": _camera_clip()})
    file = io.BytesIO(card.read_bytes())
    found = window._read_fetched(Fetched(file, "elena.charx", "example.test"))
    assert found.files and file.closed, "closed by whoever read it"
    assert cleaned == [False]
    cleaned.clear()

    opened: list[StoryBundle] = []
    monkeypatch.setattr(window, "_open_new_bundle", lambda bundle, **how: opened.append(bundle))
    data = Scenario(title="The farm").model_dump()
    data["reference_files"] = {"images/refs/a.mp4": base64.b64encode(_camera_clip()).decode()}
    path = tmp_path / "farm.sealedlore-scenario.json"
    path.write_text(json.dumps({"format": scenario.SCENARIO_FORMAT, "version": 1, **data}))
    window._import_file_at(str(path))
    assert [bundle.story.title for bundle in opened] == ["The farm"]
    assert cleaned == [False]
    cleaned.clear()

    story = StoryBundle(story=Story(title="The ride"))
    path = tmp_path / "ride.sealedlore-archive.json"
    archive.write_archive(path, story, [], {"images/videos/a.mp4": _camera_clip()})
    window._import_file_at(str(path))
    assert window.session.story.title == "The ride"
    assert cleaned == [False]
    assert HIDDEN not in window.session.pictures.read("images/videos/a.mp4")


# --- the window meanwhile --------------------------------------------------------------------


def test_the_window_goes_on_while_a_clip_is_cleaned_and_says_what_it_waits_for(
    app,  # noqa: F811
    window,  # noqa: F811
    tmp_path,
    monkeypatch,
    slow,
):
    """Its timers run, and a dialog says what it is at. Until that is up
    nothing pressed is acted on, only kept (as while the window's own thread
    did the work): a second click began the same import again beside the
    first. Checked with real clicks on a virtual display, which Qt's own
    tests can't make."""
    elena = kept_elena(window, tmp_path, monkeypatch)
    taking: list[bool] = []

    class Loop(user_files.QEventLoop):
        def exec(self, flags=user_files.QEventLoop.AllEvents):
            taking.append(not flags & user_files.QEventLoop.ExcludeUserInputEvents)
            assert taking[-1] == (_progress() is not None), "a press is acted on with it up"
            return super().exec(flags)

    monkeypatch.setattr(user_files, "QEventLoop", Loop)
    ticks: list[bool] = []
    said: list[str] = []

    def tick() -> None:
        ticks.append(user_files.waiting())
        if (progress := _progress()) is not None:
            said.append(progress.labelText())
            slow.go.set()

    timer = QTimer(window)
    timer.timeout.connect(tick)
    timer.start(10)
    window._add_card_files(elena, [str(clip(tmp_path))])
    timer.stop()
    assert len(ticks) > 5 and all(ticks) and set(said) == {"Reading ride.mp4…"}
    assert taking == [False, True]
    assert [a.name for a in elena.tavern.assets if a.held][-1] == "ride"
    assert _progress() is None and not user_files.waiting()


def test_nothing_is_begun_for_a_phone_while_a_file_is_read_in(
    app,  # noqa: F811
    window,  # noqa: F811
    tmp_path,
    monkeypatch,
    slow,
):
    """Its dialog up or not yet: the window's own thread is free now, and a
    phone's turn would have been begun beside an import."""
    elena = kept_elena(window, tmp_path, monkeypatch)
    refused: list[bool] = []

    def tick() -> None:
        if not slow.began.is_set() or slow.go.is_set():
            return
        with pytest.raises(Refused):
            window._phone_refusal()
        refused.append(_progress() is None)
        slow.go.set()

    window._phone_refusal()  # a guard: nothing in the way before
    timer = QTimer(window)
    timer.timeout.connect(tick)
    timer.start(10)
    window._add_card_files(elena, [str(clip(tmp_path))])
    timer.stop()
    assert refused == [True], "refused before its dialog was up"
    window._phone_refusal()


# --- Cancel ----------------------------------------------------------------------------------


def test_cancel_on_an_import_gives_the_window_back_and_keeps_nothing(
    app,  # noqa: F811
    window,  # noqa: F811
    tmp_path,
    monkeypatch,
    slow,
):
    clips = {f"ride{n}.mp4": _camera_clip() for n in range(4)}
    card = charx_of_files(tmp_path, clips)
    said: list = []
    monkeypatch.setattr(window, "_warn_plain", lambda *args: said.append(args))
    monkeypatch.setattr(window, "_say_left_out", lambda *args: said.append(args))
    before = [kept.id for kept in window._kept()]

    for bring_in in (
        lambda: window._import_file_at(str(card)),
        lambda: window._import_to_collection([str(card)]),
        lambda: window.import_lorebooks([card]),
    ):
        slow.began.clear()
        press_cancel_once_it_is_up(window)
        began = time.monotonic()
        bring_in()
        assert slow.began.is_set() and time.monotonic() - began < 5
    assert [kept.id for kept in window._kept()] == before and said == []
    # The threads let go of stop at the next file, not at the card's end.
    slow.go.set()
    deadline = time.monotonic() + 10
    while threads.alive() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    assert slow.cleaned == 3, "one clip of each, of the four on the card"


def test_a_file_read_on_a_thread_let_go_of_is_no_ones():
    """What ends a cancelled read at the next file."""
    outcome: list[object] = []

    def body() -> None:
        ident = threading.get_ident()
        outcome.append(stripped_or_same(b"notes") == b"notes")
        threads.let_go_of(ident)
        try:
            stripped_or_same(b"notes")
        except threads.Stopped as exc:
            outcome.append(exc)
        finally:
            threads.forget_let_go(ident)

    thread = threading.Thread(target=body)
    thread.start()
    thread.join(10)
    assert outcome[0] is True and isinstance(outcome[1], threads.Stopped)


def test_cancel_on_a_backup_of_characters_puts_none_of_it_back(
    app,  # noqa: F811
    window,  # noqa: F811
    tmp_path,
    monkeypatch,
    slow,
):
    """All or nothing, as when the disk is full: the characters come in once
    every file of theirs has."""
    elena = kept_elena(window, tmp_path, monkeypatch)
    slow.go.set()
    window._add_card_files(elena, [str(clip(tmp_path)), str(clip(tmp_path, "home.mp4"))])
    store = window._collection_store()
    backup = tmp_path / "mine.sealedlore-characters.zip"
    collection_backup.write_backup(backup, window._kept(), store, images=[])
    held = [asset.file for asset in elena.tavern.assets if asset.held]
    bundle = window._collection_session().bundle
    jane = bundle.cast[0].model_copy(update={"id": "jane", "name": "Jane Moss"}, deep=True)
    jane.reference_images, jane.tavern.assets = [], []
    bundle.cast[:] = [jane]
    window._save_collection()
    for file in held:
        store.remove(file)

    real = video_meta.strip_video_metadata
    count: list[bool] = []

    def second_waits(data: bytes) -> bytes:
        count.append(True)
        if len(count) == 2:
            slow.go.clear()
        return real(data)

    monkeypatch.setattr(video_meta, "strip_video_metadata", second_waits)
    seen: list[list[str]] = []
    timer = QTimer(window)
    timer.timeout.connect(lambda: seen.append([kept.name for kept in bundle.cast]))
    timer.start(10)
    press_cancel_once_it_is_up(window)
    window.restore_collection(backup)
    timer.stop()
    assert len(count) == 2 and seen and all(names == ["Jane Moss"] for names in seen)
    assert [kept.name for kept in bundle.cast] == ["Jane Moss"]
    assert all(store.read(file) is None for file in held), "the first clip's file is gone again"
    assert window.statusBar().currentMessage().startswith("Nothing was restored")
    slow.go.set()
    # And asked again, all of it.
    window.restore_collection(backup)
    assert "Jane Moss" in [kept.name for kept in bundle.cast] and len(bundle.cast) == 2
    assert all(HIDDEN not in store.read(file) for file in held)


def test_cancel_on_a_delete_deletes_nobody(
    app,  # noqa: F811
    window,  # noqa: F811
    tmp_path,
    monkeypatch,
    slow,
):
    """Its first step puts the card together for the Trash. A Cancel there is
    no Trash that isn't available: asked on, "Delete for good?" stood where
    the author had just called it off."""
    elena = kept_elena(window, tmp_path, monkeypatch)
    slow.go.set()
    window._add_card_files(elena, [str(clip(tmp_path))])
    trashed: list[Path] = []
    monkeypatch.setattr(window_collection, "move_to_trash", lambda path: trashed.append(path) or 1)
    asked: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "question", lambda *args, **how: asked.append(args[1]) or QMessageBox.Yes
    )
    # (An unanswered warning, "The Trash isn't available", fails the test.)
    for delete in (
        lambda: window._delete_kept(elena.id),
        lambda: window._delete_chosen([elena], [elena]),
    ):
        slow.go.clear()
        press_cancel_once_it_is_up(window)
        delete()
        assert elena.id in [kept.id for kept in window._kept()]
    assert len(asked) == 2 and trashed == []
    slow.go.set()
    window._delete_kept(elena.id)
    assert elena.id not in [kept.id for kept in window._kept()] and trashed


def test_cancel_between_many_short_pieces_is_answered(app, monkeypatch):  # noqa: F811
    """A backup of a thousand small files is a thousand short pieces, none
    long enough for a dialog of its own."""
    monkeypatch.setattr(user_files, "SHOW_AFTER_MS", 60)
    done = 0
    up: list[bool] = []
    with user_files.Waiting("Reading…") as waiting:
        with pytest.raises(user_files.Cancelled):
            for _ in range(200):
                waiting.run(lambda _cancel: time.sleep(0.005))
                done += 1
                if (progress := _progress()) is not None and not up:
                    up.append(True)
                    button = progress.findChildren(QPushButton)[0]
                    QTimer.singleShot(0, button, button.click)
    assert up and done < 200
    assert _progress() is None
