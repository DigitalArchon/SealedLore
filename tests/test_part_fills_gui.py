"""Parts the player fills, in the window: the plot editor's box, the Start
dialog's rows, Describe them yourself…, and someone made up for a part left
to the story (gui/describe_character.py, gui/start_dialog.py,
gui/window_swap.py)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QDialog  # noqa: E402

from sealedlore.engine.plot_file import read_plot_document  # noqa: E402
from sealedlore.engine.plot_md import parse_plot_markdown  # noqa: E402
from sealedlore.gui.describe_character import DescribeCharacterDialog  # noqa: E402
from sealedlore.gui.made_up_dialog import MadeUpDialog  # noqa: E402
from sealedlore.gui.main_window import MainWindow  # noqa: E402
from sealedlore.gui.plot_editor_pages import CharacterPage  # noqa: E402
from sealedlore.gui.start_dialog import LEFT_TO_STORY, StartDialog  # noqa: E402
from sealedlore.gui.swap_chooser import SwapChooser  # noqa: E402
from sealedlore.storage.repository import save_story_bundle  # noqa: E402
from sealedlore.storage.scenario import bundle_from_scenario  # noqa: E402
from tests.test_part_fills import PLOT  # noqa: E402


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_the_editor_box_says_ask_and_needs_swap(app):
    document = read_plot_document(PLOT).document
    page = CharacterPage()
    partner = next(c for c in document.characters if c.name == "Your partner")
    page.load(partner, document)
    assert page.fills.isChecked() and page.fills.isEnabled()
    page.swap.setChecked(False)
    assert not page.fills.isChecked() and not page.fills.isEnabled()
    page._store()
    # Not swappable is what a storyteller's character is anyway: not said.
    assert partner.swap is None
    page.swap.setChecked(True)
    page.fills.setChecked(True)
    page._store()
    assert partner.swap == "ask"


def test_the_describe_dialog_makes_a_card_once_named(app):
    dialog = DescribeCharacterDialog("Your partner", gender="female")
    try:
        assert not dialog.ok.isEnabled()
        dialog.name.setText("  Mara Quill ")
        dialog.description.setPlainText("A mechanic.\n\nShe fixes anything with an engine.")
        assert dialog.ok.isEnabled() and not dialog.keep(), "this story's alone by default"
        card = dialog.character()
        assert card.name == "Mara Quill" and card.gender == "female"
        assert card.full_description.startswith("A mechanic.") and card.summary == "A mechanic."
        assert card.collection is None
    finally:
        dialog.deleteLater()


def start_dialog(story_bundle) -> StartDialog:
    story = story_bundle.story
    swappable = [(c, c.name) for c in story_bundle.cast if c.swaps()]
    return StartDialog(story, story_bundle.cast, swappable=swappable, choose_swap=lambda *a: None)


def test_start_leaves_an_unfilled_part_to_the_story(app):
    story_bundle = bundle_from_scenario(parse_plot_markdown(PLOT).scenario)
    dialog = start_dialog(story_bundle)
    try:
        ids = {c.name: c.id for c in story_bundle.cast}
        assert set(dialog.left_to_story()) == {ids["The survivor"], ids["Your partner"]}
        who, swap, keep = dialog._swap_rows[ids["Your partner"]]
        assert who.text() == LEFT_TO_STORY and swap.text() == "Choose…"
        assert keep.text() == "Leave to the story" and not keep.isEnabled()
        dialog._swaps[ids["Your partner"]] = story_bundle.cast[0].model_copy(
            update={"name": "Mara Quill"}
        )
        dialog._sync_swaps()
        assert dialog.left_to_story() == [ids["The survivor"]]
        assert who.text() == "→ Mara Quill" and keep.isEnabled()
    finally:
        dialog.deleteLater()


def test_a_part_filled_in_an_earlier_playthrough_is_played_as_it_is(app):
    from sealedlore.engine.swap import swap_in
    from sealedlore.models.character import Character

    story_bundle = bundle_from_scenario(parse_plot_markdown(PLOT).scenario)
    partner = next(c for c in story_bundle.cast if c.name == "Your partner")
    swap_in(story_bundle, partner.id, Character(name="Mara Quill"))
    dialog = start_dialog(story_bundle)
    try:
        assert partner.id not in dialog.left_to_story()
    finally:
        dialog.deleteLater()


def test_starting_fills_one_part_described_and_makes_up_the_other(app, tmp_path: Path, monkeypatch):
    story_bundle = bundle_from_scenario(parse_plot_markdown(PLOT).scenario)
    save_story_bundle(story_bundle, root=tmp_path)
    window = MainWindow(root=tmp_path, use_mock=True)
    try:
        window.open_story(story_bundle.story.id)
        session = window.session
        ids = {c.name: c.id for c in session.cast}
        survivor = ids["The survivor"]

        def describe(dialog) -> int:
            dialog.name.setText("Dax Holloway")
            dialog.description.setPlainText("A ranger who knows the hills.")
            return QDialog.Accepted

        def choose_described(chooser) -> int:
            chooser.describe_button.click()
            return QDialog.Accepted

        def start(dialog) -> int:
            dialog.play_as.setCurrentIndex(dialog.play_as.findData(survivor))
            dialog._swap_rows[survivor][1].click()
            return StartDialog.Accepted

        monkeypatch.setattr(DescribeCharacterDialog, "exec", describe)
        monkeypatch.setattr(SwapChooser, "exec", choose_described)
        monkeypatch.setattr(StartDialog, "exec", start)
        backstories = []
        monkeypatch.setattr(window, "_write_backstories", backstories.append)
        asked = []

        def make_up(part_id, held, player=None, drafts=None):
            asked.append((part_id, held))
            return parsed_reply(session, part_id)

        monkeypatch.setattr(session, "make_up_part", make_up)
        monkeypatch.setattr(session, "begin", lambda held: iter(()))
        reviewed = []
        monkeypatch.setattr(
            MadeUpDialog, "exec", lambda dialog: reviewed.append(dialog.boxes) or QDialog.Accepted
        )
        window.start_story()
        # Shown before anyone took the part: only the one made up.
        assert [box.made.heading for box in reviewed[0]] == ["Your partner"]

        names = {c.id: c.name for c in session.cast}
        assert names[survivor] == "Dax Holloway"
        assert names[ids["Your partner"]] == "Mara Quill"
        # Made up once the player's own part was filled, with them in mind.
        assert asked == [(ids["Your partner"], survivor)]
        # The backstory step is for the player's own characters only.
        assert [r.original.name for r in backstories[0]] == ["The survivor"]
        # Kept for this story alone: nothing new in Your characters.
        assert not [c for c in window._collection_session().cast if c.name == "Dax Holloway"]
        partner = next(c for c in session.cast if c.id == ids["Your partner"])
        assert partner.origin == "model" and partner.gender == "female"
    finally:
        window.close()


def parsed_reply(session, part_id):
    from sealedlore.engine.part_make_up import character_from_reply

    part = next(c for c in session.cast if c.id == part_id)
    return character_from_reply(json.dumps({"name": "Mara Quill"}), part)


def test_describing_and_keeping_puts_them_in_your_characters_too(app, tmp_path: Path, monkeypatch):
    story_bundle = bundle_from_scenario(parse_plot_markdown(PLOT).scenario)
    save_story_bundle(story_bundle, root=tmp_path)
    window = MainWindow(root=tmp_path, use_mock=True)
    try:
        window.open_story(story_bundle.story.id)

        def describe(dialog) -> int:
            dialog.name.setText("Dax Holloway")
            dialog.keep_box.setChecked(True)
            return QDialog.Accepted

        monkeypatch.setattr(DescribeCharacterDialog, "exec", describe)
        kept = window._describe_now("The survivor", None, window)
        assert kept.collection is not None
        assert [c.name for c in window._collection_session().cast] == ["Dax Holloway"]
    finally:
        window.close()


def test_failed_keep_uses_the_described_character_without_a_collection_link(
    app, tmp_path, monkeypatch
):
    window = MainWindow(root=tmp_path, use_mock=True)
    try:

        def describe(dialog):
            dialog.name.setText("Dax Holloway")
            dialog.keep_box.setChecked(True)
            return QDialog.Accepted

        monkeypatch.setattr(DescribeCharacterDialog, "exec", describe)
        monkeypatch.setattr(window, "_save_collection", lambda **_: False)
        card = window._describe_now("The survivor", None, window)
        assert card.name == "Dax Holloway" and card.collection is None
        assert window._collection_session().cast == []
    finally:
        window.close()


def start_leaving_both(window, monkeypatch, review, made_up):
    """Start the story with both parts left to the story; `review(dialog)`
    answers the review, `made_up(part_id, held, player)` makes each up."""
    session = window.session
    survivor = next(c.id for c in session.cast if c.name == "The survivor")

    def start(dialog) -> int:
        dialog.play_as.setCurrentIndex(dialog.play_as.findData(survivor))
        return StartDialog.Accepted

    monkeypatch.setattr(StartDialog, "exec", start)
    monkeypatch.setattr(window, "_write_backstories", lambda made: None)
    monkeypatch.setattr(session, "make_up_part", made_up)
    monkeypatch.setattr(session, "begin", lambda held: iter(()))
    monkeypatch.setattr(MadeUpDialog, "exec", review)
    window.start_story()
    return survivor


def made_up_as(names):
    from sealedlore.engine.part_make_up import character_from_reply
    from sealedlore.models.character import Character

    calls = []

    def made_up(part_id, held, player=None, drafts=None):
        calls.append((part_id, player.name if player is not None else None))
        name = names.pop(0)
        return character_from_reply(
            json.dumps(
                {
                    "name": name,
                    "summary": f"{name}, made up.",
                    "description": f"Travels with {player.name}." if player else "",
                }
            ),
            Character(name="part"),
        )

    return made_up, calls


def test_the_player_changes_a_made_up_name_and_the_story_takes_it(app, tmp_path, monkeypatch):
    text = PLOT.replace(
        "Someone the survivor will come to trust.",
        "Someone the survivor will come to trust.\n\nYour partner keeps the fire going.",
    )
    story_bundle = bundle_from_scenario(parse_plot_markdown(text).scenario)
    save_story_bundle(story_bundle, root=tmp_path)
    window = MainWindow(root=tmp_path, use_mock=True)
    try:
        window.open_story(story_bundle.story.id)
        made_up, calls = made_up_as(["Dax Holloway", "Mara Quill"])

        def review(dialog) -> int:
            partner = next(b for b in dialog.boxes if b.made.heading == "Your partner")
            partner.name.setText("Mara Fenn")
            partner.description.setPlainText("Mara Quill used to be her name.")
            return QDialog.Accepted

        survivor = start_leaving_both(window, monkeypatch, review, made_up)
        # The partner was made up for the player's character as made up.
        assert calls == [(survivor, None), (calls[1][0], "Dax Holloway")]
        cast = {c.name: c for c in window.session.cast}
        assert "Mara Fenn" in cast and "Dax Holloway" in cast
        assert cast["Mara Fenn"].full_description == "Mara Quill used to be her name."
        assert cast["Mara Fenn"].summary == "Mara Fenn, made up."
        assert cast["Mara Fenn"].origin == "model"
    finally:
        window.close()


def test_make_up_another_replaces_the_box_and_closing_keeps_it(app, tmp_path, monkeypatch):
    story_bundle = bundle_from_scenario(parse_plot_markdown(PLOT).scenario)
    save_story_bundle(story_bundle, root=tmp_path)
    window = MainWindow(root=tmp_path, use_mock=True)
    try:
        window.open_story(story_bundle.story.id)
        made_up, calls = made_up_as(["Dax Holloway", "Mara Quill", "Wren Castellanos"])

        def review(dialog) -> int:
            survivor_box = next(b for b in dialog.boxes if b.made.heading == "The survivor")
            survivor_box.name.setText("Dax Ward")
            partner = next(b for b in dialog.boxes if b.made.heading == "Your partner")
            partner.another.click()
            assert partner.name.text() == "Wren Castellanos"
            survivor_box.name.setText("Dax Stone")
            dialog.reject()  # the close box keeps what the boxes hold
            return QDialog.Accepted

        start_leaving_both(window, monkeypatch, review, made_up)
        # Made up again for the player's character as changed in the box.
        assert calls[-1][1] == "Dax Ward"
        cast = {c.name: c for c in window.session.cast}
        assert {"Dax Stone", "Wren Castellanos"} <= cast.keys() and "Mara Quill" not in cast
        assert cast["Wren Castellanos"].full_description == "Travels with Dax Stone."
    finally:
        window.close()


def test_a_part_the_plot_hides_is_made_up_but_not_shown(app, tmp_path, monkeypatch):
    warlord = "## The warlord\n- role: storyteller"
    text = PLOT.replace("- gender: female\n", "- gender: female\n- hidden: yes\n")
    text = text.replace(warlord + "\n- hidden: yes", warlord)
    text = text.replace("- brings: The warlord", "- brings: Your partner")
    parsed = parse_plot_markdown(text)
    assert parsed.ok, [p.message for p in parsed.problems if p.error]
    story_bundle = bundle_from_scenario(parsed.scenario)
    save_story_bundle(story_bundle, root=tmp_path)
    window = MainWindow(root=tmp_path, use_mock=True)
    window.config.show_plot_spoilers = False
    try:
        window.open_story(story_bundle.story.id)
        made_up, _calls = made_up_as(["Dax Holloway", "Mara Quill"])
        shown = []

        def review(dialog) -> int:
            shown.extend(box.made.heading for box in dialog.boxes)
            dialog.boxes[0].name.setText("Dax Ward")
            return QDialog.Accepted

        start_leaving_both(window, monkeypatch, review, made_up)
        assert shown == ["The survivor"]
        partner = next(c for c in window.session.cast if c.name == "Mara Quill")
        assert partner.full_description == "Travels with Dax Ward."
    finally:
        window.close()


def test_review_checks_other_drafts_and_reserved_names_before_accepting(app):
    from sealedlore.gui.made_up_dialog import MadeUp
    from sealedlore.models.character import Character

    parts = [
        MadeUp("a", "Player", Character(name="Ada")),
        MadeUp("b", "Partner", Character(name="Ben")),
    ]
    dialog = MadeUpDialog(parts, None, reserved=[("hidden", "Cal")])
    dialog.show()
    second = dialog.boxes[1]
    for name in (" ada ", "CAL", ""):
        second.name.setText(name)
        assert not dialog.go_on.isEnabled()
        dialog.reject()
        assert dialog.isVisible()
    second.name.setText("Dee")
    dialog.reject()
    assert dialog.result() == QDialog.Accepted
