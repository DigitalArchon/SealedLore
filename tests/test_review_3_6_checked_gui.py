"""Reading a file in, and cleaning what is in it, off the window's thread (Dec
30 2026): a clip's hidden data was looked for all through it on the window's
own, some tenths of a second a megabyte at worst, in a card, a backup, a
scenario, a file for a card, and once more in every card going out."""

from __future__ import annotations

import base64
import io
import json
import os
import sys
import threading
import time
import zipfile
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

import sealedlore.gui.ref_images as ref_images  # noqa: E402
import sealedlore.gui.window_collection as window_collection  # noqa: E402
import sealedlore.storage.video_meta as video_meta  # noqa: E402
from sealedlore import threads  # noqa: E402
from sealedlore.engine.plot_md import ParsedPlotFile, PlotPicture  # noqa: E402
from sealedlore.gui import file_dialogs, user_files  # noqa: E402
from sealedlore.models.lore import LoreEntry  # noqa: E402
from sealedlore.models.scenario import Scenario  # noqa: E402
from sealedlore.models.story import Story  # noqa: E402
from sealedlore.phone.api import Refused  # noqa: E402
from sealedlore.providers.card_links import Fetched  # noqa: E402
from sealedlore.storage import archive, collection, collection_backup, scenario  # noqa: E402
from sealedlore.storage.image_meta import stripped_or_same  # noqa: E402
from sealedlore.storage.picture_store import DiskPictures  # noqa: E402
from sealedlore.storage.repository import StoryBundle, save_story_bundle  # noqa: E402
from tests.test_card_files import charx_of_files  # noqa: E402
from tests.test_collection_gui import app, kept_elena, window  # noqa: E402, F401 - fixtures
from tests.test_phone_window import open_window, sockets  # noqa: E402, F401 - sockets is a fixture
from tests.test_review_3_6_kinds_fixfiles import _camera_clip  # noqa: E402
from tests.test_review_3_6_kinds_fixfiles_gui import _grey_png  # noqa: E402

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


# --- what a reader of the first version of this found ----------------------------------------


@pytest.fixture
def shrunk(monkeypatch) -> list[bool]:
    """Any picture of more than 100 by 100 is too large here; for each made
    smaller, whether it was on the window's thread."""
    found: list[bool] = []
    here = threading.get_ident()
    real = ref_images._made_smaller

    def smaller(data: bytes) -> bytes | None:
        found.append(threading.get_ident() == here)
        return real(data)

    monkeypatch.setattr(ref_images, "PIXELS_MOST", 10_000)
    monkeypatch.setattr(ref_images, "PIXELS_READ_MOST", 1_000_000)
    monkeypatch.setattr(ref_images, "_made_smaller", smaller)
    return found


def _large() -> bytes:
    return _grey_png(150, 150)


SMALLER = "more than 0 million pixels and was made smaller"  # (100 by 100, in millions)


def test_a_cards_pictures_are_made_smaller_off_the_windows_thread_and_it_is_said_once(
    app,  # noqa: F811
    window,  # noqa: F811
    tmp_path,
    monkeypatch,
    shrunk,
):
    """Reading alone had gone off it: a card of 350 KB can hold two hundred
    pictures that take a second and more each to make smaller, as they were
    kept, on the window's thread, with nothing to stop them."""
    files = {f"view{n}.png": _grey_png(150, 150 + n) for n in range(3)}
    card = charx_of_files(tmp_path, files)
    said: list = []
    monkeypatch.setattr(window, "_say_left_out", lambda *args: said.append(args))

    def off_it(what: str, count: int) -> None:
        assert shrunk == [False] * count, what
        shrunk.clear()

    window._import_to_collection([str(card)])
    off_it("cards into Your characters", 3)
    window._import_file_at(str(card))
    off_it("File → Import…", 3)
    for _title, _lead, notes in said:
        assert sum(SMALLER in note for note in notes) == 1
    store = window._collection_store()
    for kept in window._kept()[-2:]:
        for asset in kept.tavern.assets:
            size = ref_images.shape_of(store.read(asset.file))
            assert size.width() * size.height() <= 10_000
    file = io.BytesIO(card.read_bytes())
    found = window._read_fetched(Fetched(file, "elena.charx", "example.test"))
    off_it("by a link", 3)
    assert len(found.cleaned) == 1 and SMALLER in found.cleaned[0]
    # For its lorebook alone, its pictures aren't touched.
    window._read_card(card, quietly=True)
    assert shrunk == []

    elena = window._kept()[-1]
    pack = tmp_path / "faces.zip"
    with zipfile.ZipFile(pack, "w") as zipped:
        zipped.writestr("joy.png", _large())
        zipped.writestr("anger.png", _large())
    monkeypatch.setattr(file_dialogs, "open_file_name", lambda *a, **k: (str(pack), ""))
    window._collection_expressions(elena.id)
    off_it("an expression pack", 2)
    assert {ref.expression for ref in elena.reference_images} >= {"joy", "anger"}

    (tmp_path / "well.png").write_bytes(_large())
    read: list[bool] = []
    here = threading.get_ident()
    real = ref_images.picture_bytes
    monkeypatch.setattr(
        ref_images,
        "picture_bytes",
        lambda source: (read.append(threading.get_ident() == here), real(source))[1],
    )
    parsed = ParsedPlotFile(scenario=Scenario(title="The well"))
    parsed.scenario.lore.append(LoreEntry(id="well", title="The well", content="Deep."))
    parsed.pictures.append(
        PlotPicture(
            owner_id="well",
            owner_kind="lore",
            owner_name="The well",
            source="well.png",
            caption="",
            line=3,
        )
    )
    assert ref_images.load_plot_pictures(parsed, tmp_path) == []
    assert read == [False] and parsed.scenario.reference_files


def test_a_read_that_ends_by_itself_as_cancel_is_pressed_is_cancelled_all_the_same(app):  # noqa: F811
    """Let go of, a thread stops at the next file with a `Stopped` of its
    own, or ends with a value: looked at after it had, the one came out of
    the window's slot in place of Cancelled (the cards read by then lost,
    nothing said) and the other went on to be kept."""

    def ending(raises: bool):
        ended = threading.Event()

        def work(cancel: threading.Event) -> str:
            try:
                assert cancel.wait(20)
                if raises:
                    raise threads.Stopped()
                return "kept after all"
            finally:
                ended.set()

        return ended, work

    for raises in (True, False):
        ended, work = ending(raises)
        timer = QTimer()

        def look(timer=timer, ended=ended) -> None:
            if (progress := _progress()) is None:
                return
            timer.stop()
            # After the wait's own answer to the press, and before it looks
            # at the thread again: the thread has ended by then.
            progress.canceled.connect(lambda: (ended.wait(20), time.sleep(0.05)))
            next(b for b in progress.findChildren(QPushButton) if b.text() == "Cancel").click()

        timer.timeout.connect(look)
        timer.start(20)
        with pytest.raises(user_files.Cancelled):
            user_files.off_the_window("Reading…", work)


def test_a_cancel_pressed_while_the_last_card_goes_to_the_trash_deletes_nobody(
    app,  # noqa: F811
    window,  # noqa: F811
    tmp_path,
    monkeypatch,
):
    """Written and moved to the Trash by the window's own thread, with the
    dialog up: the press was heard after the last of them, and everyone
    chosen was deleted all the same. A restore's the same."""
    monkeypatch.setattr(user_files, "SHOW_AFTER_MS", 0)
    elena = kept_elena(window, tmp_path, monkeypatch)
    window._import_to_collection([str(charx_of_files(tmp_path, {"wind.txt": b"wind"}))])
    both = list(window._kept())
    assert len(both) == 2
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **how: QMessageBox.Yes)
    trashed: list[Path] = []

    def press() -> None:
        button = next(b for b in _progress().findChildren(QPushButton) if b.text() == "Cancel")
        QTimer.singleShot(0, button, button.click)

    def move(path: Path) -> bool:
        trashed.append(path)
        if len(trashed) == 2:
            press()
        return True

    monkeypatch.setattr(window_collection, "move_to_trash", move)
    window._delete_chosen(both, both)
    assert len(trashed) == 2 and list(window._kept()) == both
    assert window.statusBar().currentMessage() == "Nobody was deleted."

    backup = tmp_path / "mine.sealedlore-characters.zip"
    store = window._collection_store()
    collection_backup.write_backup(backup, both, store, images=[])
    bundle = window._collection_session().bundle
    bundle.cast[:] = [elena.model_copy(update={"id": "jane", "name": "Jane Moss"}, deep=True)]
    bundle.cast[0].reference_images = []
    for card in both:
        for file in collection.files_of(card):
            store.remove(file)
    real = DiskPictures.write

    def write(self, file: str, data: bytes) -> None:
        real(self, file, data)
        if _progress() is not None:  # (gone once it was pressed)
            press()

    monkeypatch.setattr(DiskPictures, "write", write)
    window.restore_collection(backup)
    assert [kept.name for kept in window._kept()] == ["Jane Moss"]
    assert window.statusBar().currentMessage().startswith("Nothing was restored")
    assert not any(store.read(file) for card in both for file in collection.files_of(card))


def test_a_save_tried_again_amid_a_restore_takes_no_file_it_is_about_to_name(
    app,  # noqa: F811
    window,  # noqa: F811
    tmp_path,
    monkeypatch,
    slow,
):
    """A delete whose save failed leaves its files owed a removal. The save,
    tried again while a backup of hers is being put back, worked, and took
    the portrait the restore had just found here."""
    elena = kept_elena(window, tmp_path, monkeypatch)
    slow.go.set()
    window._add_card_files(elena, [str(clip(tmp_path))])
    slow.go.clear()
    store = window._collection_store()
    backup = tmp_path / "mine.sealedlore-characters.zip"
    collection_backup.write_backup(backup, window._kept(), store, images=[])
    files = collection.files_of(elena)
    session = window._collection_session()
    monkeypatch.setattr(session, "save", lambda: False)
    monkeypatch.setattr(window, "_say_not_saved", lambda *args: None)
    window._card_files_gone.update(collection.forget(session.bundle, elena))
    window._save_collection()  # the disk is full
    monkeypatch.undo()
    monkeypatch.setattr(video_meta, "strip_video_metadata", lambda data: slow.go.wait(20) and data)
    again: list[bool] = []

    def tick() -> None:
        again.append(window._save_collection(quiet=True))
        slow.go.set()

    timer = QTimer(window)
    timer.setSingleShot(True)
    timer.timeout.connect(tick)
    timer.start(150)
    window.restore_collection(backup)
    assert again == [True] and elena.id in [kept.id for kept in window._kept()]
    assert all(store.read(file) for file in files), "every file of hers is here"
    window._save_collection()
    assert all(store.read(file) for file in files)


def test_pictures_of_a_read_let_go_of_are_no_longer_made_smaller(monkeypatch):
    """They went on after Cancel, a second each, holding every other picture
    up."""
    made: list[bool] = []
    monkeypatch.setattr(ref_images, "PIXELS_MOST", 10_000)
    monkeypatch.setattr(ref_images, "_made_smaller", lambda data: made.append(True) or data)
    outcome: list[object] = []

    def body() -> None:
        ident = threading.get_ident()
        threads.let_go_of(ident)
        try:
            ref_images.clean_incoming({"a.png": _large(), "b.png": _large()})
        except threads.Stopped as exc:
            outcome.append(exc)
        finally:
            threads.forget_let_go(ident)

    thread = threading.Thread(target=body)
    thread.start()
    thread.join(10)
    assert len(outcome) == 1 and made == []


def test_every_way_in_ends_quietly_on_a_cancel_and_leaves_what_was_open(
    app,  # noqa: F811
    window,  # noqa: F811
    tmp_path,
    monkeypatch,
):
    """Nothing raised out of a slot, nobody and nothing kept, no box (one
    unanswered fails the test), and no memory-only scene or chat left for a
    file that never came."""
    elena = kept_elena(window, tmp_path, monkeypatch)
    window._add_card_files(elena, [str(clip(tmp_path))])
    monkeypatch.undo()
    card = charx_of_files(tmp_path, {"ride.mp4": _camera_clip()})
    monkeypatch.setattr(file_dialogs, "open_file_name", lambda *a, **k: (str(card), ""))
    monkeypatch.setattr(
        window, "_leave_for_new", lambda: pytest.fail("left what was open for nothing")
    )
    book = tmp_path / "book.json"
    book.write_text('{"entries": {"0": {"key": ["fog"], "content": "A fog bell."}}}')
    story = StoryBundle(story=Story(title="Open"))
    save_story_bundle(story, root=window.root)
    window.open_story(story.story.id)
    before = window._collection_session().bundle.model_dump_json()
    lore = len(window.session.bundle.lore)
    cancelled: list[bool] = []

    def run(self, work, words=None, **lasting):
        cancelled.append(True)
        raise user_files.Cancelled()

    monkeypatch.setattr(user_files.Waiting, "run", run)
    ways = {
        "a file": lambda: window._import_file_at(str(card)),
        "a scenario": lambda: window._import_scenario(tmp_path / "a.sealedlore-scenario.json"),
        "a story backup": lambda: window._import_archive(tmp_path / "a.sealedlore-archive.json"),
        "a card": lambda: window._import_card(card),
        "a card to the cast": lambda: window.import_card_to_cast(card),
        "a lorebook": lambda: window.import_lorebook(book),
        "lorebooks": lambda: window.import_lorebooks([book]),
        "a character's lorebook": lambda: window._collection_lorebook("import", elena.id),
        "their expressions": lambda: window._collection_expressions(elena.id),
        "a story's expressions": lambda: window.import_expressions("nobody"),
        "a swap from a file": lambda: window._card_file_now(window),
        "Replace…": lambda: window._replace_card_file(elena, 0),
        "a story from the card": lambda: window._story_from_kept(elena.id),
        "cards": lambda: window._import_to_collection([str(card)]),
        "a restore": lambda: window.restore_collection(card),
        "a file for a card": lambda: window._add_card_files(elena, [str(card)]),
    }
    for what, way in ways.items():
        cancelled.clear()
        assert way() is None, what
        assert cancelled or what == "a story's expressions", what
    fetch = object()
    window._link_fetch, window._link_where = fetch, "story"
    monkeypatch.setattr(window, "stop_link_fetch", lambda: None)
    file = io.BytesIO(card.read_bytes())
    window._on_link_fetched(fetch, Fetched(file, "elena.charx", "example.test"))
    assert window.session.story.title == "Open" and len(window.session.bundle.lore) == lore
    assert window._collection_session().bundle.model_dump_json() == before


def test_cards_and_files_read_before_a_cancel_are_kept_and_the_rest_said(
    app,  # noqa: F811
    window,  # noqa: F811
    tmp_path,
    monkeypatch,
):
    elena = kept_elena(window, tmp_path, monkeypatch)
    monkeypatch.undo()
    said: list = []
    monkeypatch.setattr(window, "_say_left_out", lambda *args: said.append(args))
    monkeypatch.setattr(window, "_warn_plain", lambda *args: said.append(args))
    real = user_files.Waiting.run
    left = [1]

    def run(self, work, words=None, **lasting):
        if not left[0]:
            raise user_files.Cancelled()
        left[0] -= 1
        return real(self, work, words)

    monkeypatch.setattr(user_files.Waiting, "run", run)
    card = str(charx_of_files(tmp_path, {"wind.txt": b"wind"}))
    was = len(window._kept())
    window._import_to_collection([card, card, card])
    assert len(window._kept()) == was + 1
    assert said[-1][2][-1] == "Cancel was pressed: the rest weren't read."
    left[0] = 1
    held = len(elena.tavern.assets)
    window._add_card_files(elena, [str(clip(tmp_path)), str(clip(tmp_path, "home.mp4"))])
    assert len(elena.tavern.assets) == held + 1
    assert said[-1][1:] == ("Added 1.", ["Cancel was pressed: the rest weren't added."])
    # None read, but one that couldn't be: that is still said.
    left[0] = 1
    (tmp_path / "torn.charx").write_bytes(b"PK")
    window._import_to_collection([str(tmp_path / "torn.charx"), card])
    assert said[-1][0] == "Could not import" and "torn.charx" in said[-1][1]


def test_the_characters_are_as_they_were_when_the_last_step_of_a_restore_fails(
    tmp_path, monkeypatch
):
    """Their files are in, and the list of drawn pictures can't be written."""
    from tests.test_review_3_6_kinds_fixfiles import _backed_up, _characters

    new = _characters(tmp_path / "new")
    jane = collection.kept("Jane Moss")
    new.bundle.cast.append(jane)

    def full(self, images) -> None:
        raise OSError(28, "No space left on device")

    path = _backed_up(tmp_path)
    monkeypatch.setattr(DiskPictures, "add_images", full)
    with collection_backup.open_backup(path) as backup:
        for replace in (False, True):
            with pytest.raises(collection_backup.BackupError, match="Nothing of it was put back"):
                collection_backup.restore(backup, new.bundle, new.pictures, replace=replace)
            assert new.bundle.cast == [jane]
    new.close(wait_seconds=1)


@pytest.mark.skipif(sys.platform == "win32", reason="phone access is Linux only for now")
def test_a_phone_told_the_desktop_waits_is_told_when_it_does_no_longer(
    app,  # noqa: F811
    tmp_path,
    sockets,  # noqa: F811
    story,
    cast,
    monkeypatch,
):
    """A passage ended while cards were read in: the state sent then said the
    desktop was waiting, nothing said it wasn't any more, and the page kept
    Send off."""
    window, _phone = open_window(tmp_path, sockets, story, cast, ["x"])  # noqa: F811
    told: list[bool] = []
    service = window._phone
    monkeypatch.setattr(
        service,
        "publish",
        lambda event, data, **how: told.append(data["desktop_waiting"]) if event == "state" else 0,
    )
    user_files.off_the_window("Reading…", lambda _cancel: time.sleep(0.2), parent=window)
    assert told == [], "nothing to say where no state went out"
    QTimer.singleShot(80, window, service.publish_state)  # as a job's end does
    user_files.off_the_window("Reading…", lambda _cancel: time.sleep(0.3), parent=window)
    deadline = time.monotonic() + 5
    while told != [True, False] and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    assert told == [True, False]
    assert not service._waited.isActive()
