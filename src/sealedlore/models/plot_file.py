"""A plot file as a document: what the editor edits and the renderer writes.

`sealedlore.engine.plot_md` turns a plot file into a `Scenario` for play, and
throws away how it was written to get there: a character's `role:` becomes
two flags, an event's shared `sets:` is folded into each variant, a condition
becomes ids. An author editing the file needs the file's own shape back, so
this is that shape, one model per thing the format has a heading or a line
for. Every value is as the author would write it: names, not ids, and a
condition that couldn't be read is kept as written rather than dropped.

The editor never checks this itself. It renders the document to Markdown and
runs the real importer over it, so what the editor passes is what imports.

A document can also be made from a story (engine/story_plot.py), for the
editor to add a plot to it and for the model to write one: then `story_id`
says which story, and which of its cards an item stands for. Those ids are
never written to the file.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from typing import Literal

from pydantic import BaseModel, Field

from sealedlore.models.node import AgencyMode
from sealedlore.models.story import OpeningMode, Perspective, Tone, WorldActivity

CharacterRole = Literal["player", "storyteller", "supporting", "author"]
PacingChoice = Literal["quiet", "any"]
# How a condition is written. "text" is one the reader couldn't make sense
# of, kept as the author wrote it so the importer can say what is wrong.
ConditionKind = Literal["fact", "at", "visited", "happened", "text"]
# The length choices the file accepts: `custom` is set in the app.
FileLength = Literal["adaptive", "brief", "standard", "two_paragraphs", "descriptive", "literary"]
# What a name in a list or a condition can stand for (`references`); a lore
# entry is named as a place is.
ReferenceKind = Literal["fact", "place", "event", "character"]


# An Opening's `location: one of A, B or C`: the player chooses where the
# story begins, of those places (engine/plot_md.py reads it).
_ONE_OF = re.compile(r"^\s*one\s+of\b\s*:?\s*(.*)$", re.IGNORECASE | re.DOTALL)
_CHOICE_BREAK = re.compile(r",|(?<=[\s,])or(?=\s)", re.IGNORECASE)


def start_choice(location: str, places: Iterable[str] | None = None) -> list[str] | None:
    """The places a location of `one of …` names, as written; None for a
    location that offers no choice. With the file's `places`, one that names
    none of them is a location like any other ("One of the outlying farms, at
    dusk")."""
    found = _ONE_OF.match(location or "")
    if not found:
        return None
    names = [name.strip() for name in _CHOICE_BREAK.split(found.group(1)) if name.strip()]
    if names and places is not None:
        known = {_said(place) for place in places}
        if not any(_said(name) in known for name in names):
            return None
    return names


def start_location(names: list[str]) -> str:
    """The location offering these places, as a plot file says it."""
    return "one of " + ", ".join(names)


def as_location(location: str, places: Iterable[str]) -> str:
    """A location that offers no choice, as a plot file with these places
    says it: with a backslash before one that would be read as a choice."""
    choice = location.startswith("\\") or start_choice(location, places) is not None
    return f"\\{location}" if choice else location


def plain_location(location: str) -> str:
    """The location itself, whatever `as_location` made of it."""
    return location.removeprefix("\\")


def _said(name: str) -> str:
    return " ".join(name.casefold().split())


class OpeningDoc(BaseModel):
    mode: OpeningMode = "generate"
    location: str = ""
    time: str = ""
    situation: str = ""
    # The notes the opening is written from, or the opening itself.
    notes: str = ""


class PictureDoc(BaseModel):
    """A reference picture: a file beside the plot file, and what it shows."""

    # Relative to the plot file's folder, with forward slashes.
    file: str = ""
    caption: str = ""
    # A character's picture's labels (engine/looks.py), blank for none.
    look: str = ""
    expression: str = ""


class CharacterDoc(BaseModel):
    name: str = ""
    role: CharacterRole = "storyteller"
    # One of the characters the author picks from at the start.
    choose: bool = False
    present: bool = False
    aliases: list[str] = Field(default_factory=list)
    voice: str = ""
    summary: str = ""
    canon: str = ""
    hidden: bool = False
    # `swap:` as the file says it: None when it doesn't (the role decides:
    # playable characters may be swapped, others not), so a file round-trips;
    # "ask" when the player fills the part (`Character.player_fills`).
    swap: bool | Literal["ask"] | None = None
    # `part:`, the spoiler-free label a player choosing sees.
    part: str = ""
    # "male" or "female": the pronouns a plot's placeholders take for them.
    gender: Literal["male", "female"] | None = None
    pictures: list[PictureDoc] = Field(default_factory=list)
    description: str = ""
    # The story's card this is, in a document made from a story; blank for
    # one the document adds.
    story_id: str = ""


class EntryDoc(BaseModel):
    """A place or a lore entry: the same lines, under different headings."""

    name: str = ""
    keywords: list[str] = Field(default_factory=list)
    always: bool = False
    hidden: bool = False
    pictures: list[PictureDoc] = Field(default_factory=list)
    description: str = ""
    # The story's lore entry this is, as for a character.
    story_id: str = ""


class FactDoc(BaseModel):
    name: str = ""
    initial: str = ""
    # Empty means any value; the importer gives a yes/no fact both.
    values: list[str] = Field(default_factory=list)
    watched: bool = False
    meaning: str = ""


class ConditionDoc(BaseModel):
    kind: ConditionKind = "fact"
    negated: bool = False
    # kind "fact": the fact and the value it is (or isn't).
    fact: str = ""
    value: str = ""
    # kinds "at" and "visited": the place, and whose place it is when not
    # the held character's (a character's name).
    place: str = ""
    who: str = ""
    # kind "happened": the event's title.
    event: str = ""
    # kind "text": the clause as written.
    text: str = ""


class AssignmentDoc(BaseModel):
    fact: str = ""
    value: str = ""


class VariantDoc(BaseModel):
    """One way an event goes; an event's own fields are the same, plus timing."""

    title: str = ""
    requires: list[ConditionDoc] = Field(default_factory=list)
    trigger: str = ""
    tell: str = ""
    sets: list[AssignmentDoc] = Field(default_factory=list)
    # None: not said, so a variant takes the event's value.
    offscreen: bool | None = None
    # Character names, and place or lore names.
    brings: list[str] = Field(default_factory=list)
    reveals: list[str] = Field(default_factory=list)
    at: str = ""


class EventDoc(VariantDoc):
    timeline: bool = False
    # First and last day, timeline events only.
    when: tuple[int, int] | None = None
    pacing: PacingChoice = "quiet"
    lead_in: bool = False
    aftermath: str = ""
    # None: the format's default (yes, unless the event has its own requires).
    must_happen: bool | None = None
    variants: list[VariantDoc] = Field(default_factory=list)


class PlotDocument(BaseModel):
    title: str = ""
    description: str = ""
    start_day: int = 1
    start_time: str = "00:00"
    agency: AgencyMode | None = None
    world_activity: WorldActivity | None = None
    perspective: Perspective | None = None
    tone: Tone | None = None
    length: FileLength | None = None
    # How its pictures look (`picture style:`): a ready-made style's name
    # ("gritty and realistic") or the author's own words, as written.
    picture_style: str = ""
    # The picture behind the transcript, a file beside the plot file
    # (`background:`, written as a picture line's path is).
    background: str = ""
    # The author's own notes, written as a comment the app never reads.
    notes: str = ""
    world: str = ""
    opening: OpeningDoc = Field(default_factory=OpeningDoc)
    characters: list[CharacterDoc] = Field(default_factory=list)
    places: list[EntryDoc] = Field(default_factory=list)
    lore: list[EntryDoc] = Field(default_factory=list)
    # `# Storyteller's notes`: what only the storyteller is told, as prose.
    # Not the author's own `notes` above, which no model and no story reads.
    storyteller_notes: str = ""
    facts: list[FactDoc] = Field(default_factory=list)
    # Timeline and optional events together, each saying which it is, so the
    # author can move one between the two without it changing lists.
    events: list[EventDoc] = Field(default_factory=list)
    # The story this document was made from (engine/story_plot.py); blank for
    # a plot file.
    story_id: str = ""

    # --- renaming: every reference follows -------------------------------------

    def _holders(self) -> list[VariantDoc]:
        holders: list[VariantDoc] = []
        for event in self.events:
            holders.append(event)
            holders.extend(event.variants)
        return holders

    def references(self, kind: ReferenceKind, name: str) -> list[Callable[[str], None]]:
        """Every place in the document that names `name` as a fact, place
        (or lore entry), event or character, each as a way to write another
        name there. Taken once as an item's rename begins, they follow that
        item alone, whatever names it passes through on the way (the plot
        editor renames a key at a time)."""
        found: list[Callable[[str], None]] = []

        def field(holder: BaseModel, attribute: str) -> None:
            found.append(lambda new: setattr(holder, attribute, new))

        def entry(names: list[str], index: int) -> None:
            found.append(lambda new: names.__setitem__(index, new))

        starts = start_choice(self.opening.location, [place.name for place in self.places]) or []
        for index, other in enumerate(starts):
            if kind == "place" and _said(other) == _said(name):
                # Kept as a list for the whole rename: read again from the
                # location, a comma typed on the way made two places of one.
                def start(new: str, index: int = index) -> None:
                    starts[index] = new
                    self.opening.location = start_location(starts)

                found.append(start)
        for holder in self._holders():
            if kind == "place" and holder.at == name:
                field(holder, "at")
            listed = {"place": holder.reveals, "character": holder.brings}.get(kind, [])
            for index, other in enumerate(listed):
                if other == name:
                    entry(listed, index)
            for condition in holder.requires:
                if kind == "fact" and condition.kind == "fact" and condition.fact == name:
                    field(condition, "fact")
                elif kind == "event" and condition.kind == "happened" and condition.event == name:
                    field(condition, "event")
                elif condition.kind in ("at", "visited"):
                    if kind == "place" and condition.place == name:
                        field(condition, "place")
                    elif kind == "character" and condition.who == name:
                        field(condition, "who")
            if kind == "fact":
                for assignment in holder.sets:
                    if assignment.fact == name:
                        field(assignment, "fact")
        return found

    def _rename(self, kind: ReferenceKind, items, attribute: str, old: str, new: str) -> None:
        follow = self.references(kind, old)
        for item in items:
            if getattr(item, attribute) == old:
                setattr(item, attribute, new)
        for write in follow:
            write(new)

    def rename_fact(self, old: str, new: str) -> None:
        self._rename("fact", self.facts, "name", old, new)

    def rename_place(self, old: str, new: str) -> None:
        self._rename("place", (*self.places, *self.lore), "name", old, new)

    def rename_event(self, old: str, new: str) -> None:
        self._rename("event", self.events, "title", old, new)

    def rename_character(self, old: str, new: str) -> None:
        self._rename("character", self.characters, "name", old, new)
