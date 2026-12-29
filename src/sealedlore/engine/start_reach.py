"""What a story that begins at one of its offered starts can no longer reach
(the author, Dec 12 2026: "Authors could spot a starting choice that
accidentally leaves a storyline unreachable"; an Opening's `location: one of
…`, engine/plot_md.py).

The places not chosen are out of the story for good (`StorySetup.
starts_set_aside`). From them, in chains, until nothing more follows:

- an event, or one way it can go, that happens at such a place, or needs
  the character to be or have been there;
- one that needs such an event to have happened;
- with `facts`, one that needs a fact to hold a value that only lost events
  and ways set (a watched fact can change by a read, so it never counts).

Play drops the chains rooted in places (`without_start_places`): an event
left in play waiting on one of them waited for good, since nothing ever
settles a dropped event, and a must-happen one stretched its window without
end. Facts are only reported: the author may set one by hand, and an event
whose fact fails is missed when its window closes anyway.

The report also names the hidden people and places that only lost events
bring in or reveal. Pure.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field

from sealedlore.models.plot import Condition, EventDef, EventVariant, Plot


@dataclass(frozen=True)
class Lost:
    """An event (`way` None) or one way it can go that can't happen, and why."""

    event_id: str
    title: str
    way: int | None
    why: str


@dataclass
class Reach:
    events: list[Lost] = field(default_factory=list)
    # Ways of events that can still happen some other way.
    ways: list[Lost] = field(default_factory=list)
    # Hidden people and places only lost events bring in or reveal (ids).
    never_brought: list[str] = field(default_factory=list)

    @property
    def lost_ids(self) -> set[str]:
        return {lost.event_id for lost in self.events}

    @property
    def lost_ways(self) -> set[tuple[str, int]]:
        return {(lost.event_id, lost.way) for lost in self.ways if lost.way is not None}


def _place_of(event: EventDef, way: EventVariant | None) -> str | None:
    return (way.place if way is not None else None) or event.place


def _every_way(reasons: list[str]) -> str:
    """Why every way an event can go is lost, said once: "happens at The
    cabin or The farmhouse", else each reason ("…; it needs …")."""
    unique = list(dict.fromkeys(reasons))
    at = "happens at "
    if all(reason.startswith(at) for reason in unique):
        places = [reason[len(at) :] for reason in unique]
        if len(places) == 1:
            return at + places[0]
        return at + ", ".join(places[:-1]) + " or " + places[-1]
    return "; it ".join(unique)


class TooTangled(Exception):
    """A plot whose events wait on one another in too long a chain to follow
    for a note."""


# How many events are looked at to say what every start leaves out: far past
# any plot an author writes, and under a second.
STEPS_MOST = 500_000


class _Steps:
    def __init__(self, most: int) -> None:
        self.left = most

    def take(self, steps: int) -> None:
        self.left -= steps
        if self.left < 0:
            raise TooTangled


def reach(
    plot: Plot,
    excluded: set[str],
    *,
    facts: bool = False,
    hidden: Mapping[str, str] | None = None,
    steps: _Steps | None = None,
) -> Reach:
    """What can't happen once the places named `excluded` (plot place names)
    are out of the story. `hidden`: the hidden people and places by id, for
    `never_brought`. `steps`: how long to look, TooTangled past it."""
    result = Reach()
    if not excluded:
        return result
    titles = {event.id: event.title for event in plot.events}
    out: dict[str, str] = {}
    out_ways: dict[tuple[str, int], str] = {}
    fact_defs = {fact.name: fact for fact in plot.facts}

    def missing_fact(condition: Condition, values: dict[str, set[str]]) -> str | None:
        fact = fact_defs.get(condition.fact)
        if fact is None or fact.watched:
            return None
        possible = values[fact.name]
        if condition.op == "=" and condition.value not in possible:
            return f"needs {fact.name} = {condition.value}, which nothing left can set"
        if condition.op == "!=" and possible == {condition.value}:
            return f"needs {fact.name} other than {condition.value}, which nothing can change"
        return None

    def settable() -> dict[str, set[str]]:
        # Start with what is true. An assignment cannot unlock its own prerequisite.
        values = {name: {fact.initial} for name, fact in fact_defs.items()}
        changed = True
        while changed:
            changed = False
            if steps is not None:
                steps.take(len(plot.events))
            for event in plot.events:
                if event.id in out or any(missing_fact(c, values) for c in event.requires):
                    continue
                for index, way in enumerate(event.variants):
                    if (event.id, index) in out_ways or any(
                        missing_fact(c, values) for c in way.requires
                    ):
                        continue
                    for assignment in way.sets:
                        possible = values.get(assignment.fact)
                        if possible is not None and assignment.value not in possible:
                            possible.add(assignment.value)
                            changed = True
        return values

    def blocked(condition: Condition) -> str | None:
        if condition.place is not None and condition.op == "=" and condition.place in excluded:
            return (
                f"needs {condition.place}"
                if condition.place_test == "at"
                else f"needs a visit to {condition.place}"
            )
        if condition.event_id is not None and condition.happened and condition.event_id in out:
            return f"needs {titles.get(condition.event_id, 'an event')} to have happened"
        return missing_fact(condition, values) if facts else None

    def first_block(conditions) -> str | None:
        return next((why for c in conditions if (why := blocked(c))), None)

    changed = True
    while changed:
        changed = False
        values = settable() if facts else {}
        for event in plot.events:
            if event.id in out:
                continue
            why = first_block(event.requires)
            if why is None and not event.variants and _place_of(event, None) in excluded:
                why = f"happens at {_place_of(event, None)}"
            if why is None and event.variants:
                for index, way in enumerate(event.variants):
                    if (event.id, index) in out_ways:
                        continue
                    place = _place_of(event, way)
                    reason = (
                        f"happens at {place}" if place in excluded else first_block(way.requires)
                    )
                    if reason is not None:
                        out_ways[(event.id, index)] = reason
                        changed = True
                if all((event.id, i) in out_ways for i in range(len(event.variants))):
                    reasons = [out_ways[(event.id, i)] for i in range(len(event.variants))]
                    why = _every_way(reasons)
            if why is not None:
                out[event.id] = why
                changed = True

    # In the order the chain was found: what is lost first, then what needs it.
    result.events = [Lost(event_id, titles[event_id], None, why) for event_id, why in out.items()]
    for event in plot.events:
        if event.id in out:
            continue
        for index, way in enumerate(event.variants):
            if (event.id, index) in out_ways:
                label = f"{event.title} / {way.title}" if way.title else event.title
                result.ways.append(Lost(event.id, label, index, out_ways[(event.id, index)]))

    if hidden:
        brought_by: dict[str, list[bool]] = {}
        for event in plot.events:
            holders = [(event, None, event.id in out)]
            holders += [
                (way, index, event.id in out or (event.id, index) in out_ways)
                for index, way in enumerate(event.variants)
            ]
            for holder, _index, lost in holders:
                for item in (*holder.brings, *holder.reveals):
                    if item in hidden:
                        brought_by.setdefault(item, []).append(lost)
        result.never_brought = [item for item, lost in brought_by.items() if all(lost)]
    return result


def without_start_places(plot: Plot | None, aside: set[str]) -> Plot | None:
    """The plot a playthrough can use when it began at the start not set
    aside: every event and way that needs a set-aside place, or an event
    that does, left out, and set-aside places revealed by nobody. The plot as
    written is kept on the story, so a Restart can begin elsewhere."""
    if plot is None or not aside:
        return plot
    places = [place for place in plot.places if place.lore_id not in aside]
    excluded = {place.name for place in plot.places if place.lore_id in aside}
    lost = reach(plot, excluded)
    gone, gone_ways = lost.lost_ids, lost.lost_ways
    events = []
    for event in plot.events:
        if event.id in gone:
            continue
        variants = [
            way.model_copy(update={"reveals": [i for i in way.reveals if i not in aside]})
            for index, way in enumerate(event.variants)
            if (event.id, index) not in gone_ways
        ]
        events.append(
            event.model_copy(
                update={
                    "variants": variants,
                    "place": None if event.place in excluded else event.place,
                    "reveals": [i for i in event.reveals if i not in aside],
                }
            )
        )
    return plot.model_copy(update={"places": places, "events": events})


@dataclass(frozen=True)
class ReportItem:
    """One thing a start loses, said as `name` + `rest` ("The barn burns" +
    " can't happen: …"), with what it is: an event (`way` None), one way an
    event can go, or a hidden person or place (`hidden_id`). The plot
    editor links `name` to the item to edit."""

    name: str
    rest: str
    event_id: str | None = None
    way: int | None = None
    hidden_id: str | None = None

    @property
    def sentence(self) -> str:
        return self.name + self.rest


@dataclass(frozen=True)
class StartReport:
    """One offered start: what beginning there leaves out of the story, an
    item a sentence (empty: everything can still happen)."""

    title: str
    items: list[ReportItem]

    @property
    def lost(self) -> list[str]:
        return [item.sentence for item in self.items]


def start_reports(
    plot: Plot | None,
    starts: list[tuple[str, str]],
    hidden: Mapping[str, str],
) -> list[StartReport]:
    """For each start (lore id, title), what beginning there loses: events
    and ways that can't happen, and hidden people and places never brought
    in. `hidden`: hidden people's and places' names by id. TooTangled for a
    plot too long to follow."""
    if plot is None or len(starts) < 2:
        return []
    by_lore = {place.lore_id: place.name for place in plot.places if place.lore_id}
    reports = []
    steps = _Steps(STEPS_MOST)
    for chosen, title in starts:
        aside = {lore_id for lore_id, _title in starts if lore_id != chosen}
        excluded = {by_lore[i] for i in aside if i in by_lore}
        found = reach(plot, excluded, facts=True, hidden=hidden, steps=steps)
        items = [
            ReportItem(item.title, f" can't happen: it {item.why}.", item.event_id)
            for item in found.events
        ]
        items += [
            ReportItem(item.title, f" can't go that way: it {item.why}.", item.event_id, item.way)
            for item in found.ways
        ]
        items += [
            ReportItem(hidden[i], " is never brought in.", hidden_id=i) for i in found.never_brought
        ]
        reports.append(StartReport(title, items))
    return reports


def starts_named(text: str, titles: list[str]) -> list[str]:
    """The offered starts a text names by title, as a whole phrase: an
    opening or a world that says "you wake in the cabin" holds only when
    the story begins there."""
    folded = " ".join((text or "").casefold().split())
    return [
        title
        for title in titles
        if re.search(r"(?<!\w)" + re.escape(" ".join(title.casefold().split())) + r"(?!\w)", folded)
    ]
