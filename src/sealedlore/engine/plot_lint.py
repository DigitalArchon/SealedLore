"""What a plot names before its time: a check the importer can't make.

An event's own text is shown to the storyteller days ahead as a lead-in (with
the names of whoever it brings taken out), and it opens the passage the event
begins in, a variant's tell after it. A hidden character or lore entry named
there, which nothing that must have happened by then has brought in, reaches
the storyteller early and with no card: Brasshaven's night of the automatons
named the hidden calculating engine, and the Silverwood's Seal breaking named
the hidden Seal of Thorns. A name the world or the opening already uses is no
secret.

The samples are held to it (tests/test_samples.py), and a plot the model
writes is sent back to be put right when it fails it (engine/plot_draft.py).

The storyteller's notes (a plot file's `# Storyteller's notes`) are sent from
the first passage, so a hidden name in them is early whatever the events say:
`hidden_named`, which the importer notes (engine/plot_md.py).

A part a player may swap for a character of their own is better spoken of as
"they" or by name: whoever plays it, the name is changed for theirs, but a
"she" stays a "she" (the author, Dec 10 2026). `gendered_near` finds the
sentences that name such a part with a he or she in them, which the importer
notes.
Pure.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass

from sealedlore.engine.chronicle import introduced
from sealedlore.engine.director import direction_text
from sealedlore.engine.validators import TITLES, mentions, name_forms, name_pattern
from sealedlore.models.character import Character
from sealedlore.models.lore import LoreEntry
from sealedlore.models.plot import Condition, EventDef, Plot


def without_names(text: str, people: Sequence[Character]) -> str:
    """`text` with each person's name and aliases, and a rank before them,
    as "someone": what a lead-in says of whoever its event will bring in.
    Given a name, the storyteller wrote the arrival (live, GLM 5.3)."""
    forms = sorted(
        {form for person in people for form in (person.name, *person.aliases) if form.strip()},
        key=len,
        reverse=True,
    )
    rank = r"(?:(?:" + "|".join(sorted(TITLES)) + r")\.?\s+)?"
    for form in forms:
        text = re.sub(rf"\b{rank}{re.escape(form)}\b", "someone", text, flags=re.IGNORECASE)
    return text


def names_entry(text: str, entry: LoreEntry) -> bool:
    """Whether a text names a lore entry: its title, or a keyword of more than
    one word, articles aside. A one-word keyword ("the singing", "the gate")
    is the story's everyday word, not the secret."""
    for form in (entry.title, *entry.keywords):
        words = re.sub(r"^(?:the|a|an)\s+", "", form.strip(), flags=re.IGNORECASE)
        if form is not entry.title and len(words.split()) < 2:
            continue
        if words and re.search(rf"(?<!\w){re.escape(words)}(?!\w)", text, re.IGNORECASE):
            return True
    return False


def brought_by(event: EventDef) -> set[str]:
    """What an event has certainly brought in once it has happened. Whoever
    an offscreen way brings joins only when the character learns of it."""
    if any(variant.offscreen for variant in event.variants):
        return set()
    ways = [set(variant.brings) | set(variant.reveals) for variant in event.variants]
    return set(event.brings) | set(event.reveals) | (set.intersection(*ways) if ways else set())


def known_once(
    plot: Plot, conditions: Sequence[Condition], seen: frozenset[str] = frozenset()
) -> set[str]:
    """Hidden ids certainly brought in by the time the conditions hold: what
    an event they need has brought, a hidden place they stand the character
    in (and whatever revealed it), and what the events that alone set a fact
    to the value they ask have brought."""

    def after(event: EventDef) -> set[str]:
        return brought_by(event) | known_once(plot, event.requires, seen | {event.id})

    def all_of(events) -> set[str]:
        events = [event for event in events if event.id not in seen]
        return set.intersection(*(after(event) for event in events)) if events else set()

    known: set[str] = set()
    for condition in conditions:
        if condition.event_id and condition.happened and condition.event_id not in seen:
            event = plot.event(condition.event_id)
            if event is not None:
                known |= after(event)
        elif condition.place and condition.op == "=":
            place = next((p for p in plot.places if p.name == condition.place), None)
            if place is not None and place.lore_id:
                known.add(place.lore_id)
                known |= all_of(
                    event
                    for event in plot.events
                    if place.lore_id in event.reveals
                    or any(place.lore_id in variant.reveals for variant in event.variants)
                )
        elif condition.fact and condition.op == "=":
            fact = plot.fact(condition.fact)
            if fact is None or fact.watched or condition.value == fact.initial:
                continue
            known |= all_of(
                event
                for event in plot.events
                if any(
                    (a.fact, a.value) == (condition.fact, condition.value)
                    for a in (a for variant in event.variants for a in variant.sets)
                )
            )
    return known


def _secrets(
    people: Sequence[Character],
    lore: Sequence[LoreEntry],
    told: str,
    only: Collection[str] | None = None,
) -> list[Character | LoreEntry]:
    """The hidden characters and entries whose names are secrets: those the
    story doesn't name from its start (`told`), among `only` when given."""
    hidden_people = [c for c in people if c.plot_hidden and (only is None or c.id in only)]
    hidden_lore = [e for e in lore if e.plot_hidden and (only is None or e.id in only)]
    secrets: list[Character | LoreEntry] = [c for c in hidden_people if not mentions(told, c)]
    secrets += [entry for entry in hidden_lore if not names_entry(told, entry)]
    return secrets


def _named(text: str, secrets: Sequence[Character | LoreEntry]) -> list[tuple[str, bool]]:
    """Those of `secrets` a text names, each as (name, whether a lore entry):
    a person by any part of their name, as the story finds people; an entry
    by its title or a keyword of more than one word."""
    return [
        (item.name, False) if isinstance(item, Character) else (item.title, True)
        for item in secrets
        if (mentions(text, item) if isinstance(item, Character) else names_entry(text, item))
    ]


def hidden_named(
    text: str, people: Sequence[Character], lore: Sequence[LoreEntry], told: str = ""
) -> list[tuple[str, bool]]:
    """The hidden characters and entries a text names, each as (name, whether
    a lore entry or place), people first. For a text the storyteller has from
    the first passage (the storyteller's notes): whatever it names, the
    storyteller knows of before any event brings it in. `told`: what the
    story says from the start, where a name is no secret."""
    return _named(text, _secrets(people, lore, told))


@dataclass(frozen=True)
class TooEarly:
    """A secret an event's text names before its time."""

    event: str
    # "lead-in", a variant's title, or "begin" for an event of one way.
    way: str
    name: str
    # A hidden lore entry or place, not a person.
    entry: bool = False

    def describe(self) -> str:
        where = "its lead-in" if self.way == "lead-in" else f"“{self.way}”"
        if self.way == "begin":
            where = "its text"
        what = (
            "which is hidden and not certainly revealed"
            if self.entry
            else ("who is hidden and not certainly brought in")
        )
        return f"Event “{self.event}”: {where} names {self.name}, {what} by then."


def named_too_early(
    plot: Plot,
    people: Sequence[Character],
    lore: Sequence[LoreEntry],
    told: str,
    *,
    only: Collection[str] | None = None,
) -> list[TooEarly]:
    """Every hidden character or entry an event names before what must have
    happened by then brings it in. `told`: what the story says from the start
    (its world and opening), where a name is no secret. `only`: the ids to
    look for (all hidden ones without)."""
    secrets = _secrets(people, lore, told, only)
    if not secrets:
        return []
    by_id = {c.id: c for c in people}

    def named(text: str, allowed: set[str]) -> list[tuple[str, bool]]:
        return _named(text, [item for item in secrets if item.id not in allowed])

    found: list[TooEarly] = []
    for event in plot.events:
        before = known_once(plot, event.requires)
        if event.lead_in:
            arriving = [by_id[i] for i in introduced(event, None) if i in by_id]
            lead = without_names(direction_text(event, "lead_in", None), arriving)
            found += [
                TooEarly(event.title, "lead-in", name, entry) for name, entry in named(lead, before)
            ]
        for variant in event.variants:
            if variant.offscreen:
                continue
            allowed = before | known_once(plot, variant.requires) | set(introduced(event, variant))
            text = direction_text(event, "begin", variant)
            way = variant.title or "begin"
            found += [
                TooEarly(event.title, way, name, entry) for name, entry in named(text, allowed)
            ]
    return found


_GENDERED = re.compile(r"\b(?:she|her|hers|herself|he|him|his|himself)\b", re.IGNORECASE)
_SENTENCE_END = re.compile(r"(?<=[.!?…])[\"”’)]*\s+")


class NamedIn:
    """Which of some people a text names, as `mentions` says of each, found by
    the text's own words: with a big world and many characters, looking for
    each of them in every sentence took a second at every pause in typing in
    the plot editor. `looks` counts what was looked at."""

    def __init__(self, people: Sequence[Character]) -> None:
        self.people = people
        self.looks = 0
        # Each form by its first word: whose, and its pattern (None for a
        # form that is that one word), made when it is first looked for.
        self.forms: dict[str, list[tuple[int, str | None]]] = {}
        self.patterns: dict[str, re.Pattern[str]] = {}
        for index, person in enumerate(people):
            for form in name_forms(person):
                word = re.search(r"\w+", form)
                if word is not None:
                    pattern = None if word.group(0) == form else name_pattern(form)
                    self.forms.setdefault(word.group(0).lower(), []).append((index, pattern))

    def named(self, text: str) -> list[Character]:
        found: set[int] = set()
        for word in {word.lower() for word in re.findall(r"\w+", text)} & self.forms.keys():
            for index, pattern in self.forms[word]:
                self.looks += 1
                if index in found:
                    continue
                if pattern is not None and pattern not in self.patterns:
                    self.patterns[pattern] = re.compile(pattern, re.IGNORECASE)
                if pattern is None or self.patterns[pattern].search(text):
                    found.add(index)
        return [self.people[index] for index in sorted(found)]


def gendered_near(
    text: str, people: NamedIn, others: NamedIn, most: int = 1_000_000
) -> list[tuple[str, str, str]]:
    """Each sentence of `text` with a he or she in it that names one of
    `people` (the parts a player may swap), or follows a sentence that does:
    (their names, "John or Jane", the word, the sentence). Where either sentence also names
    one of `others` (the characters nobody swaps), the word is most likely
    theirs, and nothing is found. What is found is said as a "may". No more is
    looked at once `most` names have been."""
    found = []
    before = ""
    for sentence in _SENTENCE_END.split(text):
        word = _GENDERED.search(sentence)
        if people.looks + others.looks > most:
            break
        if word is not None:
            near = f"{before} {sentence}"
            named = [person.name for person in people.named(near)]
            if named and not others.named(near):
                found.append((" or ".join(named), word.group(0), " ".join(sentence.split())))
        before = sentence
    return found
