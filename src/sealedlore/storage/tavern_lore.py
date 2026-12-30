"""SillyTavern lorebooks: read into lore entries, and lore written as one.

SillyTavern keeps a lorebook ("World Info") as a JSON file of entries keyed
by number; a character card carries its own in another shape (`character_book`,
entries in a list). Both are read here. A lorebook is written in the first
shape, which SillyTavern imports as it is; a card's own in the second. The
other apps' lorebooks SillyTavern imports (NovelAI's, Agnai's, RisuAI's) are
converted into its own shape as it converts them, and read from there.

SealedLore's own lore is keywords, content, always-on and enabled. What a
SillyTavern entry does beyond that (second keywords with their logic, a
chance below 100%, timing, groups, regular expressions) is kept with the
entry (`LoreEntry.tavern`) for a story whose lore fires as SillyTavern's does
(engine/tavern_firing.py), counted, and said on import in the words of the
story's rules (`LoreImport.said`). Where in the prompt an entry went is lost
under either. Conversions are pure; only `open_lorebook` (and
`read_lorebook`), `is_converted_lorebook` and `write_lorebook` touch disk.
"""

from __future__ import annotations

import base64
import copy
import itertools
import json
import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sealedlore.models.lore import LoreEntry, TavernEntry, lore_fingerprint
from sealedlore.storage.atomic import (
    VALUES_USUAL,
    NestedTooDeep,
    NumberTooLong,
    TooManyItems,
    atomic_write_bytes,
    json_for_others,
    outside_json,
    utf8,
)
from sealedlore.storage.image_meta import PNG_SIGNATURE
from sealedlore.storage.png_text import PngTextError, text_chunks

# Far past any lorebook (a big one is a megabyte or two): something else.
MAX_BYTES = 32 * 1024 * 1024
# A key SillyTavern reads as a regular expression (its `parseRegexFromString`):
# /pattern/flags whole, the pattern as short as will do, and no slash inside
# it that isn't escaped.
_REGEX_KEY = re.compile(r"/([\s\S]+?)/([gimsuy]*)")
_UNESCAPED_SLASH = re.compile(r"(^|[^\\])/")
# SillyTavern's switches at the head of an entry's text (`KNOWN_DECORATORS`).
_DECORATORS = ("@@activate", "@@dont_activate")


class LorebookError(ValueError):
    """A file that isn't a lorebook this version can read, in plain words."""


class NestedLorebook(LorebookError):
    """JSON nested past the limit (`outside_json`): a card reader says so in
    its own words."""


class OversizeLorebook(LorebookError):
    """JSON holding too much to be read (`TooManyItems`): a card reader says
    so in its own words."""


class UnconvertibleLorebook(LorebookError):
    """Another app's lorebook that SillyTavern's import can't convert either
    (its converter stops on it), in plain words."""


@dataclass
class LoreImport:
    entries: list[LoreEntry] = field(default_factory=list)
    # What SillyTavern did with them that SealedLore's own rules don't, or
    # that neither does, counted by kind.
    left_out: Counter[str] = field(default_factory=Counter)

    def notes(self, firing: str = "sealedlore") -> list[str]:
        """What a story firing its lore by `firing` ("sealedlore" or
        "sillytavern", `StoryDefaults.lore_firing`) does without, or
        differently, one sentence each; and, under SealedLore's own rules,
        last, that each entry keeps those settings for SillyTavern's. Under
        SillyTavern's rules nothing kept is said: it all works as it did
        there. Sentences, not phrases: a caller prefixing "left out" once
        made the last of them "left out Each entry keeps these settings"
        (the author's screenshot, Nov 21 2026)."""

        def counted(kind: str) -> str:
            count = self.left_out[kind]
            return f"{count} {'entry' if count == 1 else 'entries'}"

        kinds = sorted(self.left_out, key=lambda kind: _ORDER.get(kind, len(_ORDER)))
        said: list[str] = []
        unused: list[str] = []
        for kind in kinds:
            if not self.left_out[kind]:
                continue
            if kind in KEPT_FOR_FIRING:
                if firing != "sillytavern":
                    unused.append(f"{_UNUSED[kind]} ({counted(kind)})")
            else:
                words = _LOST_TAVERN if firing == "sillytavern" else _LOST
                said.append(f"{words[kind]} ({counted(kind)}).")
        if unused:
            said += [f"SealedLore's own rules don't use {phrase}." for phrase in unused]
            said.append(KEPT_NOTE)
        return said

    def said(self, lead: str, firing: str = "sealedlore") -> list[str]:
        """`notes`, each led by `lead` ("Lorebook", "Jane's lorebook") but
        the last, which speaks of every entry."""
        return [
            note if note == KEPT_NOTE else f"{lead}: {_after_colon(note)}"
            for note in self.notes(firing)
        ]


def _after_colon(note: str) -> str:
    """A sentence after a lead and a colon: "Left out…" as "left out…",
    a name ("SealedLore's…") as written."""
    if note.startswith(("Left out", "Switched off")):
        return note[0].lower() + note[1:]
    return note


# Settings each entry keeps for SillyTavern's rules, which SealedLore's own
# don't use: what happens instead under SealedLore's.
_UNUSED = {
    "secondary": "second keywords and their logic: the first keywords alone decide",
    "regex": "keywords written as regular expressions: they never match",
    "probability": "a chance below 100%: the entry is sent whenever it applies",
    "timing": "sticky, cooldown and delay",
    "group": "inclusion groups",
    "recursion": "firing only from other entries' text: the story's own words fire it",
    "filter": "character filters",
}
KEPT_FOR_FIRING = frozenset(_UNUSED)
# Lost under either rules: the story's own words, and SillyTavern's.
_LOST = {
    # Converting another app's lorebook, as SillyTavern's import loses it
    # (`convertNovelLorebook` sets every entry's `constant` false).
    "always_on": "Left out NovelAI's Always On, which SillyTavern's import drops too: the "
    "entry is sent only when a keyword is mentioned",
    # A 0% chance is never sent in SillyTavern; always on and enabled here,
    # a note to readers of the book went with every turn (a signature,
    # the author's 320-entry world file, Nov 21 2026).
    "never": "Switched off entries with a 0% chance, which SillyTavern never sends: tick "
    "Enabled on the Lore page to send one",
    "placement": "Left out where in the prompt it went: SealedLore places lore itself, "
    "always-on entries with the world",
    "empty": "Left out entries with no text",
}
_LOST_TAVERN = {
    **_LOST,
    "placement": "Left out where in the prompt it went (at a depth in the chat, by the "
    "Author's Note): SealedLore places lore itself, entries nothing can stop with the "
    "world and the rest with the turn",
}
_ORDER = {kind: index for index, kind in enumerate((*_LOST, *_UNUSED))}
KEPT_NOTE = (
    "Each entry keeps these settings, and they work when the story's lore fires as "
    "SillyTavern's does (Lore page → Lore fires by)."
)


def _keys(value: Any) -> list[str]:
    if isinstance(value, str):
        value = split_keys(value)
    if not isinstance(value, list):
        return []
    # A null in the list is no keyword at all (it was the keyword "None").
    return [text for key in value if key is not None and (text := str(key).strip())]


def is_pattern(key: str) -> bool:
    """Whether SillyTavern reads `key` as a regular expression, as its
    `parseRegexFromString` does: written /like this/ with flags from
    "gimsuy", each once, and every slash inside escaped. Any other key it
    matches as written, whatever the entry's `use_regex` says (it never
    reads that: it ticks it on every entry of a card it writes). Whether
    JavaScript would compile the pattern itself isn't checked here, its
    patterns not being Python's: a broken one counts as a pattern too."""
    match = _REGEX_KEY.fullmatch(key)
    if match is None or _UNESCAPED_SLASH.search(match.group(1)):
        return False
    flags = match.group(2)
    return len(set(flags)) == len(flags)


def split_keys(text: str) -> list[str]:
    """Keywords typed on one line, split at their commas as SillyTavern's
    own box splits them (world-info.js `customTokenizer`): a comma inside a
    pattern begun /like this and not yet closed doesn't split, and one
    finished that is no pattern after all is split at its commas. The line
    is read again whole after every key, so two things go as a pattern
    needs rather than as SillyTavern has them: only a slash where a keyword
    begins opens one (opened at any slash, "AC/DC, Queen" ran into one
    keyword, though a pattern can only begin with its slash), and the
    line's end finishes the last one too (left open, "/me, barn" did)."""
    keys: list[str] = []
    # `blank`: nothing but spaces since the keyword began. Kept as the line
    # is read: looked up at each slash by copying the line so far, a line
    # of a megabyte of slashes took nine seconds.
    start, opened, closed, blank = 0, False, False, True
    for index, char in enumerate(text):
        if char == "/" and (index == 0 or text[index - 1] != "\\"):
            if not opened and blank:
                opened = True
            elif opened:
                closed = True
        elif char == "," and (not opened or closed):
            keys += _finished(text[start:index])
            start, opened, closed, blank = index + 1, False, False, True
            continue
        blank = blank and char.isspace()
    return keys + _finished(text[start:])


def _finished(token: str) -> list[str]:
    token = token.strip()
    if token.startswith("/") and not is_pattern(token):
        return [part.strip() for part in token.split(",") if part.strip()]
    return [token] if token else []


def _decorators(content: str) -> tuple[list[str], str]:
    """SillyTavern's `parseDecorators`, exactly: the @@ lines an entry's
    text begins with that it knows, and the text with all its @@ lines
    taken off the head. A line of @@@ is a fallback, read only after one it
    didn't know; a text of nothing but @@ lines keeps them, as there."""

    def known(line: str) -> bool:
        line = line[1:] if line.startswith("@@@") else line
        return any(line.startswith(name) for name in _DECORATORS)

    if not content.startswith("@@"):
        return [], content
    found: list[str] = []
    rest, fallback = content, False
    lines = content.split("\n")
    for index, line in enumerate(lines):
        if not line.startswith("@@"):
            rest = "\n".join(lines[index:])
            break
        if line.startswith("@@@") and not fallback:
            continue
        if known(line):
            found.append(line[1:] if line.startswith("@@@") else line)
            fallback = False
        else:
            fallback = True
    return found, rest


def _int(value: Any, default: int) -> int:
    """A number of the book's as a whole number, or `default` for anything
    else: JSON's `1e999`, `Infinity` and `NaN` too (OverflowError and
    ValueError from int())."""
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def is_numbered(book: Mapping[str, Any]) -> bool:
    """A lorebook in SillyTavern's own shape (entries keyed by number), not a
    card's (entries in a list)."""
    return isinstance(book.get("entries"), Mapping)


def _shown_at(entry: Mapping[str, Any]) -> int:
    """Where SillyTavern lists an entry of its own shape: by its display
    index, else its number."""
    return _int(_or(entry.get("displayIndex"), entry.get("uid")), 0)


def entries_of(book: Mapping[str, Any]) -> list[dict[str, Any]]:
    """A lorebook's entries, in its own order, whichever shape it has."""
    entries = book.get("entries")
    if isinstance(entries, Mapping):
        found = [entry for entry in entries.values() if isinstance(entry, Mapping)]
        return sorted(found, key=_shown_at)
    if isinstance(entries, list):
        return [entry for entry in entries if isinstance(entry, Mapping)]
    return []


def looks_like_lorebook(data: Any) -> bool:
    """A lorebook SillyTavern imports, not a character card: its own (either
    shape), or another app's it converts (`other_formats`), which
    `lorebook_of` converts or says in words why it can't."""
    if other_formats(data):
        return True
    if not isinstance(data, Mapping) or "spec" in data or "format" in data:
        return False
    entries = data.get("entries")
    return isinstance(entries, Mapping | list) and all(
        isinstance(entry, Mapping) and "content" in entry
        for entry in (entries.values() if isinstance(entries, Mapping) else entries)
    )


def their_lorebook(name: str) -> str:
    """Where a character's own lorebook's entries came from, in words."""
    return f"{name}'s lorebook"


# A title's marks around its words: a bracket holding only symbols ("[👤]",
# "[›] [°]", "【☰】"), and symbols and rules at either end ("═══[World]═══",
# "⚠️⛔READ THIS⛔⚠️"). Lorebooks written for SillyTavern dress their memos so,
# where a story matches a title against the prose (a place's picture, lore held
# back until mentioned) and lists it on the Lore page.
TITLE_MOST_CHARS = 400
_BRACKETS = re.compile(r"[\[【(〔]([^\]】)〕]*)[\]】)〕]")


def _has_words(text: str) -> bool:
    """Words, not a marker: a letter or a digit, and more than one sign
    unless it is plain ASCII ("[𖤓]" is a letter by Unicode's reckoning)."""
    marks = [c for c in text if not c.isspace() and unicodedata.category(c)[0] not in "MC"]
    if len(marks) <= 1 and not any(c.isascii() and c.isalnum() for c in marks):
        return False
    return any(unicodedata.category(c)[0] == "L" or c.isascii() and c.isdigit() for c in text)


def _ends_stripped(text: str) -> str:
    """`text` less what isn't a word at either end: symbols, rules, marks."""
    kept = set("[]【】()〔〕\"'!?.…")

    def word(c: str) -> bool:
        return c in kept or unicodedata.category(c)[0] in "LN"

    start, end = 0, len(text)
    while start < end and not word(text[start]):
        start += 1
    while end > start and not word(text[end - 1]):
        end -= 1
    return text[start:end]


def clean_title(title: str) -> str:
    """An entry's title as words: brackets of nothing but symbols dropped,
    the marks at either end taken off, and one bracket around the whole
    unwrapped ("═══[World]═══" is "World"). A title with no words at all
    ("1", "★") gives "" for the reader to name the entry otherwise; digits
    alone are no title either."""
    # No title is longer: twenty thousand opening brackets took seconds an
    # entry to look for their closing ones.
    title = title[:TITLE_MOST_CHARS]
    text = _BRACKETS.sub(lambda m: m.group(0) if _has_words(m.group(1)) else " ", title)
    text = " ".join(_ends_stripped(text).split())
    whole = _BRACKETS.fullmatch(text)
    if whole:
        text = " ".join(_ends_stripped(whole.group(1)).split())
    if not any(unicodedata.category(c)[0] == "L" for c in text):
        return ""
    return text


def heading_of(content: str) -> str:
    """The heading an entry's text opens with, as its title, when its own is
    no title ("3", a card's numbered memos): a short first line in brackets,
    or a Markdown heading. "" when it opens with none."""
    first = next((line.strip() for line in content.splitlines() if line.strip()), "")
    if len(first) > 80:
        return ""
    if first.startswith("#"):
        return clean_title(first.lstrip("#"))
    if _BRACKETS.fullmatch(first) or (first.startswith("<") and first.endswith(">")):
        return clean_title(first.strip("<>/"))
    return ""


def condensed_key(raw: Mapping[str, Any]) -> str:
    """What a kept lorebook keeps an entry's condensed version under
    (`StoredLorebook.condensed`): its text's fingerprint, as a story reads
    the text (its @@activate and the like taken off), names not filled in."""
    return lore_fingerprint(_decorators(str(raw.get("content") or ""))[1])


def lore_from_book(
    book: Mapping[str, Any],
    fill: Callable[[str], str] = lambda text: text,
    came_from: str = "",
    condensed: Mapping[str, str] | None = None,
) -> LoreImport:
    """A lorebook's entries as lore. `fill` puts names in for {{char}} and
    {{user}} (storage/tavern_cards.py `macro_filler`). Each field is read
    as the Lorebook tab edits it, under the book's own names for it; the
    switches SillyTavern reads at the head of an entry's text are read as
    there and taken off it: @@activate sends the entry whatever is said,
    @@dont_activate never (and @@activate wins, being looked at first).
    `came_from` says where on each entry (`LoreEntry.came_from`);
    `condensed`, a kept lorebook's condensed versions (`condensed_key`),
    each put beside its entry, its names filled in as the entry's are."""
    result = LoreImport()
    numbered = is_numbered(book)
    for number, raw in enumerate(entries_of(book), start=1):
        decorators, text = _decorators(str(raw.get("content") or ""))
        content = fill(text).strip()
        if not content:
            result.left_out["empty"] += 1
            continue
        # SillyTavern puts the names in before it reads a key, and takes only
        # one written /like this/ as a pattern (`is_pattern`), which can't be
        # a keyword. Any other it matches as written, whatever `use_regex`
        # says, and so does a story: told by their signs where that was on
        # (every card SillyTavern writes), "{{user}}'s farm" and "(the) king"
        # were lost.
        primary = [
            key for key in (fill(key).strip() for key in entry_keys(raw, numbered=numbered)) if key
        ]
        keywords = [key for key in primary if not is_pattern(key)]
        if len(keywords) < len(primary):
            result.left_out["regex"] += 1
        secondary = entry_keys(raw, "secondary_keys", numbered=numbered)
        if secondary and entry_selective(raw, numbered=numbered):
            result.left_out["secondary"] += 1
        features = set(_features(raw, numbered))
        for kind in features:
            result.left_out[kind] += 1
        title = clean_title(fill(entry_title(raw)))
        title = title or heading_of(content) or (keywords[0] if keywords else f"Entry {number}")
        always_on, enabled = bool(raw.get("constant")), entry_enabled(raw, numbered=numbered)
        if "@@activate" in decorators:
            always_on = True
        elif "@@dont_activate" in decorators:
            enabled = False
        if "never" in features:
            enabled = False
        shorter = (condensed or {}).get(lore_fingerprint(text))
        shorter = fill(shorter).strip() if shorter else ""
        result.entries.append(
            LoreEntry(
                condensed=shorter or None,
                condensed_from=lore_fingerprint(content) if shorter else None,
                title=title,
                content=content,
                keywords=list(dict.fromkeys(keywords)),
                always_on=always_on,
                enabled=enabled,
                came_from=came_from,
                tavern=TavernEntry(
                    numbered=numbered,
                    fields=_as_fired(raw, fill, content),
                    decorators=list(decorators),
                ),
            )
        )
    return result


def _as_fired(raw: Mapping[str, Any], fill: Callable[[str], str], content: str) -> dict[str, Any]:
    """The entry's fields as a story firing its lore as SillyTavern does reads
    them (engine/tavern_firing.py): as they came, with the names filled into
    its keys as SillyTavern fills them before matching, and its text as the
    story has it."""
    # A copy all the way down: its `extensions` shared with the lorebook it
    # came from, a setting changed in Lorebooks changed the open story's entry
    # too, against the page's own word that only later stories take it.
    kept = copy.deepcopy({key: value for key, value in raw.items() if key != "content"})
    for name in ("key", "keys", "keysecondary", "secondary_keys"):
        value = kept.get(name)
        if isinstance(value, list):
            kept[name] = [fill(str(key)) for key in value]
        elif isinstance(value, str):
            kept[name] = fill(value)
    kept["content"] = content
    return kept


def uses_tavern_settings(entry: LoreEntry) -> bool:
    """Whether a lore entry brought from a lorebook carries settings only
    SillyTavern's rules read (`KEPT_FOR_FIRING`)."""
    if entry.tavern is None:
        return False
    raw, numbered = entry.tavern.fields, entry.tavern.numbered
    if entry_keys(raw, "secondary_keys", numbered=numbered) and entry_selective(
        raw, numbered=numbered
    ):
        return True
    if any(is_pattern(str(key)) for key in entry_keys(raw, numbered=numbered)):
        return True
    return any(kind in KEPT_FOR_FIRING for kind in _features(raw, numbered))


def _features(raw: Mapping[str, Any], numbered: bool) -> Iterable[str]:
    """The kinds of what a SillyTavern entry does that SealedLore doesn't."""
    extensions = raw.get("extensions") if isinstance(raw.get("extensions"), Mapping) else {}
    if numbered:
        merged = {**extensions, **raw}
    else:
        # A card's entry is read by its extensions first, as SillyTavern
        # reads one (`convertCharacterBook`): its own `position` only says
        # before or after the character, and read first it hid a place at a
        # depth or by the Author's Note there.
        set_there = {name: value for name, value in extensions.items() if value is not None}
        merged = {**raw, **set_there}
    probability = merged.get("probability")
    if (
        merged.get("useProbability", True)
        and probability not in (None, "")
        and (_int(probability, 100) < 100)
    ):
        yield "never" if _int(probability, 100) <= 0 else "probability"
    if any(_int(merged.get(name), 0) for name in ("sticky", "cooldown", "delay")):
        yield "timing"
    if str(merged.get("group") or "").strip():
        yield "group"
    # Before or after the character's definitions is the card's part of the
    # prompt, as SealedLore's lore is; the Author's Note, a depth or an
    # outlet is somewhere SealedLore has nothing like.
    if merged.get("position") not in (None, "", 0, 1, "before_char", "after_char"):
        yield "placement"
    # Kept out of recursion, or keeping its own text out of it, is what
    # SealedLore's rules do anyway (no entry fires from another's text):
    # only one that waits for recursion fires differently there.
    if any(merged.get(name) for name in ("delayUntilRecursion", "delay_until_recursion")):
        yield "recursion"
    character_filter = merged.get("characterFilter") or merged.get("character_filter")
    if isinstance(character_filter, Mapping) and (
        character_filter.get("names") or character_filter.get("tags")
    ):
        yield "filter"


def _entry(uid: int, entry: LoreEntry) -> dict[str, Any]:
    """One entry as SillyTavern writes it: its own defaults for everything
    SealedLore doesn't set."""
    return {
        "uid": uid,
        "key": list(entry.keywords),
        "keysecondary": [],
        "comment": entry.title,
        "content": entry.content,
        "constant": entry.always_on,
        "vectorized": False,
        "selective": True,
        "selectiveLogic": 0,
        "addMemo": True,
        "order": 100,
        "position": 0,
        "disable": not entry.enabled,
        "ignoreBudget": False,
        "excludeRecursion": False,
        "preventRecursion": False,
        "delayUntilRecursion": False,
        "probability": 100,
        "useProbability": True,
        "depth": 4,
        "group": "",
        "groupOverride": False,
        "groupWeight": 100,
        "scanDepth": None,
        "caseSensitive": None,
        "matchWholeWords": None,
        "useGroupScoring": None,
        "automationId": "",
        "role": None,
        "sticky": 0,
        "cooldown": 0,
        "delay": 0,
        "displayIndex": uid,
    }


def book_from_lore(entries: Sequence[LoreEntry]) -> dict[str, Any]:
    """Lore as a SillyTavern lorebook file."""
    return {"entries": {str(uid): _entry(uid, entry) for uid, entry in enumerate(entries)}}


def character_book_from_lore(entries: Sequence[LoreEntry], name: str = "") -> dict[str, Any]:
    """Lore as a character card's own lorebook (`character_book`)."""
    return {
        "name": name,
        "description": "",
        "scan_depth": 4,
        "token_budget": 2048,
        "recursive_scanning": False,
        "extensions": {},
        "entries": [
            {
                "id": uid,
                "keys": list(entry.keywords),
                "secondary_keys": [],
                "comment": entry.title,
                "name": entry.title,
                "content": entry.content,
                "constant": entry.always_on,
                "selective": False,
                "insertion_order": 100,
                "enabled": entry.enabled,
                "position": "before_char",
                "use_regex": False,
                "extensions": {},
            }
            for uid, entry in enumerate(entries)
        ],
    }


# --- SillyTavern's own conversions, exactly -------------------------------------------------
#
# Between a card's lorebook (the spec's shape) and SillyTavern's lorebook file,
# as SillyTavern itself converts them (its source, release branch, read Nov 4
# 2026: public/scripts/world-info.js `convertCharacterBook`, used when it
# imports a card's book, and src/endpoints/characters.js
# `convertWorldInfoToCharacterBook`, used when it writes one into a card). So
# a book exported from a card here, or a lorebook file put on a card, keeps
# every setting either way, where reading it down to SealedLore's lore lost
# them (the author, Nov 2026: "make that exact too").

# SillyTavern's new entry (`newWorldInfoEntryTemplate`).
_WORLD_TEMPLATE: dict[str, Any] = {
    "key": [],
    "keysecondary": [],
    "comment": "",
    "content": "",
    "constant": False,
    "vectorized": False,
    "selective": True,
    "selectiveLogic": 0,
    "addMemo": False,
    "order": 100,
    "position": 0,
    "disable": False,
    "ignoreBudget": False,
    "excludeRecursion": False,
    "preventRecursion": False,
    "matchPersonaDescription": False,
    "matchCharacterDescription": False,
    "matchCharacterPersonality": False,
    "matchCharacterDepthPrompt": False,
    "matchScenario": False,
    "matchCreatorNotes": False,
    "delayUntilRecursion": 0,
    "probability": 100,
    "useProbability": True,
    "depth": 4,
    "outletName": "",
    "group": "",
    "groupOverride": False,
    "groupWeight": 100,
    "scanDepth": None,
    "caseSensitive": None,
    "matchWholeWords": None,
    "useGroupScoring": None,
    "automationId": "",
    "role": 0,
    "sticky": None,
    "cooldown": None,
    "delay": None,
    "triggers": [],
}
# JavaScript's undefined: a field left out of the JSON it writes.
_ABSENT = object()


def _or(value: Any, default: Any) -> Any:
    """JavaScript's `value ?? default`."""
    return default if value is None or value is _ABSENT else value


def _written(fields: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in fields.items() if value is not _ABSENT}


def _js_key(value: Any) -> str:
    """A value as JavaScript names an object's key by it (`String(value)`):
    null, true and false in its words, a whole number without a ".0"."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e21:
        return str(int(value))
    return str(value)


def _array_index(key: str) -> bool:
    """A key JavaScript puts first in an object, in number order: a whole
    number written plainly ("7", never "07" or "²"), below 2**32 - 1. (Ten
    digits at most, before int() is asked: Python refuses to read one of
    thousands, with a ValueError.)"""
    return (
        key.isascii()
        and key.isdigit()
        and (key == "0" or not key.startswith("0"))
        and len(key) <= 10
        and int(key) < 2**32 - 1
    )


def world_from_book(book: Mapping[str, Any]) -> dict[str, Any]:
    """A card's lorebook as SillyTavern's lorebook file, as SillyTavern makes
    one from a card (`convertCharacterBook`), with the card's book itself
    beside the entries (`originalData`), as SillyTavern keeps it. A book in
    SillyTavern's own shape already is one, and goes as it is."""
    if isinstance(book.get("entries"), Mapping):
        return json.loads(json.dumps(book))
    original = json.loads(json.dumps(book))
    entries: dict[str, Any] = {}
    listed = original.get("entries") if isinstance(original.get("entries"), list) else []
    for index, raw in enumerate(listed):
        if not isinstance(raw, dict):
            continue
        # SillyTavern numbers an entry that has none in place, so the card's
        # book kept beside the entries carries the number too.
        raw.setdefault("id", index)
        ext = raw.get("extensions") if isinstance(raw.get("extensions"), Mapping) else {}
        uid = raw["id"]

        def x(name: str, default: Any, ext: Mapping[str, Any] = ext) -> Any:
            return _or(ext.get(name), default)

        entries[_js_key(uid)] = _written(
            {
                **_WORLD_TEMPLATE,
                "uid": uid,
                "key": raw.get("keys", _ABSENT),
                "keysecondary": raw.get("secondary_keys") or [],
                "comment": raw.get("comment") or "",
                "content": raw.get("content", _ABSENT),
                "constant": raw.get("constant") or False,
                "selective": raw.get("selective") or False,
                "order": raw.get("insertion_order", _ABSENT),
                "position": x("position", 0 if raw.get("position") == "before_char" else 1),
                "excludeRecursion": x("exclude_recursion", False),
                "preventRecursion": x("prevent_recursion", False),
                "delayUntilRecursion": x("delay_until_recursion", False),
                "disable": not raw.get("enabled"),
                "addMemo": bool(raw.get("comment")),
                "displayIndex": x("display_index", index),
                "probability": x("probability", 100),
                "useProbability": x("useProbability", True),
                "depth": x("depth", 4),
                "selectiveLogic": x("selectiveLogic", 0),
                "outletName": x("outlet_name", ""),
                "group": x("group", ""),
                "groupOverride": x("group_override", False),
                "groupWeight": x("group_weight", 100),
                "scanDepth": x("scan_depth", None),
                "caseSensitive": x("case_sensitive", None),
                "matchWholeWords": x("match_whole_words", None),
                "useGroupScoring": x("use_group_scoring", None),
                "automationId": x("automation_id", ""),
                "role": x("role", 0),
                "vectorized": x("vectorized", False),
                "sticky": x("sticky", None),
                "cooldown": x("cooldown", None),
                "delay": x("delay", None),
                "matchPersonaDescription": x("match_persona_description", False),
                "matchCharacterDescription": x("match_character_description", False),
                "matchCharacterPersonality": x("match_character_personality", False),
                "matchCharacterDepthPrompt": x("match_character_depth_prompt", False),
                "matchScenario": x("match_scenario", False),
                "matchCreatorNotes": x("match_creator_notes", False),
                "extensions": json.loads(json.dumps(ext)),
                "triggers": ext.get("triggers") or [],
                "ignoreBudget": x("ignore_budget", False),
            }
        )
    return {"entries": entries, "originalData": original}


def _js_order(entries: Mapping[str, Any]) -> list[Any]:
    """An object's values in JavaScript's order: its array-index keys first,
    ascending, then the rest as written."""
    first = sorted((key for key in entries if _array_index(str(key))), key=int)
    rest = [key for key in entries if not _array_index(str(key))]
    return [entries[key] for key in [*first, *rest]]


def book_from_world(world: Mapping[str, Any], name: str = "") -> dict[str, Any]:
    """SillyTavern's lorebook file as a card's own lorebook, as SillyTavern
    writes one into a card (`convertWorldInfoToCharacterBook`). A card's book
    already is one, and goes as it is."""
    entries = world.get("entries")
    if isinstance(entries, list):
        return json.loads(json.dumps(world))
    result: dict[str, Any] = {"entries": [], "name": name}
    for entry in _js_order(entries) if isinstance(entries, Mapping) else []:
        if not isinstance(entry, Mapping):
            continue

        def e(name: str, entry: Mapping[str, Any] = entry) -> Any:
            return entry.get(name, _ABSENT)

        own = entry.get("extensions") if isinstance(entry.get("extensions"), Mapping) else {}
        result["entries"].append(
            _written(
                {
                    "id": e("uid"),
                    "keys": e("key"),
                    "secondary_keys": e("keysecondary"),
                    "comment": e("comment"),
                    "content": e("content"),
                    "constant": e("constant"),
                    "selective": e("selective"),
                    "insertion_order": e("order"),
                    "enabled": not entry.get("disable"),
                    "position": "before_char" if entry.get("position") == 0 else "after_char",
                    # "ST keys are always regex": a plain one finds the same.
                    "use_regex": True,
                    "extensions": _written(
                        {
                            **json.loads(json.dumps(own)),
                            "position": e("position"),
                            "exclude_recursion": e("excludeRecursion"),
                            "display_index": e("displayIndex"),
                            "probability": _or(e("probability"), None),
                            "useProbability": _or(e("useProbability"), False),
                            "depth": _or(e("depth"), 4),
                            "selectiveLogic": _or(e("selectiveLogic"), 0),
                            "outlet_name": _or(e("outletName"), ""),
                            "group": _or(e("group"), ""),
                            "group_override": _or(e("groupOverride"), False),
                            "group_weight": _or(e("groupWeight"), None),
                            "prevent_recursion": _or(e("preventRecursion"), False),
                            "delay_until_recursion": _or(e("delayUntilRecursion"), False),
                            "scan_depth": _or(e("scanDepth"), None),
                            "match_whole_words": _or(e("matchWholeWords"), None),
                            "use_group_scoring": _or(e("useGroupScoring"), False),
                            "case_sensitive": _or(e("caseSensitive"), None),
                            "automation_id": _or(e("automationId"), ""),
                            "role": _or(e("role"), 0),
                            "vectorized": _or(e("vectorized"), False),
                            "sticky": _or(e("sticky"), None),
                            "cooldown": _or(e("cooldown"), None),
                            "delay": _or(e("delay"), None),
                            "match_persona_description": _or(e("matchPersonaDescription"), False),
                            "match_character_description": _or(
                                e("matchCharacterDescription"), False
                            ),
                            "match_character_personality": _or(
                                e("matchCharacterPersonality"), False
                            ),
                            "match_character_depth_prompt": _or(
                                e("matchCharacterDepthPrompt"), False
                            ),
                            "match_scenario": _or(e("matchScenario"), False),
                            "match_creator_notes": _or(e("matchCreatorNotes"), False),
                            "triggers": _or(e("triggers"), []),
                            "ignore_budget": _or(e("ignoreBudget"), False),
                        }
                    ),
                }
            )
        )
    return result


def write_world(path: Path, book: Mapping[str, Any]) -> None:
    """A card's lorebook as SillyTavern's lorebook file, every setting kept."""
    atomic_write_bytes(path, world_bytes(book))


def world_bytes(book: Mapping[str, Any]) -> bytes:
    """The file `write_world` writes, as bytes (gui/user_files.py)."""
    return utf8(json_for_others(world_from_book(book), indent=2))


# --- other apps' lorebooks, as SillyTavern converts them on import ----------------------------
#
# SillyTavern's lorebook import (world-info.js `importWorldInfo`, release 1.19.0,
# read Nov 5 2026) takes three other apps' lorebooks besides its own, and makes
# each a lorebook file of its own shape, which it then keeps and reads as any
# other: NovelAI's (`convertNovelLorebook`; a .lorebook file, or a picture with
# the book inside), Agnai's memory books (`convertAgnaiMemoryBook`) and RisuAI's
# lorebook exports (`convertRisuLorebook`). They are converted here field by
# field as there, so the rest of this module reads the result as it reads one of
# SillyTavern's own, and what a converter has no place for is gone, as it is
# there. Where a story would have kept it (NovelAI's Always On), the import says
# so (`ReadLorebook.left_out`).

# The keyword of the text in a picture that NovelAI keeps a lorebook in.
NOVEL_PICTURE_KEY = "naidata"
# What SillyTavern's lorebook import offers to open (its file box's `accept`):
# .lorebook is NovelAI's own.
LOREBOOK_SUFFIXES = (".json", ".lorebook", ".png")
# Each other app's lorebook in words, by the name `other_formats` gives it.
_FORMAT_WORDS = {"novel": "a NovelAI", "agnai": "an Agnai", "risu": "a RisuAI"}
# JavaScript's white space, which its `trim()` takes off: not Python's (a BOM
# goes there, a file separator stays).
_JS_SPACE = (
    "\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007"
    "\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
)


def other_formats(data: Any) -> list[str]:
    """Which other apps' lorebooks `data` is marked as, told as
    `importWorldInfo` tells them, each on its own: NovelAI's by any
    `lorebookVersion` (null too), Agnai's by `kind` "memory", RisuAI's by
    `type` "risu". None, and it is SillyTavern's own (or a card's)."""
    if not isinstance(data, Mapping):
        return []
    marked = {
        "novel": "lorebookVersion" in data,
        "agnai": data.get("kind") == "memory",
        "risu": data.get("type") == "risu",
    }
    return [name for name, found in marked.items() if found]


def _field(entry: Any, name: str) -> Any:
    """`entry.name` in JavaScript: what anything but an object hasn't got is
    undefined (an array's `keys` is a function, which JSON leaves out the same)."""
    return entry.get(name, _ABSENT) if isinstance(entry, Mapping) else _ABSENT


def _truthy(value: Any) -> bool:
    """A value as JavaScript's `!!` reads it: an empty list or object is true."""
    if value is _ABSENT or value is None:
        return False
    if isinstance(value, bool | int | float | str):
        return bool(value) and value == value  # NaN is false there
    return True


def _js_split(text: str) -> list[str]:
    """`text.split(',').map(x => x.trim())`: an empty part kept, as there."""
    return [part.strip(_JS_SPACE) for part in text.split(",")]


def _alike(index: int) -> dict[str, Any]:
    """What the three converters set alike on every entry: listed in the
    file's order, before the character, as the system's."""
    return {
        "vectorized": False,
        "selectiveLogic": 0,  # AND ANY
        "position": 0,
        "excludeRecursion": False,
        "delayUntilRecursion": False,
        "displayIndex": index,
        "outletName": "",
        "group": "",
        "groupOverride": False,
        "groupWeight": 100,
        "scanDepth": None,
        "caseSensitive": None,
        "matchWholeWords": None,
        "useGroupScoring": None,
        "automationId": "",
        "role": 0,
        "sticky": None,
        "cooldown": None,
        "delay": None,
        "triggers": [],
        "ignoreBudget": False,
    }


def _world(listed: Any, entry: Callable[[int, Any], dict[str, Any]]) -> dict[str, Any]:
    """A converter's lorebook file: an entry made by `entry` from each one
    listed, keyed by its place, on SillyTavern's new entry. Its `forEach`
    stops on what isn't a list, and on a null entry (whose fields it reads),
    and the import fails."""
    if not isinstance(listed, list):
        raise UnconvertibleLorebook("its entries aren't a list")
    entries: dict[str, Any] = {}
    for index, raw in enumerate(listed):
        if raw is None:
            raise UnconvertibleLorebook(f"entry {index + 1} is empty")
        made = {**_WORLD_TEMPLATE, "uid": index, **entry(index, raw), **_alike(index)}
        entries[str(index)] = _written(made)
    return {"entries": entries}


def world_from_novel(book: Mapping[str, Any]) -> dict[str, Any]:
    """A NovelAI lorebook as SillyTavern's lorebook file, as SillyTavern
    converts one (`convertNovelLorebook`): each entry's keys, text, name and
    whether it is on, its budget priority as the order. NovelAI's other
    settings go (its Always On, where and how much of it goes in, how far
    back its keys are looked for, its categories and phrase bias)."""

    def entry(index: int, raw: Any) -> dict[str, Any]:
        name = _field(raw, "displayName")
        if name is not _ABSENT and not isinstance(name, str):
            # It trims any name there is: on anything but text that stops it.
            raise UnconvertibleLorebook(f"entry {index + 1}'s name isn't text")
        return {
            "key": _field(raw, "keys"),
            "keysecondary": [],
            "comment": name if _truthy(name) else "",
            "content": _field(raw, "text"),
            "constant": False,
            "selective": False,
            "order": _or(_field(_field(raw, "contextConfig"), "budgetPriority"), 0),
            "disable": not _truthy(_field(raw, "enabled")),
            "addMemo": name is not _ABSENT and name.strip(_JS_SPACE) != "",
            "probability": 100,
            "useProbability": True,
        }

    return _world(book.get("entries"), entry)


def world_from_agnai(book: Mapping[str, Any]) -> dict[str, Any]:
    """An Agnai memory book as SillyTavern's lorebook file, as SillyTavern
    converts one (`convertAgnaiMemoryBook`): each entry's keywords, text,
    name and whether it is on, its weight as the order. Its priority goes,
    and the book's own name and description."""

    def entry(_index: int, raw: Any) -> dict[str, Any]:
        return {
            "key": _field(raw, "keywords"),
            "keysecondary": [],
            "comment": _field(raw, "name"),
            "content": _field(raw, "entry"),
            "constant": False,
            "selective": False,
            "order": _field(raw, "weight"),
            "disable": not _truthy(_field(raw, "enabled")),
            "addMemo": _truthy(_field(raw, "name")),
            "probability": 100,
            "useProbability": True,
        }

    return _world(book.get("entries"), entry)


def world_from_risu(book: Mapping[str, Any]) -> dict[str, Any]:
    """A RisuAI lorebook export as SillyTavern's lorebook file, as
    SillyTavern converts one (`convertRisuLorebook`): its keys and second
    keys split at their commas, whether it is always active or selective,
    its insertion order, and its chance of being sent. RisuAI's other
    settings go (its folders, its case setting, its switch for regular
    expressions: a key is one by how it is written, `is_pattern`)."""

    def entry(index: int, raw: Any) -> dict[str, Any]:
        keys, second = _field(raw, "key"), _field(raw, "secondkey")
        # It splits the keys, and any second keys there are: anything but
        # text stops it.
        if not isinstance(keys, str):
            raise UnconvertibleLorebook(f"entry {index + 1}'s keywords aren't text")
        if _truthy(second) and not isinstance(second, str):
            raise UnconvertibleLorebook(f"entry {index + 1}'s second keywords aren't text")
        chance = _field(raw, "activationPercent")
        return {
            "key": _js_split(keys),
            "keysecondary": _js_split(second) if _truthy(second) else [],
            "comment": _field(raw, "comment"),
            "content": _field(raw, "content"),
            "constant": _field(raw, "alwaysActive"),
            "selective": _field(raw, "selective"),
            "order": _field(raw, "insertorder"),
            "disable": False,
            "addMemo": True,
            "probability": _or(chance, 100),
            # The chance itself, as there: 0 is false, and then none is rolled.
            "useProbability": _or(chance, True),
        }

    return _world(book.get("data"), entry)


_CONVERTERS: dict[str, Callable[[Mapping[str, Any]], dict[str, Any]]] = {
    "novel": world_from_novel,
    "agnai": world_from_agnai,
    "risu": world_from_risu,
}


def _lost_converting(kind: str, book: Mapping[str, Any]) -> Counter[str]:
    """What converting `book` lost that a story would have kept, counted as
    LoreImport counts: NovelAI's Always On (its `forceActivation`)."""
    listed = book.get("entries")
    if kind != "novel" or not isinstance(listed, list):
        return Counter()
    always = sum(1 for raw in listed if _truthy(_field(raw, "forceActivation")))
    return Counter({"always_on": always}) if always else Counter()


@dataclass
class ReadLorebook:
    """A lorebook file as SillyTavern's import reads it: the book in its own
    shape (or a card's), and what converting it from another app's lost."""

    book: Mapping[str, Any]
    left_out: Counter[str] = field(default_factory=Counter)

    def lore(
        self, fill: Callable[[str], str] = lambda text: text, came_from: str = ""
    ) -> LoreImport:
        """Its entries as lore (`lore_from_book`), what the conversion lost
        said with what reading them leaves out."""
        imported = lore_from_book(self.book, fill, came_from)
        imported.left_out.update(self.left_out)
        return imported

    def notes(self) -> list[str]:
        """What converting it lost, in words, one sentence each."""
        return LoreImport(left_out=Counter(self.left_out)).notes()


# The largest lorebooks people write hold some hundreds of entries, a few
# thousand at most. A small file can hold any number of a few bytes each (a
# card's picture packs them): a hundred thousand held the window for seconds
# and took a quarter of a gigabyte as a story's lore.
ENTRIES_MOST = 10_000


def too_many_entries(book: Any) -> str | None:
    """Why a lorebook, whichever app's, isn't read in, or None."""
    if not isinstance(book, Mapping):
        return None
    listed = [book.get(name) for name in ("entries", "data")]
    count = max((len(found) for found in listed if isinstance(found, Mapping | list)), default=0)
    if count <= ENTRIES_MOST:
        return None
    return f"holds {count:,} entries, and SealedLore reads {ENTRIES_MOST:,} at most"


def lorebook_of(data: Any, name: str, *, picture: bool = False) -> ReadLorebook:
    """A lorebook file's JSON as SillyTavern's import takes it: another app's
    converted into its own shape, its own (or a card's book) as it is.
    `picture` for what a picture held, which it takes only as another app's.
    LorebookError, in words, for anything else. A file marked as two apps'
    it converts twice, and its server can't read the pair: refused too."""
    unread = too_many_entries(data)
    if unread is not None:
        raise LorebookError(f"{name} {unread}.")
    formats = other_formats(data)
    if len(formats) > 1:
        both = " and ".join(_FORMAT_WORDS[kind] for kind in formats)
        raise UnconvertibleLorebook(
            f"{name} is marked as {both} lorebook at once, which SillyTavern can't import either."
        )
    if formats:
        kind = formats[0]
        try:
            world = _CONVERTERS[kind](data)
        except UnconvertibleLorebook as exc:
            raise UnconvertibleLorebook(
                f"{name} is {_FORMAT_WORDS[kind]} lorebook that SillyTavern can't import "
                f"either: {exc}."
            ) from exc
        return ReadLorebook(world, _lost_converting(kind, data))
    if picture:
        raise LorebookError(f"{name} has no lorebook in it.")
    if not looks_like_lorebook(data):
        raise LorebookError(f"{name} isn't a SillyTavern lorebook.")
    return ReadLorebook(data)


# --- a card's own lorebook, edited in place -------------------------------------------------
#
# Your characters keep a card's lorebook as it came (TavernFields.character_book):
# the spec's shape (entries in a list), or SillyTavern's own (entries keyed
# by number) that some cards carry. The editor reads and writes each field
# under the name the book's own shape gives it (`numbered`: SillyTavern's,
# else the spec's), or the other where the entry has only that, so an edit
# changes only what was edited, reaches whoever reads the book, and the book
# goes out again in its own shape. Following the entry alone, an entry of
# SillyTavern's shape missing a field was given the spec's name for it,
# which SillyTavern never reads.

# A field as the editor names it: the spec's name, then SillyTavern's.
_ALIASES = {
    "keys": ("keys", "key"),
    "secondary_keys": ("secondary_keys", "keysecondary"),
    "insertion_order": ("insertion_order", "order"),
    "case_sensitive": ("case_sensitive", "caseSensitive"),
}
# What the editor shows in fields of its own; the rest of an entry is edited
# as JSON (`entry_rest`).
EDITED = (
    "comment",
    "name",
    "keys",
    "key",
    "secondary_keys",
    "keysecondary",
    "content",
    "constant",
    "enabled",
    "disable",
    "selective",
    "use_regex",
    "case_sensitive",
    "caseSensitive",
    "insertion_order",
    "order",
)
BOOK_EDITED = ("name", "description", "entries")


def _name_in(raw: Mapping[str, Any], field_name: str, numbered: bool) -> str:
    names = _ALIASES.get(field_name, (field_name,))
    names = names[::-1] if numbered else names
    return next((name for name in names if name in raw), names[0])


def entry_get(
    raw: Mapping[str, Any], field_name: str, default: Any = None, *, numbered: bool = False
) -> Any:
    return raw.get(_name_in(raw, field_name, numbered), default)


def entry_set(raw: dict[str, Any], field_name: str, value: Any, *, numbered: bool = False) -> None:
    raw[_name_in(raw, field_name, numbered)] = value


def entry_title(raw: Mapping[str, Any]) -> str:
    return str(raw.get("comment") or raw.get("name") or "").strip()


def set_entry_title(raw: dict[str, Any], title: str) -> None:
    """The title is SillyTavern's memo (`comment`); a spec entry's `name`
    follows it where it has one."""
    raw["comment"] = title
    if "name" in raw:
        raw["name"] = title


def entry_keys(
    raw: Mapping[str, Any], field_name: str = "keys", *, numbered: bool = False
) -> list[str]:
    return _keys(entry_get(raw, field_name, numbered=numbered))


def entry_case_sensitive(raw: Mapping[str, Any], *, numbered: bool = False) -> bool:
    """SillyTavern's own entry by its `caseSensitive`; a card's by the spec's
    field or its extensions' (the one SillyTavern reads there)."""
    if numbered:
        return bool(entry_get(raw, "case_sensitive", numbered=True))
    ext = raw.get("extensions")
    in_ext = ext.get("case_sensitive") if isinstance(ext, Mapping) else None
    return bool(entry_get(raw, "case_sensitive") or in_ext)


def set_entry_case_sensitive(raw: dict[str, Any], on: bool, *, numbered: bool = False) -> None:
    """A card's entry has it in its extensions too, made for it if need be:
    SillyTavern reads only those there (`convertCharacterBook`), so written
    only where they had it, the tick never reached it."""
    entry_set(raw, "case_sensitive", on, numbered=numbered)
    if not numbered and raw.get("extensions") is None:
        raw["extensions"] = {}
    ext = raw.get("extensions")
    if isinstance(ext, dict) and (not numbered or "case_sensitive" in ext):
        ext["case_sensitive"] = on


def entry_enabled(raw: Mapping[str, Any], *, numbered: bool = False) -> bool:
    """SillyTavern's own entry is switched off by `disable`, a card's by the
    spec's `enabled`; the other counts where an entry has only that."""
    names = ("disable", "enabled") if numbered else ("enabled", "disable")
    name = next((name for name in names if name in raw), None)
    if name is None:
        return True
    return not raw[name] if name == "disable" else bool(raw[name])


def set_entry_enabled(raw: dict[str, Any], enabled: bool, *, numbered: bool = False) -> None:
    """Under the book's own name for it, and kept in step under the other
    where the entry has that too."""
    if numbered or "disable" in raw:
        raw["disable"] = not enabled
    if not numbered or "enabled" in raw:
        raw["enabled"] = enabled


def entry_selective(raw: Mapping[str, Any], *, numbered: bool = False) -> bool:
    """Whether its second keywords count: SillyTavern's own entry is selective
    unless it says not (its new entry is), a card's only if it says so
    (`selective || false`, convertCharacterBook)."""
    return bool(raw.get("selective", numbered))


# How SillyTavern weighs an entry's second keywords (`selectiveLogic`), by its
# own numbers, in the order its menu lists them.
SELECTIVE_LOGIC = (
    (0, "sent only if one of them is mentioned too"),  # AND ANY
    (3, "sent only if all of them are mentioned too"),  # AND ALL
    (2, "not sent if one of them is mentioned"),  # NOT ANY
    (1, "not sent if all of them are mentioned"),  # NOT ALL
)


def entry_logic(raw: Mapping[str, Any], *, numbered: bool = False) -> int:
    """SillyTavern's `selectiveLogic` for the entry: its own entry has it at
    the top, a card's in its extensions (what `convertCharacterBook` reads);
    0, "one of them too", where it says nothing SillyTavern knows."""
    ext = raw.get("extensions")
    value = (
        raw.get("selectiveLogic")
        if numbered
        else (ext.get("selectiveLogic") if isinstance(ext, Mapping) else None)
    )
    return value if value in (0, 1, 2, 3) and not isinstance(value, bool) else 0


def set_entry_logic(raw: dict[str, Any], logic: int, *, numbered: bool = False) -> None:
    if numbered:
        raw["selectiveLogic"] = logic
        return
    if not isinstance(raw.get("extensions"), dict):
        raw["extensions"] = {}
    raw["extensions"]["selectiveLogic"] = logic


def book_entries(book: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The book's own entry objects, in its order, to change in place."""
    return entries_of(book)  # type: ignore[return-value]


def new_book(name: str = "") -> dict[str, Any]:
    """An empty lorebook in the spec's shape, for a card that had none."""
    return character_book_from_lore([], name=name)


def add_entry(book: dict[str, Any]) -> dict[str, Any]:
    """A new, empty entry at the end of the book, in the book's own shape.
    In SillyTavern's, numbered as it numbers one (`getFreeWorldEntryUid`):
    the first number no entry is kept under. Numbered past the highest
    `uid`, it took the place of an entry kept under that number but with
    another uid, or none."""
    entries = book.get("entries")
    if isinstance(entries, Mapping):
        found = [entry for entry in entries.values() if isinstance(entry, Mapping)]
        taken = {str(key) for key in entries}
        uid = next(number for number in itertools.count() if str(number) not in taken)
        raw = _entry(uid, LoreEntry(title="", content=""))
        # Listed after the others, as SillyTavern puts an entry it moves in.
        raw["displayIndex"] = max([*(_shown_at(entry) for entry in found), -1]) + 1
        entries[str(uid)] = raw
        return raw
    if not isinstance(entries, list):
        entries = book["entries"] = []
    ids = [_int(entry.get("id"), -1) for entry in entries if isinstance(entry, Mapping)]
    raw = character_book_from_lore([LoreEntry(title="", content="")])["entries"][0]
    raw["id"] = max([*ids, -1]) + 1
    entries.append(raw)
    return raw


def remove_entry(book: dict[str, Any], raw: Mapping[str, Any]) -> None:
    entries = book.get("entries")
    if isinstance(entries, Mapping):
        for key, entry in list(entries.items()):
            if entry is raw:
                del entries[key]
    elif isinstance(entries, list):
        book["entries"] = [entry for entry in entries if entry is not raw]


def copy_entry(book: dict[str, Any], raw: Mapping[str, Any]) -> dict[str, Any]:
    """Another entry like `raw`, under a number of its own, right after it
    (in SillyTavern's own shape, after the others: its order is its own)."""
    new = add_entry(book)
    number = {key: new[key] for key in ("uid", "id", "displayIndex") if key in new}
    new.clear()
    new.update(json.loads(json.dumps(raw)))
    new.update(number)
    entries = book.get("entries")
    if isinstance(entries, list) and any(entry is raw for entry in entries):
        del entries[next(i for i, e in enumerate(entries) if e is new)]
        entries.insert(next(i for i, e in enumerate(entries) if e is raw) + 1, new)
        # The copy took the original's display index too, and SillyTavern lists
        # by that first: every entry carrying one is given its place again, as
        # a move does (`_renumber_list`).
        _renumber_list(entries)
    return new


def _renumber_list(entries: list[Any]) -> None:
    """A card's book's display indexes as their places in its list, for the
    entries that carry one (SillyTavern writes it on a card's); one with
    none, or null, goes by its place in the list already."""
    for index, entry in enumerate(entries):
        ext = entry.get("extensions") if isinstance(entry, Mapping) else None
        if isinstance(ext, dict) and ext.get("display_index") is not None:
            ext["display_index"] = index


def move_entry(book: dict[str, Any], raw: Mapping[str, Any], step: int) -> bool:
    """`raw` a place earlier (`step` -1) or later (+1) in the book's own
    order (`book_entries`); False where it can't go. A card's book moves it
    in its list, and every entry with the display index SillyTavern writes
    on a card's (`extensions.display_index`) is given its new place there:
    SillyTavern lists by that before the list's order (`world_from_book`),
    and the old numbers put the entry back. In SillyTavern's own shape the
    entries are listed by their `displayIndex`, each renumbered in the new
    order."""
    entries = book.get("entries")
    if isinstance(entries, list):
        # Only entries are places: anything else in the list stays put.
        places = [index for index, entry in enumerate(entries) if isinstance(entry, Mapping)]
        at = next((n for n, index in enumerate(places) if entries[index] is raw), None)
        if at is None or not 0 <= at + step < len(places):
            return False
        here, there = places[at], places[at + step]
        entries[here], entries[there] = entries[there], entries[here]
        _renumber_list(entries)
        return True
    order = book_entries(book)
    at = next((n for n, entry in enumerate(order) if entry is raw), None)
    if at is None or not 0 <= at + step < len(order):
        return False
    order[at], order[at + step] = order[at + step], order[at]
    for index, entry in enumerate(order):
        entry["displayIndex"] = index
    return True


def entry_rest(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Everything on an entry the editor has no field for (its order, its
    place in the prompt, SillyTavern's own settings), to edit as JSON."""
    return {key: value for key, value in raw.items() if key not in EDITED}


def set_entry_rest(raw: dict[str, Any], rest: Mapping[str, Any]) -> None:
    for key in [key for key in raw if key not in EDITED]:
        del raw[key]
    raw.update({key: value for key, value in rest.items() if key not in EDITED})


def book_rest(book: Mapping[str, Any]) -> dict[str, Any]:
    """The book's own settings beyond its name and description (how deep
    SillyTavern scans, its budget, recursion, other apps' settings)."""
    return {key: value for key, value in book.items() if key not in BOOK_EDITED}


def set_book_rest(book: dict[str, Any], rest: Mapping[str, Any]) -> None:
    for key in [key for key in book if key not in BOOK_EDITED]:
        del book[key]
    book.update({key: value for key, value in rest.items() if key not in BOOK_EDITED})


def _file_bytes(path: Path) -> bytes:
    """A file's bytes, refused in plain words when it can't be read or is
    too large to be what is wanted."""
    try:
        if Path(path).stat().st_size > MAX_BYTES:
            raise LorebookError(f"{Path(path).name} is too large to read.")
        return Path(path).read_bytes()
    except OSError as exc:
        raise LorebookError(f"Couldn't read {path}: {exc.strerror or exc}") from exc


def _sized(data: bytes, name: str) -> bytes:
    """`data`, read already, refused as `_file_bytes` refuses a file."""
    if len(data) > MAX_BYTES:
        raise LorebookError(f"{name} is too large to read.")
    return data


def read_json(path: Path) -> Any:
    """A JSON file, refused in plain words when it can't be one."""
    return json_of(_file_bytes(path), Path(path).name)


def json_of(data: bytes, name: str) -> Any:
    """JSON from a file's bytes (or a download's), refused in plain words."""
    if len(data) > MAX_BYTES:
        raise LorebookError(f"{name} is too large to read.")
    try:
        return outside_json(data.decode("utf-8-sig"), values=VALUES_USUAL)
    except UnicodeDecodeError as exc:
        raise LorebookError(f"{name} isn't a text file.") from exc
    except NestedTooDeep as exc:
        # Kept, it would be nested in the story past what its backup reads.
        raise NestedLorebook(f"{name} is nested deeper than any lorebook.") from exc
    except NumberTooLong as exc:
        raise LorebookError(
            f"{name} holds a whole number of thousands of digits, so it can't be read."
        ) from exc
    except TooManyItems as exc:
        raise OversizeLorebook(
            f"{name} holds far more lists, objects or values than any lorebook."
        ) from exc
    except json.JSONDecodeError as exc:
        raise LorebookError(f"{name} isn't valid JSON (line {exc.lineno}).") from exc


def lorebook_in_picture(data: bytes, name: str) -> Any:
    """The lorebook a picture holds, found as SillyTavern finds one
    (`extractDataFromPng`): JSON in base64, in the text NovelAI names
    "naidata". Its JSON is read as UTF-8, where SillyTavern reads it a byte
    to a letter and garbles every one that isn't plain English."""
    try:
        text = text_chunks(data, lambda keyword: keyword == NOVEL_PICTURE_KEY)
    except PngTextError as exc:
        raise LorebookError(f"{name} has no lorebook in it.") from exc
    if NOVEL_PICTURE_KEY not in text:
        raise LorebookError(f"{name} has no lorebook in it.")
    encoded = "".join(text[NOVEL_PICTURE_KEY].split())
    try:
        return json_of(base64.b64decode(encoded + "=" * (-len(encoded) % 4), validate=True), name)
    except ValueError as exc:  # bad base64 (binascii.Error), or not JSON (LorebookError)
        raise LorebookError(f"{name} has a lorebook in it that can't be read.") from exc


def open_lorebook(path: Path, data: bytes | None = None) -> ReadLorebook:
    """A lorebook file as SillyTavern's import reads one (`importWorldInfo`):
    a picture by the lorebook NovelAI keeps in it, anything else as JSON,
    each taken as `lorebook_of` takes it. LorebookError, in words, else.
    `data`: its bytes, read already (gui/user_files.py)."""
    name = Path(path).name
    try:
        data = _file_bytes(path) if data is None else _sized(data, name)
        if data.startswith(PNG_SIGNATURE):
            return lorebook_of(lorebook_in_picture(data, name), name, picture=True)
        return lorebook_of(json_of(data, name), name)
    except RecursionError as exc:
        # Nested past any real one: it escaped as an error the window never
        # catches, and the import did nothing without a word.
        raise LorebookError(f"{name} is nested deeper than any lorebook.") from exc


def read_lorebook(path: Path) -> Mapping[str, Any]:
    """A lorebook file's book, as SillyTavern keeps it (`open_lorebook`)."""
    return open_lorebook(path).book


def is_converted_lorebook(path: Path, raw: bytes | None = None) -> bool:
    """Whether a file is another app's lorebook SillyTavern's import converts,
    told as there: any .lorebook file (NovelAI's own name for one), a picture
    with one of them in it, or JSON marked as one (`other_formats`). Whether
    it converts is for `open_lorebook` to say, in words."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".lorebook":
        return True
    if suffix not in LOREBOOK_SUFFIXES:
        return False
    try:
        data = _file_bytes(path) if raw is None else _sized(raw, path.name)
        found = (
            lorebook_in_picture(data, path.name)
            if data.startswith(PNG_SIGNATURE)
            else json_of(data, path.name)
        )
    except (LorebookError, RecursionError):
        return False
    return bool(other_formats(found))


def write_lorebook(path: Path, entries: Sequence[LoreEntry]) -> None:
    atomic_write_bytes(Path(path), lorebook_bytes(entries))


def lorebook_bytes(entries: Sequence[LoreEntry]) -> bytes:
    """The file `write_lorebook` writes, as bytes (gui/user_files.py)."""
    return utf8(json_for_others(book_from_lore(entries), indent=2))
