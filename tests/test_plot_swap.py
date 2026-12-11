"""Characters a player may swap for their own (the author, Dec 10 2026): a
plot's `swap:` and `part:`, read, written and carried into a story's cards.
Left out, the role decides: playable characters may be swapped, others not."""

from __future__ import annotations

import os

import pytest

from sealedlore.engine.plot_file import (
    check_plot_document,
    read_plot_document,
    render_plot_markdown,
)
from sealedlore.engine.plot_md import parse_plot_markdown
from sealedlore.engine.story_plot import apply_document, document_from_story
from sealedlore.models.character import Character
from sealedlore.models.plot_file import CharacterDoc, PlotDocument
from sealedlore.storage.scenario import bundle_from_scenario

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

FILE = """---
title: Swaps
---

# Characters

## John
- role: player
- part: the survivor

A former soldier.

## Jane
- role: player
- swap: no

Keeps the farm.

## Elena
- role: supporting
- swap: yes
- part: your closest friend

A medic.

## Marcus
- role: storyteller

Runs Hellsville.
"""


def cards(text: str = FILE) -> dict[str, Character]:
    parsed = parse_plot_markdown(text)
    assert parsed.ok, parsed.problems
    scenario = parsed.scenario
    return {c.name: c for c in [*scenario.cast, *scenario.supporting]}


def test_the_role_decides_unless_the_file_says():
    found = cards()
    assert found["John"].swappable is None and found["John"].swaps()
    assert found["John"].part == "the survivor"
    assert found["Jane"].swappable is False and not found["Jane"].swaps()
    assert found["Elena"].swaps(supporting=True) and found["Elena"].part == "your closest friend"
    assert not found["Marcus"].swaps()


def test_a_supporting_card_is_swapped_only_when_marked():
    """Even one whose card says it is playable (the default of a card made
    outside a plot file)."""
    assert not Character(name="Ben").swaps(supporting=True)
    assert Character(name="Ben", swappable=True).swaps(supporting=True)


def test_a_part_nobody_can_see_is_noted_and_a_bad_swap_is_an_error():
    parsed = parse_plot_markdown(
        "# Characters\n\n## Marcus\n- role: storyteller\n- part: the mayor\n\nRuns it.\n"
    )
    assert parsed.ok
    assert any("can't be swapped" in p.message for p in parsed.problems)
    bad = parse_plot_markdown("# Characters\n\n## John\n- role: player\n- swap: perhaps\n")
    assert not bad.ok and any("`swap` should be yes, no or ask" in p.message for p in bad.problems)


GENDERED = """---
title: Words for a part
---

# World
Elena keeps the clinic. She has no rifle. Marcus says he trusts Elena.

# Characters

## John
- role: player

A former soldier. Elena patched him up once.

## Elena Ruiz
- role: supporting
- swap: yes

A medic.

## Marcus Webb
- role: supporting

The town's leader.

# Facts
- elena: in town (in town, gone) — where Elena Ruiz is and what became of her

# Events

## The broadcast
- tell: It gives John a direction, and gives Elena the certainty that he is looking.
"""


def test_a_he_or_she_beside_a_part_a_player_may_swap_is_noted():
    """The name changes for whoever plays the part, the word doesn't: the
    importer says where to write "they" or the name (the author, Dec 10
    2026). A sentence naming someone nobody swaps is left alone, as are the
    characters' own cards."""
    parsed = parse_plot_markdown(GENDERED)
    notes = [p.message for p in parsed.problems if "a part a player may swap" in p.message]
    assert parsed.ok and not any(p.error for p in parsed.problems)
    assert len(notes) == 3, notes
    # The sentence after the one naming her.
    assert notes[0].startswith("“She has no rifle.” says “She” beside Elena Ruiz")
    # A fact's line on its own.
    assert "says “her” beside Elena Ruiz" in notes[1]
    # Both parts a sentence names.
    assert "beside John or Elena Ruiz" in notes[2]
    assert not any("Marcus" in note or "patched" in note for note in notes)


def test_the_file_reads_and_writes_as_it_was():
    document = read_plot_document(FILE).document
    by_name = {c.name: c for c in document.characters}
    # As written: John's swap left to his role, Jane's and Elena's said.
    assert by_name["John"].swap is None and by_name["Jane"].swap is False
    assert by_name["Elena"].swap is True and by_name["Elena"].part == "your closest friend"
    rendered = render_plot_markdown(document).text
    assert "- swap: no" in rendered and "- swap: yes" in rendered
    assert rendered.count("- swap:") == 2 and "- part: the survivor" in rendered
    assert render_plot_markdown(read_plot_document(rendered).document).text == rendered
    assert not [p for p in check_plot_document(document)[1] if p.error]


def test_a_story_carries_them_and_the_editor_changes_them():
    bundle = bundle_from_scenario(parse_plot_markdown(FILE).scenario)
    document = document_from_story(bundle)
    by_name = {c.name: c for c in document.characters}
    assert by_name["Elena"].swap is True and by_name["John"].swap is None
    before = document.model_copy(deep=True)
    by_name["John"].swap = False
    by_name["Marcus"].swap = True
    by_name["Marcus"].part = "the man who runs the town"
    apply_document(document, bundle, before=before, read=lambda _file: None)
    found = {c.name: c for c in [*bundle.cast, *bundle.supporting.characters]}
    assert not found["John"].swaps()
    assert found["Marcus"].swaps() and found["Marcus"].part == "the man who runs the town"


pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from sealedlore.gui.plot_editor_pages import CharacterPage  # noqa: E402


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_the_editor_box_follows_the_role_until_changed(app):
    page = CharacterPage()
    doc = CharacterDoc(name="Elena", role="supporting")
    page.load(doc, PlotDocument(characters=[doc]))
    assert not page.swap.isChecked() and not page.part.isEnabled()
    page.role.setCurrentIndex(page.role.findData("player"))
    # A playable character is swappable unless the author says not.
    assert page.swap.isChecked() and doc.swap is None and page.part.isEnabled()
    page.swap.setChecked(False)
    assert doc.swap is False
    page.role.setCurrentIndex(page.role.findData("storyteller"))
    # Unticked was the player's default no longer: the storyteller's is the same.
    assert not page.swap.isChecked() and doc.swap is None
    page.swap.setChecked(True)
    page.part.setText("  the mayor  ")
    assert doc.swap is True and doc.part == "the mayor"
    PlotDocument(characters=[doc])  # still a valid document


def test_the_page_keeps_a_gender_and_offers_conversion_only_for_a_swappable_part(app):
    page = CharacterPage()
    doc = CharacterDoc(name="Elena", role="supporting")
    page.load(doc, PlotDocument(characters=[doc]))
    assert page.gender.currentData() == "" and not page.convert.isEnabled()
    page.swap.setChecked(True)
    assert page.convert.isEnabled()
    page.gender.setCurrentIndex(page.gender.findData("female"))
    assert doc.gender == "female"
    page.load(CharacterDoc(name="Marcus", gender="male"), PlotDocument())
    assert page.gender.currentData() == "male"


def test_convert_offers_each_sentence_to_change_and_makes_what_is_ticked(app, monkeypatch):
    from sealedlore.engine.plot_file import read_plot_document
    from sealedlore.gui import plot_editor
    from sealedlore.gui.placeholder_dialog import ConvertDialog
    from sealedlore.gui.plot_editor import CHARACTER, PlotEditorWindow

    text = GENDERED.replace("- swap: yes\n", "- swap: yes\n- gender: female\n").replace(
        "## Marcus Webb\n- role: supporting\n",
        "## Marcus Webb\n- role: supporting\n- gender: male\n",
    )
    document = read_plot_document(text).document
    window = PlotEditorWindow()
    try:
        window.load_document(document, path=None)
        index = next(i for i, c in enumerate(document.characters) if c.name == "Elena Ruiz")
        window._select((CHARACTER, index, -1))
        shown = []

        def review(dialog) -> int:
            rows = dialog.rows
            shown.append([row.text() for row in rows])
            assert all(row.take.isChecked() for row in rows), "nobody else to mean: all sure"
            # Changed in its box, then kept as it reads there.
            no_rifle = next(row for row in rows if "rifle" in row.text())
            assert no_rifle.text() == "{Elena:They} has no rifle."
            no_rifle.box.setPlainText("{Elena:Thy} keeps no rifle.")
            assert "a pronoun is they, them" in no_rifle.problems.text()
            no_rifle.box.setPlainText("{Elena:They} keeps no rifle.")
            assert no_rifle.problems.isHidden()
            # One left as it is: it isn't made.
            next(row for row in rows if "certainty" in row.text()).take.setChecked(False)
            dialog.done(ConvertDialog.Accepted)
            return ConvertDialog.Accepted

        monkeypatch.setattr(ConvertDialog, "exec", review)
        window._pages[CHARACTER].convert.click()
        assert shown
        assert document.world == (
            "{Elena} keeps the clinic. {Elena:They} keeps no rifle. Marcus says he trusts {Elena}."
        )
        fact = next(f for f in document.facts if f.name == "elena")
        assert fact.meaning.endswith("where {Elena Ruiz} is and what became of {Elena:them}")
        assert document.events[0].tell.endswith("gives Elena the certainty that he is looking.")
        # Her own card is hers: not looked in.
        elena = next(c for c in document.characters if c.name == "Elena Ruiz")
        assert elena.description == "A medic."
        assert window.modified

        # The one left is offered again, alone; a change in it is asked about.
        def cancel(dialog) -> int:
            shown.append([row.text() for row in dialog.rows])
            dialog.done(ConvertDialog.Rejected)
            return ConvertDialog.Rejected

        monkeypatch.setattr(ConvertDialog, "exec", cancel)
        window._pages[CHARACTER].convert.click()
        assert len(shown[-1]) == 1 and "{Elena} the certainty" in shown[-1][0]

        # Nobody else names them: said, and nothing opened.
        document.characters.append(CharacterDoc(name="Bram Lowe", swap=True))
        window._rebuild_tree(select=(CHARACTER, len(document.characters) - 1, -1))
        said = []
        monkeypatch.setattr(
            plot_editor.QMessageBox, "information", lambda *args: said.append(args[2])
        )
        window._pages[CHARACTER].convert.click()
        assert said and "Nothing else in the plot names Bram Lowe" in said[0]
    finally:
        window._set_modified(False)
        window.close()
        window.deleteLater()


def test_a_sentence_changed_in_the_list_is_asked_about_before_cancelling(app, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from sealedlore.engine.part_words import Proposal
    from sealedlore.gui.placeholder_dialog import ConvertDialog

    proposal = Proposal("World", 0, 0, 20, "Elena keeps a clinic.", "{Elena} keeps a clinic.", True)
    dialog = ConvertDialog("Elena", "female", [proposal], [Character(name="Elena")])
    try:
        dialog.show()
        dialog.reject()
        assert not dialog.isVisible(), "nothing changed: nothing to ask"
        dialog.show()
        dialog.rows[0].box.setPlainText("{Elena} runs a clinic.")
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Cancel)
        dialog.reject()
        assert dialog.isVisible()
    finally:
        dialog.deleteLater()
