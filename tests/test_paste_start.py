"""Start from your own text: a pasted scenario sorted into a story's parts, never rewritten."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QInputDialog  # noqa: E402

from sealedlore.engine.paste_sorting import REQUEST_KIND, RESPONSE_KIND, PasteSorting  # noqa: E402
from sealedlore.engine.paste_start import (  # noqa: E402
    CHARACTER,
    INSTRUCTIONS,
    LEFT_OUT,
    OPENING,
    WORLD,
    PasteSort,
    Person,
    paragraphs,
    parse_sort,
    scenario_from_paste,
    unsorted,
)
from sealedlore.engine.usage import KIND_LABELS  # noqa: E402
from sealedlore.gui.paste_start_dialog import PasteStartDialog  # noqa: E402
from sealedlore.models.generation import ReasoningConfig  # noqa: E402
from sealedlore.models.node import CHAT_USER_ID  # noqa: E402
from sealedlore.providers.mock import MockChatProvider  # noqa: E402
from sealedlore.storage.paths import ensure_story_dir  # noqa: E402
from sealedlore.storage.repository import read_api_log  # noqa: E402

PASTE = """\
The story is set in a frozen valley where the dead walk, eight months after the fall.
THE RULES:
A bite kills within a day. Nobody has ever recovered from one.
Mara led her brother Tom out of the city when it burned, and has kept him alive. She trusts nobody.
Tom is nineteen, brave and careless, and hides that he has been coughing blood.
Story begins:
I push the pharmacy door open and wave Tom in behind me.
Keep replies to two short paragraphs."""

REPLY = {
    "paragraphs": [
        {"n": 1, "place": "world"},
        {"n": 2, "place": "heading"},
        {"n": 3, "place": "world"},
        {"n": 4, "place": "character", "who": "Mara"},
        {"n": 5, "place": "character", "who": "Tom"},
        {"n": 6, "place": "heading"},
        {"n": 7, "place": "opening"},
        {"n": 8, "place": "instructions"},
    ],
    "player": "Mara",
    "characters": [
        {
            "name": "Mara",
            "known_as": [],
            "one_line": "A survivor who trusts nobody.",
            "from_an_existing_work": None,
        },
        {
            "name": "Tom",
            "known_as": ["Tommy"],
            "one_line": "Her younger brother.",
            "from_an_existing_work": "null",
        },
        {
            "name": "Dr. Hale",
            "known_as": [],
            "one_line": "Ran the clinic.",
            "from_an_existing_work": None,
        },
    ],
    "starting_scene": {
        "location": "The pharmacy on Mill Street",
        "situation": "They have just come in.",
        "present": ["Mara", "Tommy"],
    },
    "title": "The Pharmacy",
}


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def wait_until(app: QApplication, done, seconds: float = 10) -> None:
    end = time.monotonic() + seconds
    while not done() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.005)
    assert done()


def test_the_paste_is_cut_at_every_line_and_blank_lines_go():
    assert paragraphs("One.\r\n\r\n  Two.  \n\nThree.\n") == ["One.", "Two.", "Three."]
    assert paragraphs("   \n\n") == []
    assert len(paragraphs(PASTE)) == 8


def test_the_reply_is_held_to_what_was_asked():
    sort = parse_sort(json.dumps(REPLY), 8)
    assert sort.places == [
        (WORLD, ""),
        (LEFT_OUT, ""),
        (WORLD, ""),
        (CHARACTER, "Mara"),
        (CHARACTER, "Tom"),
        (LEFT_OUT, ""),
        (OPENING, ""),
        (INSTRUCTIONS, ""),
    ]
    assert sort.player == "Mara" and sort.who() == ["Mara", "Tom", "Dr. Hale"]
    # Known by another name, still the same person; "null" is no work at all.
    assert sort.present == ["Mara", "Tom"]
    assert [p.from_work for p in sort.people] == ["", "", ""]
    assert sort.title == "The Pharmacy" and sort.location == "The pharmacy on Mill Street"


def test_what_the_reply_leaves_out_or_gets_wrong_goes_to_the_world():
    reply = {
        "paragraphs": [
            {"n": 1, "place": "somewhere"},
            {"n": 2, "place": "character", "who": ""},
            {"n": 9, "place": "opening"},
            "not a paragraph",
        ],
        "player": "Ann",
    }
    sort = parse_sort("Here you are:\n" + json.dumps(reply), 3)
    assert sort.places == [(WORLD, "")] * 3
    # The player is one of the people, and there at the start.
    assert sort.who() == ["Ann"] and sort.present == ["Ann"]
    with pytest.raises(ValueError):
        parse_sort("I can't sort this.", 3)


def test_the_story_is_made_from_the_authors_own_paragraphs():
    parts = paragraphs(PASTE)
    made = scenario_from_paste(parts, parse_sort(json.dumps(REPLY), len(parts)))
    story = made.scenario
    assert story.world_bible == f"{parts[0]}\n\n{parts[2]}"
    mara, tom = story.cast
    assert (mara.name, mara.full_description, mara.summary) == (
        "Mara",
        parts[3],
        "A survivor who trusts nobody.",
    )
    assert (tom.name, tom.aliases, tom.full_description) == ("Tom", ["Tommy"], parts[4])
    # Named with nothing of their own and not there: one of the story's people.
    assert [c.name for c in story.supporting] == ["Dr. Hale"]
    assert story.style.notes == parts[7]
    assert (story.style.person, story.style.tense) == ("second", "present")
    assert made.player_id == mara.id and story.suggested_character_id == mara.id
    assert story.starting_scene.present_character_ids == [mara.id, tom.id]
    assert story.starting_scene.location == "The pharmacy on Mill Street"
    # The opening is the author's turn, for the box: the story writes none.
    assert made.opening_turn == parts[6] and story.opening_text == ""
    assert story.title == "The Pharmacy"
    every = "\n".join(
        [
            story.world_bible or "",
            *(c.full_description or "" for c in story.cast),
            story.style.notes or "",
            made.opening_turn,
        ]
    )
    for kept in (parts[0], parts[2], parts[3], parts[4], parts[6], parts[7]):
        assert kept in every, "nothing of the author's is reworded"


def test_a_paragraph_for_someone_who_isnt_one_of_the_people_is_refused():
    parts = ["One.", "Two."]
    sort = PasteSort(
        places=[(WORLD, ""), (CHARACTER, "Nobody")], people=[Person("Ann")], player="Ann"
    )
    with pytest.raises(ValueError):
        scenario_from_paste(parts, sort)


def test_with_nothing_sorted_everything_is_the_world_and_nobody_is_played():
    parts = ["One.", "Two."]
    made = scenario_from_paste(parts, unsorted(parts), title="Mine")
    assert made.scenario.world_bible == "One.\n\nTwo."
    assert made.player_id is None and made.scenario.cast == [] and made.opening_turn == ""
    assert made.scenario.title == "Mine"


def test_the_call_is_logged_into_the_new_story_and_counted(tmp_path: Path):
    sorting = PasteSorting(
        MockChatProvider([json.dumps(REPLY)]), PASTE, "m", reasoning=ReasoningConfig()
    )
    assert sorting.request.purpose == REQUEST_KIND
    list(sorting.stream())
    assert sorting.result().player == "Mara"
    ensure_story_dir("story-1", tmp_path)  # the story is saved first
    sorting.log("story-1", root=tmp_path)
    kinds = [entry["kind"] for entry in read_api_log("story-1", root=tmp_path)]
    assert kinds == [REQUEST_KIND, RESPONSE_KIND]
    assert RESPONSE_KIND in KIND_LABELS
    with pytest.raises(ValueError):
        PasteSorting(MockChatProvider([]), "  \n ", "m", reasoning=ReasoningConfig())


def sorted_dialog(app, reply: str, text: str = PASTE) -> PasteStartDialog:
    dialog = PasteStartDialog(MockChatProvider([reply]), model="", default_model="m")
    dialog.paste.setPlainText(text)
    dialog.sort_button.click()
    wait_until(app, lambda: dialog._thread is None and dialog.pages.currentIndex() == 1)
    return dialog


def test_the_dialog_shows_where_each_paragraph_went_and_any_can_be_moved(app, monkeypatch):
    dialog = sorted_dialog(app, json.dumps(REPLY))
    assert dialog.table.rowCount() == 8
    assert dialog.player.currentData() == "Mara"
    assert dialog.check_title.text() == "The Pharmacy"
    # Tom's line moved into the world, and a new person given the clinic.
    tom_row = dialog.table.cellWidget(4, 0)
    tom_row.setCurrentIndex(tom_row.findData(WORLD))
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("Old Jem", True))
    dialog._add_person()
    assert dialog.table.cellWidget(4, 0).currentData() == WORLD, "a choice made stays"
    clinic = dialog.table.cellWidget(0, 0)
    clinic.setCurrentIndex(clinic.findData(f"{CHARACTER}:Old Jem"))
    dialog.start_button.click()
    assert dialog.result() == QDialog.Accepted
    story = dialog.made.scenario
    parts = paragraphs(PASTE)
    assert parts[4] in story.world_bible and parts[0] not in story.world_bible
    jem = next(c for c in story.cast if c.name == "Old Jem")
    assert jem.full_description == parts[0]
    dialog.deleteLater()


def test_a_reply_that_cant_be_read_leaves_everything_in_the_world_to_place(app):
    dialog = sorted_dialog(app, "Sorry, I can't sort this one.")
    assert not dialog.note.isHidden() and "couldn't be read" in dialog.note.text()
    assert all(dialog.table.cellWidget(row, 0).currentData() == WORLD for row in range(8))
    assert dialog.player.currentData() == ""
    dialog.start_button.click()
    assert dialog.made.player_id is None
    dialog.deleteLater()


def test_the_window_starts_the_story_with_the_first_turn_waiting_in_the_box(
    app, tmp_path, monkeypatch
):
    from sealedlore.gui import main_window
    from sealedlore.gui.main_window import MainWindow

    def exec_(dialog) -> int:
        dialog.provider = MockChatProvider([json.dumps(REPLY)])
        dialog.paste.setPlainText(PASTE)
        dialog.sort_button.click()
        wait_until(app, lambda: dialog._thread is None and dialog.pages.currentIndex() == 1)
        dialog.start_button.click()
        return QDialog.Accepted

    monkeypatch.setattr(main_window.PasteStartDialog, "exec", exec_)
    window = MainWindow(root=tmp_path / "data", use_mock=True)
    try:
        window.start_from_text()
        session = window.session
        assert session is not None and session.story.title == "The Pharmacy"
        mara = next(c for c in session.cast if c.name == "Mara")
        assert session.story.held_character_id == mara.id
        assert session.nodes == {} or len(session.nodes) == 0, "nothing is written for the author"
        text, _ooc = window.composer.draft()
        assert text == "I push the pharmacy door open and wave Tom in behind me."
        kinds = [entry["kind"] for entry in read_api_log(session.story.id, root=window.root)]
        assert kinds[:2] == [REQUEST_KIND, RESPONSE_KIND]
        assert CHAT_USER_ID not in {c.id for c in session.cast}
    finally:
        window._private_allows_close = window._private_may_close = lambda: True
        window.close()
