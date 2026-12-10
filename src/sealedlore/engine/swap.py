"""One of the player's own characters in the place of one of the story's (the
author, Dec 10 2026: a plot's best friend or love interest, or its main
character, played by "their own personal favorite character, while still
playing the same story" — a wizard in the survival story).

The player's character takes the original's id, so everything the story ties
to the part by id holds for them: an event that brings them in, a condition
on where they are, the opening scene, a "play one of these". What the story
says of the part in words is renamed: every text that names the original by
their name, a distinctive part of it or an alias that is a name, now names
the player's character. Whether the rest of what it says still fits them (a
"she", a trait the plot relies on) is the review's to say (step 4), from the
original card kept on the story (`Story.swaps`).

Pure: the window makes the player's character the story's (a linked copy,
their pictures copied in) before handing it over.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Sequence

from sealedlore.engine.scene_state import rename_in_scene
from sealedlore.engine.validators import TITLES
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


def _is_name(word: str) -> bool:
    return bool(word) and word[0].isupper() and word.strip(".").casefold() not in TITLES


def name_pairs(
    original: Character, newcomer: Character, others: Sequence[Character] = ()
) -> list[tuple[str, str]]:
    """What the story's words should say instead of what: the whole name
    (one of a single word as the new first name, as it is said), then each
    part of it that is a name and no one else's ("Elena" of "Elena Ruiz",
    not "Captain" nor a surname a sister shares), the part in the same place
    of the new name (else its first), and each alias that is a name rather
    than an epithet ("Ellie", not "the medic"), as the new first name.
    Longest first, each looked for once."""
    new = newcomer.name.strip()
    new_parts = [part for part in new.split() if _is_name(part)] or [new]
    others_parts = {
        part.casefold()
        for other in others
        for name in (other.name, *other.aliases)
        for part in name.split()
    }
    pairs: dict[str, str] = {}
    old = original.name.strip()
    parts = [part for part in old.split() if _is_name(part)]
    if old and old != new:
        # A name of one word is said as a first name is ("John hears of
        # it"): the new first name, not the whole new name, in its place.
        pairs[old] = new_parts[0] if len(old.split()) == 1 else new
    if len(parts) > 1:
        for index, part in enumerate(parts):
            if part.casefold() in others_parts or len(part) < 2:
                continue
            pairs.setdefault(part, new_parts[index] if index < len(new_parts) else new_parts[0])
    for alias in original.aliases:
        alias = alias.strip()
        if alias and _is_name(alias.split()[0]) and alias.casefold() not in others_parts:
            pairs.setdefault(alias, new_parts[0])
    pairs = {old_name: new_name for old_name, new_name in pairs.items() if old_name != new_name}
    return sorted(pairs.items(), key=lambda pair: len(pair[0]), reverse=True)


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


def story_texts(bundle: StoryBundle, newcomer_id: str) -> Iterator[Text]:
    """Every text of the story that may name someone, but the player's
    character's own card (their words are theirs). Lore and place titles are
    left as they are: the plot names its places by them."""
    story = bundle.story
    for owner, name in (
        (story, "world_bible"),
        (story, "storyteller_notes"),
        (story.setup, "description"),
        (story.setup, "opening_text"),
        (story.style, "notes"),
    ):
        yield _field(owner, name)
    for scene in (story.setup.starting_scene, story.scene):
        yield _field(scene, "location")
        yield _field(scene, "situation")
        for index in range(len(scene.still_open)):
            yield _item(scene.still_open, index)
        for offstage in scene.offstage_but_nearby:
            yield _field(offstage, "note")
    for card in (*bundle.cast, *bundle.supporting.characters):
        if card.id == newcomer_id:
            continue
        # (A condensed version is of the text before: out of date now, it is
        # written again, as after any edit.)
        for name in ("summary", "full_description", "voice_notes", "personality"):
            yield _field(card, name)
    for entry in bundle.lore:
        yield _field(entry, "content")
        for index in range(len(entry.keywords)):
            yield _item(entry.keywords, index)
    plot = story.plot
    if plot is not None:
        for fact in plot.facts:
            yield _field(fact, "meaning")
        for event in plot.events:
            for name in ("title", "trigger", "tell", "aftermath"):
                yield _field(event, name)
            for variant in event.variants:
                for name in ("title", "trigger", "tell"):
                    yield _field(variant, name)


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
    newcomer.part = original.part
    # Who plays them, of the story's choices, is chosen after the swap.
    newcomer.forget_own_model()
    if cards is supporting:
        # A supporting card has no skills, as one moved there has none.
        newcomer.competence.tiers = {}
    cards[index] = newcomer
    others = [card for card in (*cast, *supporting) if card.id != original.id]
    pairs = name_pairs(original, newcomer, others)
    rename = renamer(pairs)
    changed = 0
    for read, write in story_texts(bundle, newcomer.id):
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
