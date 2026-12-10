"""How the player's own character came to be in a story's part: a backstory
for this story, typed by the player or drafted by the authoring model and
edited, added to their card in the story as "In this story: …" (the author,
Dec 10 2026, in place of a check that looked for what no longer fit and
rewrote the card and the story to fix it: "Create a backstory that explains
how Char1 ended up in this world/situation. The user can type it themselves,
use AI to make it up and then edit it or not. The backstory becomes part of
their card in the story.").

The storyteller knows the player's character only by their card, which was
written for somewhere else: played, an orc in Hellsville's doctor's part
never learned he was the town's doctor until his card said so.

The model reads the part as the story was written for it, the world, how the
story opens and the player's character; never the plot, so the draft the
player reads gives nothing away of what is to come. Pure: the session makes
the call, the window asks the player."""

from __future__ import annotations

import re

from sealedlore.engine.prompt_texts import DEFAULT_TEXTS, PromptTexts
from sealedlore.messages import ContentPart, PromptMessage
from sealedlore.models.character import Character
from sealedlore.storage.repository import StoryBundle

# What a draft is written in: room for a model that reasons first.
SWAP_BACKSTORY_MAX_TOKENS = 4000
# As a draft puts a character of the player's into the story it writes.
IN_THIS_STORY = "In this story: "
NOT_GIVEN = "(not given)"

_LABEL = re.compile(r"^\s*(?:\*\*)?(?:backstory|in this story)(?:\*\*)?\s*:\s*(?:\*\*)?\s*", re.I)
_FENCE = re.compile(r"^```[^\n]*\n(.*?)\n?```$", re.S)


def card_lines(card: Character) -> str:
    """A card as the model reads it: what it says, field by field."""
    fields = (
        ("Name", card.name),
        ("Part", card.part or ""),
        ("Summary", card.summary or ""),
        ("Description", card.full_description or ""),
        ("Personality", card.personality or ""),
    )
    return "\n".join(f"{label}: {value.strip()}" for label, value in fields if value.strip())


def build_swap_backstory_messages(
    bundle: StoryBundle,
    original: Character,
    newcomer: Character,
    *,
    texts: PromptTexts = DEFAULT_TEXTS,
) -> list[PromptMessage]:
    story = bundle.story
    ask = texts.fill(
        "swap.backstory.ask",
        name=newcomer.name,
        original=original.name,
        part=card_lines(original),
        card=card_lines(newcomer),
        world=(story.world_bible or "").strip() or NOT_GIVEN,
        opening=(story.setup.opening_text or "").strip() or NOT_GIVEN,
    )
    return [
        PromptMessage(role="system", parts=(ContentPart(text=texts["swap.backstory"]),)),
        PromptMessage(role="user", parts=(ContentPart(text=ask),)),
    ]


def backstory_from_reply(text: str) -> str:
    """The draft as the player is shown it: without a fence, a label of its
    own ("Backstory:", "In this story:") or quotation marks around it."""
    text = text.strip()
    fenced = _FENCE.match(text)
    if fenced:
        text = fenced.group(1).strip()
    text = _LABEL.sub("", text, count=1).strip()
    if len(text) > 1 and text[0] in '"“' and text[-1] in '"”' and text.count(text[0]) <= 2:
        text = text[1:-1].strip()
    return re.sub(r"\n{3,}", "\n\n", text)


def add_backstory(card: Character, backstory: str) -> bool:
    """Their backstory added to their description for this story, as "In
    this story: …". False when there is none to add."""
    words = _LABEL.sub("", backstory.strip(), count=1).strip()
    words = re.sub(r"\n{3,}", "\n\n", words)
    if not words:
        return False
    card.full_description = "\n\n".join(
        part for part in ((card.full_description or "").rstrip(), IN_THIS_STORY + words) if part
    )
    return True
