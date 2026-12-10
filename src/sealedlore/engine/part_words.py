"""Placeholders for the words a story uses of a part a player may swap: its
name and its pronouns, written in a plot as `{Elena}` and `{Elena:they}`,
filled with whoever plays the part (the author, Dec 10 2026: names and
pronouns turned into placeholders in the plot editor, at a button, by the
same detection the importer uses, the author checking what it found).

A name placeholder holds the name as the text said it (`{Elena Ruiz}`,
`{Elena}`, `{Ruiz}`, `{Ellie}`) and is filled with the same form of the name
of whoever plays the part. A pronoun placeholder holds a name of the part and
the pronoun's role, said as "they" says it, since only "they" has a word for
each (`they`, `them`, `their`, `theirs`, `themselves`; capitalised, so is the
word filled in), and is filled with that role's word for the gender of
whoever plays it: `{Elena:their}` is "her" for a woman, "his" for a man.

`mark` finds where a text names a part or may mean them by a he or she, as
placeholders to make: names are sure; a pronoun is sure only when the
sentence, and the one before it, name nobody else it could be. Pure."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from sealedlore.engine.validators import TITLES, name_forms
from sealedlore.models.character import Character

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


GENDERS = ("male", "female")
ROLES = ("they", "them", "their", "theirs", "themselves")
WORDS = {
    "male": ("he", "him", "his", "his", "himself"),
    "female": ("she", "her", "her", "hers", "herself"),
}
_PLACEHOLDER = re.compile(r"\{([^{}\n:]{1,80}?)(?::([A-Za-z]+))?\}")
# Words that come after an object "her" ("tells her that", "gives her the
# key"), not after a possessive one ("her brother"); and after a "his" that
# stands alone ("the choice is his to make").
_NOT_OWNED = frozenset(
    """
    to and or but nor in on at with for from by as that than again back away up down out
    off over into onto across through the a an alone here there now then too so if when
    while before after until since about around behind beside toward towards under upon
    once still yet ever never home first last more less all both nothing something
    anything everything is was be been
    """.split()
)
_SENTENCE_END = re.compile(r"(?<=[.!?…])[\"”’)]*\s+")
_LETTERS = re.compile(r"[A-Za-z]+")


@dataclass
class Player:
    """Who plays a part now: the card the plot was written with (its names
    are what the placeholders hold), the name they go by and their gender
    ("male", "female", or None for "they")."""

    original: Character
    name: str
    gender: str | None


@dataclass(frozen=True)
class Mark:
    """A placeholder to make: `old` (at `start` to `end` in the text) becomes
    `new`. `sure`: a name, or a pronoun nobody else nearby could be."""

    start: int
    end: int
    old: str
    new: str
    sure: bool


def has_placeholders(text: str | None) -> bool:
    return bool(text) and _PLACEHOLDER.search(text) is not None


def keys_of(card: Character) -> list[str]:
    """The names a placeholder may hold for this part, longest first: the
    whole name, its given and family names, and aliases that are names."""
    keys = {card.name.strip(), *_name_parts(card.name)}
    keys |= {alias.strip() for alias in card.aliases if alias.strip()[:1].isupper()}
    return sorted((key for key in keys if key), key=lambda key: (-len(key), key))


def _capitalised(word: str, like: str) -> str:
    return word[:1].upper() + word[1:] if like[:1].isupper() else word


def fill(text: str, players: Sequence[Player]) -> str:
    """Every placeholder of `text` filled for whoever plays each part; one
    naming no part of `players` is left as it is."""
    if not text or "{" not in text:
        return text
    lookup = {key.casefold(): player for player in players for key in keys_of(player.original)}

    def one(match: re.Match) -> str:
        key, role = match.group(1).strip(), match.group(2)
        player = lookup.get(key.casefold())
        if player is None:
            return match.group(0)
        if role is not None:
            if role.casefold() not in ROLES:
                return match.group(0)
            gender = player.gender if player.gender in WORDS else None
            word = (
                role.casefold() if gender is None else WORDS[gender][ROLES.index(role.casefold())]
            )
            return _capitalised(word, role)
        if player.name == player.original.name:
            return key
        pairs = {
            old.casefold(): new
            for old, new in name_pairs(player.original, Character(name=player.name))
        }
        return pairs.get(key.casefold(), player.name)

    return _PLACEHOLDER.sub(one, text)


def _role(word: str, after: str, gender: str) -> str:
    """The "they" word for a he or she: an ambiguous "her" or "his" by the
    word after it."""
    lowered = word.casefold()
    owned = bool(after) and after.casefold() not in _NOT_OWNED
    if gender == "female" and lowered == "her":
        return "their" if owned else "them"
    if gender == "male" and lowered == "his":
        return "their" if owned else "theirs"
    return ROLES[WORDS[gender].index(lowered)]


def _inside_braces(text: str, start: int) -> bool:
    return text.rfind("{", 0, start) > text.rfind("}", 0, start)


def mark(
    text: str, card: Character, gender: str | None, others: Sequence[Character] = ()
) -> list[Mark]:
    """Where `text` names this part (sure), and where a he or she of their
    gender in a sentence naming them, or after one that does, may mean them
    (sure only when the two sentences name nobody among `others` who could
    be meant: anyone of the same gender or of none said). Nothing already
    a placeholder is marked again."""
    if not text:
        return []
    marks: list[Mark] = []
    taken: list[tuple[int, int]] = []
    for key in keys_of(card):
        pattern = re.compile(rf"(?<![\w{{]){re.escape(key)}(?![\w}}])")
        for found in pattern.finditer(text):
            start, end = found.span()
            if _inside_braces(text, start) or any(a < end and start < b for a, b in taken):
                continue
            taken.append((start, end))
            marks.append(Mark(start, end, found.group(0), "{" + key + "}", True))
    if gender in WORDS:
        short = (_name_parts(card.name) or [card.name])[0]
        words = set(WORDS[gender])
        rivals = [
            o for o in others if o.id != card.id and getattr(o, "gender", None) in (None, gender)
        ]
        position, before = 0, ""
        for sentence in _SENTENCE_END.split(text):
            start_at = text.find(sentence, position)
            position = start_at + len(sentence)
            near = f"{before} {sentence}"
            if mentions_part(near, card):
                sure = not any(mentions_part(near, rival) for rival in rivals)
                for word in _LETTERS.finditer(sentence):
                    if word.group(0).casefold() not in words:
                        continue
                    start = start_at + word.start()
                    if _inside_braces(text, start):
                        continue
                    rest = _LETTERS.search(text, start + len(word.group(0)))
                    between = text[start + len(word.group(0)) : rest.start()] if rest else ""
                    after = rest.group(0) if rest and not re.search(r"[^\s]", between) else ""
                    role = _role(word.group(0), after, gender)
                    marks.append(
                        Mark(
                            start,
                            start + len(word.group(0)),
                            word.group(0),
                            "{" + short + ":" + _capitalised(role, word.group(0)) + "}",
                            sure,
                        )
                    )
            before = sentence
    return sorted(marks, key=lambda m: m.start)


def mentions_part(text: str, card: Character) -> bool:
    """Whether `text` names this card, by a name form or a placeholder."""
    if any(
        re.search(rf"\{{{re.escape(key)}(?::[A-Za-z]+)?\}}", text, re.IGNORECASE)
        for key in keys_of(card)
    ):
        return True
    return any(
        re.search(rf"(?<!\w){re.escape(form)}(?!\w)", text) for form in name_forms(card) if form
    )


def apply(text: str, marks: Sequence[Mark]) -> str:
    """`text` with the marks taken made, from the end back so places hold."""
    for item in sorted(marks, key=lambda m: m.start, reverse=True):
        if text[item.start : item.end] == item.old:
            text = text[: item.start] + item.new + text[item.end :]
    return text
