"""A part the player fills, left to the story: the authoring model makes up
someone to play it (the author, Dec 11 2026: a plot's player or partner the
player neither chose nor described, "Let the story make them up").

The model reads the part as the plot file wrote it (what it is for, often no
more than a placeholder's name and a line), the world, where and how the
story opens, whom the player plays when that is someone else, and the names
already in the story; never the plot, as the backstory writer never does
(engine/swap_backstory.py): the card is on the Cast board for the player to
read. The reply is a card, swapped into the part as a player's own character
would be (engine/swap.py). Pure: the session makes the call."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

from sealedlore.engine.jsonreply import extract_json
from sealedlore.engine.prompt_texts import DEFAULT_TEXTS, PromptTexts
from sealedlore.engine.swap import CARD_FIELDS, renamer
from sealedlore.engine.swap_backstory import NOT_GIVEN, card_lines
from sealedlore.messages import ContentPart, PromptMessage
from sealedlore.models.character import Character
from sealedlore.storage.repository import StoryBundle

# Room for a whole card, and a model that reasons first.
MAKE_UP_MAX_TOKENS = 4000

_GENDER = {"male": "a man", "female": "a woman"}


def build_make_up_messages(
    bundle: StoryBundle,
    part: Character,
    player: Character | None,
    *,
    drafts: Mapping[str, Character] | None = None,
    texts: PromptTexts = DEFAULT_TEXTS,
) -> list[PromptMessage]:
    """The request for someone to play `part`; `player` is whom the player
    plays, when that is another part (a partner made up for them)."""
    story = bundle.story
    aside = set(story.setup.choose_one_of)
    if player is None or player.id not in aside:
        aside.clear()
    else:
        aside.remove(player.id)
    drafts = drafts or {}
    names = sorted(
        {
            drafts.get(card.id, card).name
            for card in (*bundle.cast, *bundle.supporting.characters)
            if card.id != part.id
            and card.id not in aside
            and not card.plot_hidden
            and card.name.strip()
        }
    )
    ask = texts.fill(
        "swap.make_up.ask",
        part=card_lines(part),
        gender=texts.fill("swap.make_up.gender", gender=_GENDER[part.gender])
        if part.gender in _GENDER
        else "",
        player=texts.fill("swap.make_up.player", card=card_lines(player))
        if player is not None and player.id != part.id
        else "",
        names=", ".join(names) or NOT_GIVEN,
        world=(story.world_bible or "").strip() or NOT_GIVEN,
        place=(story.setup.starting_scene.location or "").strip() or NOT_GIVEN,
        opening=(story.setup.opening_text or "").strip() or NOT_GIVEN,
    )
    ask = re.sub(r"\n{3,}", "\n\n", ask)
    return [
        PromptMessage(role="system", parts=(ContentPart(text=texts["swap.make_up"]),)),
        PromptMessage(role="user", parts=(ContentPart(text=ask),)),
    ]


def _said(reply: dict, key: str) -> str:
    value = reply.get(key)
    return value.strip() if isinstance(value, str) else ""


def character_from_reply(text: str, part: Character, taken: Sequence[str] = ()) -> Character:
    """The card the reply makes, as a new character for the part (swap_in
    gives it the part's id and flags). ValueError when it names nobody, or
    someone already in the story."""
    reply = extract_json(text, dict, "character")
    name = _said(reply, "name")
    if not name:
        raise ValueError("the reply gave them no name")
    if name.casefold() in {other.strip().casefold() for other in taken}:
        raise ValueError("the reply named someone already in the story")
    gender = _said(reply, "gender").casefold()
    card = Character(
        name=name,
        summary=_said(reply, "summary") or None,
        full_description=_said(reply, "description") or None,
        personality=_said(reply, "personality") or None,
        voice_notes=_said(reply, "voice") or None,
        gender=part.gender or (gender if gender in _GENDER else None),  # type: ignore[arg-type]
        origin="model",
    )
    return card


def reviewed_card(
    generated: Character,
    edited: Character,
    names_when_written: Mapping[str, str],
    current: Mapping[str, Character],
) -> Character:
    """Keep the names in generated prose in step with the review. Fields
    the player wrote themselves keep their wording."""
    pairs = [(old, current[i].name) for i, old in names_when_written.items()]
    if all(old == new for old, new in pairs):
        return edited
    rename = renamer(sorted(pairs, key=lambda pair: len(pair[0]), reverse=True))
    changes = {}
    for _, field in CARD_FIELDS:
        value = getattr(edited, field)
        if value and value == getattr(generated, field):
            changes[field] = rename(value)
    return edited.model_copy(update=changes)
