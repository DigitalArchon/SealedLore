"""What the review of 3.6.0rc2 found in what is saved, read back, imported and
exported, the window's side (Dec 2026): each test fails on the code before
its fix, unless it says it holds what a fix must leave as it was. Every file
is made here."""

from __future__ import annotations

import json
import os
import sys
import threading
import zipfile
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from sealedlore.gui.main_window import MainWindow  # noqa: E402
from sealedlore.gui.window_phone import NO_TOR, SETTINGS_UNREAD  # noqa: E402
from sealedlore.models.config import Config, ProviderConfig  # noqa: E402
from sealedlore.storage import collection, disk  # noqa: E402
from sealedlore.storage.paths import COLLECTION_ID  # noqa: E402
from sealedlore.storage.repository import (  # noqa: E402
    load_config,
    load_story_bundle,
    read_api_log,
    save_config,
)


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
        assert window.start_phone_access() in (SETTINGS_UNREAD, NO_TOR)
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
