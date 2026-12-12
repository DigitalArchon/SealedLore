"""Parts the player fills (a plot file's `swap: ask`): read, written and
carried as the other swap settings are, and someone made up for a part left
to the story (engine/part_make_up.py)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sealedlore.engine.part_make_up import build_make_up_messages, character_from_reply
from sealedlore.engine.part_words import keys_of, name_pairs
from sealedlore.engine.plot_file import read_plot_document, render_plot_markdown
from sealedlore.engine.plot_md import parse_plot_markdown
from sealedlore.engine.story_plot import document_from_story
from sealedlore.engine.swap import swap_in
from sealedlore.models.character import Character
from sealedlore.storage.scenario import bundle_from_scenario

PLOT = """---
title: After the fall
---

# World
The cities fell. A few survive in the hills.

# Characters

## The survivor
- role: player
- swap: ask
- part: you

## Your partner
- role: storyteller
- swap: ask
- part: the one who comes to share your road
- gender: female

Someone the survivor will come to trust.

## The warlord
- role: storyteller
- hidden: yes

Rules the bandit camp.

# Facts
- camp_found: no (yes, no)

# Events

## The camp is found
- trigger: the survivor goes looking for trouble
- brings: The warlord
- tell: A ragged scout warns of the warlord's camp to the east.
"""


def bundle():
    return bundle_from_scenario(parse_plot_markdown(PLOT).scenario)


def card(bundle, name: str) -> Character:
    return next(c for c in (*bundle.cast, *bundle.supporting.characters) if c.name == name)


def test_swap_ask_makes_a_part_the_player_fills():
    parsed = parse_plot_markdown(PLOT)
    assert parsed.ok, parsed.problems
    cast = {c.name: c for c in parsed.scenario.cast}
    partner = cast["Your partner"]
    # Swappable though the storyteller's: the player fills the part.
    assert partner.player_fills and partner.swaps()
    assert cast["The survivor"].player_fills
    assert not cast["The warlord"].player_fills and not cast["The warlord"].swaps()


def test_swap_ask_reads_and_writes_as_it_was():
    document = read_plot_document(PLOT).document
    partner = next(c for c in document.characters if c.name == "Your partner")
    assert partner.swap == "ask"
    rendered = render_plot_markdown(document).text
    assert "- swap: ask" in rendered
    assert read_plot_document(rendered).document == document


def test_a_story_carries_it_into_the_plot_editor():
    document = document_from_story(bundle())
    swaps = {c.name: c.swap for c in document.characters}
    assert swaps["Your partner"] == "ask" and swaps["The survivor"] == "ask"


def test_whoever_fills_the_part_keeps_it_the_players_to_fill():
    # So a Restart, which keeps the story as filled, asks again.
    story = bundle()
    partner = card(story, "Your partner")
    swap_in(story, partner.id, Character(name="Mara Quill"))
    assert card(story, "Mara Quill").player_fills


def test_the_model_reads_the_part_the_player_and_the_world_never_the_plot():
    story = bundle()
    survivor = card(story, "The survivor")
    swap_in(story, survivor.id, Character(name="Dax Holloway", full_description="A ranger."))
    partner = card(story, "Your partner")
    messages = build_make_up_messages(story, partner, card(story, "Dax Holloway"))
    text = "\n".join(part.text for message in messages for part in message.parts)
    assert "Someone the survivor will come to trust." in text
    assert "The part is a woman." in text
    assert "Dax Holloway" in text and "A ranger." in text
    assert "The cities fell." in text
    # Neither the plot nor whom it keeps hidden.
    assert "warlord" not in text.casefold() and "scout" not in text
    assert "\n\n\n" not in text


def test_without_a_gender_or_another_player_nothing_is_said_of_them():
    story = bundle()
    survivor = card(story, "The survivor")
    messages = build_make_up_messages(story, survivor, survivor)
    text = messages[1].parts[0].text
    assert "The part is" not in text and "whom this part is written around" not in text
    assert "\n\n\n" not in text


def test_the_reply_is_a_new_character_for_the_part():
    partner = card(bundle(), "Your partner")
    reply = json.dumps(
        {
            "name": "Mara Quill",
            "gender": "male",
            "summary": "A mechanic who lost her shop.",
            "description": "Wiry, grease to the elbows.",
            "personality": "Wry.",
            "voice": "Short sentences.",
        }
    )
    made = character_from_reply("Here she is:\n" + reply, partner, ["Dax Holloway"])
    assert made.name == "Mara Quill" and made.origin == "model"
    assert made.full_description == "Wiry, grease to the elbows."
    assert made.voice_notes == "Short sentences."
    # The part's gender, where the plot says it, wins.
    assert made.gender == "female"


@pytest.mark.parametrize(
    ("reply", "said"),
    [('{"name": ""}', "no name"), ('{"name": "dax holloway"}', "already in the story")],
)
def test_a_reply_naming_nobody_or_someone_taken_is_refused(reply: str, said: str):
    partner = card(bundle(), "Your partner")
    with pytest.raises(ValueError, match=said) as failure:
        character_from_reply(reply, partner, ["Dax Holloway"])
    assert "dax holloway" not in str(failure.value).casefold(), "a taken name may be hidden"


def test_the_session_makes_them_up_on_the_authoring_model(tmp_path: Path, estimator):
    from sealedlore.engine.session import StorySession
    from sealedlore.models.config import Config, ProviderConfig
    from sealedlore.providers.mock import MockChatProvider
    from sealedlore.storage.repository import read_api_log

    config = Config(
        providers=[ProviderConfig(name="NanoGPT", api_key="k", model="story-model")],
        active_provider_name="NanoGPT",
        authoring_model="authoring-model",
    )
    provider = MockChatProvider([json.dumps({"name": "Mara Quill", "summary": "A mechanic."})])
    session = StorySession(
        bundle(), config, provider, root=tmp_path, estimator=estimator, learn_corrections=False
    )
    partner = card(session.bundle, "Your partner")
    made = session.make_up_part(partner.id, card(session.bundle, "The survivor").id)
    assert made.name == "Mara Quill"
    assert provider.last_request.model == "authoring-model"
    assert card(session.bundle, "Your partner").name == "Your partner", "nothing changed yet"
    kinds = [e["kind"] for e in read_api_log(session.story.id, root=tmp_path)]
    assert kinds[-2:] == ["swap_make_up_request", "swap_make_up_response"]


def test_a_part_named_as_a_description_is_renamed_only_whole():
    # "The survivor" is no given name "The": swapping someone in renamed
    # every capitalised "The" in the story, unless another name had one too.
    story = bundle_from_scenario(
        parse_plot_markdown(PLOT.replace("## The warlord", "## Warlord Kess")).scenario
    )
    survivor = card(story, "The survivor")
    record = swap_in(story, survivor.id, Character(name="Dax Holloway"))
    assert record.renamed == [("The survivor", "Dax Holloway")]
    assert story.story.world_bible.startswith("The cities fell.")
    assert name_pairs(Character(name="Your partner"), Character(name="Mara Quill")) == [
        ("Your partner", "Mara Quill")
    ]
    assert keys_of(Character(name="THE PLAYER'S PARTNER")) == ["THE PLAYER'S PARTNER"]


def test_making_up_a_partner_does_not_name_a_player_set_aside():
    story = bundle()
    chosen = card(story, "The survivor")
    other = Character(name="Another survivor")
    story.cast.append(other)
    story.story.setup.choose_one_of = [chosen.id, other.id]
    part = card(story, "Your partner")
    assert other.name not in build_make_up_messages(story, part, chosen)[1].parts[0].text
    assert other.name in build_make_up_messages(story, part, None)[1].parts[0].text


def test_generated_name_cannot_duplicate_another_uncommitted_nonplayer_part(tmp_path, estimator):
    from sealedlore.engine.session import StorySession
    from sealedlore.models.config import Config
    from sealedlore.providers.mock import MockChatProvider

    story = bundle()
    partner = card(story, "Your partner")
    survivor = card(story, "The survivor")
    provider = MockChatProvider([json.dumps({"name": "mara quill"})])
    session = StorySession(story, Config(), provider, root=tmp_path, estimator=estimator)
    with pytest.raises(ValueError, match="already in the story"):
        session.make_up_part(survivor.id, drafts={partner.id: Character(name="Mara Quill")})
    assert "Mara Quill" in provider.last_request.messages[1].parts[0].text
