"""Add from… in the plot editor (engine/plot_bring.py, gui/plot_bring.py):
characters, places and lore the author already has, from Your characters, a
lorebook or a story, copied into a plot with their pictures (the author, Dec
10 2026: characters they use a lot, in a plot story to share)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from sealedlore.engine.plot_bring import (
    CHARACTERS,
    LORE,
    PLACES,
    Offer,
    bring_in,
    collection_offers,
    lorebook_offers,
    story_offers,
)
from sealedlore.engine.plot_file import check_plot_document
from sealedlore.models.character import Character
from sealedlore.models.collection import CollectionInfo
from sealedlore.models.image import ImageRef
from sealedlore.models.lore import LoreEntry
from sealedlore.models.plot import PlaceDef, Plot
from sealedlore.models.plot_file import CharacterDoc, EntryDoc, PictureDoc, PlotDocument
from sealedlore.models.story import Story
from sealedlore.models.supporting import SupportingCast
from sealedlore.models.tavern import TavernFields
from sealedlore.storage.repository import StoryBundle
from sealedlore.storage.tavern_lore import lore_from_book
from tests.test_lore_people import book

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def wizard() -> Character:
    return Character(
        name="Merrin Vale",
        summary="A hedge wizard who talks to crows.",
        full_description="Merrin is a wandering wizard.",
        personality="Curious, stubborn.",
        voice_notes="Speaks in riddles when nervous.",
        aliases=["Merrin"],
        reference_images=[
            ImageRef(
                id="r1", file="images/refs/merrin.png", look="travelling cloak", expression="happy"
            )
        ],
        collection=CollectionInfo(),
        tavern=TavernFields(character_book=book()),
    )


def test_your_characters_come_whole_with_versions_named():
    older = wizard().model_copy(
        update={"collection": CollectionInfo(family="x", version="Older"), "id": "older"}
    )
    offers = collection_offers([wizard(), older])
    assert [offer.label for offer in offers] == ["Merrin Vale", "Merrin Vale — Older"]
    doc = offers[0].item
    assert isinstance(doc, CharacterDoc) and doc.name == "Merrin Vale"
    # The personality goes after the description, as the storyteller is told it.
    assert "Merrin is a wandering wizard." in doc.description
    assert "Personality: Curious, stubborn." in doc.description
    assert doc.voice == "Speaks in riddles when nervous." and doc.aliases == ["Merrin"]
    assert doc.pictures[0].look == "travelling cloak"
    # A new plot's: not hidden, chosen or placed, and linked to nothing.
    assert not (doc.hidden or doc.choose or doc.present) and doc.story_id == ""
    # Their own lorebook rides beside them, brought only when asked.
    assert offers[0].lore and all(isinstance(entry, EntryDoc) for entry in offers[0].lore)


def test_a_story_gives_its_cast_supporting_places_and_lore():
    farm = LoreEntry(title="The farmhouse", content="Boarded windows.", keywords=["farm"])
    rumour = LoreEntry(title="The rumour", content="Someone saw lights.")
    hidden = Character(name="Ben", plot_hidden=True, is_player_available=False)
    bundle = StoryBundle(
        story=Story(
            title="Doomsville", plot=Plot(places=[PlaceDef(name="The farmhouse", lore_id=farm.id)])
        ),
        cast=[Character(name="John"), hidden],
        supporting=SupportingCast(characters=[Character(name="Elena")]),
        lore=[farm, rumour],
    )
    offers = {offer.label: offer for offer in story_offers(bundle)}
    assert offers["The farmhouse"].group == PLACES and offers["The rumour"].group == LORE
    assert offers["Elena"].item.role == "supporting"
    # Hidden until an event in that story's plot; not in this one's.
    assert offers["Ben"].item.hidden is False


def test_bringing_in_copies_skips_a_name_taken_and_says_what_lost_its_pictures():
    document = PlotDocument(characters=[CharacterDoc(name="John")])
    copied: list[tuple[str, str]] = []

    def copy(picture: PictureDoc, owner: str) -> PictureDoc | None:
        copied.append((picture.file, owner))
        return PictureDoc(file=f"pictures/{owner}.png")

    merrin = collection_offers([wizard()])[0]
    john = Offer(group=CHARACTERS, label="John", item=CharacterDoc(name="john"))
    notes = bring_in(document, [merrin, john], with_lore=True, copy_picture=copy)
    names = [character.name for character in document.characters]
    assert names == ["John", "Merrin Vale"]
    assert any("john is already in the plot" in note for note in notes)
    picture = document.characters[1].pictures[0]
    # The plot's own copy, its labels kept.
    assert picture.file == "pictures/Merrin Vale.png" and picture.expression == "happy"
    assert copied == [("images/refs/merrin.png", "Merrin Vale")]
    assert len(document.lore) == len(merrin.lore)
    # The offer itself is untouched: bringing again copies afresh.
    assert merrin.item.pictures[0].file == "images/refs/merrin.png"

    without = PlotDocument()
    notes = bring_in(without, [collection_offers([wizard()])[0]])
    assert without.characters[0].pictures == [] and not without.lore
    assert notes == ["Brought without their pictures: Merrin Vale."]


def test_what_is_brought_imports_cleanly():
    """The importer is the judge: a plot made only of what was brought has
    no problems."""
    entries = lore_from_book(book()).entries
    document = PlotDocument(title="Brought")
    bring_in(document, collection_offers([wizard()]) + lorebook_offers(entries))
    assert document.characters and document.lore
    problems = [p for p in check_plot_document(document)[1] if p.error]
    assert problems == []


def test_switched_off_lorebook_entries_are_offered_and_said_so():
    entries = [
        LoreEntry(title="On", content="a"),
        LoreEntry(title="Off", content="b", enabled=False),
        LoreEntry(title="", content="nameless"),
    ]
    labels = [offer.label for offer in lorebook_offers(entries)]
    assert labels == ["On", "Off (switched off in the lorebook)"]


pytest.importorskip("PySide6")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from sealedlore.engine.plot_bring import Source  # noqa: E402
from sealedlore.gui.main_window import MainWindow  # noqa: E402
from sealedlore.gui.plot_bring import BringDialog, SourceChoice  # noqa: E402
from sealedlore.gui.plot_editor import CHARACTER, PlotEditorWindow  # noqa: E402
from sealedlore.models.lorebook import StoredLorebook  # noqa: E402
from sealedlore.storage import lorebooks  # noqa: E402
from tests.test_plot_editor_story_gui import PNG  # noqa: E402


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_the_dialog_ticks_what_to_bring(app):
    source = Source("Your characters", collection_offers([wizard()]))
    plain = Source("Lorebook", lorebook_offers([LoreEntry(title="Hellsville", content="A town.")]))
    dialog = BringDialog(
        [
            SourceChoice("Your characters", lambda: source),
            SourceChoice("Lorebook: x", lambda: plain),
        ]
    )
    assert not dialog.add_button.isEnabled() and not dialog.lore.isHidden()
    group = dialog.tree.topLevelItem(0)
    assert group.text(0) == "Characters (1)"
    group.child(0).setCheckState(0, Qt.Checked)
    assert dialog.add_button.text() == "Add 1" and dialog.chosen()[0].label == "Merrin Vale"
    dialog.lore.setChecked(True)
    assert dialog.with_lore()
    dialog.where.setCurrentIndex(1)
    # A source with no lorebooks offers none to bring.
    assert dialog.lore.isHidden() and not dialog.with_lore() and dialog.chosen() == []
    dialog.search.setText("zzz")
    assert dialog.tree.topLevelItem(0).child(0).isHidden()
    dialog.deleteLater()


def test_the_editor_brings_your_character_and_a_lorebook_entry(app, tmp_path: Path, monkeypatch):
    window = MainWindow(root=tmp_path / "data", use_mock=True)
    try:
        collection = window._collection_session()
        merrin = wizard()
        collection.cast.append(merrin)
        collection.pictures.write("images/refs/merrin.png", PNG)
        stored = StoredLorebook(name="Doomsville", book=book())
        lorebooks.save_lorebook(stored, window.root)

        editor = PlotEditorWindow(host=window)
        editor.path = tmp_path / "plot" / "mine.md"
        editor.path.parent.mkdir()
        choices = editor._bring_choices()
        assert [choice.name for choice in choices[:2]] == [
            "Your characters",
            "Lorebook: Doomsville",
        ]

        ours = choices[0].load()
        monkeypatch.setattr(editor, "_ask_what_to_bring", lambda _c: (ours, ours.offers, False))
        editor.bring_in()
        character = editor.document.characters[-1]
        assert character.name == "Merrin Vale"
        copied = editor.path.parent / character.pictures[0].file
        assert copied.read_bytes() == PNG and copied.parent.name == "pictures"
        assert editor.modified and editor.current_ref()[0] == CHARACTER
        assert not [p for p in editor.problems if p.error]

        lore_choice = choices[1]
        monkeypatch.setattr(
            editor,
            "_ask_what_to_bring",
            lambda _choices: (lore_choice.load(), lore_choice.load().offers[:1], False),
        )
        editor.bring_in()
        assert editor.document.lore[-1].name == "Doomsville"
        editor._set_modified(False)
        editor.close()
    finally:
        window.close()


def test_an_unsaved_plot_is_saved_first_for_the_pictures(app, tmp_path: Path, monkeypatch):
    """Pictures live beside the plot file: one with no place yet is saved
    first (asked); declined, the character comes without them, said so."""
    from PySide6.QtWidgets import QMessageBox

    window = MainWindow(root=tmp_path / "data", use_mock=True)
    try:
        collection = window._collection_session()
        collection.cast.append(wizard())
        collection.pictures.write("images/refs/merrin.png", PNG)
        editor = PlotEditorWindow(host=window)
        source = editor._bring_choices()[0].load()
        monkeypatch.setattr(editor, "_ask_what_to_bring", lambda _c: (source, source.offers, False))
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Cancel)
        told: list[str] = []
        monkeypatch.setattr(QMessageBox, "information", lambda _p, _t, text: told.append(text))
        editor.bring_in()
        assert editor.document.characters[-1].pictures == []
        assert told and "without their pictures" in told[0]
        editor._set_modified(False)
        editor.close()
    finally:
        window.close()


def test_the_editor_offers_other_stories_but_not_its_own(app, tmp_path: Path):
    window = MainWindow(root=tmp_path / "data", use_mock=True)
    try:
        editor = PlotEditorWindow(host=window)
        stories = [c for c in editor._bring_choices() if c.name.startswith("Story: ")]
        assert stories == []  # none yet
        editor.close()
        assert PlotEditorWindow(host=None).bring_button.isHidden()
    finally:
        window.close()
