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
    assert not bad.ok and any("`swap` should be yes or no" in p.message for p in bad.problems)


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
