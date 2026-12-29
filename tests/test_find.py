"""Find in the story (Ctrl+F): matching, and the window showing a match,
including one in an older message the transcript hadn't built. Offscreen."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtCore import QEvent, QPoint, Qt  # noqa: E402
from PySide6.QtGui import QContextMenuEvent, QKeyEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QMenu  # noqa: E402

from sealedlore.gui.app import load_stylesheet  # noqa: E402
from sealedlore.gui.find_bar import Match, find_matches  # noqa: E402
from sealedlore.gui.main_window import MainWindow  # noqa: E402
from sealedlore.gui.transcript import PAGE  # noqa: E402
from sealedlore.storage.repository import StoryBundle, save_story_bundle  # noqa: E402
from tests.conftest import make_exchange  # noqa: E402

EXCHANGES = PAGE  # 2 × PAGE messages: the oldest half starts unbuilt


def test_matches_ignore_case_and_keep_offsets_into_the_text_as_it_is():
    texts = [("a", "The Guard arrived. the guard left."), ("b", "İstanbul, then the Guard.")]
    assert find_matches(texts, "GUARD") == [
        Match("a", 4, 5),
        Match("a", 23, 5),
        Match("b", 19, 5),
    ]
    # Characters that mean something in a pattern are just characters.
    assert find_matches([("c", "Is it (really) 3.5?")], "(really) 3.5") == [Match("c", 6, 12)]
    assert find_matches(texts, "   ") == []


@pytest.fixture
def app() -> QApplication:
    # Scroll positions need the real stylesheet: without it, offscreen, the
    # column lays its messages out zero high.
    app = QApplication.instance() or QApplication([])
    before = app.styleSheet()
    app.setStyleSheet(load_stylesheet())
    yield app
    app.setStyleSheet(before)


@pytest.fixture
def window(app, tmp_path: Path, story, cast):
    nodes = make_exchange(EXCHANGES)
    for node in nodes:  # long enough that a match off screen is far off it
        node.content = f"{node.content} " + "The station hummed through its night cycle. " * 12
    nodes[2].content = "Long ago, the Kestrel came down in the snow."  # u1: unbuilt at first
    nodes[-1].content = "Now the kestrel's wreck is a shelter."
    bundle = StoryBundle(story=story, cast=cast, nodes=nodes)
    bundle.story.active_leaf_id = nodes[-1].id
    bundle.story.held_character_id = "char-serrik"
    save_story_bundle(bundle, root=tmp_path)
    window = MainWindow(root=tmp_path, use_mock=True)
    window.resize(1366, 768)
    window.show()
    window.open_story(story.id)
    yield window
    window.close()


def settle(app: QApplication) -> None:
    for _ in range(10):
        app.processEvents()


def search(window: MainWindow, text: str) -> None:
    window.find_action.trigger()
    window.find_bar.field.setText(text)
    window.find_bar._timer.stop()
    window._on_find_changed(text)


def visible(window: MainWindow, label) -> bool:
    top = label.mapTo(window.transcript.widget(), label.rect().topLeft()).y()
    view = window.transcript.verticalScrollBar().value()
    return view <= top + label.height() and top <= view + window.transcript.viewport().height()


def test_find_starts_at_the_latest_match_and_enter_goes_back_to_an_unbuilt_one(
    app, window: MainWindow
):
    assert window.transcript.unbuilt > 0
    search(window, "kestrel")
    settle(app)
    assert window.find_bar.count.text() == "2 of 2"
    latest = window.transcript.message_widget(f"a{EXCHANGES - 1}").body
    assert latest.selectedText() == "kestrel"
    assert visible(window, latest)

    # Enter in the field: the earlier match, in a message not built until now.
    window.transcript.verticalScrollBar().setValue(window.transcript.verticalScrollBar().maximum())
    QApplication.sendEvent(
        window.find_bar.field, QKeyEvent(QEvent.KeyPress, Qt.Key_Return, Qt.NoModifier)
    )
    settle(app)
    assert window.find_bar.count.text() == "1 of 2"
    earlier = window.transcript.message_widget("u1").body
    assert earlier.selectedText() == "Kestrel"
    assert latest.selectedText() == "", "the last match is no longer selected"
    assert visible(window, earlier)


def test_a_rebuild_keeps_the_count_without_moving_the_reader(app, window: MainWindow):
    search(window, "kestrel")
    settle(app)
    window.transcript.verticalScrollBar().setValue(0)
    window.reload_transcript()
    assert window.find_bar.count.text() == "2 of 2"
    search(window, "no such words")
    assert window.find_bar.count.text() == "No matches"


def test_esc_closes_the_bar_and_ctrl_f_leaves_the_map(app, window: MainWindow, monkeypatch):
    window.show_map(True)
    window.find_action.trigger()
    assert not window.map_shown() and window.find_open()
    assert window.find_action.shortcut().matches(Qt.CTRL | Qt.Key_F)

    # Typing in the bar, Esc closes it, even while a passage is being written.
    stopped: list[bool] = []
    monkeypatch.setattr(window, "stop_generation", lambda: stopped.append(True))
    monkeypatch.setattr(window, "_busy", True)
    window.find_bar.field.setFocus()
    settle(app)
    window._on_escape()
    assert not window.find_open() and stopped == []
    window._on_escape()
    assert stopped == [True], "with the bar closed, Esc stops the passage as before"


@pytest.fixture
def long_window(app, tmp_path: Path, story, cast):
    nodes = make_exchange(3 * PAGE)  # 240 messages
    for node in nodes:
        node.content = f"{node.content} " + "The station hummed through its night cycle. " * 6
    nodes[2].content = "Long ago, the Kestrel came down in the snow."
    nodes[-1].content = "Now the kestrel's wreck is a shelter."
    bundle = StoryBundle(story=story, cast=cast, nodes=nodes)
    bundle.story.active_leaf_id = nodes[-1].id
    bundle.story.held_character_id = "char-serrik"
    save_story_bundle(bundle, root=tmp_path)
    window = MainWindow(root=tmp_path, use_mock=True)
    window.resize(1366, 768)
    window.show()
    window.open_story(story.id)
    yield window
    window.close()


def test_a_match_far_back_moves_the_window_there_and_back(app, long_window: MainWindow):
    """Only a window around the match is built, not every message after it."""
    window = long_window
    view = window.transcript
    search(window, "kestrel")
    settle(app)
    window._step_find(-1)  # the one in the story's first exchange
    settle(app)
    assert view.message_widget("u1").body.selectedText() == "Kestrel"
    assert view.unbuilt_later > PAGE, "every message after the match was built"
    assert visible(window, view.message_widget("u1").body)
    window._step_find(1)  # round to the newest again
    settle(app)
    assert view.at_latest
    assert view.message_widget(f"a{3 * PAGE - 1}").body.selectedText() == "kestrel"


def test_editing_an_old_message_keeps_the_window_there(app, long_window: MainWindow):
    window = long_window
    view = window.transcript
    view.scroll_to_node("u2")
    settle(app)
    assert view.unbuilt_later > PAGE
    window._edit_node("u2", "Author turn 2, put right.")
    settle(app)
    # Looked up without moving the window: the edit has to have kept it there.
    edited = view._built_widget("u2")
    assert edited is not None, "the reader was left at the newest page"
    assert edited.body.text() == "Author turn 2, put right."
    assert view.unbuilt_later > PAGE, "the edit rebuilt the whole story after the message"
    assert visible(window, edited.body)


def test_a_rebuild_selects_the_match_it_counts_again(app, window: MainWindow):
    """After a rebuild (a turn, a theme or text size) the count still said
    "2 of 2" and nothing was selected (the review after 3.1.0b8)."""
    search(window, "kestrel")
    settle(app)
    window.reload_transcript()
    settle(app)
    assert window.find_bar.count.text() == "2 of 2"
    latest = window.transcript.message_widget(f"a{EXCHANGES - 1}").body
    assert latest.selectedText() == "kestrel"
    window.set_theme("high_contrast")
    settle(app)
    latest = window.transcript.message_widget(f"a{EXCHANGES - 1}").body
    assert window.find_bar.count.text() == "2 of 2" and latest.selectedText() == "kestrel"
    window.set_theme("dark")


def test_find_and_its_words_stay_with_the_story_they_were_typed_in(
    app, window: MainWindow, tmp_path: Path, story, cast
):
    """A search from one story or chat stood over the next one opened, and
    Ctrl+F there ran it again (the review after 3.1.0b8)."""
    other = story.model_copy(
        update={"id": "story-2", "title": "Another story", "active_leaf_id": "a1"}
    )
    save_story_bundle(StoryBundle(story=other, cast=cast, nodes=make_exchange(2)), root=tmp_path)
    search(window, "kestrel")
    settle(app)
    window.open_story("story-2")
    settle(app)
    assert not window.find_open() and window.find_bar.field.text() == ""
    assert window.find_bar.count.text() == ""
    window.find_action.trigger()
    assert window.find_bar.field.text() == "" and window._matches == []
    window.find_bar.field.setText("turn")
    window.find_bar._timer.stop()
    window._on_find_changed("turn")
    window.close_story()
    window.open_story(story.id)
    window.find_action.trigger()
    assert window.find_bar.field.text() == "" and window._matches == []


def test_a_script_written_without_spaces_and_what_is_drawn_as_one_stay_whole(app):
    from sealedlore.gui.plain_text import BREAK, breakable

    # Qt breaks a line anywhere in Chinese and Japanese: marked, every page
    # of such a story was, in the middle of its sentences.
    for prose in ("雪落在农场上，没有人说话。" * 12, "ゆきがのうじょうにふる。" * 12):
        assert breakable(prose) == prose
    for joined, one in (
        ("e\u0301" * 100, "e\u0301"),
        ("\U0001f469\u200d\U0001f33e" * 40, "\U0001f469\u200d\U0001f33e"),
        ("\U0001f44d\U0001f3fd" * 60, "\U0001f44d\U0001f3fd"),
    ):
        pieces = breakable(joined).split(BREAK)
        assert len(pieces) > 2 and "".join(pieces) == joined
        assert all(piece.replace(one, "") == "" for piece in pieces)


def test_find_and_copy_read_a_long_word_as_it_was_written(app, monkeypatch):
    from sealedlore.gui.markdown_text import shown_text
    from sealedlore.gui.plain_text import BREAK
    from sealedlore.gui.transcript import TextBody

    menus: list[QMenu] = []
    monkeypatch.setattr(QMenu, "popup", lambda menu, *_a: menus.append(menu))
    address = "https://doomsville.example/map?at=" + "".join(f"{n:03}" for n in range(60))
    for text in (f"See {address}\nand come.", f"**See** {address}\n\nand come."):
        label = TextBody()
        label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        label.set_markdown(text)
        # A part that a mark for breaking the word stands in the middle of.
        [match] = find_matches([("m", shown_text(text))], "017018019020021022")
        label.setSelection(match.start, match.length)
        assert label.selectedText().replace(BREAK, "") == "017018019020021022"
        assert BREAK in label.selectedText()
        label.setSelection(0, len(shown_text(text)))
        clipboard = QApplication.clipboard()
        clipboard.clear()
        QTest.keyClick(label, Qt.Key_C, Qt.ControlModifier)
        copied = clipboard.text()
        assert address in copied and copied.endswith("\nand come.")
        clipboard.clear()
        label.contextMenuEvent(
            QContextMenuEvent(QContextMenuEvent.Mouse, QPoint(1, 1), QPoint(1, 1))
        )
        menus[-1].actions()[0].trigger()
        assert clipboard.text() == copied
