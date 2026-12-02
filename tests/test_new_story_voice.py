"""A story made new is told to the player, as it happens: the second person and
the present tense, wherever it is made. A story with neither set keeps that."""

from __future__ import annotations

import json
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from sealedlore.engine.plot_md import parse_plot_markdown  # noqa: E402
from sealedlore.engine.prompt import TurnRequest  # noqa: E402
from sealedlore.engine.session import StorySession  # noqa: E402
from sealedlore.models.config import Config  # noqa: E402
from sealedlore.models.lorebook import StoredLorebook  # noqa: E402
from sealedlore.models.story import (  # noqa: E402
    NEW_STORY_PERSON,
    NEW_STORY_TENSE,
    Story,
    StyleDirectives,
    new_story_style,
)
from sealedlore.providers.mock import MockChatProvider  # noqa: E402
from sealedlore.storage import lorebooks  # noqa: E402
from sealedlore.storage.paths import sample_stories  # noqa: E402
from sealedlore.storage.repository import StoryBundle, save_story_bundle  # noqa: E402
from sealedlore.storage.scenario import bundle_from_scenario, fresh_playthrough  # noqa: E402
from sealedlore.storage.tavern_cards import read_card, scenario_from_card  # noqa: E402


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def told(style: StyleDirectives) -> tuple[str | None, str | None]:
    return style.person, style.tense


def test_a_new_story_is_told_in_the_second_person_and_the_present_tense():
    assert (NEW_STORY_PERSON, NEW_STORY_TENSE) == ("second", "present")
    assert told(new_story_style()) == ("second", "present")
    # Nothing else about the style differs from a bare one.
    bare = StyleDirectives().model_dump()
    new = new_story_style().model_dump()
    assert {k for k in bare if bare[k] != new[k]} == {"person", "tense", "response_style"}
    assert new_story_style().response_style == "two_paragraphs"
    assert new_story_style().tone is None and StyleDirectives().tone is None


def test_a_style_with_neither_set_is_still_not_set():
    """Every story made before this has neither, and loads as it was."""
    assert told(StyleDirectives()) == (None, None)
    assert told(Story(title="An older story").style) == (None, None)
    loaded = Story.model_validate(
        {"title": "Saved before", "style": {"person": None, "tense": None}}
    )
    assert told(loaded.style) == (None, None)


def test_every_sample_starts_told_to_the_player():
    samples = sample_stories()
    assert samples
    for _title, path in samples:
        parsed = parse_plot_markdown(path.read_text(encoding="utf-8"))
        assert parsed.ok, path.name
        assert told(parsed.scenario.style) == ("second", "present"), path.name


def test_a_plot_files_own_length_and_perspective_still_stand():
    text = (
        "---\ntitle: The Farm\nlength: brief\nperspective: with_character\n---\n\n"
        "# World\n\nA farm in winter.\n"
    )
    parsed = parse_plot_markdown(text)
    assert parsed.ok
    style = parsed.scenario.style
    assert (style.response_style, style.perspective) == ("brief", "with_character")
    assert told(style) == ("second", "present")


def test_a_story_from_a_character_card_starts_told_to_the_player(tmp_path: Path):
    path = tmp_path / "marta.json"
    card = {
        "spec": "chara_card_v2",
        "spec_version": "2.0",
        "data": {
            "name": "Marta",
            "description": "Keeps the gate at Hellsville.",
            "first_mes": "Who goes there?",
        },
    }
    path.write_text(json.dumps(card), encoding="utf-8")
    made = scenario_from_card(read_card(path), player="John")
    assert told(made.scenario.style) == ("second", "present")


def test_a_story_from_a_lorebook_starts_told_to_the_player():
    book = StoredLorebook(
        name="Doomsville",
        book={
            "entries": {
                "0": {
                    "uid": 0,
                    "key": ["Hellsville"],
                    "content": "A walled town.",
                    "comment": "Hellsville",
                }
            }
        },
    )
    scenario, _notes = lorebooks.scenario_from(book, title="Dust", player="John")
    assert told(scenario.style) == ("second", "present")


def test_a_restart_of_a_story_with_neither_set_keeps_it_so():
    """A copy tells the story as the story it comes from was told: one made
    before this, the storyteller's choice."""
    older = StoryBundle(story=Story(title="Made before"))
    assert told(fresh_playthrough(older, "Made before (again)").story.style) == (None, None)
    newer = StoryBundle(story=Story(title="Made now", style=new_story_style()))
    assert told(fresh_playthrough(newer, "Made now (again)").story.style) == ("second", "present")


def test_the_storyteller_is_told_so_where_it_reads_last(tmp_path: Path):
    parsed = parse_plot_markdown(
        "---\ntitle: The Farm\n---\n\n# World\n\nA farm in winter.\n\n"
        "# Characters\n\n## John\n- role: player\n\nA drifter.\n"
    )
    assert parsed.ok, parsed.problems
    bundle = bundle_from_scenario(parsed.scenario)
    save_story_bundle(bundle, root=tmp_path)
    session = StorySession(
        bundle, Config(), MockChatProvider(), root=tmp_path, learn_corrections=False
    )
    john = next(c for c in session.cast if c.name == "John")
    prompt = session.assemble(
        TurnRequest(speaker_id=john.id, user_text="I knock.", controlled_character_id=john.id)
    )
    last = prompt.messages[-1].parts[-1].text
    assert "REMEMBER: Write in the second person and the present tense" in last
    assert 'John is "you"' in last
    system = "\n".join(part.text for part in prompt.messages[0].parts)
    assert "Narrative person: second." in system and "Narrative tense: present." in system


def test_a_draft_from_an_idea_offers_it_first_and_the_premises_own_still(app):
    from sealedlore.gui.generate_dialog import GenerateDialog

    dialog = GenerateDialog(MockChatProvider(), model="m", default_model="m")
    assert (dialog.person.currentData(), dialog.tense.currentData()) == ("second", "present")
    offered = [dialog.person.itemData(i) for i in range(dialog.person.count())]
    assert offered == [None, "first", "second", "third"]
    assert [dialog.tense.itemData(i) for i in range(dialog.tense.count())] == [
        None,
        "past",
        "present",
    ]
    dialog.deleteLater()
