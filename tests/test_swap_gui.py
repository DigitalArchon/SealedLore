"""Swapping a part for one of the player's own characters at the start, in
the window (gui/start_dialog.py, gui/swap_chooser.py, gui/window_swap.py)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QLabel  # noqa: E402

from sealedlore.engine.plot_md import parse_plot_markdown  # noqa: E402
from sealedlore.gui import window_swap, window_tavern  # noqa: E402
from sealedlore.gui.main_window import MainWindow  # noqa: E402
from sealedlore.gui.start_dialog import StartDialog, swap_label  # noqa: E402
from sealedlore.gui.swap_chooser import SwapChooser  # noqa: E402
from sealedlore.models.character import Character  # noqa: E402
from sealedlore.models.collection import CollectionInfo  # noqa: E402
from sealedlore.models.image import ImageRef  # noqa: E402
from sealedlore.storage.repository import save_story_bundle  # noqa: E402
from sealedlore.storage.scenario import bundle_from_scenario  # noqa: E402
from tests.test_plot_editor_story_gui import PNG  # noqa: E402

PLOT = """---
title: The farm
---

# World
John keeps the farm with Jane. Elena is the medic in town.

# Characters

## John
- role: player
- part: the survivor

A former soldier.

## Jane
- role: player

Keeps the farm.

## Elena Ruiz
- role: supporting
- swap: yes
- part: your closest friend

A medic. John trusts her.

# Facts
- town: standing (standing, fallen)

# Events

## Elena is taken
- when: day 3 to 5
- tell: Elena is taken from the clinic at night; John hears of it at dawn.
"""


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def merrin() -> Character:
    return Character(
        name="Merrin Vale",
        full_description="A hedge wizard who talks to crows.",
        reference_images=[ImageRef(id="r1", file="images/refs/merrin.png")],
        collection=CollectionInfo(),
    )


def test_a_hidden_part_is_shown_by_the_part_alone():
    ben = Character(name="Ben", plot_hidden=True, part="the boy in the caves")
    assert (
        swap_label(ben, hidden_from_you=True)
        == "Someone the story brings in later: the boy in the caves"
    )
    assert swap_label(ben, hidden_from_you=False) == "Ben: the boy in the caves"
    assert swap_label(Character(name="Jane"), hidden_from_you=False) == "Jane"


def test_the_start_dialog_swaps_and_keeps_as_written(app):
    bundle = bundle_from_scenario(parse_plot_markdown(PLOT).scenario)
    john = next(c for c in bundle.cast if c.name == "John")
    elena = bundle.supporting.characters[0]
    wizard = merrin()
    asked: list[str] = []

    def choose(card, label, _parent):
        asked.append(label)
        return wizard

    dialog = StartDialog(
        bundle.story,
        bundle.cast,
        swappable=[(john, "John: the survivor"), (elena, "Elena Ruiz: your closest friend")],
        choose_swap=choose,
    )
    who, swap, keep = dialog._swap_rows[john.id]
    assert who.text() == "as written" and not keep.isEnabled()
    swap.click()
    assert asked == ["John: the survivor"] and dialog.swaps() == {john.id: wizard}
    assert who.text() == "→ Merrin Vale" and keep.isEnabled()
    # Play as names whoever plays the part.
    index = dialog.play_as.findData(john.id)
    assert dialog.play_as.itemText(index) == "Merrin Vale (in John's part)"
    # The rows below name whoever plays the part.
    assert dialog.presence._labels[john.id].text() == "Merrin Vale"
    assert dialog.players.rows[john.id][0].text() == "Merrin Vale"
    keep.click()
    assert dialog.swaps() == {} and dialog.play_as.itemText(index) == "John"
    assert dialog.presence._labels[john.id].text() == "John"
    dialog.deleteLater()


def test_a_part_set_aside_by_the_choice_of_who_to_play_cant_be_swapped(app):
    bundle = bundle_from_scenario(parse_plot_markdown(PLOT).scenario)
    john, jane = bundle.cast[0], bundle.cast[1]
    bundle.story.setup.choose_one_of = [john.id, jane.id]
    dialog = StartDialog(
        bundle.story,
        bundle.cast,
        swappable=[(john, "John"), (jane, "Jane")],
        choose_swap=lambda *_a: merrin(),
    )
    dialog.play_as.setCurrentIndex(dialog.play_as.findData(jane.id))
    dialog._swap_rows[jane.id][1].click()
    assert jane.id in dialog.swaps()
    dialog.play_as.setCurrentIndex(dialog.play_as.findData(john.id))
    dialog._sync_swaps()
    assert jane.id not in dialog.swaps() and not dialog._swap_rows[jane.id][1].isEnabled()
    dialog.deleteLater()


def test_the_chooser_brings_a_card_in_and_chooses_it(app):
    kept = [merrin(), Character(name="Ann", collection=CollectionInfo(version="Older"))]
    brought = Character(name="Zed")
    chooser = SwapChooser("John", kept, from_file=lambda _parent: brought)
    assert chooser.list.count() == 2 and chooser.list.item(0).text() == "Ann — Older"
    assert not chooser.ok.isEnabled()
    chooser.file_button.click()
    assert chooser.chosen() is brought and chooser.ok.isEnabled()
    chooser.search.setText("ann")
    assert chooser.chosen() is None  # the chosen one is filtered out of sight
    chooser.deleteLater()
    empty = SwapChooser("John", [])
    assert not empty.empty.isHidden() and empty.file_button.isHidden()
    empty.deleteLater()


def test_starting_swaps_john_for_your_wizard(app, tmp_path: Path, monkeypatch):
    bundle = bundle_from_scenario(parse_plot_markdown(PLOT).scenario)
    save_story_bundle(bundle, root=tmp_path)
    window = MainWindow(root=tmp_path, use_mock=True)
    try:
        collection = window._collection_session()
        wizard = merrin()
        collection.cast.append(wizard)
        collection.pictures.write("images/refs/merrin.png", PNG)
        window.open_story(bundle.story.id)
        john_id = next(c.id for c in window.session.cast if c.name == "John")

        def choose_merrin(chooser) -> int:
            chooser.list.setCurrentRow(0)
            return QDialog.Accepted

        def start(dialog) -> int:
            dialog.play_as.setCurrentIndex(dialog.play_as.findData(john_id))
            dialog._swap_rows[john_id][1].click()
            return StartDialog.Accepted

        monkeypatch.setattr(SwapChooser, "exec", choose_merrin)
        monkeypatch.setattr(StartDialog, "exec", start)
        checked = []
        monkeypatch.setattr(window, "_write_backstories", checked.append)
        window.start_story()

        session = window.session
        assert [record.original.name for record in checked[0]] == ["John"]
        played = next(c for c in session.cast if c.id == john_id)
        assert played.name == "Merrin Vale" and played.linked.card_id == wizard.id
        assert session.story.held_character_id == john_id
        # Their picture is the story's own copy.
        assert (
            played.reference_images
            and session.pictures.read(played.reference_images[0].file) == PNG
        )
        assert "Merrin keeps the farm" in session.story.world_bible
        tell = session.story.plot.events[0].tell
        assert "Merrin hears of it" in tell and "John" not in tell
        assert session.story.swaps[0].original.name == "John"
        # Their card in Your characters is as it was.
        assert collection.cast[0].name == "Merrin Vale" and collection.cast[0].id == wizard.id
    finally:
        window.close()


def test_a_card_by_link_is_kept_and_offered(app, tmp_path: Path, monkeypatch):
    """The link is fetched while the chooser waits, and kept in Your
    characters as an import would keep it."""
    window = MainWindow(root=tmp_path, use_mock=True)
    try:
        monkeypatch.setattr(window_swap.LinkDialog, "exec", lambda self: QDialog.Accepted)
        monkeypatch.setattr(
            window_swap.LinkDialog, "link", lambda self: "https://example.test/card.png"
        )
        monkeypatch.setattr(
            window_swap, "read_link", lambda link: type("L", (), {"host": "example.test"})()
        )

        class Fake:
            file, name, picture, lorebook = None, "card.png", None, False
            closed = False

            def close(self):
                Fake.closed = True

        fetched = Fake()

        def start(fetch) -> None:
            QTimer.singleShot(0, lambda: fetch.fetched.emit(fetch, fetched))

        monkeypatch.setattr(window_swap._LinkFetch, "start", start)
        card = type("Card", (), {})()
        monkeypatch.setattr(window_tavern, "tavern_from_file", lambda *a, **k: card)
        monkeypatch.setattr(window_swap, "TavernCard", type(card))
        kept = Character(name="Lark", collection=CollectionInfo())
        monkeypatch.setattr(window, "_kept_from_card", lambda c, came_from: (kept, []))
        got = window._card_link_now(window)
        assert got is kept and kept in window._collection_session().cast
        assert Fake.closed
    finally:
        window.close()


def test_each_swap_gets_a_backstory_typed_or_drafted_and_the_kept_ones_go_on_the_card(
    app, tmp_path: Path, monkeypatch
):
    from sealedlore.engine.session import StorySession
    from sealedlore.gui.swap_backstory_dialog import WRITE_AGAIN, SwapBackstoryDialog

    bundle = bundle_from_scenario(parse_plot_markdown(PLOT).scenario)
    save_story_bundle(bundle, root=tmp_path)
    window = MainWindow(root=tmp_path, use_mock=True)
    try:
        window.open_story(bundle.story.id)
        session = window.session
        john, elena = session.cast[0], session.supporting[0]
        made = [
            session.swap_in(john.id, merrin()),
            session.swap_in(elena.id, Character(name="Grak", full_description="An orc.")),
        ]
        drafted = []

        def draft(self, record):
            drafted.append(record.original.name)
            return "Grak came south after the war band broke."

        monkeypatch.setattr(StorySession, "write_swap_backstory", draft)
        shown = []

        def finish(dialog) -> int:
            shown.append(dialog)
            merrin_box, grak_box = dialog.boxes
            # A hidden part says what an AI draft may give away; this one isn't.
            assert "brings them in" not in merrin_box.part.heading
            merrin_box.box.setPlainText("Merrin walked out of a snowstorm into this world.")
            grak_box.write_button.click()
            assert grak_box.text() == "Grak came south after the war band broke."
            assert grak_box.write_button.text() == WRITE_AGAIN
            dialog.done(QDialog.Accepted)
            return QDialog.Accepted

        monkeypatch.setattr(SwapBackstoryDialog, "exec", finish)
        window._write_backstories(made)
        assert shown and drafted == ["Elena Ruiz"]
        assert session.cast[0].full_description.endswith(
            "In this story: Merrin walked out of a snowstorm into this world."
        )
        assert session.supporting[0].full_description == (
            "An orc.\n\nIn this story: Grak came south after the war band broke."
        )
    finally:
        window.close()


def test_a_draft_that_fails_says_so_and_leaves_the_box_to_the_player(
    app, tmp_path: Path, monkeypatch
):
    from sealedlore.engine.session import StorySession
    from sealedlore.gui.swap_backstory_dialog import SwapBackstoryDialog

    bundle = bundle_from_scenario(parse_plot_markdown(PLOT).scenario)
    save_story_bundle(bundle, root=tmp_path)
    window = MainWindow(root=tmp_path, use_mock=True)
    try:
        window.open_story(bundle.story.id)
        record = window.session.swap_in(window.session.cast[0].id, merrin())

        def fails(self, swap):
            raise ValueError("the reply held no backstory")

        monkeypatch.setattr(StorySession, "write_swap_backstory", fails)
        warned = []
        monkeypatch.setattr(window, "_warn_plain", lambda title, text: warned.append(text))

        def try_it(dialog) -> int:
            box = dialog.boxes[0]
            box.write_button.click()
            assert box.text() == ""
            dialog.done(QDialog.Rejected)
            return QDialog.Rejected

        monkeypatch.setattr(SwapBackstoryDialog, "exec", try_it)
        before = window.session.cast[0].full_description
        window._write_backstories([record])
        assert warned and "the reply held no backstory" in warned[0]
        assert window.session.cast[0].full_description == before
    finally:
        window.close()


def test_a_backstory_typed_is_asked_about_before_starting_without_it(app, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from sealedlore.gui.swap_backstory_dialog import Part, SwapBackstoryDialog

    dialog = SwapBackstoryDialog([Part("Grak, in Elena's part", "e", "Grak", hidden=True)], None)
    try:
        box = dialog.boxes[0]
        assert not box.write_button.isEnabled()
        labels = [label.text() for label in box.findChildren(QLabel)]
        assert any("may tell you who they are" in text for text in labels)
        box.box.setPlainText("He came south.")
        answers = [QMessageBox.Cancel, QMessageBox.Discard]
        asked = []

        def answer(*args, **kwargs):
            asked.append(args[1])
            return answers.pop(0)

        monkeypatch.setattr(QMessageBox, "question", answer)
        dialog.show()
        dialog.reject()
        assert asked == ["Discard what you wrote?"] and dialog.isVisible()
        dialog.reject()
        assert not dialog.isVisible() and dialog.backstories() == {}
    finally:
        dialog.deleteLater()


def test_the_chooser_asks_their_gender_only_where_the_story_has_placeholders(app):
    jo = Character(name="Jo", full_description="She keeps her rifle close; her dog trusts her.")
    zed = Character(name="Zed", full_description="A wanderer.")
    chooser = SwapChooser("Elena", [jo, zed], gender="male", asks_gender=True)
    try:
        assert not chooser.gender_row.isHidden()
        chooser.list.setCurrentRow(0)  # Jo, sorted first
        assert chooser.chosen() is jo and chooser.chosen_gender() == "female"
        # Nothing in Zed's card says: the part's.
        chooser.list.setCurrentRow(1)
        assert chooser.chosen_gender() == "male"
        chooser.gender.setCurrentIndex(chooser.gender.findData("female"))
        assert chooser.chosen_gender() == "female"
    finally:
        chooser.deleteLater()
    quiet = SwapChooser("John", [jo])
    try:
        assert quiet.gender_row.isHidden() and quiet.chosen_gender() is None
    finally:
        quiet.deleteLater()


PLACEHOLDERS = PLOT.replace(
    "# World\nJohn keeps the farm with Jane. Elena is the medic in town.",
    "# World\nJohn keeps the farm with Jane. {Elena} is the medic in town; {Elena:they} "
    "keeps {Elena:their} bag packed.",
).replace("- part: your closest friend\n", "- part: your closest friend\n- gender: female\n")


def test_a_swap_with_the_gender_said_fills_the_part_s_pronouns(app, tmp_path: Path, monkeypatch):
    bundle = bundle_from_scenario(parse_plot_markdown(PLACEHOLDERS).scenario)
    save_story_bundle(bundle, root=tmp_path)
    window = MainWindow(root=tmp_path, use_mock=True)
    try:
        collection = window._collection_session()
        grak = Character(name="Grak", full_description="An orc. He fights.")
        collection.cast.append(grak)
        window.open_story(bundle.story.id)
        session = window.session
        # As written until a swap.
        assert session.story.world_bible.endswith(
            "Elena is the medic in town; she keeps her bag packed."
        )
        elena = next(c for c in session.supporting if c.name == "Elena Ruiz")
        asked = []

        def choose_grak(chooser) -> int:
            asked.append(not chooser.gender_row.isHidden())
            chooser.list.setCurrentRow(0)
            chooser.gender.setCurrentIndex(chooser.gender.findData("male"))
            return QDialog.Accepted

        monkeypatch.setattr(SwapChooser, "exec", choose_grak)
        chosen = window._choose_swap(elena, "your closest friend", window)
        assert asked == [True] and chosen.gender == "male"
        assert collection.cast[0].gender is None, "their card in Your characters is as it was"
        made, notes = window._apply_swaps({elena.id: chosen})
        assert not notes
        assert session.story.world_bible.endswith(
            "Grak is the medic in town; he keeps his bag packed."
        )
    finally:
        window.close()
