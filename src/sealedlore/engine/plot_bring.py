"""What the author already has, brought into a plot file (the author, Dec 10
2026: "if the user has existing stuff in SealedLore they can select any of
them to use in their plot", characters they play a lot among them, to make a
plot story with them to share).

Three sources: Your characters (storage/collection.py), the Lorebooks
(storage/lorebooks.py) and any story. Each item becomes what a plot file holds
of it (engine/story_plot.py `character_doc`, `entry_doc`): the file is shared
on its own, so nothing links back to where it came from. A story's own state
stays behind: who is hidden until an event, who is in the opening scene, who
a "play one of these" offers. Pure: the window reads the sources, and copies
the pictures beside the plot file (gui/plot_bring.py).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field

from sealedlore.engine.placeholders import Names, names_for
from sealedlore.engine.story_plot import character_doc, entry_doc
from sealedlore.models.character import Character
from sealedlore.models.lore import LoreEntry
from sealedlore.models.plot_file import CharacterDoc, EntryDoc, PictureDoc, PlotDocument
from sealedlore.storage.repository import StoryBundle
from sealedlore.storage.tavern_lore import lore_from_book, their_lorebook

CHARACTERS = "Characters"
PLACES = "Places"
LORE = "Lore"
GROUPS = (CHARACTERS, PLACES, LORE)

# Reads one of a source's pictures (its path in the source), or None.
ReadPicture = Callable[[str], "bytes | None"]


@dataclass(frozen=True)
class Offer:
    """One thing a source can give the plot."""

    group: str
    label: str
    item: CharacterDoc | EntryDoc
    # What it is, in a line, for the list's tooltip.
    about: str = ""
    # A character's own lorebook (a SillyTavern card's), as lore entries:
    # brought only when the author asks.
    lore: tuple[EntryDoc, ...] = ()


@dataclass
class Source:
    """A place things can be brought from, and how its pictures are read."""

    name: str
    offers: list[Offer] = field(default_factory=list)
    read: ReadPicture = lambda _file: None


def _about(text: str | None) -> str:
    first = (text or "").strip().split("\n", 1)[0]
    return first[:200] + ("…" if len(first) > 200 else "")


def _fresh_character(doc: CharacterDoc) -> CharacterDoc:
    """A card as a new plot's: nobody hidden, chosen, placed or marked
    swappable yet."""
    return doc.model_copy(
        update={
            "hidden": False,
            "choose": False,
            "present": False,
            # Whether a player may swap them is the new plot's to say.
            "swap": None,
            "part": "",
            "story_id": "",
        }
    )


def _fresh_entry(doc: EntryDoc) -> EntryDoc:
    return doc.model_copy(update={"hidden": False, "story_id": ""})


def _lore_docs(entries: Iterable[LoreEntry], names: Names | None = None) -> list[EntryDoc]:
    """Entries as a plot's, {{char}} as whoever `names` says it is: the file
    has no place for whose an entry was, and there it named nobody."""
    named = [names.whose_it_is(entry) if names else entry for entry in entries]
    return [_fresh_entry(entry_doc(entry)) for entry in named if entry.title.strip()]


def character_offer(card: Character, *, supporting: bool = False, label: str = "") -> Offer:
    """A card as a plot's character: its whole description (a SillyTavern
    card's personality after it, as the storyteller is told it), its voice,
    aliases and pictures with their labels; its own lorebook beside it."""
    doc = character_doc(card, supporting=supporting, personality=True, pictures=True)
    book = card.tavern.character_book if card.tavern is not None else None
    lore = (
        _lore_docs(
            lore_from_book(book, came_from=their_lorebook(card.name)).entries,
            Names(char=card.name),
        )
        if book
        else []
    )
    return Offer(
        group=CHARACTERS,
        label=label or card.name,
        item=_fresh_character(doc),
        about=_about(card.summary or card.full_description),
        lore=tuple(lore),
    )


def collection_offers(cards: Sequence[Character]) -> list[Offer]:
    """Your characters, each version named after its main card's name."""
    offers = []
    for card in cards:
        version = card.collection.version if card.collection is not None else ""
        label = f"{card.name} — {version}" if version else card.name
        offers.append(character_offer(card, label=label))
    return sorted(offers, key=lambda offer: offer.label.casefold())


def lorebook_offers(entries: Sequence[LoreEntry]) -> list[Offer]:
    """A lorebook's entries (`lorebooks.lore_of`), as lore: one that is a
    place is moved to Places in the editor with its "a place" box. Entries
    the lorebook switched off are offered too, said so."""
    offers = []
    for entry, doc in zip(
        (entry for entry in entries if entry.title.strip()), _lore_docs(entries), strict=True
    ):
        off = "" if entry.enabled else " (switched off in the lorebook)"
        offers.append(
            Offer(group=LORE, label=entry.title + off, item=doc, about=_about(entry.content))
        )
    return offers


def story_offers(bundle: StoryBundle) -> list[Offer]:
    """A story's cast, its supporting characters, its places (those its plot
    tracks) and its other lore."""
    plot = bundle.story.plot
    places = {place.lore_id for place in plot.places if place.lore_id} if plot else set()
    offers = [character_offer(card) for card in bundle.cast]
    offers += [character_offer(card, supporting=True) for card in bundle.supporting.characters]
    names = names_for(bundle.story, [*bundle.cast, *bundle.supporting.characters])
    for entry in map(names.whose_it_is, bundle.lore):
        if not entry.title.strip():
            continue
        offers.append(
            Offer(
                group=PLACES if entry.id in places else LORE,
                label=entry.title,
                item=_fresh_entry(entry_doc(entry, pictures=True)),
                about=_about(entry.content),
            )
        )
    return offers


def _taken(document: PlotDocument) -> set[str]:
    items = [*document.characters, *document.places, *document.lore]
    return {item.name.strip().casefold() for item in items if item.name.strip()}


def has_pictures(offers: Iterable[Offer]) -> bool:
    return any(offer.item.pictures for offer in offers)


# Copies one picture into the plot's folder: the source's picture and the
# owner's name (for the file's name), the plot's own picture, or None.
CopyPicture = Callable[[PictureDoc, str], "PictureDoc | None"]


def bring_in(
    document: PlotDocument,
    offers: Sequence[Offer],
    *,
    with_lore: bool = False,
    copy_picture: CopyPicture | None = None,
) -> list[str]:
    """Add the offers to the document: characters to its characters, places
    and lore to theirs, each copied. A name the plot already has (an item of
    any kind, or one brought just before) is left out, said so: the importer
    would refuse the second. Pictures are copied by `copy_picture`; without
    it, or where it fails, the item comes without them, said so. With
    `with_lore`, a character's own lorebook comes as lore entries too.
    Returns what was said."""
    taken = _taken(document)
    notes: list[str] = []
    lost_pictures: list[str] = []

    def take(item, target: list) -> bool:
        name = item.name.strip()
        if not name:
            return False
        if name.casefold() in taken:
            notes.append(f"{name} is already in the plot: left out.")
            return False
        taken.add(name.casefold())
        item = item.model_copy(deep=True)
        pictures = []
        for picture in item.pictures:
            copied = copy_picture(picture, name) if copy_picture is not None else None
            if copied is None:
                lost_pictures.append(name)
                continue
            pictures.append(
                copied.model_copy(
                    update={
                        "caption": picture.caption,
                        "look": picture.look,
                        "expression": picture.expression,
                    }
                )
            )
        item.pictures = pictures
        target.append(item)
        return True

    for offer in offers:
        if offer.group == CHARACTERS:
            target = document.characters
        elif offer.group == PLACES:
            target = document.places
        else:
            target = document.lore
        if take(offer.item, target) and with_lore:
            for entry in offer.lore:
                take(entry, document.lore)
    if lost_pictures:
        names = sorted(set(lost_pictures), key=lost_pictures.index)
        notes.append("Brought without their pictures: " + ", ".join(names) + ".")
    return notes
