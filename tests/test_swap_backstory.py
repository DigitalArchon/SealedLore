"""A backstory for the player's own character in a story's part
(engine/swap_backstory.py): what the model reads (never the plot), the draft
as the player is shown it, and how it goes on their card in the story."""

from __future__ import annotations

from pathlib import Path

import pytest

from sealedlore.engine.plot_md import parse_plot_markdown
from sealedlore.engine.swap import swap_in
from sealedlore.engine.swap_backstory import (
    add_backstory,
    backstory_from_reply,
    build_swap_backstory_messages,
)
from sealedlore.models.character import Character
from sealedlore.storage.scenario import bundle_from_scenario
from tests.test_swap_gui import PLOT

GRAK = "An orc who never healed anyone."


def swapped():
    bundle = bundle_from_scenario(parse_plot_markdown(PLOT).scenario)
    elena = bundle.supporting.characters[0]
    record = swap_in(bundle, elena.id, Character(name="Grak", full_description=GRAK))
    return bundle, record, bundle.supporting.characters[0]


def test_the_model_reads_the_part_the_world_the_opening_and_their_card_never_the_plot():
    bundle, record, grak = swapped()
    bundle.story.setup.opening_text = "Snow on the farm road; the clinic's lamp is lit."
    messages = build_swap_backstory_messages(bundle, record.original, grak)
    asked = messages[1].parts[0].text
    assert asked.startswith("Grak takes the place of Elena Ruiz in this story.")
    assert "Name: Elena Ruiz\nPart: your closest friend" in asked
    assert "Description: A medic." in asked and f"Description: {GRAK}" in asked
    assert "John keeps the farm with Jane." in asked
    assert "the clinic's lamp is lit" in asked
    tells = [event.tell for event in bundle.story.plot.events if event.tell]
    assert tells and not any(tell in asked for tell in tells), "the plot is never sent"
    assert "backstory" in messages[0].parts[0].text


def test_a_world_or_opening_left_blank_says_so():
    bundle, record, grak = swapped()
    bundle.story.world_bible = ""
    bundle.story.setup.opening_text = ""
    asked = build_swap_backstory_messages(bundle, record.original, grak)[1].parts[0].text
    assert "The world:\n(not given)" in asked and "How the story opens:\n(not given)" in asked


@pytest.mark.parametrize(
    "reply",
    [
        "He came south with the war band.",
        "Backstory: He came south with the war band.",
        "**In this story:** He came south with the war band.",
        "“He came south with the war band.”",
        "```\nHe came south with the war band.\n```",
    ],
)
def test_the_draft_is_shown_without_labels_fences_or_quotation_marks(reply):
    assert backstory_from_reply(reply) == "He came south with the war band."


def test_a_backstory_goes_on_their_description_for_this_story():
    card = Character(name="Grak", full_description=GRAK)
    assert add_backstory(card, "In this story: He keeps the clinic.\n\n\n\nHe hates snow.")
    assert card.full_description == (
        f"{GRAK}\n\nIn this story: He keeps the clinic.\n\nHe hates snow."
    )
    assert not add_backstory(card, "   ")
    assert not add_backstory(card, "In this story:")


def test_the_session_drafts_on_the_authoring_model_and_gives_what_the_player_keeps(
    tmp_path: Path, estimator
):
    from sealedlore.engine.session import StorySession
    from sealedlore.models.config import Config, ProviderConfig
    from sealedlore.providers.mock import MockChatProvider
    from sealedlore.storage.repository import read_api_log

    bundle = bundle_from_scenario(parse_plot_markdown(PLOT).scenario)
    config = Config(
        providers=[ProviderConfig(name="NanoGPT", api_key="k", model="story-model")],
        active_provider_name="NanoGPT",
        authoring_model="authoring-model",
    )
    provider = MockChatProvider(["Backstory: Grak came south after the war band broke."])
    session = StorySession(
        bundle, config, provider, root=tmp_path, estimator=estimator, learn_corrections=False
    )
    elena = session.supporting[0]
    record = session.swap_in(elena.id, Character(name="Grak", full_description=GRAK))
    draft = session.write_swap_backstory(record)
    assert draft == "Grak came south after the war band broke."
    assert provider.last_request.model == "authoring-model"
    assert session.supporting[0].full_description == GRAK, "a draft changes nothing"
    kinds = [e["kind"] for e in read_api_log(session.story.id, root=tmp_path)]
    assert kinds[-2:] == ["swap_backstory_request", "swap_backstory_response"]
    assert session.give_backstory(elena.id, draft + " He keeps the clinic.")
    assert session.supporting[0].full_description.endswith(
        "In this story: Grak came south after the war band broke. He keeps the clinic."
    )
    assert not session.give_backstory(elena.id, "")
