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
from collections.abc import Callable, Sequence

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


# A part of a name that is a word: letters, an apostrophe or a hyphen between.
_WORD = re.compile(r"[^\W\d_]+(?:['’-][^\W\d_]+)*")


def _is_name(word: str) -> bool:
    return bool(word) and word[0].isupper() and word.strip(".").casefold() not in TITLES


def _name_parts(name: str) -> list[str]:
    """The words of a name that are names: its titles left out ("Investigator
    Teodor Vance"), and an epithet after "the" too ("Calix the Unbound" is
    Calix): "the Unbound" said alone is no surname to rename."""
    words = name.split()
    folded = [word.casefold() for word in words]
    if "the" in folded[1:]:
        words = words[: folded.index("the", 1)]
    return [word for word in words if _is_name(word)]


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
    if not all(_WORD.fullmatch(part) for part in new_parts):
        # Not a given name and a family name ("Unit K-7"): said whole.
        new_parts = [new]
    others_parts = {
        part.casefold()
        for other in others
        for name in (other.name, *other.aliases)
        for part in name.split()
    }
    pairs: dict[str, str] = {}
    old = original.name.strip()
    parts = _name_parts(old)
    if old and old != new:
        # A name of one word is said as a first name is ("John hears of
        # it"): the new first name, not the whole new name, in its place.
        pairs[old] = new_parts[0] if len(old.split()) == 1 else new
    # The given name for the new given name, the family name for the new
    # family name; a middle name is left alone. A name of one part with a
    # title before it is a family name ("Captain Thorne" is Thorne), and
    # with an epithet after it a given name ("Calix the Unbound" is Calix).
    if len(parts) > 1:
        placed = {parts[0]: new_parts[0], parts[-1]: new_parts[-1]}
    elif parts and parts[0] != old:
        titled = not _is_name(old.split()[0])
        placed = {parts[0]: new_parts[-1] if titled else new_parts[0]}
    else:
        placed = {}
    for part, new_part in placed.items():
        if part.casefold() not in others_parts and len(part) >= 2:
            pairs.setdefault(part, new_part)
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


def story_texts(bundle: StoryBundle, newcomer_id: str) -> dict[str, Text]:
    """Every text of the story that may name someone, by a key a model can
    read ("world", "event The fall of Hellsville: tell", "Jane: description"),
    but the player's character's own card (their words are theirs: see
    `card_texts`). Lore and place titles are left as they are: the plot names
    its places by them. A key that would come twice is numbered."""
    texts: dict[str, Text] = {}

    def add(key: str, text: Text) -> None:
        number, unique = 2, key
        while unique in texts:
            unique = f"{key} ({number})"
            number += 1
        texts[unique] = text

    story = bundle.story
    for key, owner, name in (
        ("world", story, "world_bible"),
        ("storyteller's notes", story, "storyteller_notes"),
        ("story description", story.setup, "description"),
        ("opening", story.setup, "opening_text"),
        ("style notes", story.style, "notes"),
    ):
        add(key, _field(owner, name))
    for where, scene in (("starting scene", story.setup.starting_scene), ("scene", story.scene)):
        add(f"{where}: location", _field(scene, "location"))
        add(f"{where}: situation", _field(scene, "situation"))
        for index in range(len(scene.still_open)):
            add(f"{where}: still open {index + 1}", _item(scene.still_open, index))
        for offstage in scene.offstage_but_nearby:
            add(f"{where}: nearby", _field(offstage, "note"))
    for card in (*bundle.cast, *bundle.supporting.characters):
        if card.id == newcomer_id:
            continue
        # (A condensed version is of the text before: out of date now, it is
        # written again, as after any edit.)
        for key, name in CARD_FIELDS:
            add(f"{card.name}: {key}", _field(card, name))
    for entry in bundle.lore:
        add(f"lore {entry.title}: content", _field(entry, "content"))
        for index in range(len(entry.keywords)):
            add(f"lore {entry.title}: keyword {index + 1}", _item(entry.keywords, index))
    plot = story.plot
    if plot is not None:
        for fact in plot.facts:
            add(f"fact {fact.name}: meaning", _field(fact, "meaning"))
        for event in plot.events:
            for name in ("title", "trigger", "tell", "aftermath"):
                add(f"event {event.title}: {name}", _field(event, name))
            for variant in event.variants:
                for name in ("title", "trigger", "tell"):
                    add(f"event {event.title} / {variant.title}: {name}", _field(variant, name))
    return texts


# A card's texts, by what a key calls them and the field they are.
CARD_FIELDS = (
    ("summary", "summary"),
    ("description", "full_description"),
    ("voice", "voice_notes"),
    ("personality", "personality"),
)
# The player's character's own, by key: what the review may change of them.
YOU = "you"


def card_texts(card: Character) -> dict[str, Text]:
    return {f"{YOU}: {key}": _field(card, name) for key, name in CARD_FIELDS}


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
    for read, write in story_texts(bundle, newcomer.id).values():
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
