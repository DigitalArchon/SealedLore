"""A story from a pasted text: the author's own words, sorted into a story's parts. Pure.

The author (Dec 2026): a Simple Chat is quicker to get into than a story,
because the whole scenario can be pasted into the first message and played at
once; a story wants its parts set up first. This takes the same paste and
sorts it, so the story starts as quickly with everything a story keeps.

The model never rewrites the text. The paste is cut into numbered paragraphs,
and the model only says where each one belongs (the world, one person's own
card, the author's opening turn, instructions to the storyteller, or nothing),
who the author plays, who else is in the first scene and where it begins. The
story is then made from the author's own paragraphs, so nothing is lost or
reworded, and a paragraph put in the wrong place is moved, not rewritten.

Tried before it was built (Dec 2 2026, a 17-paragraph crossover scenario):
GLM 5.3 sorted it right twice in 3.7 s; Sonnet 4.6 twice put one paragraph of
the player's history in the world. Hence the review step in the window.

A person's own history goes on their own card, never in the world: in a
story whose whole premise stood in the world, the other characters quoted the
player's history they had never been told (the same day's probe, GLM 5.3).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from sealedlore.engine.jsonreply import extract_json
from sealedlore.engine.prompt_texts import DEFAULT_TEXTS, PromptTexts
from sealedlore.messages import ContentPart, PromptMessage
from sealedlore.models.character import Character
from sealedlore.models.scenario import Scenario
from sealedlore.models.scene import SceneState
from sealedlore.models.story import new_story_style

# Where a paragraph can go. A person's card is (CHARACTER, their name).
WORLD = "world"
CHARACTER = "character"
OPENING = "opening"
INSTRUCTIONS = "instructions"
LEFT_OUT = "left_out"
PLACES = (WORLD, CHARACTER, OPENING, INSTRUCTIONS, LEFT_OUT)
# What the model may call a line that only introduces the next ("THESE ARE
# THE RULES:", "Story begins:"): left out.
HEADING = "heading"

# More than this many paragraphs is more than a scenario: the rest go to the
# world unsorted, and the review says so.
MOST_PARAGRAPHS = 200
# The reply is a list of numbers and names: small, whatever the paste.
SORT_MAX_TOKENS = 4_000


def paragraphs(text: str) -> list[str]:
    """The paste cut at every line break, blank lines dropped: a pasted
    scenario is a paragraph a line, and a hard-wrapped one is still read in
    order and put back together where its lines go to one place."""
    return [line.strip() for line in text.replace("\r\n", "\n").split("\n") if line.strip()]


def build_sort_messages(
    parts: Sequence[str], texts: PromptTexts = DEFAULT_TEXTS
) -> list[PromptMessage]:
    numbered = "\n\n".join(f"[{number}] {text}" for number, text in enumerate(parts, 1))
    return [
        PromptMessage(role="system", parts=(ContentPart(text=texts["paste.sort"]),)),
        PromptMessage(role="user", parts=(ContentPart(text=numbered),)),
    ]


@dataclass
class Person:
    name: str
    known_as: list[str] = field(default_factory=list)
    # In the model's own words, one sentence: the card's summary.
    one_line: str = ""
    # The work they come from, for someone who exists in one ("Star Trek:
    # Deep Space Nine"): the storyteller already knows them.
    from_work: str = ""


@dataclass
class PasteSort:
    """Where each paragraph goes (in order, one place a paragraph: a place
    and, for a person's card, whose), and what the model read about the
    story's start. Everything here can be changed before the story is made."""

    places: list[tuple[str, str]]
    people: list[Person] = field(default_factory=list)
    player: str = ""
    title: str = ""
    location: str = ""
    situation: str = ""
    present: list[str] = field(default_factory=list)

    def who(self) -> list[str]:
        return [person.name for person in self.people]


def unsorted(parts: Sequence[str]) -> PasteSort:
    """No model, or a reply that couldn't be read: everything in the world,
    for the author to place by hand."""
    return PasteSort(places=[(WORLD, "") for _ in parts])


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _items(value: object) -> list:
    return value if isinstance(value, list) else []


def _names(value: object) -> list[str]:
    return [name for name in (_text(item) for item in _items(value)) if name]


def _same(one: str, other: str) -> bool:
    return one.casefold() == other.casefold()


def parse_sort(reply: str, count: int) -> PasteSort:
    """The model's reply held to what was asked. A paragraph it left out or
    placed somewhere unknown goes to the world; a person's paragraph names
    someone of the list, or a person is added for the name it gives; the
    player and everyone present are people of the list. Raises ValueError
    for a reply with no JSON object in it, or none that places paragraphs."""
    data = extract_json(reply, dict, "sorted paragraphs")
    if not _items(data.get("paragraphs")):
        raise ValueError("it placed no paragraphs")
    people: list[Person] = []

    def person(name: str) -> Person | None:
        name = name.strip()
        if not name:
            return None
        for known in people:
            if _same(known.name, name) or any(_same(alias, name) for alias in known.known_as):
                return known
        found = Person(name=name)
        people.append(found)
        return found

    for item in _items(data.get("characters")):
        if not isinstance(item, dict) or not _text(item.get("name")):
            continue
        found = person(_text(item.get("name")))
        if found is None:
            continue
        found.known_as = [n for n in _names(item.get("known_as")) if not _same(n, found.name)]
        found.one_line = _text(item.get("one_line")) or found.one_line
        work = _text(item.get("from_an_existing_work"))
        found.from_work = "" if work.casefold() in ("", "null", "none") else work

    places: list[tuple[str, str]] = [(WORLD, "")] * count
    for item in _items(data.get("paragraphs")):
        if not isinstance(item, dict):
            continue
        number = item.get("n")
        if not isinstance(number, int) or not 1 <= number <= count:
            continue
        place = _text(item.get("place")).casefold()
        if place == HEADING:
            place = LEFT_OUT
        if place == CHARACTER:
            found = person(_text(item.get("who")))
            places[number - 1] = (CHARACTER, found.name) if found else (WORLD, "")
        elif place in PLACES:
            places[number - 1] = (place, "")

    player = person(_text(data.get("player")))
    scene = data.get("starting_scene") if isinstance(data.get("starting_scene"), dict) else {}
    present = []
    for name in _names(scene.get("present")):
        found = person(name)
        if found is not None and found.name not in present:
            present.append(found.name)
    if player is not None and player.name not in present:
        present.insert(0, player.name)
    return PasteSort(
        places=places,
        people=people,
        player=player.name if player else "",
        title=_text(data.get("title")),
        location=_text(scene.get("location")),
        situation=_text(scene.get("situation")),
        present=present,
    )


@dataclass
class PastedStory:
    """What the window needs: the story's base, and the author's own opening
    turn to put in the box (never sent for them)."""

    scenario: Scenario
    player_id: str | None
    opening_turn: str


def _joined(parts: Sequence[str], places: Sequence[tuple[str, str]], place: tuple[str, str]) -> str:
    return "\n\n".join(text for text, where in zip(parts, places, strict=True) if where == place)


def scenario_from_paste(parts: Sequence[str], sort: PasteSort, *, title: str = "") -> PastedStory:
    """A new story from the author's paragraphs as `sort` places them.

    The world is the world paragraphs, in order; each person's card holds
    their own paragraphs as its description, their one line as its summary.
    Someone named with no paragraph of their own and not in the first scene
    is a supporting character (they are in the story's people, not its
    cast). Instructions go to the style's notes. The opening is the author's
    turn: the story has no opening of its own, and the window puts the turn
    in the box. Told as any new story is (second person, present tense)."""
    places = list(sort.places)
    if len(places) != len(parts):
        raise ValueError("every paragraph needs a place")
    names = sort.who()
    for place, who in places:
        if place == CHARACTER and who not in names:
            raise ValueError(f"{who or 'someone'} has a paragraph but isn't one of the people")
    own = {name: _joined(parts, places, (CHARACTER, name)) for name in names}
    cast: list[Character] = []
    supporting: list[Character] = []
    by_name: dict[str, Character] = {}
    for person in sort.people:
        character = Character(
            name=person.name,
            aliases=list(person.known_as),
            summary=person.one_line or None,
            full_description=own[person.name] or None,
            canon=person.from_work or None,
        )
        by_name[person.name] = character
        if own[person.name] or person.name in sort.present or person.name == sort.player:
            cast.append(character)
        else:
            supporting.append(character)
    player = by_name.get(sort.player)
    style = new_story_style()
    style.notes = _joined(parts, places, (INSTRUCTIONS, "")) or None
    present = [
        by_name[name].id for name in sort.present if name in by_name and by_name[name] in cast
    ]
    if player is not None and player.id not in present:
        present.insert(0, player.id)
    scenario = Scenario(
        title=title.strip() or sort.title or "A story of my own",
        world_bible=_joined(parts, places, (WORLD, "")) or None,
        starting_scene=SceneState(
            location=sort.location or None,
            situation=sort.situation or None,
            present_character_ids=present,
        ),
        suggested_character_id=player.id if player else None,
        cast=cast,
        supporting=supporting,
        style=style,
    )
    return PastedStory(
        scenario=scenario,
        player_id=player.id if player else None,
        opening_turn=_joined(parts, places, (OPENING, "")),
    )


_FIRST_WORDS = re.compile(r"\S+(?:\s+\S+){0,11}")


def shown(text: str) -> str:
    """A paragraph's first words, for a list that shows many."""
    found = _FIRST_WORDS.match(text)
    head = found.group(0) if found else text
    return head + ("…" if len(head) < len(text) else "")
