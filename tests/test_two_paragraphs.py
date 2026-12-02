"""The Two paragraphs length: room for an answer and something new each turn."""

from __future__ import annotations

from pathlib import Path

from sealedlore.engine.plot_file import read_plot_document, render_plot_markdown
from sealedlore.engine.plot_md import parse_plot_markdown
from sealedlore.engine.prompt import TurnRequest
from sealedlore.engine.prompt_texts import DEFAULT_TEXTS
from sealedlore.engine.response_style import PRESET_ORDER, PRESETS, for_turn, instruction_for
from sealedlore.engine.session import StorySession
from sealedlore.models.config import Config
from sealedlore.models.story import StyleDirectives
from sealedlore.providers.mock import MockChatProvider
from sealedlore.storage.repository import save_story_bundle
from sealedlore.storage.scenario import bundle_from_scenario

FARM = (
    "---\ntitle: The Farm\nlength: {length}\n---\n\n# World\n\nA farm in winter.\n\n"
    "# Characters\n\n## John\n- role: player\n\nA drifter.\n"
)


def test_it_is_offered_between_standard_and_descriptive():
    assert PRESET_ORDER.index("two_paragraphs") == PRESET_ORDER.index("standard") + 1
    assert PRESET_ORDER.index("descriptive") == PRESET_ORDER.index("two_paragraphs") + 1
    preset = PRESETS["two_paragraphs"]
    assert preset.label == "Two paragraphs" and "120–180 words" in preset.summary
    assert set(PRESET_ORDER) == set(PRESETS)


def test_its_wording_states_numbers_and_what_the_second_paragraph_is_for():
    instruction = instruction_for("two_paragraphs")
    assert instruction.directive == DEFAULT_TEXTS["length.two_paragraphs"]
    assert instruction.directive.startswith("Two short paragraphs, about 120 to 180 words.")
    assert "bring something of their own" in instruction.directive
    assert instruction.reminder.startswith("Length: two short paragraphs, about 120 to 180 words")


def test_chosen_for_one_turn_it_is_that_turns_alone():
    story = StyleDirectives()  # Match my turn
    turn = for_turn(story, override="two_paragraphs")
    assert turn.is_override and turn.directive == DEFAULT_TEXTS["length.two_paragraphs"]
    same = for_turn(StyleDirectives(response_style="two_paragraphs"), override="two_paragraphs")
    assert not same.is_override


def test_the_storyteller_is_told_it_as_the_story_s_length_and_where_it_reads_last(tmp_path: Path):
    parsed = parse_plot_markdown(FARM.format(length="two_paragraphs"))
    assert parsed.ok, parsed.problems
    assert parsed.scenario.style.response_style == "two_paragraphs"
    bundle = bundle_from_scenario(parsed.scenario)
    save_story_bundle(bundle, root=tmp_path)
    session = StorySession(
        bundle, Config(), MockChatProvider(), root=tmp_path, learn_corrections=False
    )
    john = next(c for c in session.cast if c.name == "John")
    prompt = session.assemble(
        TurnRequest(speaker_id=john.id, user_text="I knock.", controlled_character_id=john.id)
    )
    system = "\n".join(part.text for part in prompt.messages[0].parts)
    assert "Length of your passages: Two short paragraphs, about 120 to 180 words." in system
    last = prompt.messages[-1].parts[-1].text
    assert "Length: two short paragraphs, about 120 to 180 words" in last


def test_a_plot_file_keeps_it_through_the_editor():
    document = read_plot_document(FARM.format(length="two_paragraphs")).document
    assert document.length == "two_paragraphs"
    again = parse_plot_markdown(render_plot_markdown(document).text)
    assert again.ok and again.scenario.style.response_style == "two_paragraphs"
