"""A story's tone: the model default (a new story's own: nothing said), Gritty and realistic or
Light-hearted; its own section of the cached system block, chosen wherever person and tense
are."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from sealedlore.engine.authoring import STYLE_CHOICE_FIELDS  # noqa: E402
from sealedlore.engine.plot_file import read_plot_document, render_plot_markdown  # noqa: E402
from sealedlore.engine.plot_md import parse_plot_markdown  # noqa: E402
from sealedlore.engine.private_prompt import private_rules_sections  # noqa: E402
from sealedlore.engine.prompt import SECTION_TONE, TurnRequest, story_rules_sections  # noqa: E402
from sealedlore.engine.prompt_texts import DEFAULT_TEXTS, TEXTS  # noqa: E402
from sealedlore.engine.session import StorySession  # noqa: E402
from sealedlore.gui.inspector import SECTION_LABELS  # noqa: E402
from sealedlore.models.config import Config  # noqa: E402
from sealedlore.models.story import TONES, Story, StyleDirectives, new_story_style  # noqa: E402
from sealedlore.providers.mock import MockChatProvider  # noqa: E402
from sealedlore.storage.repository import save_story_bundle  # noqa: E402
from sealedlore.storage.scenario import bundle_from_scenario  # noqa: E402

FARM = (
    "---\ntitle: The Farm\n{front}---\n\n# World\n\nA farm in winter.\n\n"
    "# Characters\n\n## John\n- role: player\n\nA drifter.\n"
)


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def tone_text(story: Story) -> str:
    return dict(story_rules_sections(story))[SECTION_TONE]


def test_each_tone_says_no_moralizing_and_the_model_default_says_nothing():
    for tone in TONES:
        text = DEFAULT_TEXTS[f"storyteller.tone.{tone}"]
        assert text.startswith("# TONE: ") and "never moralize" in text
    assert "shy away" in DEFAULT_TEXTS["storyteller.tone.gritty"]
    assert "light-hearted" in DEFAULT_TEXTS["storyteller.tone.light"]
    assert tone_text(Story(title="Older")) == ""
    assert tone_text(Story(title="New", style=new_story_style())) == ""
    assert "storyteller.tone.balanced" not in TEXTS
    assert SECTION_LABELS[SECTION_TONE] == "Tone"


def test_it_stands_in_the_cached_system_block_and_survives_a_hand_edited_style(tmp_path: Path):
    parsed = parse_plot_markdown(FARM.format(front="tone: gritty\n"))
    assert parsed.ok, parsed.problems
    bundle = bundle_from_scenario(parsed.scenario)
    bundle.story.style.detached = True
    bundle.story.style.custom_text = "Write like a ship's log."
    save_story_bundle(bundle, root=tmp_path)
    session = StorySession(
        bundle, Config(), MockChatProvider(), root=tmp_path, learn_corrections=False
    )
    john = next(c for c in session.cast if c.name == "John")
    turn = TurnRequest(speaker_id=john.id, user_text="I knock.", controlled_character_id=john.id)
    system = "\n".join(part.text for part in session.assemble(turn).messages[0].parts)
    assert "# TONE: GRITTY AND REALISTIC" in system and "ship's log" in system
    tail = session.assemble(turn).messages[-1].parts[-1].text
    assert "TONE" not in tail, "nothing of it goes in the turn's own part"


def test_a_private_scenes_compact_rules_keep_it():
    story = Story(title="Private", style=StyleDirectives(tone="light"))
    full = story_rules_sections(story)
    names = [name for name, _text in private_rules_sections(story, full)]
    assert SECTION_TONE in names


def test_a_plot_file_names_it_and_the_editor_keeps_it():
    for tone in TONES:
        parsed = parse_plot_markdown(FARM.format(front=f"tone: {tone}\n"))
        assert parsed.ok and parsed.scenario.style.tone == tone
        document = read_plot_document(FARM.format(front=f"tone: {tone}\n")).document
        assert document.tone == tone
        again = parse_plot_markdown(render_plot_markdown(document).text)
        assert again.scenario.style.tone == tone
    # Not named: a new story's own, the model default.
    assert parse_plot_markdown(FARM.format(front="")).scenario.style.tone is None
    bad = parse_plot_markdown(FARM.format(front="tone: balanced\n"))
    assert any("tone" in problem.message for problem in bad.problems)


def test_drafts_and_the_review_may_set_it():
    assert STYLE_CHOICE_FIELDS["tone"] == TONES


def test_the_style_page_and_the_guide_offer_it(app):
    from sealedlore.gui.style_panel import StylePanel

    panel = StylePanel()
    style = StyleDirectives()
    panel.set_style(style)
    assert panel.tone.currentData() is None and panel.tone.currentText() == "Model default"
    panel.tone.setCurrentIndex(panel.tone.findData("light"))
    assert style.tone == "light"
    panel.deleteLater()
