"""One of the player's own characters in the place of one of the story's (the
author, Dec 10 2026: a plot's best friend or love interest, or its main
character, played by "their own personal favorite character, while still
playing the same story" — a wizard in the survival story).

The player's character takes the original's id, so everything the story ties
to the part by id holds for them: an event that brings them in, a condition
on where they are, the opening scene, a "play one of these". What the story
says of the part in words follows them: a text written with placeholders
for the part (engine/part_words.py) is filled for them, exactly, its name
and its pronouns; every other text that names the original by their name, a
distinctive part of it or an alias that is a name, is renamed. The original
card is kept on the story (`Story.swaps`).

Pure: the window makes the player's character the story's (a linked copy,
their pictures copied in) before handing it over.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence

from sealedlore.engine.part_words import (
    PLACEHOLDER,
    Player,
    fill,
    has_placeholders,
    keys_of,
    name_pairs,
)
from sealedlore.engine.scene_state import rename_in_scene
from sealedlore.models.character import Character
from sealedlore.models.swap import Swap
from sealedlore.storage.repository import StoryBundle

# A text in the story: read it, write it back.
Text = tuple[Callable[[], "str | None"], Callable[[str], None]]


def swappable(bundle: StoryBundle) -> list[tuple[Character, bool]]:
    """Whom the player may swap for one of their own, with whether each is a
    supporting card: in the story's order, the cast first."""
    found = [(card, False) for card in bundle.cast if card.swaps()]
    found += [(card, True) for card in bundle.supporting.characters if card.swaps(supporting=True)]
    return found


def renamer(pairs: Sequence[tuple[str, str]]) -> Callable[[str], str]:
    """A function giving a text with every name of `pairs` changed, in one
    pass (so a new name is never renamed again), as a whole word: "Elena's"
    is renamed, "Elenara" is not."""
    if not pairs:
        return lambda text: text
    lookup = dict(pairs)
    pattern = re.compile(
        r"(?<![\w])(" + "|".join(re.escape(old) for old, _new in pairs) + r")(?![\w])"
    )
    return lambda text: pattern.sub(lambda match: lookup[match.group(1)], text)


def _field(owner, name: str) -> Text:
    return (lambda: getattr(owner, name), lambda value: setattr(owner, name, value))


def _item(items: list, index: int) -> Text:
    def write(value: str) -> None:
        items[index] = value

    return (lambda: items[index], write)


def story_texts(bundle: StoryBundle, leave_out: str | None = None) -> dict[str, Text]:
    """Every text of the story that may name someone, by a key that holds
    while the names in it change (ids, not titles: "world", "card <id>:
    description", "event <id>: tell"), but the card `leave_out` (a swapped-in
    character's words are theirs). Lore and place titles aren't texts here:
    the plot names its places by them."""
    texts: dict[str, Text] = {}
    story = bundle.story
    for key, owner, name in (
        ("world", story, "world_bible"),
        ("storyteller's notes", story, "storyteller_notes"),
        ("story description", story.setup, "description"),
        ("opening", story.setup, "opening_text"),
        ("style notes", story.style, "notes"),
    ):
        texts[key] = _field(owner, name)
    for where, scene in (("starting scene", story.setup.starting_scene), ("scene", story.scene)):
        texts[f"{where}: location"] = _field(scene, "location")
        texts[f"{where}: situation"] = _field(scene, "situation")
        for index in range(len(scene.still_open)):
            texts[f"{where}: still open {index + 1}"] = _item(scene.still_open, index)
        for index, offstage in enumerate(scene.offstage_but_nearby):
            texts[f"{where}: nearby {index + 1}"] = _field(offstage, "note")
    for card in (*bundle.cast, *bundle.supporting.characters):
        if card.id == leave_out:
            continue
        # (A condensed version is of the text before: out of date now, it is
        # written again, as after any edit.)
        for key, name in CARD_FIELDS:
            texts[f"card {card.id}: {key}"] = _field(card, name)
    for entry in bundle.lore:
        texts[f"lore {entry.id}: content"] = _field(entry, "content")
        for index in range(len(entry.keywords)):
            texts[f"lore {entry.id}: keyword {index + 1}"] = _item(entry.keywords, index)
    plot = story.plot
    if plot is not None:
        for fact in plot.facts:
            texts[f"fact {fact.name}: meaning"] = _field(fact, "meaning")
        for event in plot.events:
            for name in ("title", "trigger", "tell", "aftermath"):
                texts[f"event {event.id}: {name}"] = _field(event, name)
            for index, variant in enumerate(event.variants):
                for name in ("title", "trigger", "tell"):
                    texts[f"event {event.id} / {index + 1}: {name}"] = _field(variant, name)
    return texts


# A card's texts, by what a key calls them and the field they are.
CARD_FIELDS = (
    ("summary", "summary"),
    ("description", "full_description"),
    ("voice", "voice_notes"),
    ("personality", "personality"),
)


def players(bundle: StoryBundle) -> list[Player]:
    """Who plays each of the story's characters now, for the placeholders:
    the card the plot was written with (a swapped part's first original)
    and the name and gender of whoever plays it (the original's gender when
    theirs isn't said, so the story's words stay whole)."""
    first: dict[str, Character] = {}
    for record in bundle.story.swaps:
        first.setdefault(record.original.id, record.original)
    found = []
    for card in (*bundle.cast, *bundle.supporting.characters):
        original = first.get(card.id, card)
        found.append(Player(original, card.name, card.gender or original.gender))
    return found


def has_placeholders_for(bundle: StoryBundle, card: Character) -> bool:
    """Whether the story keeps placeholders for this part: whether their
    gender, when someone else plays it, changes anything."""
    original = next(
        (swap.original for swap in bundle.story.swaps if swap.original.id == card.id), card
    )
    keys = {key.casefold() for key in keys_of(original)}
    return any(
        found.group(1).strip().casefold() in keys
        for template in bundle.story.part_templates.values()
        for found in PLACEHOLDER.finditer(template)
    )


def settle_templates(bundle: StoryBundle) -> bool:
    """Each text holding placeholders kept as written (`Story.part_templates`)
    and filled for whoever plays each part. True when anything was filled."""
    who = players(bundle)
    settled = False
    for key, (read, write) in story_texts(bundle).items():
        text = read() or ""
        if has_placeholders(text):
            bundle.story.part_templates[key] = text
            write(fill(text, who))
            settled = True
    return settled


def swap_in(bundle: StoryBundle, original_id: str, newcomer: Character) -> Swap:
    """Put `newcomer` (already the story's: a linked copy, its pictures in)
    in the place of the story's card `original_id`, under its id. It keeps
    what is the story's of the part: whether the author may play them, whom
    only the author writes, whether the plot keeps them hidden, the part and
    whether they may be swapped (again, before the story begins). Every text
    naming the original names the newcomer now. Returns the record, which is
    kept on the story. KeyError when the story has no such card."""
    cast, supporting = bundle.cast, bundle.supporting.characters
    where = next(
        (
            (cards, index)
            for cards in (cast, supporting)
            for index, card in enumerate(cards)
            if card.id == original_id
        ),
        None,
    )
    if where is None:
        raise KeyError(original_id)
    cards, index = where
    original = cards[index]
    newcomer = newcomer.model_copy(deep=True)
    newcomer.id = original.id
    newcomer.is_player_available = original.is_player_available
    newcomer.author_only = original.author_only
    newcomer.plot_hidden = original.plot_hidden
    newcomer.swappable = original.swappable
    newcomer.player_fills = original.player_fills
    newcomer.part = original.part
    # Who plays them, of the story's choices, is chosen after the swap.
    newcomer.forget_own_model()
    if cards is supporting:
        # A supporting card has no skills, as one moved there has none.
        newcomer.competence.tiers = {}
    # The texts written with placeholders, filled again for the newcomer:
    # each only while it says what it was filled with (the story's own edit
    # since is left to the renaming below).
    before = players(bundle)
    cards[index] = newcomer
    bundle.story.swaps.append(Swap(original=original))
    after = players(bundle)
    bundle.story.swaps.pop()
    texts = story_texts(bundle, newcomer.id)
    refilled = 0
    for key, template in bundle.story.part_templates.items():
        if key in texts:
            read, write = texts[key]
            if (read() or "") == fill(template, before):
                write(fill(template, after))
                refilled += 1
    others = [card for card in (*cast, *supporting) if card.id != original.id]
    pairs = name_pairs(original, newcomer, others)
    rename = renamer(pairs)
    changed = refilled
    for read, write in texts.values():
        text = read()
        if not text:
            continue
        renamed = rename(text)
        if renamed != text:
            write(renamed)
            changed += 1
    if cards is supporting:
        # On the roster by name: their place there is the newcomer's.
        keep = {card.name.strip().casefold() for card in others if card.name.strip()}
        for scene in (bundle.story.setup.starting_scene, bundle.story.scene):
            rename_in_scene(scene, original, newcomer.name, keep=keep)
    record = Swap(original=original, renamed=pairs, texts_changed=changed)
    bundle.story.swaps.append(record)
    return record
