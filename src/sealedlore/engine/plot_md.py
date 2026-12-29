"""Plot files: a story, its facts and its events, written as Markdown.

The format is in SampleStories/PLOT_FORMAT.md. It is meant to stay readable
as a document: a few fixed headings and `- key: value` lines carry the
structure, and everything else is prose. Pure: text in, a `Scenario` and a
list of problems out. Nothing is guessed — anything that can't be read is a
problem with its line number, and an error stops the import.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from typing import Literal, get_args

from sealedlore.engine.chronicle import time_of_day_minutes
from sealedlore.engine.part_words import (
    has_placeholders,
    left_plain,
    part_keys,
    parts_held,
    placeholder_problems,
)
from sealedlore.engine.picture_styles import read_style
from sealedlore.engine.plot_lint import NamedIn, gendered_near, hidden_named
from sealedlore.engine.start_reach import (
    StartReport,
    TooTangled,
    start_reports,
    starts_named,
)
from sealedlore.engine.validators import name_forms
from sealedlore.models.character import Character
from sealedlore.models.lore import LoreEntry
from sealedlore.models.node import AgencyMode, ResponseStyle
from sealedlore.models.plot import (
    MINUTES_PER_DAY,
    Assignment,
    Condition,
    ConditionOp,
    EventDef,
    EventKind,
    EventVariant,
    FactDef,
    Pacing,
    PlaceDef,
    Plot,
)
from sealedlore.models.plot_file import plain_location, start_choice
from sealedlore.models.scenario import Scenario
from sealedlore.models.scene import SceneState
from sealedlore.models.story import Perspective, Tone, WorldActivity, new_story_style

PLOT_SUFFIX = ".md"

YES = "yes"
NO = "no"

# Top-level sections, by every name an author is likely to give them.
_SECTIONS = {
    "world": "world",
    "world info": "world",
    "setting": "world",
    "opening": "opening",
    "start": "opening",
    "characters": "characters",
    "cast": "characters",
    "places": "places",
    "lore": "lore",
    "facts": "facts",
    "timeline": "timeline",
    "events": "events",
    "optional events": "events",
    "map": "map",
    # What only the storyteller is told (`Story.storyteller_notes`): prose,
    # never lore. Not a place, never revealed, no keywords.
    "storyteller's notes": "storyteller",
    "storyteller’s notes": "storyteller",
    "notes for the storyteller": "storyteller",
}

_OPENING_FIELDS = {"mode", "location", "time", "situation"}
_CHARACTER_FIELDS = {
    "role",
    "choose",
    "present",
    "aliases",
    "voice",
    "canon",
    "summary",
    "hidden",
    "swap",
    "part",
    "gender",
    "picture",
}
_PLACE_FIELDS = {"keywords", "always", "hidden", "picture"}
# The sections whose headings are names a plot goes by, and what each is.
_NAMED_ITEMS = {
    "characters": "a character's name",
    "places": "a place's title",
    "lore": "a lore entry's title",
}
# The settings that may be given more than once: a line per picture.
PICTURE = "picture"
REPEATED = frozenset({PICTURE})
# What a picture line may name. The app reads these and no others.
PICTURE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif")
_EVENT_FIELDS = {
    "when",
    "pacing",
    "lead_in",
    "aftermath",
    "requires",
    "trigger",
    "tell",
    "sets",
    "offscreen",
    "brings",
    "reveals",
    "must_happen",
    "at",
}
_VARIANT_FIELDS = {
    "requires",
    "trigger",
    "tell",
    "sets",
    "offscreen",
    "brings",
    "reveals",
    "at",
}
_ALL_FIELDS = _OPENING_FIELDS | _CHARACTER_FIELDS | _PLACE_FIELDS | _EVENT_FIELDS

_ROLES = {"player", "storyteller", "supporting", "author"}

_HEADING_START = re.compile(r"(#{1,3})\s+")
# A field's name is words with spaces between them, written so that a run of
# spaces is read once: as `[A-Za-z _-]*?\s*:` the pattern tried every split
# of the run, and a line of 30,000 spaces with no colon took a second. No
# setting's name has a digit, but a fact's may (`_FACT_NAME`).
_FIELD = re.compile(r"^\s*[-*]\s+([A-Za-z][A-Za-z0-9_-]*(?: +[A-Za-z0-9_-]+)*)\s*:\s*(.*)$")
_FACT_NAME = re.compile(r"^[a-z][a-z0-9_]*$")
_MEANING_SEPARATOR = re.compile(r"—|–|(?<=\s)--?(?=\s)")
_WATCH = re.compile(r"\[watch(?:ed)?\]", re.IGNORECASE)

# The most a plot file may hold, far past any an author writes: a file made
# to be slow froze the window as it was read, and the story made of it is
# listed whole on its pages.
PLOT_FILE_MOST = 2 * 1024 * 1024
_ITEMS_MOST = {
    "characters": 1000,
    "places": 5000,
    "lore": 5000,
    "facts": 1000,
    "timeline": 1000,
    "events": 1000,
}
_VARIANTS_MOST = 50
_STARTS_MOST = 50
_PICTURES_MOST = 10_000
# Names or conditions on one line.
_LIST_MOST = 200
# How many problems are listed, and how much is looked through for what is
# only worth a note: names in sentences, characters beside a placeholder,
# letters for hidden names.
_PROBLEMS_MOST = 2000
_LOOKS_MOST = 500_000
_PLAIN_MOST = 500_000
_LETTERS_MOST = 50_000_000
# Words of a location read for the place it names, and letters of a condition
# for the character.
_LOCATION_WORDS = 200
_NAME_LETTERS = 500


def _number(digits: str) -> int | None:
    """A day as a number; None for more digits than any story has days."""
    return int(digits) if len(digits) <= 9 else None


def _heading(line: str) -> tuple[int, str] | None:
    """A heading's level and title: one to three `#`, a space, the title, and
    any closing `#`s left off. Read by hand, as `^(#{1,3})\\s+(.+?)\\s*#*\\s*$`
    read it: that pattern tried every way to share two runs of spaces between
    its parts, and a heading of 6 KB took half a minute."""
    start = _HEADING_START.match(line)
    if start is None or "\n" in line:
        return None
    rest = line[start.end() :]
    if not rest:
        # Nothing but spaces after the `#`s: two or more made an empty title.
        return (len(start.group(1)), "") if start.end() - start.end(1) > 1 else None
    title = rest.rstrip().rstrip("#").rstrip()
    # A title of `#`s alone keeps its first.
    return len(start.group(1)), title or "#"


# Words after which a place is where the scene is measured from, not where
# it is: "on the road to the keep", "a hill above the town".
_NOT_AT = frozenset(
    "from near by outside beyond toward towards to above below off past between north south "
    "east west behind across over under beside around before after".split()
)
# "of" after one of these is a distance or a direction ("five miles south of
# Hellsville"); after anything else it is a part ("the east gate of Hellsville").
_AWAY_OF = frozenset(
    "north south east west northeast northwest southeast southwest mile miles league leagues "
    "day days hour hours short sight outside edge".split()
)
_ARTICLES = frozenset(("the", "a", "an"))


def _plain_words(text: str) -> list[str]:
    return re.findall(r"[\w']+", text.lower().replace("’", "'"))


def starting_place(location: str | None, places: Sequence[tuple[str, Sequence[str]]]) -> str | None:
    """The place (by name) a starting scene's location puts the story at.

    `places`: each place's name and its other names (its keywords). The
    location's first clause is read, and any later clause that is a place's
    name and nothing else ("The barracks, Hollowmouth"). A name that follows
    a word of direction or distance doesn't count: "A seemingly abandoned
    farmhouse, five miles south of Hellsville" is at the farmhouse, "The road
    north of Hellsville" is at no place the plot has, and "The east gate of
    Hellsville" is at Hellsville. Nothing is guessed: with no match the story
    opens nowhere the plot knows, as every story did before. Live, events
    `at:` the place a story opens at never began: no passage named the place
    in so many words, so the plot never knew anyone was there.
    """
    clauses = [c for c in re.split(r"[,;:(]|\s[—–-]\s", location or "") if c.strip()]
    # The places by their words, as a clause says them.
    named: dict[tuple[str, ...], list[str]] = {}
    for name, others in places:
        for form in (name, *others):
            own = tuple(w for w in _plain_words(form) if w not in _ARTICLES)
            if own:
                named.setdefault(own, []).append(name)
    words = tuple(_plain_words(clauses[0])[:_LOCATION_WORDS]) if clauses else ()
    lengths = sorted({len(own) for own in named if len(own) <= len(words)}, reverse=True)
    # The first in the clause, the longest of those there.
    for at in range(len(words)):
        before = [w for w in words[:at] if w not in _ARTICLES]
        last = before[-1] if before else ""
        if last in _NOT_AT or (last == "of" and before[-2:-1] and before[-2] in _AWAY_OF):
            continue
        for length in lengths:
            if at + length <= len(words) and (found := named.get(words[at : at + length])):
                return min(found)
    for clause in clauses[1:]:
        own = tuple(w for w in _plain_words(clause) if w not in _ARTICLES)
        if own in named:
            return named[own][0]
    return None


@dataclass(frozen=True)
class PlotProblem:
    line: int
    message: str
    error: bool = False

    def describe(self) -> str:
        kind = "Error" if self.error else "Note"
        where = f"line {self.line}" if self.line else "file"
        return f"{kind}, {where}: {self.message}"


@dataclass(frozen=True)
class PlotPicture:
    """A `- picture:` line: a file beside the plot file, for a character's
    card or a place's or lore entry's. The parser reads no files; whoever
    imports the plot does (gui/ref_images.load_plot_pictures)."""

    owner_kind: str  # "character", "lore", or "background" (the front matter's)
    owner_id: str
    owner_name: str
    # As written, relative to the plot file's folder, with forward slashes.
    source: str
    caption: str
    line: int
    # A character's picture's labels (engine/looks.py): the look that lasts
    # and the moment's expression or pose.
    look: str = ""
    expression: str = ""


# The labels a picture line may carry after its caption, each after its own
# `|`: `- picture: pictures/john-angry.jpg | look: winter coat | expression: angry`.
PICTURE_LABELS = ("look", "expression")
_PICTURE_LABEL = re.compile(r"^\s*(look|expression)\s*:(.*)$", re.IGNORECASE)


@dataclass(frozen=True)
class PictureLine:
    """A `- picture:` line read: the file, its caption and its labels."""

    source: str
    caption: str
    look: str = ""
    expression: str = ""
    # Labels named a second time on the line; the first stands.
    repeated: tuple[str, ...] = ()


def picture_line(value: str) -> PictureLine:
    """`pictures/john.png | front view | look: armour | expression: angry`.
    Shared by the importer and the editor's reader, so the two read a line
    the same way. Any part after the file that isn't a label is the caption,
    as it always was (a caption may hold a `|` of its own)."""
    source, _, rest = value.partition("|")
    caption: list[str] = []
    labels: dict[str, str] = {}
    repeated: list[str] = []
    for part in rest.split("|") if rest else []:
        match = _PICTURE_LABEL.match(part)
        if match is None:
            caption.append(part)
        elif (key := match.group(1).lower()) in labels:
            repeated.append(key)
        else:
            labels[key] = " ".join(match.group(2).split())
    return PictureLine(
        source.strip().replace("\\", "/"),
        "|".join(caption).strip(),
        labels.get("look", ""),
        labels.get("expression", ""),
        tuple(repeated),
    )


def picture_parts(value: str) -> tuple[str, str]:
    """`pictures/john.png | front view` as (path, caption)."""
    line = picture_line(value)
    return line.source, line.caption


def picture_problem(source: str) -> str | None:
    """Why a picture's path can't be used, or None. A plot file may come from
    someone else: a path must stay inside the folder the file is in."""
    parts = source.split("/")
    if not source:
        return "`picture` needs a file: `- picture: pictures/name.png | what it shows`."
    if source.startswith(("/", "~")) or ":" in source or ".." in parts or "" in parts:
        return (
            f"The picture “{source}” must be a file in the plot file's own folder or one "
            "inside it, written from there (pictures/name.png)."
        )
    if not source.lower().endswith(PICTURE_SUFFIXES):
        return f"“{source}” isn't a picture the app reads ({', '.join(PICTURE_SUFFIXES)})."
    return None


@dataclass
class ParsedPlotFile:
    scenario: Scenario
    problems: list[PlotProblem] = field(default_factory=list)
    pictures: list[PlotPicture] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not any(problem.error for problem in self.problems)


@dataclass
class _Block:
    level: int
    title: str
    line: int
    # (line number, text) for the lines directly under the heading, before
    # any sub-heading.
    lines: list[tuple[int, str]] = field(default_factory=list)
    children: list[_Block] = field(default_factory=list)

    def text(self) -> str:
        """Everything under the heading, sub-headings included, as written."""
        parts = [_unescaped(text) for _, text in self.lines]
        for child in self.children:
            parts.append(f"{'#' * child.level} {child.title}")
            parts.append(child.text())
        return _joined([(0, part) for part in parts])


def _paragraphs(block: _Block) -> list[tuple[int, str]]:
    """A section's text as paragraphs, each with the line it begins on; a
    list item (`- …`) is a paragraph of its own."""
    found: list[tuple[int, str]] = []
    current: list[str] = []
    start = 0

    def close() -> None:
        if current:
            found.append((start, " ".join(current)))
            current.clear()

    def walk(part: _Block) -> None:
        nonlocal start
        for line, text in part.lines:
            stripped = text.strip()
            if not stripped or stripped.startswith("- "):
                close()
            if not stripped:
                continue
            if not current:
                start = line
            current.append(stripped)
        close()
        for child in part.children:
            walk(child)

    walk(block)
    return found


def _clip(sentence: str, most: int = 90) -> str:
    return sentence if len(sentence) <= most else sentence[: most - 1].rstrip() + "…"


@dataclass
class _Fields:
    values: dict[str, tuple[int, str]]
    prose: str
    # Every `- picture:` line, in order: (line number, value).
    pictures: list[tuple[int, str]] = field(default_factory=list)
    # Every line of each setting that may be given more than once (`REPEATED`).
    repeated: dict[str, list[tuple[int, str]]] = field(default_factory=dict)


def _norm(value: str) -> str:
    return " ".join(value.strip().lower().split())


def _key(raw: str) -> str:
    return re.sub(r"[\s-]+", "_", raw.strip().lower())


def _slug(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_") or "event"


# A line that starts its own line in Markdown: a list item, a heading, a
# quote, a table row or a fence.
_OWN_LINE = re.compile(r"\s*(?:[-*+]\s|\d+[.)]\s|#|>|\||```|~~~)")


# A backslash before what would otherwise be a heading, a fence or a setting:
# the line is text, less that backslash, as in Markdown. The plot editor
# writes them (engine/plot_file.py `_Writer.prose`).
_ESCAPED = re.compile(r"^(\s*)\\(\\*(?:#{1,3}(?:\s|$)|```|[-*]\s))")


def _unescaped(line: str) -> str:
    return _ESCAPED.sub(r"\1\2", line)


def _prose(lines: list[tuple[int, str]]) -> str:
    """The prose of an item: `_joined`, its escaped lines as they read."""
    return _joined([(number, _unescaped(line)) for number, line in lines])


def _joined(lines: list[tuple[int, str]]) -> str:
    """The prose as Markdown reads it: a line wrapped in the file joins the
    line before it, and a blank line starts a paragraph. Kept as wrapped,
    the samples' cards showed their file's line breaks in the Cast page's
    fields (Oct 18 2026). A list item, a heading or a quote keeps its line,
    and so does a line after one ending in two spaces (a hard break).

    Each line out is kept as its pieces and joined once: joined as each
    line came, a long paragraph was copied whole for every line of it."""
    out: list[list[str]] = []  # each line out, as the lines it joins
    broken = False  # the line before ended in a hard break
    for _, raw in lines:
        line = raw.rstrip()
        if (
            line
            and out
            and out[-1][0]
            and not broken
            and not _OWN_LINE.match(line)
            and not out[-1][0].lstrip().startswith("#")
        ):
            out[-1].append(line.strip())
        else:
            out.append([line])
        broken = raw.endswith("  ")
    text = "\n".join(" ".join(pieces) for pieces in out)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def fact_parts(rest: str) -> tuple[str, list[str], bool, str]:
    """The pieces of a fact line after its name: `initial (values) [watch] — meaning`.
    Read in one pass each: with the spaces round a mark in its pattern, and
    the values found from every bracket, a line of 39 KB took ten seconds."""
    pieces = [piece.strip() for piece in _WATCH.split(rest)]
    watched = len(pieces) > 1
    parts = _MEANING_SEPARATOR.split(" ".join(pieces).strip(), maxsplit=1)
    head, meaning = parts[0].strip(), (parts[1].strip() if len(parts) > 1 else "")
    values: list[str] = []
    if head.endswith(")"):
        # The brackets at its end: from the first "(" after any other ")".
        start = head.find("(", head.rfind(")", 0, len(head) - 1) + 1)
        if start >= 0:
            values = [_norm(value) for value in re.split(r"[|,]", head[start + 1 : -1])]
            values = [value for value in values if value]
            head = head[:start].strip()
    return _norm(head), values, watched, meaning


@dataclass(frozen=True)
class Clause:
    """One condition as written, before anything is looked up.

    `reference` is the place, the event or the fact it names; `who` the
    character whose place is meant, when one is named.
    """

    kind: Literal["fact", "at", "visited", "happened"]
    negated: bool = False
    reference: str = ""
    value: str = ""
    who: str = ""


# (From the first of a run of spaces: looked for from each, a long run was
# read again and again.)
_WHO_SUFFIX = re.compile(
    r"(?<!\s)\s+(?:(?:is\s+)?(?:not\s+|never\s+)?(?:at|has\s+visited|visited))\b",
    re.IGNORECASE,
)
_AT = re.compile(r"at\s*(!=|=|\bis not\b|\bisn't\b|\bis\b)\s*(.+)", re.IGNORECASE)
# A fact that happens to be called `visited` ("visited = yes") is a fact.
_BARE_AT = re.compile(r"(not\s+)?at\s+(?![=!]|is\b)(.+)", re.IGNORECASE)
_VISITED = re.compile(r"(not\s+|never\s+)?(?:has\s+)?visited\s+(?![=!]|is\b)(.+)", re.IGNORECASE)
# The two below are looked for from the left and their names checked by hand
# (`_happened`, `_comparison`). Each was one pattern with a lazy name before
# `\s+`, which read a run of spaces again from every place in it: a
# `requires:` line of 30,000 spaces took 37 seconds.
_HAPPENED = re.compile(
    r"\s(has not happened|hasn['’]t happened|not happened|has happened|happened)\Z",
    re.IGNORECASE,
)
_OPERATOR_AT = re.compile(r"!=|=|\bis not\b|\bisn't\b|\bis\b")
_OPERATOR = re.compile(r"(!=|=|\bis not\b|\bisn't\b|\bis\b)\s*(.+)")
_COMPARED = re.compile(r"[A-Za-z][\w ]*")
_NEGATED_FLAG = re.compile(r"not\s+([A-Za-z][\w]*)", re.IGNORECASE)
_FLAG = re.compile(r"[A-Za-z][\w]*")


def split_clauses(text: str) -> list[str]:
    """The conditions in a `requires:` line, as written."""
    return [
        clause.strip()
        for clause in re.split(r",|\band\b|;", text, flags=re.IGNORECASE)
        if clause.strip()
    ]


def _happened(clause: str) -> tuple[str, str] | None:
    """The event and the words after it in `<event> has happened`: the longest
    such ending, with a name of at least a character before it."""
    found = _HAPPENED.search(clause, 1)
    if found is None:
        return None
    name = clause[: found.start()]
    if "\n" in clause[: max(len(name.rstrip()), 1)]:
        return None
    return name, found.group(1)


def _comparison(clause: str) -> tuple[str, str, str] | None:
    """The name, the operator and the value in `<fact> = <value>`: the first
    operator with a value after it, and before it a name of letters, digits
    and spaces."""
    at = 1
    while (found := _OPERATOR_AT.search(clause, at)) is not None:
        start = found.start()
        if not _COMPARED.fullmatch(clause[:start].rstrip()):
            return None
        if (rest := _OPERATOR.fullmatch(clause, start)) is not None:
            return clause[:start], rest.group(1), rest.group(2)
        at = start + 1
    return None


def read_clause(clause: str, names: Collection[str]) -> Clause | None:
    """Read one condition. `names` are the characters a place test can be about,
    as they may be written (a name or an alias, `_norm`alised): `John at = The
    Beacon`."""
    who = ""
    for found in reversed(list(_WHO_SUFFIX.finditer(clause, 0, _NAME_LETTERS)) if names else []):
        name = _norm(clause[: found.start()])
        if name in names:
            who = name
            clause = re.sub(r"^\s+(?:is\s+)?", "", clause[found.start() :])
            break
    if at := _AT.fullmatch(clause):
        negated = at.group(1).strip().lower() not in ("=", "is")
        return Clause("at", negated, at.group(2).strip(), who=who)
    if bare_at := _BARE_AT.fullmatch(clause):
        return Clause("at", bool(bare_at.group(1)), bare_at.group(2).strip(), who=who)
    if visited := _VISITED.fullmatch(clause):
        return Clause("visited", bool(visited.group(1)), visited.group(2).strip(), who=who)
    if who:
        return None
    if happened := _happened(clause):
        # "hasn't happened" has no "not" in it.
        negated = bool(re.search(r"not|n['’]t", happened[1], re.IGNORECASE))
        return Clause("happened", negated, happened[0].strip())
    if match := _comparison(clause):
        negated = match[1].strip() not in ("=", "is")
        return Clause("fact", negated, _key(match[0]), _norm(match[2]))
    if negated_flag := _NEGATED_FLAG.fullmatch(clause):
        return Clause("fact", False, _key(negated_flag.group(1)), NO)
    if _FLAG.fullmatch(clause):
        return Clause("fact", False, _key(clause), YES)
    return None


def _comment_spans(text: str) -> list[tuple[int, int]]:
    """Where each `<!-- … -->` is, as (start, end), as a lazy `<!--.*?-->`
    finds them, in one pass. The pattern looked for an end from every
    `<!--`, each to the end of the text when none closed: a plot file of
    unclosed comments took 31 seconds at 270 KB. Once one `<!--` has no end,
    no later one has either."""
    spans: list[tuple[int, int]] = []
    at = 0
    while (start := text.find("<!--", at)) >= 0:
        end = text.find("-->", start + 4)
        if end < 0:
            break
        spans.append((start, end + 3))
        at = end + 3
    return spans


# What would begin or end a comment, in text that is no comment (or in one):
# with a backslash in it, one fewer than written.
_OPENS_COMMENT = re.compile(r"<\\(\\*)!--")
_ENDS_COMMENT = re.compile(r"--\\(\\*)>")


def _comments(text: str) -> list[str]:
    """Each comment's words, as written."""
    return [
        _ENDS_COMMENT.sub(r"--\1>", text[start + 4 : end - 3])
        for start, end in _comment_spans(text)
    ]


def _strip_comments(text: str) -> str:
    # Comments are the author's notes to themselves. Kept line for line so
    # problems still point at the right place.
    parts: list[str] = []
    at = 0
    for start, end in _comment_spans(text):
        parts += [text[at:start], "\n" * text.count("\n", start, end)]
        at = end
    parts.append(text[at:])
    return "".join(parts)


def _in_circles(needs: dict[str, set[str]]) -> dict[str, str]:
    """Each event's circle: the events it needs, in however many steps, that
    need it too (itself alone when there are none), by one of theirs. In one
    pass each way over what needs what."""
    order: list[str] = []
    seen: set[str] = set()
    for start in needs:
        if start in seen:
            continue
        seen.add(start)
        walk = [(start, iter(needs[start]))]
        while walk:
            at, rest = walk[-1]
            following = next((n for n in rest if n in needs and n not in seen), None)
            if following is None:
                order.append(at)
                walk.pop()
            else:
                seen.add(following)
                walk.append((following, iter(needs[following])))
    needed_by: dict[str, list[str]] = {event_id: [] for event_id in needs}
    for event_id, others in needs.items():
        for other in others & needs.keys():
            needed_by[other].append(event_id)
    circle: dict[str, str] = {}
    for root in reversed(order):
        todo = [root] if root not in circle else []
        while todo:
            at = todo.pop()
            if at not in circle:
                circle[at] = root
                todo += needed_by[at]
    return {event_id: circle[event_id] for event_id in needs}


class _Parser:
    def __init__(self, text: str, fallback_title: str) -> None:
        text = _strip_comments(text.replace("\r\n", "\n"))
        self.text = _OPENS_COMMENT.sub(r"<\1!--", text)
        self.fallback_title = fallback_title
        self.problems: list[PlotProblem] = []
        self.notes = self.errors = 0
        # Filled as the sections are read, for conditions and `brings`.
        self.people: dict[str, str] = {}
        self.place_entries: dict[str, LoreEntry] = {}
        # The Opening's `location: one of …`: its line and the names given.
        self.start_names: tuple[int, list[str]] | None = None
        # Places and lore both: anything `reveals:` can name.
        self.lore_entries: dict[str, LoreEntry] = {}
        self.pictures: list[PlotPicture] = []
        # Each event's heading line, for problems found across events.
        self.event_lines: dict[str, int] = {}

    def note(self, line: int, message: str) -> None:
        self.notes += 1
        if self.notes == _PROBLEMS_MOST:
            line, message = 0, "There are more notes than are listed here."
        if self.notes <= _PROBLEMS_MOST:
            self.problems.append(PlotProblem(line, message))

    def error(self, line: int, message: str) -> None:
        self.errors += 1
        if self.errors <= _PROBLEMS_MOST:
            self.problems.append(PlotProblem(line, message, error=True))

    def held(self, name: str, block: _Block) -> _Block:
        """A section with no more items than a plot file may hold: an error
        says so, and the rest is left."""
        most = _ITEMS_MOST.get(name)
        if most is None:
            return block
        items = [line for line, text in block.lines if text.strip()] if name == "facts" else []
        items = items or [child.line for child in block.children]
        if len(items) > most:
            self.error(
                items[most],
                f"“# {block.title}” has {len(items):,} items: a plot file holds {most:,} at most.",
            )
            if name == "facts":
                block.lines = [(line, text) for line, text in block.lines if line < items[most]]
            block.children = block.children[:most]
        for child in block.children:
            if name in ("timeline", "events") and len(child.children) > _VARIANTS_MOST:
                self.error(
                    child.line,
                    f"“{child.title}” has {len(child.children):,} ways to go: an event has "
                    f"{_VARIANTS_MOST} at most.",
                )
                child.children = child.children[:_VARIANTS_MOST]
        return block

    def listed(self, line: int, text: str, what: str, breaks: str = ",") -> list[str]:
        """The names on a line, no more than a line may have."""
        names = [name.strip() for name in re.split(breaks, text, maxsplit=_LIST_MOST)]
        if len(names) > _LIST_MOST:
            self.error(line, f"{what} has more than {_LIST_MOST} on one line.")
            del names[_LIST_MOST:]
        return [name for name in names if name]

    # --- structure -------------------------------------------------------------

    def front_matter(self, lines: list[str]) -> tuple[dict[str, tuple[int, str]], int]:
        """`---` … `---` at the top: `key: value` lines. Returns where the body starts."""
        index = 0
        while index < len(lines) and not lines[index].strip():
            index += 1
        if index >= len(lines) or lines[index].strip() != "---":
            return {}, 0
        values: dict[str, tuple[int, str]] = {}
        for end in range(index + 1, len(lines)):
            line = lines[end]
            if line.strip() == "---":
                return values, end + 1
            if not line.strip():
                continue
            key, colon, value = line.partition(":")
            if not colon:
                self.note(end + 1, f"Not a `key: value` line, so it was ignored: {line.strip()}")
                continue
            values[_key(key)] = (end + 1, value.strip())
        self.error(index + 1, "The `---` block at the top is never closed.")
        return values, len(lines)

    def blocks(self, lines: list[str], start: int) -> list[_Block]:
        top: list[_Block] = []
        stack: list[_Block] = []
        loose: list[tuple[int, str]] = []
        in_fence = False
        for index in range(start, len(lines)):
            number, line = index + 1, lines[index]
            if line.lstrip().startswith("```"):
                in_fence = not in_fence
            match = None if in_fence else _heading(line)
            if match:
                block = _Block(match[0], match[1], number)
                while stack and stack[-1].level >= block.level:
                    stack.pop()
                if stack:
                    stack[-1].children.append(block)
                elif block.level == 1:
                    top.append(block)
                else:
                    self.note(number, f"“{block.title}” comes before any `#` section; ignored.")
                    continue
                stack.append(block)
            elif stack:
                stack[-1].lines.append((number, line))
            elif line.strip():
                loose.append((number, line))
        if loose:
            self.note(loose[0][0], "Text before the first `#` section is ignored.")
        return top

    def fields(self, block: _Block, known: set[str]) -> _Fields:
        """The `- key: value` lines straight after a heading, and the prose after them.

        Only a run of known keys counts, so a bullet list in a description
        ("- Strength: legendary") stays prose. A key that belongs somewhere
        else in the format is pointed out, since it is almost certainly a
        field in the wrong place.
        """
        # Each value as its lines, joined once at the end.
        values: dict[str, tuple[int, list[str]]] = {}
        repeated: dict[str, list[tuple[int, list[str]]]] = {PICTURE: []}
        lines = block.lines
        index = 0
        current: str | None = None
        held: list[str] = []
        while index < len(lines):
            number, line = lines[index]
            match = _FIELD.match(line)
            if match and _key(match.group(1)) in known:
                current = _key(match.group(1))
                held = [match.group(2).strip()]
                if current in REPEATED:
                    repeated.setdefault(current, []).append((number, held))
                    index += 1
                    continue
                if current in values:
                    self.note(number, f"`{current}` is given twice; the later one is used.")
                values[current] = (number, held)
            elif match and _key(match.group(1)) in _ALL_FIELDS:
                self.note(
                    number,
                    f"`{_key(match.group(1))}` isn't used under “{block.title}”, "
                    "so it was kept as prose.",
                )
                break
            elif current is not None and line.startswith(("  ", "\t")) and line.strip():
                # An indented line continues the field above it.
                held.append(line.strip())
            elif not line.strip():
                # Blank lines inside the run are fine; the run ends at prose.
                while index < len(lines) and not lines[index][1].strip():
                    index += 1
                next_match = _FIELD.match(lines[index][1]) if index < len(lines) else None
                if not (next_match and _key(next_match.group(1)) in known):
                    break
                continue
            else:
                break
            index += 1
        said = {
            key: [(number, " ".join(value).strip()) for number, value in found]
            for key, found in repeated.items()
        }
        return _Fields(
            {key: (number, " ".join(value).strip()) for key, (number, value) in values.items()},
            _prose(lines[index:]),
            said[PICTURE],
            said,
        )

    def body(self, block: _Block, known: set[str]) -> _Fields:
        """`fields`, with any sub-headings under the item kept in its prose.

        A `### Skills` list inside a character's description is part of the
        description; only events have sub-headings of their own.
        """
        found = self.fields(block, known)
        parts = [found.prose] if found.prose else []
        for child in block.children:
            parts.append(f"{'#' * child.level} {child.title}")
            if text := child.text():
                parts.append(text)
        return _Fields(found.values, "\n\n".join(parts), found.pictures, found.repeated)

    def keep_pictures(self, found: _Fields, kind: str, owner_id: str, name: str) -> None:
        """Note an item's picture lines for whoever imports the file."""
        for line, value in found.pictures:
            if len(self.pictures) >= _PICTURES_MOST:
                self.error(line, f"A plot file has {_PICTURES_MOST:,} pictures at most.")
                return
            read = picture_line(value)
            problem = picture_problem(read.source)
            if problem:
                self.error(line, problem)
                continue
            look, expression = read.look, read.expression
            for label in read.repeated:
                self.note(line, f"The picture line names its {label} twice; the first is kept.")
            if (look or expression) and kind != "character":
                self.note(
                    line,
                    "Only a character's pictures have a look and an expression; "
                    f"left off {name}'s picture.",
                )
                look = expression = ""
            self.pictures.append(
                PlotPicture(kind, owner_id, name, read.source, read.caption, line, look, expression)
            )

    # --- values -----------------------------------------------------------------

    def swap(self, line: int, value: str) -> tuple[bool, bool]:
        """`swap:` as (swappable, the player fills the part): yes, no, or ask."""
        lowered = _norm(value)
        if lowered == "ask":
            return True, True
        if lowered in ("yes", "true", "y", "on"):
            return True, False
        if lowered in ("no", "false", "n", "off", ""):
            return False, False
        self.error(line, f"`swap` should be yes, no or ask, not “{value}”.")
        return False, False

    def flag(self, line: int, value: str, what: str) -> bool:
        lowered = _norm(value)
        if lowered in ("yes", "true", "y", "on"):
            return True
        if lowered in ("no", "false", "n", "off", ""):
            return False
        self.error(line, f"`{what}` should be yes or no, not “{value}”.")
        return False

    def clock(self, line: int, value: str) -> int | None:
        """ "day 3, 16:00", "day 3", or "16:00" (on day 1), as minutes from day 1, 00:00."""
        text = _norm(value)
        day_match = re.search(r"day\s*(\d+)", text)
        time_match = re.search(r"(\d{1,2})[:.](\d{2})", text)
        if not day_match and not time_match:
            self.error(line, f"Can't read the time “{value}”; write e.g. “day 1, 16:00”.")
            return None
        day = _number(day_match.group(1)) if day_match else 1
        hours, minutes = (
            (int(time_match.group(1)), int(time_match.group(2))) if time_match else (0, 0)
        )
        if day is None or day < 1 or hours > 23 or minutes > 59:
            self.error(line, f"“{value}” isn't a time on the story's clock.")
            return None
        return (day - 1) * MINUTES_PER_DAY + hours * 60 + minutes

    def window(self, line: int, value: str) -> tuple[int, int] | None:
        text = _norm(value)
        match = re.fullmatch(r"days?\s*(\d+)\s*(?:-|–|—|to)\s*(?:day\s*)?(\d+)", text)
        if match:
            first, last = _number(match.group(1)), _number(match.group(2))
        elif single := re.fullmatch(r"days?\s*(\d+)", text):
            first = last = _number(single.group(1))
        else:
            self.error(line, f"Can't read the days “{value}”; write e.g. “day 30–50”.")
            return None
        if first is None or last is None or first < 1 or last < first:
            self.error(line, f"“{value}” isn't a range of days.")
            return None
        return first, last

    def pacing(self, line: int, value: str) -> Pacing:
        text = _norm(value)
        if text in ("quiet", "quiet moment", "lull", "at a lull", "a quiet moment"):
            return "quiet"
        if text in ("any", "any time", "anytime", "immediately", "at once", "whenever"):
            return "any"
        self.error(line, f"`pacing` is “quiet moment” or “any time”, not “{value}”.")
        return "quiet"

    # --- sections ----------------------------------------------------------------

    def facts(self, block: _Block | None) -> list[FactDef]:
        if block is None:
            return []
        facts: list[FactDef] = []
        for number, line in block.lines:
            match = _FIELD.match(line)
            if not match:
                if line.strip():
                    self.note(
                        number,
                        f"Not a fact, so it was skipped: {_clip(line.strip())} (a fact is "
                        "`- name: value — what it means`, on one line).",
                    )
                continue
            name = _key(match.group(1))
            if not _FACT_NAME.match(name):
                self.error(number, f"“{match.group(1)}” can't be a fact name: letters, digits, _.")
                continue
            if any(fact.name == name for fact in facts):
                self.error(number, f"The fact `{name}` is defined twice.")
                continue
            initial, values, watched, meaning = fact_parts(match.group(2))
            if not initial:
                self.error(number, f"`{name}` needs a starting value: `- {name}: no — …`.")
                continue
            if has_placeholders(" ".join((initial, *values))):
                self.note(number, f"A placeholder in the values of `{name}` isn't filled in.")
            if not values and initial in (YES, NO):
                values = [YES, NO]
            if values and initial not in values:
                self.error(
                    number, f"`{name}` starts as “{initial}”, which isn't one of its values."
                )
                continue
            if not meaning and watched:
                self.note(
                    number, f"`{name}` has no meaning line; the read that keeps it needs one."
                )
            facts.append(
                FactDef(name=name, initial=initial, meaning=meaning, values=values, watched=watched)
            )
        return facts

    def conditions(
        self, line: int, text: str, facts: dict[str, FactDef], events: dict[str, str]
    ) -> list[Condition]:
        conditions: list[Condition] = []
        clauses = split_clauses(text)
        if len(clauses) > _LIST_MOST:
            self.error(line, f"`requires` has more than {_LIST_MOST} conditions on one line.")
            return []
        for clause in clauses:
            condition = self.condition(line, clause, facts, events)
            if condition is not None:
                conditions.append(condition)
        return conditions

    def place_name(self, line: int, reference: str) -> str | None:
        entry = self.place_entries.get(_norm(reference))
        if entry is None:
            self.error(line, f"No place called “{reference.strip()}” (the Places section).")
            return None
        return entry.title

    def condition(
        self, line: int, clause: str, facts: dict[str, FactDef], events: dict[str, str]
    ) -> Condition | None:
        found = read_clause(clause, self.people)
        if found is None:
            self.error(line, f"Can't read the condition “{clause}”; write `fact = value`.")
            return None
        op: ConditionOp = "!=" if found.negated else "="
        if found.kind in ("at", "visited"):
            name = self.place_name(line, found.reference)
            if name is None:
                return None
            who = self.people[_norm(found.who)] if found.who else None
            return Condition(place=name, place_test=found.kind, op=op, who=who)
        if found.kind == "happened":
            reference = found.reference
            event_id = events.get(_norm(reference)) or events.get(_slug(reference))
            if event_id is None:
                self.error(line, f"No event called “{reference}”.")
                return None
            return Condition(event_id=event_id, happened=not found.negated)
        name, value = found.reference, found.value
        fact = facts.get(name)
        if fact is None:
            self.error(line, f"No fact called `{name}` (the Facts section defines them).")
            return None
        if fact.values and value not in fact.values:
            self.error(
                line, f"`{name}` can't be “{value}”; it is one of: {', '.join(fact.values)}."
            )
            return None
        return Condition(fact=name, op=op, value=value)

    def assignments(self, line: int, text: str, facts: dict[str, FactDef]) -> list[Assignment]:
        assignments: list[Assignment] = []
        for clause in self.listed(line, text, "`sets`", ",|;"):
            name, equals, value = clause.partition("=")
            name, value = _key(name), _norm(value)
            if not equals or not value:
                self.error(line, f"Can't read “{clause}”; `sets` takes `fact = value`.")
                continue
            fact = facts.get(name)
            if fact is None:
                self.error(line, f"No fact called `{name}` (the Facts section defines them).")
                continue
            if fact.values and value not in fact.values:
                self.error(
                    line, f"`{name}` can't be “{value}”; it is one of: {', '.join(fact.values)}."
                )
                continue
            assignments.append(Assignment(fact=name, value=value))
        return assignments

    def brought(self, values: dict[str, tuple[int, str]]) -> tuple[list[str], list[str]]:
        """`brings:` characters and `reveals:` places, as ids."""
        brings: list[str] = []
        reveals: list[str] = []
        if "brings" in values:
            line, text = values["brings"]
            for name in self.listed(line, text, "`brings`"):
                character_id = self.people.get(_norm(name))
                if character_id is None:
                    self.error(line, f"`brings` names “{name}”, who isn't in the Characters.")
                else:
                    brings.append(character_id)
        if "reveals" in values:
            line, text = values["reveals"]
            for name in self.listed(line, text, "`reveals`"):
                entry = self.lore_entries.get(_norm(name))
                if entry is None:
                    self.error(
                        line, f"`reveals` names “{name}”, which isn't in the Places or Lore."
                    )
                else:
                    reveals.append(entry.id)
        return brings, reveals

    def events(
        self, block: _Block | None, kind: EventKind, facts: dict[str, FactDef], ids: dict[str, str]
    ) -> list[EventDef]:
        if block is None:
            return []
        events: list[EventDef] = []
        for child in block.children:
            parsed = self.event(child, kind, facts, ids)
            if parsed is not None:
                events.append(parsed)
                self.event_lines[parsed.id] = child.line
        if block.lines and _prose(block.lines):
            self.note(block.line, f"Text directly under “# {block.title}” is ignored.")
        return events

    def event(
        self, block: _Block, kind: EventKind, facts: dict[str, FactDef], ids: dict[str, str]
    ) -> EventDef | None:
        found = self.fields(block, _EVENT_FIELDS)
        values = found.values
        event_id = ids[_norm(block.title)]

        def get(key: str) -> tuple[int, str]:
            return values.get(key, (block.line, ""))

        window = self.window(*get("when")) if "when" in values else None
        if kind == "timed" and window is None and "when" not in values:
            self.error(block.line, f"“{block.title}” is on the timeline but has no `when`.")
        shared_sets = self.assignments(*get("sets"), facts) if "sets" in values else []
        shared_offscreen = (
            self.flag(*get("offscreen"), "offscreen") if "offscreen" in values else None
        )
        tell = "\n\n".join(part for part in (get("tell")[1], found.prose) if part)

        variants: list[EventVariant] = []
        for child in block.children:
            if child.level != 3:
                continue
            variant_fields = self.fields(child, _VARIANT_FIELDS)
            variant = self.variant(child.title, variant_fields, child.line, facts, ids)
            # What the event sets, every way it goes; a variant's own value
            # for the same fact wins.
            own = {assignment.fact for assignment in variant.sets}
            variant.sets = [a for a in shared_sets if a.fact not in own] + variant.sets
            if "offscreen" not in variant_fields.values and shared_offscreen is not None:
                variant.offscreen = shared_offscreen
            variants.append(variant)
        if not variants:
            variants = [
                EventVariant(sets=shared_sets, offscreen=bool(shared_offscreen)),
            ]

        if not tell and not any(variant.tell for variant in variants):
            if not all(variant.offscreen for variant in variants):
                self.note(block.line, f"“{block.title}” has nothing to tell the storyteller.")
        brings, reveals = self.brought(values)
        must_happen = None
        if "must_happen" in values:
            must_happen = self.flag(*get("must_happen"), "must happen")
            if kind != "timed":
                self.note(get("must_happen")[0], "`must happen` is for timeline events only.")

        return EventDef(
            id=event_id,
            title=block.title,
            kind=kind,
            window=window,
            pacing=self.pacing(*get("pacing")) if "pacing" in values else "quiet",
            lead_in=self.flag(*get("lead_in"), "lead-in") if "lead_in" in values else False,
            requires=(
                self.conditions(*get("requires"), facts, ids) if "requires" in values else []
            ),
            trigger=get("trigger")[1],
            tell=tell,
            aftermath=get("aftermath")[1],
            variants=variants,
            must_happen=must_happen,
            brings=brings,
            reveals=reveals,
            place=self.place_name(*get("at")) if "at" in values else None,
        )

    def variant(
        self, title: str, found: _Fields, line: int, facts: dict[str, FactDef], ids: dict[str, str]
    ) -> EventVariant:
        values = found.values

        def get(key: str) -> tuple[int, str]:
            return values.get(key, (line, ""))

        brings, reveals = self.brought(values)
        return EventVariant(
            title=title,
            brings=brings,
            reveals=reveals,
            place=self.place_name(*get("at")) if "at" in values else None,
            requires=self.conditions(*get("requires"), facts, ids) if "requires" in values else [],
            trigger=get("trigger")[1],
            tell="\n\n".join(part for part in (get("tell")[1], found.prose) if part),
            sets=self.assignments(*get("sets"), facts) if "sets" in values else [],
            offscreen=self.flag(*get("offscreen"), "offscreen") if "offscreen" in values else False,
        )

    def event_ids(self, blocks: list[_Block | None]) -> dict[str, str]:
        """Every event's id, by its title and by its id, before any is parsed.

        Conditions can name an event defined further down.
        """
        ids: dict[str, str] = {}
        taken: set[str] = set()
        for block in blocks:
            if block is None:
                continue
            for child in block.children:
                slug = base = _slug(child.title)
                suffix = 2
                while slug in taken:
                    slug = f"{base}_{suffix}"
                    suffix += 1
                if slug != base:
                    self.note(child.line, f"Two events are called “{child.title}”.")
                taken.add(slug)
                ids.setdefault(_norm(child.title), slug)
                ids.setdefault(slug, slug)
        return ids

    def characters(
        self, block: _Block | None, scene: SceneState
    ) -> tuple[list[Character], list[Character], list[str]]:
        cast: list[Character] = []
        supporting: list[Character] = []
        choose: list[str] = []
        if block is None:
            return cast, supporting, choose
        named: set[str] = set()
        for child in block.children:
            found = self.body(child, _CHARACTER_FIELDS)
            values = found.values
            role_line, role = values.get("role", (child.line, "storyteller"))
            role = _norm(role)
            if role not in _ROLES:
                self.error(
                    role_line, f"`role` is one of {', '.join(sorted(_ROLES))}, not “{role}”."
                )
                role = "storyteller"
            prose = found.prose
            summary = values.get("summary", (0, ""))[1] or _first_sentence(prose)
            character = Character(
                name=child.title,
                aliases=self.listed(*values.get("aliases", (0, "")), "`aliases`"),
                summary=summary or None,
                full_description=prose or None,
                voice_notes=values.get("voice", (0, ""))[1] or None,
                canon=values.get("canon", (0, ""))[1] or None,
                is_player_available=role in ("player", "author"),
                author_only=role == "author",
            )
            chooses = False
            if "choose" in values:
                line, value = values["choose"]
                if _norm(value) not in ("start", "at start", "one", "yes"):
                    self.error(line, f"`choose` takes “start”, not “{value}”.")
                elif role not in ("player", "author"):
                    self.error(line, f"{child.title} can't be chosen at the start: not a player.")
                else:
                    chooses = True
            present = self.flag(*values["present"], "present") if "present" in values else False
            if "hidden" in values:
                character.plot_hidden = self.flag(*values["hidden"], "hidden")
                if character.plot_hidden and (present or chooses):
                    self.error(
                        values["hidden"][0],
                        f"{child.title} is hidden until an event brings them in, so can't be "
                        "in the opening scene or chosen at the start.",
                    )
            if "swap" in values:
                line, said = values["swap"]
                character.swappable, character.player_fills = self.swap(line, said)
            part = values.get("part", (0, ""))[1].strip()
            if part:
                character.part = part
                if not character.swaps(supporting=role == "supporting"):
                    self.note(
                        values["part"][0],
                        f"{child.title} has a part but can't be swapped (`swap: yes` lets "
                        "the player swap them): nobody sees it.",
                    )
            if "gender" in values:
                line, said = values["gender"]
                gender = said.strip().casefold()
                if gender in ("male", "female"):
                    character.gender = gender  # type: ignore[assignment]
                else:
                    self.error(line, f"`gender` is male or female, not “{said.strip()}”.")
            self.keep_pictures(found, "character", character.id, character.name)
            if _norm(character.name) in named:
                # Said as events are: everything that names them takes the
                # later one (the plot editor shows it against the card).
                self.note(
                    child.line,
                    f"Two characters are called “{child.title}”: what names them "
                    "can't tell them apart.",
                )
            named.add(_norm(character.name))
            self.people[_norm(character.name)] = character.id
            for alias in character.aliases:
                self.people.setdefault(_norm(alias), character.id)
            if role == "supporting":
                if chooses:
                    self.error(child.line, f"{child.title} is supporting, so can't be played.")
                supporting.append(character)
                if present:
                    scene.present_others.append(character.name)
                continue
            cast.append(character)
            if chooses:
                choose.append(character.id)
            if present and not chooses:
                scene.present_character_ids.append(character.id)
            elif present:
                self.note(
                    values["present"][0],
                    f"{child.title} is chosen at the start, so is in the scene if picked.",
                )
        if block.children and not any(c.is_player_available for c in cast):
            self.note(block.line, "Nobody has `role: player`, so the author can only direct.")
        return cast, supporting, choose

    def name_clashes(self, characters: list[Character]) -> None:
        """Warn when two people answer to the same name part.

        The validators match parts of names ("Serrik" for "Serrik Vaun"), so a
        player's John beside an NPC called John Smith makes John Smith's lines
        look like the storyteller writing the author's character.
        """
        forms = {
            character.name: {form.lower() for form in name_forms(character)}
            for character in characters
        }
        names = list(forms)
        # Who answers to each form, so only those who share one are compared.
        answering: dict[str, list[int]] = {}
        for index, name in enumerate(names):
            for form in forms[name]:
                answering.setdefault(form, []).append(index)
        for index, first in enumerate(names):
            others = {other for form in forms[first] for other in answering[form] if other > index}
            for second in (names[other] for other in sorted(others)):
                if self.notes > _PROBLEMS_MOST:
                    return
                shared = forms[first] & forms[second]
                if shared:
                    self.note(
                        0,
                        f"{first} and {second} both answer to "
                        f"“{sorted(shared, key=len)[0].title()}”. The checks match parts of "
                        "names, so one can be mistaken for the other; a different name, or an "
                        "alias the story uses instead, avoids it.",
                    )

    def names_like_places(self, characters: list[Character], titles: list[str]) -> None:
        """Warn when a part of someone's name is a place's or lore entry's
        whole name ("Ysolde of Sylvaranth", "Mags of the Undercroft"): the
        checks match parts of names, so every passage naming the place names
        them too, and a hidden one is brought in by it."""
        names = {}
        for title in titles:
            words = [
                w for w in re.findall(r"[\w’']+", title) if w.lower() not in ("the", "a", "an")
            ]
            if len(words) == 1:
                names[words[0].lower()] = title
        for character in characters:
            for form in name_forms(character):
                place = names.get(form.lower())
                if place is not None and " " not in form:
                    self.note(
                        0,
                        f"{character.name} answers to “{form}”, which is also {place}'s name. "
                        "The checks match parts of names, so a passage naming the place "
                        "names them too; an alias without it avoids that.",
                    )
                    break

    def places(self, block: _Block | None, *, are_places: bool = True) -> list[LoreEntry]:
        """`# Places` (where the story can be) or, with `are_places` off, `# Lore`:
        the same entries, but never offered to the chronicle as somewhere to be."""
        if block is None:
            return []
        entries: list[LoreEntry] = []
        for child in block.children:
            found = self.body(child, _PLACE_FIELDS)
            if not found.prose:
                self.note(child.line, f"“{child.title}” has no description.")
            keywords = [
                child.title,
                *self.listed(*found.values.get("keywords", (0, "")), "`keywords`"),
            ]
            always = (
                self.flag(*found.values["always"], "always") if "always" in found.values else False
            )
            entry = LoreEntry(
                title=child.title,
                content=found.prose or child.title,
                keywords=keywords,
                always_on=always,
            )
            if "hidden" in found.values:
                entry.plot_hidden = self.flag(*found.values["hidden"], "hidden")
            self.keep_pictures(found, "lore", entry.id, entry.title)
            if _norm(child.title) in self.lore_entries:
                self.error(child.line, f"Two places or lore entries are called “{child.title}”.")
            self.lore_entries[_norm(child.title)] = entry
            if are_places:
                self.place_entries[_norm(child.title)] = entry
            entries.append(entry)
        return entries

    def start_places(self) -> list[str]:
        """The places the Opening's `location: one of …` lets the player
        begin at, as lore ids, in the file's order: each must be one of the
        file's places. Fewer than two is no choice."""
        if self.start_names is None:
            return []
        line, names = self.start_names
        found: list[str] = []
        if len(names) > _STARTS_MOST:
            self.error(line, f"`location: one of` names {_STARTS_MOST} places at most.")
            return []
        for name in names:
            entry = self.place_entries.get(_norm(name))
            if entry is None:
                self.error(
                    line,
                    f"“{name}” isn't one of the file's places: `location: one of` names places "
                    "under # Places.",
                )
            elif entry.plot_hidden:
                self.error(line, f"{entry.title} is hidden, so the story can't begin there.")
            elif entry.id not in found:
                found.append(entry.id)
        if not names:
            self.error(line, "`location: one of` needs the names of the starting places.")
        elif len(found) < 2 and len(found) == len(set(map(_norm, names))):
            self.note(line, "`location: one of` names fewer than two places: nothing to choose.")
        return found if len(found) > 1 else []

    def start_notes(self, scenario: Scenario) -> None:
        line = self.start_names[0] if self.start_names else 0
        for message in start_lines(scenario):
            self.note(line, message)

    def opening(
        self, block: _Block | None, scene: SceneState, places: list[str]
    ) -> tuple[str, str]:
        if block is None:
            return "", "generate"
        found = self.body(block, _OPENING_FIELDS)
        values = found.values
        mode = "generate"
        if "mode" in values:
            line, value = values["mode"]
            text = _norm(value)
            if text in ("as written", "as_written", "written"):
                mode = "as_written"
            elif text not in ("generate", "generated"):
                self.error(line, f"`mode` is “generate” or “as written”, not “{value}”.")
        line, location = values.get("location", (0, ""))
        names = start_choice(location, places)
        if names is not None:
            # Where the player begins, of these places: read once the
            # places are (`start_places`); the first stands until then.
            self.start_names = (line, names)
            location = names[0] if names else ""
        elif start_choice(location) is not None:
            self.note(
                line,
                f"“{_clip(location)}” names none of the file's places, so it is the location as "
                "it stands and offers no choice of where to begin.",
            )
        scene.location = plain_location(location) or None
        scene.time_of_day = values.get("time", (0, ""))[1] or None
        scene.situation = values.get("situation", (0, ""))[1] or None
        return found.prose, mode

    def gendered_parts(
        self, sections: dict[str, _Block], cast: list[Character], supporting: list[Character]
    ) -> None:
        """A he or she in a sentence naming a part a player may swap for their
        own character: noted, since whoever plays it the name changes and the
        word doesn't (the author, Dec 10 2026: write "they" for such a part).
        Characters' cards are left out: a he or she in one is nearly always
        that card's own character; so is a sentence naming someone nobody
        swaps, whose word it most likely is."""
        people = [c for c in cast if c.swaps()]
        people += [c for c in supporting if c.swaps(supporting=True)]
        if not people:
            return
        swapped = {c.id for c in people}
        parts = NamedIn(people)
        others = NamedIn([c for c in (*cast, *supporting) if c.id not in swapped])
        for name, block in sections.items():
            if name == "characters":
                continue
            for line, paragraph in _paragraphs(block):
                if self.notes > _PROBLEMS_MOST:
                    return
                for name, word, sentence in gendered_near(paragraph, parts, others, _LOOKS_MOST):
                    self.note(
                        line,
                        f"“{_clip(sentence)}” says “{word}” beside {name}, a part a player may "
                        "swap for a character of their own: make it a placeholder (Convert to "
                        "placeholders, in the plot editor) or write the name.",
                    )

    def placeholders_named(
        self,
        front: dict[str, tuple[int, str]],
        sections: dict[str, _Block],
        people: list[Character],
    ) -> None:
        """A placeholder that names nobody, or a pronoun role that isn't one
        (engine/part_words.py), or one where none is filled (a title, a name,
        a picture's caption): noted, since it would reach the story as
        written, braces and all. So is a name left plain in a text that has a
        placeholder for it: a swap changes only the placeholders there."""

        def unfilled(line: int, what: str, text: str) -> None:
            if has_placeholders(text):
                self.note(
                    line,
                    f"A placeholder in {what} (“{_clip(text)}”) isn't filled in: it stays as "
                    "written, braces and all. Write the name itself.",
                )

        for key, what in (("title", "the title"), ("picture_style", "the picture style")):
            line, text = front.get(key, (0, ""))
            unfilled(line, what, text)
        for section, what in _NAMED_ITEMS.items():
            for child in sections[section].children if section in sections else ():
                unfilled(child.line, what, child.title)
                for line, text in child.lines:
                    setting = _FIELD.match(text)
                    if setting is not None and _key(setting.group(1)) in ("aliases", PICTURE):
                        unfilled(line, f"`{_key(setting.group(1))}`", setting.group(2))
        keys = part_keys(people)
        looks = 0
        for name, block in sections.items():
            paragraphs = _paragraphs(block)
            for line, paragraph in paragraphs:
                for problem in placeholder_problems(paragraph, keys):
                    self.note(line, f"A placeholder: {problem}.")
            if name in ("world", "storyteller"):
                # One text, however many paragraphs.
                paragraphs = [(block.line, "\n\n".join(text for _line, text in paragraphs))]
            for line, text in paragraphs:
                named = parts_held(text, keys)
                looks += len(named) * len(people)
                if looks > _PLAIN_MOST or self.notes > _PROBLEMS_MOST:
                    break
                for problem in left_plain(text, named, people):
                    self.note(line, f"A placeholder: {problem}.")

    def storyteller_notes(
        self,
        block: _Block | None,
        people: Sequence[Character],
        lore: Sequence[LoreEntry],
        told: str,
    ) -> str:
        """`# Storyteller's notes`: what only the storyteller is told, taken as
        written, sub-headings included; "" for none. The storyteller has them
        from the first passage, so a hidden character or place named in them
        is known to it before the event that brings them in: noted, since the
        author may mean it (engine/plot_lint.py has the name matching)."""
        if block is None:
            return ""
        notes = block.text()
        names = sum(1 + len(c.aliases) for c in people if c.plot_hidden)
        names += sum(1 + len(e.keywords) for e in lore if e.plot_hidden)
        if names * (len(notes) + len(told)) > _LETTERS_MOST:
            self.note(block.line, "Too much is hidden to look for it all in these notes.")
            return notes
        for name, entry in hidden_named(notes, people, lore, told):
            self.note(
                block.line,
                f"The storyteller's notes name {name}, "
                + (
                    "which is hidden: the storyteller would learn of it before the event "
                    "that reveals it."
                    if entry
                    else "who is hidden: the storyteller would learn of them before the "
                    "event that brings them in."
                ),
            )
        return notes

    def literal(
        self, front: dict[str, tuple[int, str]], key: str, choices: tuple[str, ...]
    ) -> str | None:
        if key not in front:
            return None
        line, value = front[key]
        text = _key(value)
        if text not in choices:
            self.error(line, f"`{key}` is one of {', '.join(choices)}, not “{value}”.")
            return None
        return text

    # --- the whole file ----------------------------------------------------------

    def requirement_loops(self, events: Sequence[EventDef]) -> None:
        """Events that each need another of them to have happened first can
        never happen: an error, on the first of them in the file. Only the
        event's own `requires:` count (a variant's choose between versions of
        an event that happens anyway)."""
        needs = {
            event.id: {
                condition.event_id
                for condition in event.requires
                if condition.event_id is not None and condition.happened
            }
            for event in events
        }

        titles = {event.id: event.title for event in events}
        loops: dict[str, list[str]] = {}
        for event_id, group in _in_circles(needs).items():
            loops.setdefault(group, []).append(event_id)
        for loop in loops.values():
            if len(loop) == 1 and loop[0] not in needs[loop[0]]:
                continue
            names = ", ".join(f"“{titles[event_id]}”" for event_id in loop)
            if len(loop) == 1:
                message = f"{names} requires itself to have happened first: it can never happen."
            else:
                message = (
                    f"{names} each require another of them first: none of them can ever happen."
                )
            self.error(self.event_lines.get(loop[0], 0), message)

    def parse(self) -> ParsedPlotFile:
        lines = self.text.split("\n")
        front, body_start = self.front_matter(lines)
        sections: dict[str, _Block] = {}
        for block in self.blocks(lines, body_start):
            name = _SECTIONS.get(_norm(block.title))
            if name is None:
                self.note(block.line, f"“# {block.title}” isn't a section this format reads.")
                continue
            if name in sections:
                self.error(block.line, f"There are two “{block.title}” sections.")
                continue
            sections[name] = self.held(name, block)

        title = front.get("title", (0, ""))[1] or self.fallback_title
        scene = SceneState()
        world = sections["world"].text() if "world" in sections else ""
        named = (
            [child.title for child in sections["places"].children] if "places" in sections else []
        )
        opening, mode = self.opening(sections.get("opening"), scene, named)
        cast, supporting, choose = self.characters(sections.get("characters"), scene)
        self.name_clashes(cast + supporting)
        places = self.places(sections.get("places"))
        lore = [*places, *self.places(sections.get("lore"), are_places=False)]
        start_places = self.start_places()
        if "map" in sections:
            # A map drawn up beforehand was a Visual Story's, a game of its
            # own now: an older file's is read past, and said so.
            self.note(
                sections["map"].line, "The # Map section is skipped: SealedLore keeps no map."
            )
        titles = [entry.title for entry in lore]
        self.names_like_places(cast + supporting, titles)
        self.gendered_parts(sections, cast, supporting)
        self.placeholders_named(front, sections, cast + supporting)
        notes = self.storyteller_notes(
            sections.get("storyteller"),
            cast + supporting,
            lore,
            # What the story says from its start: a name in it is no secret.
            "\n".join(
                part or ""
                for part in (world, opening, scene.location, scene.time_of_day, scene.situation)
            ),
        )

        facts = self.facts(sections.get("facts"))
        defined = {fact.name: fact for fact in facts}
        ids = self.event_ids([sections.get("timeline"), sections.get("events")])
        events = [
            *self.events(sections.get("timeline"), "timed", defined, ids),
            *self.events(sections.get("events"), "optional", defined, ids),
        ]
        self.requirement_loops(events)
        # A file that names no start begins at the hour its starting scene
        # names ("time: mid-morning"), when that reads as one: at 00:00 the
        # director took a morning's first scene for the small hours.
        start = (
            self.clock(*front["start"])
            if "start" in front
            else time_of_day_minutes(scene.time_of_day)
        )
        plot = (
            Plot(
                start_minutes=start or 0,
                facts=facts,
                events=events,
                places=[PlaceDef(name=entry.title, lore_id=entry.id) for entry in places],
                start_place=starting_place(
                    scene.location, [(entry.title, entry.keywords) for entry in places]
                ),
            )
            if facts or events
            else None
        )
        brought = {
            item_id
            for event in events
            for holder in (event, *event.variants)
            for item_id in (*holder.brings, *holder.reveals)
        }
        for item in (*cast, *supporting, *lore):
            if item.plot_hidden and item.id not in brought:
                name = getattr(item, "name", None) or getattr(item, "title", "")
                self.note(0, f"{name} is hidden, but no event brings them in.")
        if plot is None and "start" in front:
            self.note(front["start"][0], "`start` sets the clock, but there are no events.")

        # A plot file names no person or tense: a story made from one starts as
        # any new story does, and Setup changes it before the story begins.
        style = new_story_style()
        perspective = self.literal(front, "perspective", get_args(Perspective))
        if perspective:
            style.perspective = perspective  # type: ignore[assignment]
        tone = self.literal(front, "tone", get_args(Tone))
        if tone:
            style.tone = tone  # type: ignore[assignment]
        length = self.literal(front, "length", get_args(ResponseStyle))
        if length == "custom":
            self.error(front["length"][0], "A custom length is set in the app, not in the file.")
        elif length:
            style.response_style = length  # type: ignore[assignment]

        scenario = Scenario(
            title=title,
            description=front.get("description", (0, ""))[1] or None,
            world_bible=world or None,
            opening_text=opening,
            opening_mode=mode,  # type: ignore[arg-type]
            starting_scene=scene,
            suggested_character_id=(
                choose[0] if choose else next((c.id for c in cast if c.is_player_available), None)
            ),
            choose_one_of=choose if len(choose) > 1 else [],
            start_places=start_places,
            start_place_id=start_places[0] if start_places else None,
            style=style,
            cast=cast,
            lore=lore,
            supporting=supporting,
            plot=plot,
            # Whoever imports a file hasn't read its secrets: Setup keeps
            # them unread until asked, as it does a draft's.
            storyteller_notes=notes or None,
            storyteller_notes_by="model" if notes else "author",
        )
        agency = self.literal(front, "agency", get_args(AgencyMode))
        if agency:
            scenario.agency_mode = agency  # type: ignore[assignment]
        activity = self.literal(front, "world_activity", get_args(WorldActivity))
        if activity:
            scenario.world_activity = activity  # type: ignore[assignment]
        if "picture_style" in front:
            # A ready-made style by its name ("gritty and realistic"), else
            # the author's own words (engine/picture_styles.py).
            scenario.picture_style, scenario.image_style = read_style(front["picture_style"][1])
        if "background" in front:
            line, value = front["background"]
            source, _caption = picture_parts(value)
            problem = picture_problem(source)
            if problem:
                self.error(line, problem.replace("`picture`", "`background`"))
            else:
                self.pictures.append(
                    PlotPicture("background", "", "The background", source, "", line)
                )
        for key, (line, _) in front.items():
            if key not in (
                "title",
                "description",
                "start",
                "agency",
                "world_activity",
                "perspective",
                "tone",
                "length",
                "picture_style",
                "background",
            ):
                self.note(line, f"`{key}` isn't a setting this format reads.")
        if start_places and self.start_names is not None:
            self.start_notes(scenario)
        if not world:
            self.note(0, "There is no # World section.")
        return ParsedPlotFile(
            scenario, sorted(self.problems, key=lambda p: p.line), list(self.pictures)
        )


@dataclass(frozen=True)
class StartOverview:
    """What a story's offered starts leave out (`reports`, a start each that
    loses anything) and the sentences about an opening or world that names
    a start (`named`)."""

    reports: list[StartReport]
    named: list[str]

    def lines(self) -> list[str]:
        lost = [f"Beginning at {report.title}: " + " ".join(report.lost) for report in self.reports]
        return lost + self.named


def start_overview(scenario: Scenario) -> StartOverview:
    """What each start a story offers leaves out (engine/start_reach.py),
    and an opening or world that names a start: true only when the story
    begins there. Empty for a story with no choice."""
    titles = {entry.id: entry.title for entry in scenario.lore}
    starts = [(i, titles[i]) for i in scenario.start_places if i in titles]
    if len(starts) < 2:
        return StartOverview([], [])
    hidden = {c.id: c.name for c in (*scenario.cast, *scenario.supporting) if c.plot_hidden}
    hidden |= {e.id: e.title for e in scenario.lore if e.plot_hidden}
    named = []
    try:
        reports = [r for r in start_reports(scenario.plot, starts, hidden) if r.items]
    except TooTangled:
        reports = []
        named.append("This plot is too long to say what each starting place leaves out.")
    said = ((scenario.opening_text, "The opening"), (scenario.world_bible, "The world"))
    for text, where in said:
        found = starts_named(text or "", [title for _id, title in starts])
        if found:
            named.append(
                f"{where} names {', '.join(found)}, a starting place the story may not "
                "begin at: say it of whichever start the player chose, or leave it out."
            )
    return StartOverview(reports, named)


def start_lines(scenario: Scenario) -> list[str]:
    """`start_overview` as sentences, the importer's notes."""
    return start_overview(scenario).lines()


def _first_sentence(text: str) -> str:
    paragraph = text.strip().split("\n\n", 1)[0].replace("\n", " ")
    match = re.match(r"(.+?[.!?])(\s|$)", paragraph)
    sentence = match.group(1) if match else paragraph
    return sentence if len(sentence) <= 240 else sentence[:237].rstrip() + "…"


def front_matter_of(text: str) -> dict[str, str]:
    """A plot file's front matter (`title`, `description`, `background`…) as
    plain values, read as the importer reads it, for a list of plot files that
    needs nothing else of them (the start page's sample stories)."""
    parser = _Parser(text, "")
    values, _body = parser.front_matter(parser.text.split("\n"))
    return {key: value for key, (_line, value) in values.items()}


def parse_plot_markdown(text: str, *, fallback_title: str = "Untitled") -> ParsedPlotFile:
    """Read a plot file. `fallback_title` (usually the file's name) is used when
    the file sets none."""
    return _Parser(text, fallback_title).parse()


def rekey_plot(
    plot: Plot,
    *,
    file_people: Sequence[Character],
    file_lore: Sequence[LoreEntry],
    story_people: Sequence[Character],
    story_lore: Sequence[LoreEntry],
) -> tuple[Plot, list[str]]:
    """A parsed plot's links re-keyed to a story's own cards, by name.

    Every parse of a file gives its characters and lore entries fresh ids, and
    the plot's `brings:`, `reveals:`, `Name at =` conditions and places carry
    them. Attached to a story as parsed (Story → Plot → Add a plot from a file…), no
    event could bring anyone in and every named-character condition tested
    nobody (the review of Oct 20 2026). Each id among the file's own cards
    (`file_people`, `file_lore`) becomes the story card's of the same name
    (or alias, or title); an id the file doesn't know is left as it is (a
    plot built against the story's own cards). Returns the plot and what it
    couldn't match: a `brings`/`reveals` of nobody is dropped, a condition
    about nobody stays and tests nobody, a place keeps its name alone.
    """
    story_by_name: dict[str, str] = {}
    for character in story_people:
        for alias in character.aliases:
            story_by_name.setdefault(_norm(alias), character.id)
    for character in story_people:
        story_by_name[_norm(character.name)] = character.id
    lore_by_title = {_norm(entry.title): entry.id for entry in story_lore}
    file_names = {character.id: character.name for character in file_people}
    file_titles = {entry.id: entry.title for entry in file_lore}
    problems: list[str] = []

    def found(item_id: str) -> str | None:
        """The story's id for a file card's; None for none; the id itself
        when the file doesn't know it."""
        if item_id in file_names:
            return story_by_name.get(_norm(file_names[item_id]))
        if item_id in file_titles:
            return lore_by_title.get(_norm(file_titles[item_id]))
        return item_id

    def brought(ids: list[str], field_name: str, where: str) -> list[str]:
        kept: list[str] = []
        for item_id in ids:
            story_id = found(item_id)
            if story_id is None:
                name = file_names.get(item_id) or file_titles.get(item_id, item_id)
                problems.append(
                    f"{where}: `{field_name}` names {name}, not in this story's cast or lore, "
                    "so it brings them in no longer."
                )
            else:
                kept.append(story_id)
        return list(dict.fromkeys(kept))

    rekeyed = plot.model_copy(deep=True)
    for event in rekeyed.events:
        holders = [(event, event.title)]
        holders += [(v, f"{event.title} › {v.title or 'its variant'}") for v in event.variants]
        for holder, where in holders:
            holder.brings = brought(holder.brings, "brings", where)
            holder.reveals = brought(holder.reveals, "reveals", where)
            for condition in holder.requires:
                if condition.who is None or condition.who not in file_names:
                    continue
                story_id = found(condition.who)
                if story_id is None:
                    problems.append(
                        f"{where}: a condition is about {file_names[condition.who]}, not in "
                        "this story's cast, so it tests nobody."
                    )
                else:
                    condition.who = story_id
    for place in rekeyed.places:
        if place.lore_id is not None and place.lore_id in file_titles:
            place.lore_id = found(place.lore_id)
    return rekeyed, problems
