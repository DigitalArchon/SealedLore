"""What the story relies on of a swapped part that may not fit the player's
character, and a fix for each (the author, Dec 10 2026: "This aspect of your
character card may affect the plot in unforeseen ways, would you like it
changed?", the player choosing to see the spoiler and do it by hand, or to
accept the change and play).

One call on the authoring model a swap, after it is made and before the
story begins. It sees the card the story was written for, the player's
character, and the story by keys (engine/swap.py `story_texts`,
`card_texts`): the world, the notes and the plot whole, and every other text
that names them. Each finding is said to the player without spoilers
(`about`), with the spoiler behind it (`why`) and its fix: edits to the
player's character's card for this story, or to the story's words. Code
holds each edit to the text it names (found there, of the kind the fix
says), and keeps only findings with an edit left. Pure: the session makes
the call, the window asks the player.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from sealedlore.engine.jsonreply import extract_json
from sealedlore.engine.prompt_texts import DEFAULT_TEXTS, PromptTexts
from sealedlore.engine.swap import Text, card_texts, story_texts
from sealedlore.engine.validators import mentions
from sealedlore.messages import ContentPart, PromptMessage
from sealedlore.models.character import Character
from sealedlore.storage.repository import StoryBundle

YOUR_CHARACTER = "your character"
THE_STORY = "the story"
FIXES = (YOUR_CHARACTER, THE_STORY)
MOST_FINDINGS = 6
SWAP_REVIEW_MAX_TOKENS = 4000
# Texts sent whole whatever they name: where a clash would be.
ALWAYS = ("world", "storyteller's notes", "opening", "story description")


@dataclass
class Edit:
    where: str
    old: str
    new: str


@dataclass
class Finding:
    about: str
    why: str
    fix: str
    edits: list[Edit] = field(default_factory=list)


@dataclass
class SwapReview:
    """The findings for one swap; `dropped`: edits code refused (a key
    unknown or of the wrong kind, words not found there)."""

    character_id: str
    name: str
    findings: list[Finding] = field(default_factory=list)
    dropped: int = 0


def _card_view(card: Character) -> dict[str, str]:
    view = {
        "name": card.name,
        "aliases": ", ".join(alias for alias in card.aliases if alias.strip()),
        "summary": card.summary or "",
        "description": card.full_description or "",
        "personality": card.personality or "",
        "voice": card.voice_notes or "",
        "part": card.part or "",
        # The player doesn't know of a hidden part until the story brings it
        # in: what is said to them must not either.
        "hidden": "yes: the story keeps them out until an event brings them in"
        if card.plot_hidden
        else "",
    }
    return {key: value for key, value in view.items() if value.strip()}


def shown_texts(bundle: StoryBundle, newcomer: Character) -> dict[str, str]:
    """The story's texts the check reads, by key: the world, the notes, the
    opening and every text of the plot whole; any other only where it names
    the player's character."""
    shown = {}
    for key, (read, _write) in story_texts(bundle, newcomer.id).items():
        text = (read() or "").strip()
        if not text:
            continue
        if key in ALWAYS or key.startswith(("event ", "fact ")) or mentions(text, newcomer):
            shown[key] = text
    return shown


def build_swap_review_messages(
    bundle: StoryBundle,
    original: Character,
    newcomer: Character,
    *,
    texts: PromptTexts = DEFAULT_TEXTS,
) -> list[PromptMessage]:
    yours = {key: (read() or "").strip() for key, (read, _write) in card_texts(newcomer).items()}
    shown = shown_texts(bundle, newcomer)
    parts = [
        texts.fill(
            "swap.review.original",
            card=json.dumps(_card_view(original), ensure_ascii=False, indent=1),
        ),
        texts.fill(
            "swap.review.newcomer",
            name=newcomer.name,
            card=json.dumps(yours, ensure_ascii=False, indent=1),
        ),
        texts.fill(
            "swap.review.texts",
            texts="\n\n".join(f"[{key}]\n{text}" for key, text in shown.items()),
        ),
    ]
    return [
        PromptMessage(role="system", parts=(ContentPart(text=texts["swap.review"]),)),
        PromptMessage(role="user", parts=(ContentPart(text="\n\n".join(parts)),)),
    ]


def _places(bundle: StoryBundle, newcomer: Character) -> dict[str, dict[str, Text]]:
    return {
        YOUR_CHARACTER: card_texts(newcomer),
        THE_STORY: story_texts(bundle, newcomer.id),
    }


def parse_swap_review(text: str, bundle: StoryBundle, newcomer: Character) -> SwapReview:
    """The reply as findings the program can make: each edit held to a text
    of its fix's kind that holds its words (or, on the player's card, to an
    addition at a field's end). ValueError for a reply that isn't the shape."""
    data = extract_json(text, dict, "findings")
    found = data.get("findings")
    if not isinstance(found, list):
        raise ValueError("the reply has no findings")
    places = _places(bundle, newcomer)
    review = SwapReview(character_id=newcomer.id, name=newcomer.name)
    for item in found:
        if not isinstance(item, dict):
            continue
        fix = str(item.get("fix") or "").strip().casefold()
        about = str(item.get("about") or "").strip()
        if fix not in FIXES or not about:
            review.dropped += 1
            continue
        edits = []
        for raw in item.get("edits") or []:
            if not isinstance(raw, dict):
                review.dropped += 1
                continue
            where = str(raw.get("where") or "").strip()
            old = str(raw.get("old") if raw.get("old") is not None else "")
            new = str(raw.get("new") if raw.get("new") is not None else "")
            text = places[fix].get(where)
            current = (text[0]() or "") if text is not None else None
            appending = fix == YOUR_CHARACTER and old == "" and new.strip()
            if current is None or new == old or (not appending and (not old or old not in current)):
                review.dropped += 1
                continue
            edits.append(Edit(where=where, old=old, new=new))
        if edits:
            review.findings.append(
                Finding(about=about, why=str(item.get("why") or "").strip(), fix=fix, edits=edits)
            )
        if len(review.findings) == MOST_FINDINGS:
            break
    return review


def apply_finding(bundle: StoryBundle, newcomer: Character, finding: Finding) -> list[str]:
    """Make one finding's edits: each where its words still are (an earlier
    finding may have changed them), an addition at the field's end. Returns
    what couldn't be done, in words."""
    texts = _places(bundle, newcomer)[finding.fix]
    notes = []
    for edit in finding.edits:
        place = texts.get(edit.where)
        if place is None:
            notes.append(f"{edit.where} is gone")
            continue
        read, write = place
        current = read() or ""
        if edit.old == "" and finding.fix == YOUR_CHARACTER:
            write((current.rstrip() + "\n\n" + edit.new.strip()).strip())
        elif edit.old and edit.old in current:
            write(current.replace(edit.old, edit.new, 1))
        else:
            notes.append(f"{edit.where} no longer says “{edit.old[:60]}”")
    return notes
