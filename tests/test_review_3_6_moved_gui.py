"""What a reader found of reading files in off the window's thread (Dec 30
2026): the app crashed as it closed after a Cancel, a dialog held no window
back, a Cancel pressed as the work ended did nothing, pictures on a share
were still made ready on the window's thread, and forty lorebooks said
nothing."""

from __future__ import annotations

import dataclasses
import json
import os
import shutil
import threading
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import Qt, QTimer  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QMessageBox,
    QProgressDialog,
    QPushButton,
)

import sealedlore.gui.ref_images as ref_images  # noqa: E402
import sealedlore.gui.window_tavern as window_tavern  # noqa: E402
from sealedlore import threads  # noqa: E402
from sealedlore.engine.plot_md import ParsedPlotFile, PlotPicture  # noqa: E402
from sealedlore.gui import image_codec, user_files  # noqa: E402
from sealedlore.gui.cast_board import Thumbs  # noqa: E402
from sealedlore.models.lore import LoreEntry  # noqa: E402
from sealedlore.models.scenario import Scenario  # noqa: E402
from sealedlore.models.story import Story  # noqa: E402
from sealedlore.storage import disk, lorebooks  # noqa: E402
from sealedlore.storage.picture_store import MemoryPictures  # noqa: E402
from sealedlore.storage.repository import StoryBundle, save_story_bundle  # noqa: E402
from sealedlore.storage.tavern_cards import TavernCard  # noqa: E402
from tests.test_collection_gui import app, window  # noqa: E402, F401 - fixtures
from tests.test_never_freeze import _run_python  # noqa: E402
from tests.test_review_3_6_kinds_fixfiles_gui import _grey_png  # noqa: E402
from tests.test_tavern import png_card  # noqa: E402

SHARE_WORDS = "from the network share"


def _progress() -> QProgressDialog | None:
    return next(
        (
            widget
            for widget in QApplication.topLevelWidgets()
            if isinstance(widget, QProgressDialog) and widget.isVisible()
        ),
        None,
    )


def _press(progress: QProgressDialog) -> None:
    next(b for b in progress.findChildren(QPushButton) if b.text() == "Cancel").click()


def _said(window, monkeypatch) -> list[str]:  # noqa: F811
    """What the window's boxes would say."""
    said: list[str] = []
    monkeypatch.setattr(
        window, "_warn_plain", lambda title, message, notes=(): said.extend([message, *notes])
    )
    monkeypatch.setattr(
        window, "_say_left_out", lambda title, lead, notes: said.extend([lead, *notes])
    )
    return said


# --- the app closed while a thread let go of is still at a picture --------------------------


def test_the_app_ends_with_a_thread_let_go_of_still_at_a_picture(tmp_path):
    """Cancel on a card of large pictures, then the window closed: the
    thread was in Qt's picture code as Python took Qt down, and the app
    crashed (a segfault, three times of three)."""
    printed = _run_python(
        """
        import atexit, sys, time
        from PySide6 import QtCore
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication
        from sealedlore import threads
        from sealedlore.gui import app as gui_app

        done = []
        atexit.register(lambda: print("exit handlers ran", flush=True))
        torn_down = getattr(QtCore, "__moduleShutdown", None)
        if torn_down is not None:
            real = torn_down
            atexit.unregister(torn_down)
            def shutdown():
                print("Qt taken down with it still at work", flush=True)
                real()
            setattr(QtCore, "__moduleShutdown", shutdown)
            atexit.register(shutdown)
        qt = QApplication([])
        threads.BackgroundThread(target=lambda: time.sleep(30), name="user-file").start()
        QTimer.singleShot(0, qt.quit)
        code = gui_app._leave(qt.exec())
        print("left the ordinary way", flush=True)
        raise SystemExit(code)
        """,
        env={"HOME": str(tmp_path)},
    )
    assert "exit handlers ran" in printed
    assert "taken down" not in printed and "ordinary way" not in printed


# --- a dialog that holds the window behind it back --------------------------------------------


def test_a_dialog_made_with_no_window_in_front_still_holds_them_all_back(
    app,  # noqa: F811
    window,  # noqa: F811
    monkeypatch,
):
    """None is in front a moment after the desktop's own file dialog closes:
    "Reading its pictures…" belonged to no window then, and a click on the
    window behind it began the same import again beside the first."""
    window.show()
    app.processEvents()
    monkeypatch.setattr(QApplication, "activeWindow", staticmethod(lambda: None))
    up: list[tuple] = []

    def look() -> None:
        if (progress := _progress()) is not None and not up:
            up.append((progress.parentWidget(), progress.windowModality()))
            go.set()

    go = threading.Event()
    timer = QTimer(window)
    timer.timeout.connect(look)
    timer.start(20)
    user_files.off_the_window("Reading…", lambda _cancel: go.wait(20))
    timer.stop()
    assert up == [(window, Qt.ApplicationModal)]


def test_a_wait_never_stands_over_the_dialog_of_the_one_before_it(
    app,  # noqa: F811
    window,  # noqa: F811
    monkeypatch,
):
    """Hidden, that one can still be said to be in front a moment before it is
    deleted: this one's dialog went with it, and nothing ended the wait."""
    window.show()
    app.processEvents()
    before = user_files.Waiting("The first", window)
    gone = before._dialog()
    monkeypatch.setattr(QApplication, "activeWindow", staticmethod(lambda: gone))
    gone.hide()
    waiting = user_files.Waiting("The second")
    assert waiting._parent is window  # or what follows never ends
    before.close()
    assert waiting.run(lambda _cancel: time.sleep(0.3) or "done") == "done"
    waiting.close()


def _plot(folder: Path, count: int = 2) -> ParsedPlotFile:
    """A plot file's reading, a place with that many pictures beside it."""
    parsed = ParsedPlotFile(scenario=Scenario(title="The well"))
    parsed.scenario.lore.append(LoreEntry(id="well", title="The well", content="Deep."))
    for number in range(count):
        (folder / f"well{number}.png").write_bytes(_grey_png(40, 40 + number))
        parsed.pictures.append(
            PlotPicture(
                owner_id="well",
                owner_kind="lore",
                owner_name="The well",
                source=f"well{number}.png",
                caption="",
                line=3 + number,
            )
        )
    return parsed


def test_a_plot_files_pictures_are_read_over_the_window_that_imports_them(
    app,  # noqa: F811
    window,  # noqa: F811
    tmp_path,
    monkeypatch,
):
    over: list = []
    real = user_files.Waiting

    class Watched(real):
        def __init__(self, words, parent=None):
            over.append(parent)
            super().__init__(words, parent)

    monkeypatch.setattr(user_files, "Waiting", Watched)
    (tmp_path / "well.png").write_bytes(_grey_png(40, 40))
    plot = tmp_path / "well.md"
    plot.write_text(
        "---\ntitle: The well\n---\n\n# World\n\nA farm.\n\n# Characters\n\n## John\n\n"
        "- role: player\n- picture: well.png\n\nA man.\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(QMessageBox, "exec", lambda box: QMessageBox.Yes)
    parsed = window._read_plot_file(plot)
    assert parsed.scenario.reference_files
    assert over == [window]


# --- pictures on a share, made ready off the window's thread too -------------------------------


def test_a_plot_files_pictures_on_a_share_are_made_ready_off_the_windows_thread(
    app,  # noqa: F811
    tmp_path,
    monkeypatch,
):
    """Read off it, each was then decoded, scaled and written on it: half a
    second and more a photograph, with the window held."""
    monkeypatch.setattr(disk, "remote", lambda path, mountinfo=None: True)
    here = threading.get_ident()
    on_it: list[bool] = []
    real = ref_images._prepared
    monkeypatch.setattr(
        ref_images,
        "_prepared",
        lambda *args: (on_it.append(threading.get_ident() == here), real(*args))[1],
    )
    parsed = _plot(tmp_path)
    assert ref_images.load_plot_pictures(parsed, tmp_path) == []
    assert on_it == [False, False] and len(parsed.scenario.reference_files) == 2
    # What can't be read is said as it was, and stops no other.
    parsed = _plot(tmp_path)
    (tmp_path / "well0.png").write_bytes(b"not a picture")
    (tmp_path / "well1.png").unlink()
    parsed.pictures.append(dataclasses.replace(parsed.pictures[0], source="../out.png"))
    problems = [p.message for p in ref_images.load_plot_pictures(parsed, tmp_path)]
    assert "isn't a picture this app can read" in problems[0]
    assert "there is no such file beside the plot file" in problems[1]
    assert "leads outside the plot file's folder" in problems[2]


def test_cancel_on_a_share_leaves_the_rest_of_a_plots_pictures_out(
    app,  # noqa: F811
    tmp_path,
    monkeypatch,
):
    """A guard."""
    monkeypatch.setattr(disk, "remote", lambda path, mountinfo=None: True)
    monkeypatch.setattr(user_files, "SHOW_AFTER_MS", 60)
    asked: list[str] = []

    def slow(path, *, cancel=None, limit=None, within=None):
        asked.append(Path(path).name)
        assert cancel.wait(20)
        raise disk.Cancelled()

    monkeypatch.setattr(disk, "read_bytes", slow)
    words: list[str] = []

    def look() -> None:
        if (progress := _progress()) is not None:
            words.append(progress.labelText())
            _press(progress)

    timer = QTimer()
    timer.timeout.connect(look)
    timer.start(20)
    problems = ref_images.load_plot_pictures(_plot(tmp_path, 3), tmp_path)
    timer.stop()
    assert asked == ["well0.png"] and SHARE_WORDS in words[0]
    assert len(problems) == 3 and all("Cancel was pressed" in p.message for p in problems)


# --- a Cancel pressed as the work ends -----------------------------------------------------------


def test_a_cancel_pressed_as_the_work_ends_is_heard(app, monkeypatch):  # noqa: F811
    """The thread had ended and the window had yet to look (every 20 ms):
    the press did nothing, and what was cancelled was kept."""
    monkeypatch.setattr(user_files, "SHOW_AFTER_MS", 60)
    ended = threading.Event()

    def work(_cancel: threading.Event) -> str:
        time.sleep(0.2)
        ended.set()
        return "kept after all"

    def look() -> None:
        # On the window's thread, before the wait's own look at the thread.
        if (progress := _progress()) is not None:
            timer.stop()
            assert ended.wait(20)
            time.sleep(0.05)
            _press(progress)

    timer = QTimer()
    timer.timeout.connect(look)
    timer.start(5)
    with pytest.raises(user_files.Cancelled):
        user_files.off_the_window("Reading…", work)


@pytest.mark.parametrize("by", ["write_bytes", "Folder", "off_the_window"])
def test_a_file_written_whole_as_cancel_is_pressed_is_said_to_be(app, tmp_path, monkeypatch, by):  # noqa: F811
    """The new backup stood on the share, and the author was told it wasn't
    written. What comes after it isn't begun."""
    monkeypatch.setattr(disk, "remote", lambda path, mountinfo=None: True)
    monkeypatch.setattr(user_files, "SHOW_AFTER_MS", 60)
    target = tmp_path / "A story.sealedlore-story.zip"
    target.write_bytes(b"the old backup")
    ended = threading.Event()

    def write(path, data=None, *, source=None, cancel=None) -> None:
        time.sleep(0.2)
        Path(path).write_bytes(data)
        ended.set()

    def look() -> None:
        if (progress := _progress()) is not None and not ended.is_set():
            assert ended.wait(20)
            time.sleep(0.03)  # its thread's last steps, under its own lock
            _press(progress)

    monkeypatch.setattr(disk, "write_bytes", write)
    timer = QTimer()
    timer.timeout.connect(look)
    timer.start(5)
    if by == "write_bytes":
        user_files.write_bytes(target, b"the new one")
    elif by == "off_the_window":
        work = lambda cancel: write(target, b"the new one")  # noqa: E731
        user_files.off_the_window("Writing…", work, lasting=True)
    else:
        with user_files.Folder(tmp_path) as folder:
            folder.write(target, b"the new one")
            with pytest.raises(user_files.Cancelled):
                folder.write(tmp_path / "another", b"")
        assert not (tmp_path / "another").exists()
    timer.stop()
    assert ended.is_set() and target.read_bytes() == b"the new one"


def test_a_picture_isnt_begun_to_be_written_again_once_cancel_was_pressed(monkeypatch):
    """Only an import's own cleaning looked: a large picture added from a
    share went on being encoded for seconds, every other picture waiting."""
    written: list[str] = []
    monkeypatch.setattr(ref_images, "encoded", lambda image, fmt, quality: written.append(fmt))
    ended: list[BaseException] = []
    data = _grey_png(3000, 40)

    def prepare() -> None:
        ident = threading.get_ident()
        threads.let_go_of(ident)
        try:
            ref_images.picture_bytes_of(data, ".png")
        except threads.Stopped as exc:
            ended.append(exc)
        finally:
            threads.forget_let_go(ident)

    thread = threads.BackgroundThread(target=prepare)
    thread.start()
    thread.join(20)
    assert ended and not written


def test_a_box_that_lists_sixty_files_still_shows_its_button(window, monkeypatch, tmp_path):  # noqa: F811
    """One line for each, and the button stood below the screen's bottom."""
    boxes: list[tuple[str, str, str]] = []
    monkeypatch.setattr(
        QMessageBox,
        "exec",
        lambda box: boxes.append((box.text(), box.informativeText(), box.detailedText())),
    )
    paths = [tmp_path / f"notes-{number}.json" for number in range(60)]
    for path in paths:
        path.write_text("{}")
    window.import_lorebooks(paths)
    ((text, listed, whole),) = boxes
    assert text.startswith("60 files") and listed.endswith("…and 52 more")
    assert len(listed.splitlines()) == 9 and "notes-0.json" in listed
    assert all(path.name in whole for path in paths)
    boxes.clear()
    window._say_left_out("A card", "Read.", [f"note {number}" for number in range(40)])
    window._say_left_out("A card", "Read.", ["one", "two"])
    assert boxes[0][1].endswith("…and 32 more") and boxes[1] == ("Read.", "• one\n• two", "")


def _cards(tmp_path: Path, names: tuple[str, ...]) -> list[str]:
    paths = []
    for name in names:
        folder = tmp_path / name
        folder.mkdir()
        data = {"spec": "chara_card_v2", "spec_version": "2.0"}
        card = png_card(folder, {"chara": {**data, "data": {"name": name, "description": "d"}}})
        paths.append(str(shutil.copy(card, tmp_path / f"{name}.png")))
    return paths


def test_no_cancel_is_offered_as_the_last_file_is_kept(
    app,  # noqa: F811
    window,  # noqa: F811
    tmp_path,
    monkeypatch,
):
    """By then there is nothing left to cancel: pressed there, it did
    nothing and everything was kept."""
    monkeypatch.setattr(user_files, "SHOW_AFTER_MS", 0)
    up: list[bool] = []
    real = window._kept_from_card
    monkeypatch.setattr(
        window,
        "_kept_from_card",
        lambda card, came: (up.append(_progress() is not None), real(card, came))[1],
    )
    window._import_to_collection(_cards(tmp_path, ("Ann", "Ben", "Cat")))
    assert up == [True, True, False]
    assert [card.name for card in window._kept()] == ["Ann", "Ben", "Cat"]

    up.clear()
    import sealedlore.storage.collection as collection

    real_add = collection.add_file
    monkeypatch.setattr(
        collection,
        "add_file",
        lambda *args: (up.append(_progress() is not None), real_add(*args))[1],
    )
    files = []
    for number in range(3):
        files.append(str(tmp_path / f"view{number}.png"))
        Path(files[-1]).write_bytes(_grey_png(20, 20 + number))
    window._add_card_files(window._kept()[0], files)
    assert up == [True, True, False]


# --- a card's own picture that isn't kept, beside one made smaller ------------------------------


def test_a_cards_picture_that_isnt_kept_is_said_whatever_became_of_the_others(
    app,  # noqa: F811
    window,  # noqa: F811
    tmp_path,
    monkeypatch,
):
    """That an expression had been made smaller was taken for why the card's
    own picture wasn't there, and nothing said it wasn't."""
    monkeypatch.setattr(ref_images, "PIXELS_MOST", 10_000)
    monkeypatch.setattr(ref_images, "PIXELS_READ_MOST", 1_000_000)
    save_story_bundle(StoryBundle(story=Story(id="farm", title="The farm")), root=tmp_path / "data")
    window.open_story("farm")
    said = _said(window, monkeypatch)
    monkeypatch.setattr(window, "_ask_where_card_goes", lambda *args: (True, False))
    drawing = b"<svg xmlns='http://www.w3.org/2000/svg'/>"
    card = TavernCard(
        {"name": "Elena"}, picture=drawing, expressions=[("joy", _grey_png(150, 150))]
    )
    window._card_into_story(ref_images.clean_card(card))
    assert [c.name for c in window.session.cast] == ["Elena"]
    assert "Its picture is in a format SealedLore doesn't keep." in said
    assert sum("made smaller" in line for line in said) == 1


# --- many lorebooks at once -----------------------------------------------------------------------


def test_many_lorebooks_are_read_under_one_dialog_with_a_cancel(
    app,  # noqa: F811
    window,  # noqa: F811
    tmp_path,
    monkeypatch,
):
    """Each had a wait of its own, none long enough to say so: forty that
    took a moment apiece held the window with nothing said and no Cancel."""
    said = _said(window, monkeypatch)
    paths = []
    for number in range(30):
        entry = {"uid": 0, "key": ["well"], "comment": "The well", "content": "Deep."}
        paths.append(tmp_path / f"book{number}.json")
        paths[-1].write_text(json.dumps({"entries": {"0": entry}}), encoding="utf-8")
    paths[1].write_text("no lorebook", encoding="utf-8")
    paths[2].write_text("{}", encoding="utf-8")
    monkeypatch.setattr(user_files, "SHOW_AFTER_MS", 120)
    real = window_tavern.open_lorebook
    monkeypatch.setattr(
        window_tavern, "open_lorebook", lambda *args: (time.sleep(0.03), real(*args))[1]
    )
    before = len(window._lorebooks())

    def look() -> None:
        if (progress := _progress()) is not None:
            timer.stop()
            _press(progress)

    timer = QTimer(window)
    timer.timeout.connect(look)
    timer.start(5)
    window.import_lorebooks(paths)
    assert not timer.isActive()
    kept = window._lorebooks()[before:]
    # The ones read by then are kept, and what couldn't be read is said once.
    assert 0 < len(kept) < 28
    lead, first, second = said
    assert "2 files" in lead and "book1.json" in first and "book2.json" in second
    assert len(lorebooks.load_lorebooks(tmp_path / "data").books) == len(window._lorebooks())


# --- pictures while another thread is at one -----------------------------------------------------


def test_a_list_of_pictures_never_waits_for_one_being_written_off_the_window(app):  # noqa: F811
    """A picture of millions of pixels takes seconds to write, with every
    other picture waiting for it: the window stood still for up to six."""
    store = MemoryPictures(lambda *_: "")
    store.write("images/refs/a.png", _grey_png(30, 30))
    came: list = []
    told: list[bool] = []
    thumbs = Thumbs(lambda: store, lambda: told.append(True), app)
    held, go = threading.Event(), threading.Event()

    def writing() -> None:
        with image_codec.CODEC_LOCK:
            held.set()
            go.wait(20)

    thread = threads.BackgroundThread(target=writing)
    thread.start()
    assert held.wait(20)
    try:
        thumbs.fill("images/refs/a.png", 20, 20, came.append)
        began = time.monotonic()
        while time.monotonic() - began < 0.3:
            app.processEvents()
        assert came == [] and thread.is_alive()
    finally:
        go.set()
    thread.join(20)
    until = time.monotonic() + 20
    while not came and time.monotonic() < until:
        app.processEvents()
    assert len(came) == 1 and not came[0].isNull() and told


def test_a_picture_no_ones_any_more_is_not_written_again(monkeypatch):
    """Cancel pressed while it was read: writing it is most of the work, and
    holds every other picture up."""
    written: list[bool] = []
    monkeypatch.setattr(ref_images, "PIXELS_MOST", 10_000)
    monkeypatch.setattr(ref_images, "PIXELS_READ_MOST", 1_000_000)
    monkeypatch.setattr(ref_images, "encoded", lambda *args: written.append(True) or b"")
    real = ref_images.image_of

    def read(data: bytes):
        image = real(data)
        threads.let_go_of(threading.get_ident())
        return image

    monkeypatch.setattr(ref_images, "image_of", read)
    raised: list[BaseException] = []

    def clean() -> None:
        try:
            ref_images.clean_incoming({"a.png": _grey_png(150, 150)})
        except BaseException as exc:  # noqa: BLE001 - looked at below
            raised.append(exc)
        finally:
            threads.forget_let_go(threading.get_ident())

    thread = threads.BackgroundThread(target=clean)
    thread.start()
    thread.join(20)
    assert [type(exc) for exc in raised] == [threads.Stopped] and written == []
