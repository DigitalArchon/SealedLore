"""What the review of 3.6.0rc2 found in what is saved, read back, imported and
exported, the window's side (Dec 2026): each test fails on the code before
its fix, unless it says it holds what a fix must leave as it was. Every file
is made here."""

from __future__ import annotations

import ast
import errno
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

from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from sealedlore.engine.drafting import StoryDraft  # noqa: E402
from sealedlore.gui.main_window import MainWindow  # noqa: E402
from sealedlore.gui.window_collection import SAVE_DELAY_MS  # noqa: E402
from sealedlore.gui.window_phone import NO_TOR, NO_TOR_WINDOWS, SETTINGS_UNREAD  # noqa: E402
from sealedlore.models.character import Character  # noqa: E402
from sealedlore.models.config import Config, ProviderConfig  # noqa: E402
from sealedlore.models.generation import ReasoningConfig  # noqa: E402
from sealedlore.models.image import GeneratedImage, ImageRef  # noqa: E402
from sealedlore.models.lorebook import StoredLorebook  # noqa: E402
from sealedlore.models.story import Story  # noqa: E402
from sealedlore.models.video import GeneratedVideo  # noqa: E402
from sealedlore.providers.base import ProviderError  # noqa: E402
from sealedlore.providers.mock import MockChatProvider  # noqa: E402
from sealedlore.storage import atomic, collection, disk, lorebooks, repository  # noqa: E402
from sealedlore.storage.collection_backup import write_backup  # noqa: E402
from sealedlore.storage.library import story_listings  # noqa: E402
from sealedlore.storage.paths import COLLECTION_ID, story_dir  # noqa: E402
from sealedlore.storage.repository import (  # noqa: E402
    StoryBundle,
    load_config,
    load_story_bundle,
    read_api_log,
    save_config,
    save_story_bundle,
)
from tests.conftest import make_exchange  # noqa: E402


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, tmp_path: Path):
    window = MainWindow(root=tmp_path / "data", use_mock=True)
    yield window
    window.close()


@pytest.fixture
def said(monkeypatch) -> list[str]:
    """Every message box answered Ok, its words kept."""
    words: list[str] = []

    def exec_(box) -> int:
        words.append(f"{box.windowTitle()}: {box.text()} {box.informativeText()}")
        return QMessageBox.Ok

    monkeypatch.setattr(QMessageBox, "exec", exec_)
    return words


# --- S8: a characters backup whose log holds an id that isn't text ------------------


def test_characters_put_back_are_kept_whatever_their_log_holds(app, window, tmp_path, said):
    path = tmp_path / "theirs.sealedlore-characters.zip"
    log = [
        {"id": ["l1"], "kind": "image_response", "usage": {"cost": 0.25}},
        {"id": "l2", "kind": "image_response", "usage": {"cost": 0.5}},
    ]
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "manifest.json", json.dumps({"format": "sealedlore-characters", "version": 1})
        )
        marcus = collection.kept("Marcus").model_dump(mode="json")
        archive.writestr("characters.json", json.dumps([marcus]))
        archive.writestr("api_log.jsonl", "".join(json.dumps(entry) + "\n" for entry in log))
    window.restore_collection(path)
    app.processEvents()
    assert [c.name for c in load_story_bundle(COLLECTION_ID, window.root).cast] == ["Marcus"]
    assert [entry["id"] for entry in read_api_log(COLLECTION_ID, window.root)] == ["l2"]
    assert window.collection_shown()
    assert said == []


# --- S9: a plot file on a share, reached by a link in the home folder ---------------


def _png() -> bytes:
    from PySide6.QtGui import QImage

    from sealedlore.gui.image_codec import encoded

    image = QImage(4, 4, QImage.Format_RGB32)
    image.fill(0x5A6B7C)
    return encoded(image, "PNG")


@pytest.fixture
def share(tmp_path: Path, monkeypatch) -> Path:
    """A folder said to be a network share; whatever looks at it on the
    window's thread fails the test: once the share has gone, that look waits
    as long as the system does."""
    import builtins
    import io

    share = tmp_path / "mnt" / "nas"
    share.mkdir(parents=True)
    under = str(share.resolve())
    home = tmp_path / "home"
    home.mkdir()
    (home / "NAS").symlink_to(share)
    named = str(home / "NAS")
    mounts = f"20 1 0:20 / / rw - ext4 /dev/sda1 rw\n21 1 0:21 / {under} rw - cifs //nas/s rw\n"
    monkeypatch.setattr(disk, "_mount_table", lambda: mounts)

    def guard(real, *, link_itself: bool = False):
        def guarded(file=".", *args, **kwargs):
            if isinstance(file, (str, os.PathLike)):
                path = os.fspath(file)
                there = path.startswith((under, named + "/")) or (path == named and not link_itself)
                if there and threading.current_thread() is threading.main_thread():
                    raise AssertionError(f"{path} looked at on the window's thread")
            return real(file, *args, **kwargs)

        return guarded

    monkeypatch.setattr(io, "open", guard(io.open))
    monkeypatch.setattr(builtins, "open", guard(builtins.open))
    for name in ("open", "stat", "listdir", "scandir"):
        monkeypatch.setattr(os, name, guard(getattr(os, name)))
    for name in ("lstat", "readlink"):  # these look at the link, not what it names
        monkeypatch.setattr(os, name, guard(getattr(os, name), link_itself=True))
    return home / "NAS"


def _on_the_share(share: Path, name: str, data: bytes) -> None:
    """Written by a thread of its own, as only the window's is watched."""

    def write() -> None:
        path = share / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    writer = threading.Thread(target=write)
    writer.start()
    writer.join()


def _plot_file(*pictures: str) -> str:
    lines = "\n".join(f"- picture: {picture}" for picture in pictures)
    return f"""---
title: Doomsville
---

# World

Winter, years after the end.

# Characters

## John Smith

- role: player
{lines}

He keeps the farm.
"""


posix_only = pytest.mark.skipif(sys.platform == "win32", reason="Linux's mount table")


@posix_only
def test_a_plot_files_pictures_on_a_share_come_without_the_window_looking(
    app, window, share, tmp_path, monkeypatch
):
    _on_the_share(share, "john.png", _png())
    _on_the_share(share, "notes.png", b"not a picture")
    (tmp_path / "secret.png").write_bytes(_png())
    writer = threading.Thread(
        target=lambda: (share / "out.png").symlink_to(tmp_path / "secret.png")
    )
    writer.start()
    writer.join()
    text = _plot_file("john.png", "notes.png", "none.png", "out.png")
    _on_the_share(share, "Doomsville.md", text.encode("utf-8"))
    monkeypatch.setattr(QMessageBox, "exec", lambda box: QMessageBox.Yes)
    parsed = window._read_plot_file(share / "Doomsville.md")
    john = parsed.scenario.cast[0]
    assert [Path(ref.file).suffix for ref in john.reference_images] == [".png"]
    assert len(parsed.scenario.reference_files) == 1
    notes = {problem.line: problem.message for problem in parsed.problems}
    said_of = [notes[line] for line in sorted(notes)]
    assert len(said_of) == 3, said_of
    assert "isn't a picture" in said_of[0]
    assert "no such file" in said_of[1]
    assert "outside the plot file's folder" in said_of[2]


@posix_only
def test_a_share_that_has_gone_is_waited_for_once_not_once_a_picture(
    app, window, share, monkeypatch
):
    from sealedlore.engine.plot_md import parse_plot_markdown
    from sealedlore.gui.ref_images import load_plot_pictures

    asked: list[str] = []

    def gone(path, **_kwargs):
        asked.append(Path(path).name)
        raise disk.ShareGone(path)

    monkeypatch.setattr(disk, "read_bytes", gone)
    parsed = parse_plot_markdown(_plot_file("a.png", "b.png", "c.png"), fallback_title="x")
    problems = load_plot_pictures(parsed, share)
    assert asked == ["a.png"]
    assert len(problems) == 3
    assert all("network share" in problem.message for problem in problems)


@posix_only
def test_a_picture_linked_from_this_computer_to_a_share_is_outside_its_folder(share, tmp_path):
    from sealedlore.gui.ref_images import inside

    plots = tmp_path / "plots"
    plots.mkdir()
    (plots / "john.png").symlink_to(share / "john.png")
    assert inside(plots, "john.png") is None
    assert inside(share, "pictures/john.png") == share / "pictures" / "john.png"
    assert inside(share, "../john.png") is None
    assert inside(share, "/etc/john.png") is None


# --- S4: a picture much longer than it is high ---------------------------------------


@pytest.fixture
def scaled_at_most(monkeypatch):
    """Every picture's scaling watched: more pixels than ten screens' and the
    test fails there, before anything is made."""
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QPixmap

    real, most = QPixmap.scaled, 10 * 1920 * 1080

    def scaled(pixmap, *args):
        size, rest = (
            (args[0], args[1:]) if isinstance(args[0], QSize) else (QSize(*args[:2]), args[2:])
        )
        whole = pixmap.size().scaled(size, rest[0]) if rest else size
        assert whole.width() * whole.height() <= most, f"scaled to {whole.toTuple()}"
        return real(pixmap, *args)

    monkeypatch.setattr(QPixmap, "scaled", scaled)
    monkeypatch.setattr(QPixmap, "scaledToWidth", lambda *_a: pytest.fail("no limit on its height"))


def _striped(width: int, height: int):
    """Red, green and blue thirds along its longer side."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QPainter, QPixmap

    pixmap = QPixmap(width, height)
    painter = QPainter(pixmap)
    for third, colour in enumerate((Qt.red, Qt.green, Qt.blue)):
        if width >= height:
            painter.fillRect(third * width // 3, 0, width // 3 + 1, height, colour)
        else:
            painter.fillRect(0, third * height // 3, width, height // 3 + 1, colour)
    painter.end()
    return pixmap


THIN = pytest.mark.parametrize("shape", [(30000, 1), (1, 30000), (9000, 3), (3, 9000)])


@THIN
def test_a_long_thin_picture_fills_a_cell_without_being_made_whole(app, scaled_at_most, shape):
    from sealedlore.gui.ref_images import cover

    cell = cover(_striped(*shape), 150, 200)
    assert cell.size().toTuple() == (150, 200)
    # Its middle across; down, a sixth of what is cut off is cut above.
    middle = cell.toImage().pixelColor(75, 100).name()
    assert middle == ("#00ff00" if shape[0] > shape[1] else "#ff0000")


@THIN
def test_a_long_thin_picture_stands_behind_the_story_without_being_made_whole(
    app, scaled_at_most, shape
):
    from sealedlore.gui.image_codec import encoded
    from sealedlore.gui.transcript import TranscriptView

    view = TranscriptView()
    view.resize(1600, 900)
    assert view.set_background(encoded(_striped(*shape).toImage(), "PNG"))
    seen = view.grab().toImage().pixelColor(800, 450)
    assert seen.green() > max(seen.red(), seen.blue()), "its middle shows, under the wash"


@THIN
def test_a_long_thin_picture_stands_on_a_card_without_being_made_whole(app, scaled_at_most, shape):
    from sealedlore.gui.people_page import Person, PersonCard
    from sealedlore.gui.start_page import Card

    picture = _striped(*shape)
    john = Person(card_id="john", name="John", line="He keeps the farm.", picture="john.png")
    person = PersonCard(john, max_height=300, can_draw=False, can_play=False)
    person.resize(300, 500)
    person.set_pixmap(picture)
    assert person.picture.pixmap().width() == person.width()
    card = Card("Doomsville", "Winter.", picture=True)
    card.resize(300, 300)
    card.grab()
    card.set_picture(picture)
    assert card.picture.pixmap().width() == card.picture.width()


def test_a_long_thin_picture_picked_up_on_the_board_stays_small(app, scaled_at_most, monkeypatch):
    from PySide6.QtGui import QDrag
    from PySide6.QtWidgets import QWidget

    from sealedlore.gui.cast_board import _picture_drag

    carried = []
    monkeypatch.setattr(QDrag, "exec", lambda drag, *_a: carried.append(drag.pixmap().size()))
    source = QWidget()
    for shape in ((1, 3000), (3000, 1), (80, 120)):
        _picture_drag(source, "one", _striped(*shape))
    assert [size.toTuple() for size in carried] == [(1, 144), (72, 1), (72, 108)]


@pytest.mark.parametrize("shape", [(832, 1248), (1024, 1024), (1536, 864), (1920, 1080), (90, 60)])
@pytest.mark.parametrize("space", [(1433, 877), (1919, 700), (132, 176), (301, 160)])
def test_an_ordinary_picture_fills_a_space_as_it_did(app, shape, space):
    """Holds what must not change: scaled whole, then cut, pixel for pixel."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QLinearGradient, QPainter, QPixmap

    from sealedlore.gui.ref_images import cover

    picture = QPixmap(*shape)
    painter = QPainter(picture)
    slope = QLinearGradient(0, 0, *shape)
    slope.setColorAt(0, Qt.red)
    slope.setColorAt(0.5, Qt.cyan)
    slope.setColorAt(1, Qt.black)
    painter.fillRect(picture.rect(), slope)
    painter.setPen(Qt.white)
    painter.drawEllipse(5, 5, shape[0] - 10, shape[1] - 10)
    painter.end()
    width, height = space
    scaled = picture.scaled(width, height, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    left = (scaled.width() - width) // 2
    top = min((scaled.height() - height) // 6, scaled.height() - height)
    before = scaled.copy(left, top, width, height)
    assert cover(picture, width, height).toImage() == before.toImage()


# --- S11: a story backup whose messages don't hold together --------------------------


@pytest.mark.parametrize("keep", ["disk", "memory"])
def test_a_backup_whose_messages_dont_hold_together_opens_with_them_shown(
    app, window, said, tmp_path, monkeypatch, keep
):
    from sealedlore.models.story import Story
    from sealedlore.storage.archive import archive_data
    from sealedlore.storage.repository import StoryBundle
    from tests.conftest import make_exchange

    nodes = make_exchange(3)
    story = Story(title="Doomsville", active_leaf_id=nodes[-1].id)
    if keep == "memory":
        story.mode, story.chat_keep = "chat", "memory"
        monkeypatch.setattr(window, "_ask_memory_import", lambda _title: "memory")
    data = archive_data(StoryBundle(story=story, nodes=nodes), [], {})
    data["nodes"][2]["parent_id"] = "nobody"
    data["nodes"][3]["meta"]["usage"] |= {"prompt_tokens": 3, "cache_read_tokens": 10**400}
    path = tmp_path / "doomsville.sealedlore-archive.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    window.show()
    window._import_archive(path)
    app.processEvents()
    assert said == []
    assert "isn't in its file" in window.statusBar().currentMessage()
    shown = [text for _id, text in window.transcript.searchable_texts]
    assert shown == [node.content for node in nodes[2:]]
    assert window.branch_bar.isVisible(), "the messages before it are a branch away"
    assert len(window.session.branch_list()) == 2
    monkeypatch.setattr(window, "_private_may_close", lambda *_a, **_k: True)


# --- S10: a copy of a story that a full disk stops ------------------------------------


def test_a_copy_a_full_disk_stops_is_said_in_words(app, window, said, monkeypatch):
    import errno
    import shutil

    from sealedlore.models.story import Story
    from sealedlore.storage.paths import story_dir
    from sealedlore.storage.repository import StoryBundle, save_story_bundle

    story = Story(title="Doomsville")
    save_story_bundle(StoryBundle(story=story), root=window.root)
    refs = story_dir(story.id, window.root) / "images"
    refs.mkdir()
    for name in "ab":
        (refs / f"{name}.png").write_bytes(b"picture")

    def full(*_args, **_kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(shutil, "copy2", full)
    window.duplicate_entire_story(story.id)
    assert len(said) == 1
    assert "couldn't be copied: the disk is full" in said[0]
    assert "[" not in said[0]
    assert [entry.name for entry in refs.parent.parent.iterdir()] == [story.id]


# --- S12: a long name without a space ---------------------------------------------------


LONG = "Seven" + "x" * 295


def test_a_long_word_in_a_file_never_widens_the_window(app, window, said):
    """Each of a story's names, wherever the window shows it: a wrapped
    label, a button or a list as wide as its longest word made the window
    wider than the screen, and it stayed so for the next story."""
    from sealedlore.engine.branches import branches
    from sealedlore.models.character import Character
    from sealedlore.models.lore import LoreEntry
    from sealedlore.models.plot import FactDef, Plot
    from sealedlore.models.story import Story
    from sealedlore.models.summary import Summary
    from sealedlore.storage.repository import StoryBundle, save_story_bundle
    from tests.conftest import make_exchange
    from tests.test_ui_tidy import needs_real_fonts

    needs_real_fonts()
    john = Character(name=LONG, summary=LONG)
    nodes = make_exchange(4, speaker_id=john.id)
    nodes[2].meta.branch_name = LONG
    nodes[4].meta.branch_name = f"{LONG}2"
    nodes[3].content = f"He screams. {LONG}"
    nodes[5].content = f"**He** screams. {LONG}"
    nodes[7].meta.model = LONG
    story = Story(title=LONG, active_leaf_id=nodes[-1].id, held_character_id=john.id)
    story.defaults.main_model = LONG
    story.image_style = LONG
    story.scene.location = story.scene.situation = LONG
    story.plot = Plot(
        facts=[FactDef(name=LONG, initial="no", values=[LONG, "no"])], start_place=LONG
    )
    bundle = StoryBundle(
        story=story,
        nodes=nodes,
        cast=[john, Character(name=f"Elena{LONG}")],
        lore=[LoreEntry(title=LONG, content=LONG, came_from=LONG)],
        summaries=[Summary(content=LONG, covered_node_ids=[n.id for n in nodes[:2]], model=LONG)],
    )
    assert len(branches(nodes, [node.id for node in nodes])) == 3
    save_story_bundle(bundle, root=window.root)
    window.resize(1600, 900)
    window.show()
    app.processEvents()
    window.open_story(story.id)
    window.right_tabs.setCurrentWidget(window.lore_panel)
    window.lore_panel.list.setCurrentRow(0)
    for page in range(window.right_tabs.count()):
        window.right_tabs.setCurrentIndex(page)
        app.processEvents()
        assert window.minimumSizeHint().width() <= 1300, window.right_tabs.tabText(page)
    column = window.transcript.widget()
    assert column.width() <= window.transcript.viewport().width(), "every message is seen whole"
    window.show_cast_board(True)
    app.processEvents()
    assert window.minimumSizeHint().width() <= 1300
    window.show_cast_board(False)


def test_a_long_word_is_broken_only_where_it_is_shown(app):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QLabel, QMessageBox

    from sealedlore.gui.markdown_text import shown_text
    from sealedlore.gui.plain_text import breakable, short
    from sealedlore.gui.transcript import TextBody

    for ordinary in (
        "He keeps the farm, and says little.",
        "0123456789abcdef" * 4,  # a fingerprint, to be copied
        "/home/john/" + "/".join(["folder"] * 30),
        "https://example.com/" + "-".join(["part"] * 40),
    ):
        assert breakable(ordinary) == ordinary
    assert breakable(LONG).replace("\u200b", "") == LONG
    assert breakable(breakable(LONG)) == breakable(LONG)
    assert short("John Smith") == "John Smith"
    assert len(short(LONG)) == 60 and short(LONG).endswith("…")

    # Made with its text, given it, or Qt's own (a message box's).
    made = QLabel(LONG)
    given = QLabel()
    given.setText(f"<{LONG}")
    box = QMessageBox(QMessageBox.Information, "Doomsville", LONG)
    marked = QLabel()
    marked.setTextFormat(Qt.RichText)
    marked.setText(f'<a href="https://example.com/?{LONG}">here</a>')
    for label in (made, given, box.findChild(QLabel, "qt_msgbox_label")):
        label.setWordWrap(True)
        assert label.minimumSizeHint().width() < 400
    assert "\u200b" not in marked.text(), "markup is left as it was made"

    body = TextBody()
    for text in (f"He screams. {LONG}", f"**He** screams. {LONG}"):
        body.set_markdown(text)
        body.setWordWrap(True)
        assert body.minimumSizeHint().width() < 400
        assert body.source == text, "what is edited, sent and copied by the app is as written"
        # Find's places in the text are the label's own.
        assert shown_text(text).index("Seven") == shown_text("He screams. Seven").index("Seven")


# --- S2: a config.json that is there and can't be opened --------------------------------


def _settings_out_of_reach(monkeypatch, root: Path) -> bytes:
    """Settings of the author's in the data folder, that can't be opened."""
    root.mkdir()
    farm = ProviderConfig(name="farm", base_url="https://models.example.org/v1", model="farm-1")
    save_config(Config(providers=[farm], text_scale=1.0, show_dice_rolls=False), root)
    path = root / "config.json"
    theirs, read = path.read_bytes(), Path.read_bytes

    def read_bytes(self):
        if self == path:
            raise PermissionError(13, "Permission denied", str(self))
        return read(self)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    return theirs


def test_settings_that_cant_be_opened_are_said_and_left_as_they_are(app, tmp_path, monkeypatch):
    root = tmp_path / "data"
    with monkeypatch.context() as patched:
        theirs = _settings_out_of_reach(patched, root)
        window = MainWindow(root=root, use_mock=True)
    try:
        banner = window.saving_banner
        assert not banner.isHidden() and "couldn't be opened" in banner.message.text()
        # Everything the window saves by itself, and a page over the whole of it.
        window.set_show_dice_rolls(not window.config.show_dice_rolls)
        window.show_collection(True)
        assert not banner.isHidden()
        window.show_collection(False)
        assert window.start_phone_access() in (SETTINGS_UNREAD, NO_TOR, NO_TOR_WINDOWS)
        banner.dismiss_button.click()
        assert banner.isHidden()
    finally:
        window.close()
    assert (root / "config.json").read_bytes() == theirs
    assert [p.name for p in load_config(root).providers] == ["farm"]


def test_saving_settings_over_ones_that_couldnt_be_opened_asks_and_keeps_them(
    app, tmp_path, monkeypatch
):
    root = tmp_path / "data"
    with monkeypatch.context() as patched:
        theirs = _settings_out_of_reach(patched, root)
        window = MainWindow(root=root, use_mock=True)
    asked: list[str] = []
    answers = [QMessageBox.Cancel, QMessageBox.Save]

    def question(_parent, title, *_args, **_kwargs):
        asked.append(title)
        return answers.pop(0)

    monkeypatch.setattr(QMessageBox, "question", question)
    try:
        window.config.show_dice_rolls = True
        window._settings_saved(None, None)
        assert (root / "config.json").read_bytes() == theirs
        assert not window.saving_banner.isHidden()
        window._settings_saved(None, None)
        assert load_config(root).show_dice_rolls is True
        assert (root / "config.json.broken").read_bytes() == theirs
        assert window.saving_banner.isHidden()
        window._settings_saved(None, None)
    finally:
        window.close()
    assert asked == ["Replace the settings that couldn't be opened?"] * 2


# --- S1, S3: a full disk ----------------------------------------------------------------


@pytest.fixture
def disk_(monkeypatch):
    """A disk that can be full: no file can be written, nor the log added to."""

    class Disk:
        full = False

    made, appended = atomic.tempfile.mkstemp, atomic.append_jsonl

    def refuse() -> None:
        if Disk.full:
            raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(atomic.tempfile, "mkstemp", lambda *a, **k: (refuse(), made(*a, **k))[1])
    monkeypatch.setattr(repository, "append_jsonl", lambda *a, **k: (refuse(), appended(*a, **k)))
    return Disk


@pytest.fixture
def asked(monkeypatch):
    """Every question asked, by its title, answered from `answers`; one more
    than was expected fails."""

    class Asked(list):
        answers: list = []

    asked = Asked()

    def question(_parent, title, text, *_args, **_kwargs):
        asked.append(f"{title}: {text}")
        answer = asked.answers.pop(0)
        return answer() if callable(answer) else answer

    monkeypatch.setattr(QMessageBox, "question", question)
    return asked


@pytest.fixture
def farm(app, tmp_path, story, cast, disk_):
    """A story of two exchanges, open, on a disk with room."""
    bundle = StoryBundle(story=story, cast=cast, nodes=make_exchange(2))
    bundle.story.active_leaf_id = "a1"
    bundle.story.held_character_id = "char-serrik"
    save_story_bundle(bundle, root=tmp_path)
    window = MainWindow(root=tmp_path, use_mock=True)
    window.resize(1366, 768)
    window.show()
    window.open_story(story.id)
    yield window
    disk_.full = False
    window.close()


def _until(app, condition, seconds: float = 20.0) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        app.processEvents()
        time.sleep(0.005)


def _turn(app, window, text: str) -> None:
    window.composer.input.setPlainText(text)
    window.send_turn()
    _until(app, lambda: not window._busy)


def _saved(window) -> StoryBundle:
    return load_story_bundle(window.session.story.id, window.root)


def _over_the_window(window) -> str:
    banner = window.saving_banner
    return "" if banner.isHidden() else banner.message.text()


def _type(app, field, text: str) -> None:
    field.setFocus()
    field.moveCursor(field.textCursor().MoveOperation.End)
    QTest.keyClicks(field, text)


def _pause(app) -> None:
    """Past the moment after the last key when what was typed is saved."""
    QTest.qWait(SAVE_DELAY_MS + 150)
    app.processEvents()


TURN = "I open the door, slowly, and look out at the snow."


def test_a_turn_that_got_no_answer_comes_back_though_the_disk_is_full(app, farm, disk_, said):
    """It left the story, which couldn't be saved, and never reached the
    composer; the controls stayed the job's."""
    farm._current_provider().error = ProviderError("the endpoint is down")
    real = farm._start

    def start(*args, **kwargs):
        done = real(*args, **kwargs)
        disk_.full = True
        return done

    farm._start = start
    _turn(app, farm, TURN)
    assert farm.composer.input.toPlainText() == TURN
    assert [node.content for node in farm.session.nodes].count(TURN) == 0
    assert farm.composer.send_button.isEnabled() and not farm.composer.stop_button.isEnabled()
    assert len(said) == 1 and "the endpoint is down" in said[0]
    assert "can't save this story: the disk is full" in _over_the_window(farm)
    # Sent again once there is room, it is there once, on the disk too.
    disk_.full = False
    farm._start = real
    farm._current_provider().error = None
    _turn(app, farm, TURN)
    assert [node.content for node in _saved(farm).nodes].count(TURN) == 1
    assert _over_the_window(farm) == ""


def test_a_passage_that_came_while_the_disk_was_full_is_kept_once_there_is_room(
    app, farm, disk_, said
):
    """Its record in the API log too, which is what it cost."""
    kinds = len(read_api_log(farm.session.story.id, farm.root))
    disk_.full = True
    _turn(app, farm, TURN)
    shown = farm.session.nodes[-1]
    assert shown.kind == "assistant" and shown.content
    assert len(_saved(farm).nodes) == 4, "nothing of it is on the disk"
    assert "can't save this story" in _over_the_window(farm)
    assert farm.composer.send_button.isEnabled() and said == []
    # The first save after there is room, whoever makes it, has all of it.
    disk_.full = False
    farm._try_saving()
    assert _saved(farm).nodes[-1].content == shown.content
    logged = read_api_log(farm.session.story.id, farm.root)[kinds:]
    assert [entry["kind"] for entry in logged[:2]] == ["request", "response"]
    assert logged[1]["request_log_ref"] == logged[0]["id"]
    assert _over_the_window(farm) == "" and farm.session.unsaved is None
    assert "saved again" in farm.statusBar().currentMessage()


def test_what_goes_wrong_as_a_job_ends_never_leaves_the_window_locked(app, farm, capsys):
    """Whatever it is: the turn is the author's again, and the controls."""
    farm._current_provider().error = ProviderError("the endpoint is down")
    farm._warn_plain = lambda *_a: None

    def broken(*_args, **_kwargs):
        raise RuntimeError("a fault of our own")

    farm.session.delete_from = broken
    _turn(app, farm, TURN)
    assert farm.composer.input.toPlainText() == TURN
    assert farm.composer.send_button.isEnabled() and not farm.composer.stop_button.isEnabled()
    farm._current_provider().error = None
    farm._reload_unless_editing = broken
    _turn(app, farm, "I wait.")
    assert farm.composer.send_button.isEnabled() and not farm.composer.stop_button.isEnabled()
    assert "a fault of our own" in capsys.readouterr().err


def test_what_is_typed_on_a_full_disk_is_said_once_and_kept(app, farm, disk_, said, asked):
    """Ten minutes of it: one note that stays, no box at every key, and all
    of it on the disk once there is room."""
    farm.show_cast_board(True, "char-serrik", card=True)
    before = farm.session.cast[0].summary
    disk_.full = True
    for words in (" Limps", " since", " the siege."):
        _type(app, farm.cast_panel.summary, words)
        _pause(app)
    farm.set_show_dice_rolls(not farm.config.show_dice_rolls)
    assert said == [] and asked == []
    note = _over_the_window(farm)
    assert "can't save this story and your settings: the disk is full" in note
    assert farm.saving_banner.isVisible(), "over the cast board too"
    assert farm._saves_retry.isActive()
    farm.saving_banner.retry_button.click()
    assert _over_the_window(farm) == note and "Still not saved" in farm.statusBar().currentMessage()
    assert _saved(farm).cast[0].summary == before
    disk_.full = False
    farm._saves_retry.timeout.emit()  # what the window does every twenty seconds
    assert _saved(farm).cast[0].summary == before + " Limps since the siege."
    assert load_config(farm.root).show_dice_rolls == farm.config.show_dice_rolls
    assert _over_the_window(farm) == "" and not farm._saves_retry.isActive()
    assert said == [] and asked == []


def test_your_characters_and_lorebooks_typed_on_a_full_disk_are_kept(app, farm, disk_, said):
    ann = collection.kept("Ann")
    farm._collection_session().cast.append(ann)
    assert farm._save_collection()
    lorebooks.save_lorebook(StoredLorebook(name="Farm lore", book={"entries": {}}), farm.root)
    [book] = farm._lorebooks()
    disk_.full = True
    for name in ("Anna", "Annabel"):
        ann.name = name
        farm._collection_save.start()
        book.name = f"{name}'s lore"
        farm._lorebook_changed(book.id)
        _pause(app)
    assert said == []
    assert "your characters and your lorebooks: the disk is full" in _over_the_window(farm)
    disk_.full = False
    farm._try_saving()
    assert load_story_bundle(COLLECTION_ID, farm.root).cast[0].name == "Annabel"
    assert [b.name for b in lorebooks.load_lorebooks(farm.root).books] == ["Annabel's lore"]
    assert _over_the_window(farm) == ""


def test_a_replaced_characters_picture_goes_once_the_save_that_drops_it_is_there(
    app, farm, tmp_path, monkeypatch, disk_, said
):
    """Restored from a backup, on a disk with room for the files and none for
    the list: the one on disk still names it."""
    session = farm._collection_session()
    ann = collection.kept("Ann")
    session.cast.append(ann)
    backup = tmp_path / "ann.sealedlore-characters.zip"
    write_backup(backup, session.cast, session.pictures)
    session.pictures.write("images/refs/hers.png", _png())
    ann.reference_images = [ImageRef(id="hers", file="images/refs/hers.png")]
    assert farm._save_collection()
    monkeypatch.setattr(farm, "_ask_replace_kept", lambda _names: True)
    with monkeypatch.context() as patched:
        patched.setattr(repository, "write_records", lambda *_a, **_k: _no_room())
        farm.restore_collection(backup)
    on_disk = load_story_bundle(COLLECTION_ID, farm.root).cast[0]
    assert session.pictures.read(on_disk.reference_images[0].file) == _png()
    farm._try_saving()
    assert load_story_bundle(COLLECTION_ID, farm.root).cast[0].reference_images == []
    farm.restore_collection(backup)
    assert _over_the_window(farm) == "" and len(said) == 1


def test_quitting_on_a_full_disk_asks_and_a_no_keeps_everything(
    app, tmp_path, farm, disk_, asked, said
):
    farm.show_cast_board(True, "char-serrik", card=True)
    disk_.full = True
    _type(app, farm.cast_panel.summary, " Limps.")
    asked.answers = [QMessageBox.Cancel]
    farm.close()
    assert farm.isVisible() and len(asked) == 1
    assert "can't save this story" in asked[0] and "the disk is full" in asked[0]
    assert farm.session.cast[0].summary.endswith(" Limps.")
    # Room made while it asks, and Retry: saved, and it closes.
    asked.answers = [lambda: setattr(disk_, "full", False) or QMessageBox.Retry]
    farm.close()
    assert not farm.isVisible() and len(asked) == 2 and said == []
    assert _saved(farm).cast[0].summary.endswith(" Limps.")


def test_quitting_without_what_cant_be_saved_does_the_rest_of_it(
    app, farm, disk_, asked, monkeypatch, capsys
):
    """Phone access stopped, the client let go, whatever else fails."""
    done: list[str] = []
    for name in ("stop_phone_access", "_end_tor_now", "_close_collection", "_discard_provider"):
        real = getattr(farm, name)
        monkeypatch.setattr(farm, name, lambda real=real, name=name: (done.append(name), real()))

    def broken() -> None:
        raise RuntimeError("a fault of our own")

    monkeypatch.setattr(farm, "stop_link_fetch", broken)
    disk_.full = True
    farm.set_show_dice_rolls(not farm.config.show_dice_rolls)
    asked.answers = [QMessageBox.Discard]
    farm.close()
    assert not farm.isVisible() and len(asked) == 1
    assert done == ["stop_phone_access", "_end_tor_now", "_close_collection", "_discard_provider"]
    assert not farm._saves_retry.isActive()
    assert "a fault of our own" in capsys.readouterr().err


def test_quitting_in_the_middle_of_a_turn_on_a_full_disk_asks_once_it_has_stopped(
    app, farm, disk_, asked
):
    provider = farm._current_provider()
    provider.responses, provider.chunk_size, provider.delay = ["Snow falls. " * 200], 12, 0.02
    disk_.full = True
    farm.composer.input.setPlainText(TURN)
    farm.send_turn()
    _until(app, lambda: farm.session.nodes[-1].kind == "assistant")
    asked.answers = [QMessageBox.Cancel]
    farm.close()
    assert asked == [], "the job is stopped first"
    _until(app, lambda: not farm._busy and asked)
    assert farm.isVisible() and len(asked) == 1 and not farm._close_when_idle
    assert farm.composer.send_button.isEnabled()
    kept = farm.session.nodes[-1].content
    disk_.full = False
    farm.close()
    assert not farm.isVisible() and len(asked) == 1
    assert load_story_bundle(farm.session.story.id, farm.root).nodes[-1].content == kept


def test_another_story_isnt_opened_over_one_that_cant_be_saved(app, farm, disk_, asked):
    other = StoryBundle(story=Story(title="Doomsville"))
    save_story_bundle(other, root=farm.root)
    first = farm.session.story.id
    disk_.full = True
    farm.show_cast_board(True, "char-serrik", card=True)
    _type(app, farm.cast_panel.summary, " Limps.")
    asked.answers = [QMessageBox.Cancel, QMessageBox.Cancel, QMessageBox.Discard]
    farm.open_story(other.story.id)
    assert farm.session.story.id == first
    farm.close_story()
    assert farm.session is not None and farm.session.cast[0].summary.endswith(" Limps.")
    farm.open_story(other.story.id)
    assert farm.session.story.id == other.story.id and len(asked) == 3
    assert "this story isn't saved" in asked[0].casefold() and "the disk is full" in asked[0]
    # Nothing of the one left is said to be unsaved any more.
    disk_.full = False
    farm._try_saving()
    assert _over_the_window(farm) == ""


def test_a_new_story_that_cant_be_saved_is_tried_again_or_given_up(app, farm, disk_, asked):
    farm.start_story = lambda: None
    was = {listing.id for listing in story_listings(farm.root)}

    def new() -> StoryBundle:
        bundle = StoryBundle(story=Story(title="Doomsville"), cast=[Character(name="John")])
        bundle.pending_files = {"images/refs/john.png": _png()}
        return bundle

    disk_.full = True
    asked.answers = [QMessageBox.Retry, QMessageBox.Discard]
    farm._open_new_bundle(new())
    assert len(asked) == 2 and "the disk is full" in asked[0]
    assert {listing.id for listing in story_listings(farm.root)} == was
    asked.answers = [lambda: setattr(disk_, "full", False) or QMessageBox.Retry]
    bundle = new()
    farm._open_new_bundle(bundle)
    assert farm.session.story.id == bundle.story.id
    kept = story_dir(bundle.story.id, farm.root) / "images" / "refs" / "john.png"
    assert kept.read_bytes() == _png(), "the pictures it brought come with the second try"


def test_a_draft_paid_for_is_written_once_there_is_room(app, farm, disk_, asked):
    """With the log of the call that made it, and not twice."""
    reply = {
        "title": "Doomsville",
        "world": "Winter, four years on.",
        "cast": [{"name": "John", "summary": "Keeps the farm."}],
        "opening": {"kind": "as_written", "text": "Snow falls on the farm."},
    }
    provider = MockChatProvider([json.dumps(reply)])
    draft = StoryDraft(provider, "a farm in winter", "mock/model", reasoning=ReasoningConfig())
    list(draft.stream())
    was = {listing.id for listing in story_listings(farm.root)}
    disk_.full = True
    asked.answers = [
        QMessageBox.Retry,
        lambda: setattr(disk_, "full", False) or QMessageBox.Retry,
    ]
    bundle, _warnings = farm._written_or_given_up(lambda: draft.build(root=farm.root))
    now = {listing.id for listing in story_listings(farm.root)} - was
    assert now == {bundle.story.id} and len(asked) == 2
    kinds = [entry["kind"] for entry in read_api_log(bundle.story.id, farm.root)]
    assert kinds == ["draft_request", "draft_response"]


def test_a_picture_or_video_paid_for_is_filed_once_there_is_room(app, farm, disk_, said):
    store = farm.session.pictures
    farm._grab_frames = lambda _video: None
    store.write("images/one.png", _png())
    picture = GeneratedImage(file="images/one.png", prompt="snow", model="hidream", size="")
    pending = GeneratedVideo(
        id="v1", prompt="snow falls", model="wan", status="pending", api="nanogpt", base_url="x"
    )
    finished = pending.model_copy(update={"status": "failed", "error": "refused"})
    disk_.full = True
    farm._on_image_finished("job-1", farm.session.story.id, [picture], store)
    farm._on_video_accepted(farm.session.story.id, pending, store)
    assert "can't save a picture or video just made" in _over_the_window(farm)
    farm._try_saving()
    assert store.images() == [] and store.videos() == []
    # The video ends before there is room: its older record never replaces it.
    farm._on_video_finished(farm.session.story.id, finished, store)
    disk_.full = False
    farm._try_saving()
    assert [image.id for image in store.images()] == [picture.id]
    assert [(video.id, video.status) for video in store.videos()] == [("v1", "failed")]
    assert _over_the_window(farm) == "" and said == []


def test_the_background_stays_while_the_story_on_disk_names_it(app, farm, disk_, monkeypatch):
    farm.session.set_background(_png(), ".png")
    old = farm.session.story.background_image
    with monkeypatch.context() as patched:
        patched.setattr(repository, "write_records", lambda *_a, **_k: _no_room())
        farm.session.set_background(_png(), ".jpg")
        farm.session.clear_background()
    assert farm.session.pictures.read(old) is not None
    assert _saved(farm).story.background_image == old


def _no_room() -> None:
    raise OSError(errno.ENOSPC, "No space left on device")


def test_settings_that_cant_be_saved_are_said_when_the_author_saves_them(app, farm, disk_, said):
    disk_.full = True
    farm.config.show_dice_rolls = not farm.config.show_dice_rolls
    farm._settings_saved(farm.session.story, farm.session.model)
    assert len(said) == 1 and "couldn't be saved: the disk is full" in said[0]
    disk_.full = False
    farm._try_saving()
    assert load_config(farm.root).show_dice_rolls == farm.config.show_dice_rolls


def test_the_phones_address_leaves_the_keychain_only_once_the_settings_let_go_of_it(
    app, farm, disk_, memory_keychain
):
    farm.config.phone.onion.api_key = "ED25519-V3:old"
    farm.config.phone.service_id = "old"
    assert farm._save_config()
    assert "ED25519-V3:old" in memory_keychain.store.values()
    disk_.full = True
    farm.phone_new_address()
    assert "ED25519-V3:old" in memory_keychain.store.values()
    disk_.full = False
    farm._try_saving()
    assert load_config(farm.root).phone.service_id == ""
    assert "ED25519-V3:old" not in memory_keychain.store.values()


def test_what_else_the_disk_refuses_is_said(app, farm):
    """An exception nobody catches (gui/app.py): the disk's, in words."""
    farm.tell_unwritten(OSError(errno.ENOSPC, "No space left on device"))
    assert "couldn't be saved: the disk is full" in farm.statusBar().currentMessage()
    farm.statusBar().clearMessage()
    farm.tell_unwritten(ValueError("a fault of our own"))
    farm.tell_unwritten(FileNotFoundError(2, "No such file"))
    assert farm.statusBar().currentMessage() == ""


def test_the_window_saves_only_where_a_failure_is_told():
    """Held for what comes next: `self._save_config`, `session.save` (told by
    its watch) and `_save_new` say a save that failed; a call of the
    storage's own from the window's code is one that doesn't."""
    gui = Path(MainWindow.__module__.replace(".", "/")).parent
    folder = Path(__file__).parents[1] / "src" / gui
    # The model listings are a day's cache, and catch the disk's refusal
    # themselves; the plot editor is told why, and keeps what is in it.
    told = {
        "save_config": {"window_saves.py", "image_jobs.py", "video_jobs.py"},
        "save_story_bundle": {"window_plot.py"},
        "save_new_story": {"window_saves.py", "window_plot.py"},
    }
    for path in sorted(folder.glob("*.py")):
        for call in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Name):
                if call.func.id in told:
                    assert path.name in told[call.func.id], f"{path.name}:{call.lineno}"
