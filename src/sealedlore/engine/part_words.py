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
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import quote

from sealedlore.engine.validators import TITLES, name_forms
from sealedlore.models.character import Character
from sealedlore.models.plot_file import CharacterDoc, PlotDocument

# A part of a name that is a word: letters, an apostrophe or a hyphen between.
_WORD = re.compile(r"[^\W\d_]+(?:['’-][^\W\d_]+)*")
# "J.", "J.R.", "K": an initial, never said alone.
_INITIAL = re.compile(r"(?:[^\W\d_]\.)*[^\W\d_]\.?")
# A nickname in quotes or brackets within a name: Jack "Red" Harlow.
_NICKNAME = re.compile(r"[\"“(][^\"“”()]*[\"”)]")


def _is_name(word: str) -> bool:
    """A capital in it ("d'Artagnan" has one) and no title."""
    return any(c.isupper() for c in word) and word.strip(".").casefold() not in TITLES


# Words a description begins with, never a name's first word.
_DESCRIBING = frozenset(
    "the a an my your our their his her its this that no some any every another".split()
)
# Words before a name that say what someone is like, or what kind of thing:
# "Old Tom" is Tom, "Unit Seven" is Seven.
_QUALITIES = frozenset(
    "old young big little great good mad blind poor dear wild fat unit number subject patient "
    "project".split()
)
# Small words within a name ("Ludwig van Beethoven"), and those a family name
# may begin with ("Van Helsing" is Helsing; "Ben Carter" is not Carter).
_PARTICLES = frozenset(
    "de van von da di du des del della dos das den der ten ter la le el al bin ibn ben abu "
    "mac mc san st y e zu af av ap".split()
)
_BEGINNING = frozenset("van von de la le el san st mc".split())
# What a name goes on to be called: "Calix the Unbound", "Elena of Stonebridge".
_EPITHET = frozenset("the of".split())
_SUFFIX = re.compile(r"(?i:jr|sr|esq|ph\.?d|m\.?d)\.?|[IVX]{2,}")


@lru_cache(maxsize=4096)
def _name_parts(name: str) -> tuple[str, ...]:
    """The words of a name that are names: its titles, initials and suffixes
    left out ("Investigator Teodor Vance", "Thomas A. Reed Jr."), and an
    epithet after "the" or "of" too ("Calix the Unbound" is Calix, "Elena of
    Stonebridge" Elena): "the Unbound" said alone is no surname to rename,
    and Stonebridge is a place."""
    words = _NICKNAME.sub(" ", name).split()
    if not words or words[0].casefold() in _DESCRIBING:
        # A part named as a description ("The survivor", "Your partner",
        # "THE PLAYER'S PARTNER") has no given or family name: only the whole
        # is theirs. Split, swapping someone in renamed every "The" and
        # "Your" in the story ("The cities fell" → "Mara cities fell").
        return ()
    kept: list[str] = []
    for word in words:
        folded = word.strip(".,").casefold()
        if kept and (folded in _EPITHET or (word.islower() and folded not in _PARTICLES)):
            break
        kept.append(word.rstrip(","))
        if word.endswith(","):
            break
    while len(kept) > 1 and kept[0].strip(".").casefold() in _QUALITIES | _BEGINNING:
        del kept[0]
    while len(kept) > 1 and _SUFFIX.fullmatch(kept[-1]):
        del kept[-1]
    parts = [word for word in kept if _is_name(word)]
    return tuple(word for word in parts if not _INITIAL.fullmatch(word)) or tuple(parts[:1])


# How a text says a name: whole, as a given or a family name, or by an alias.
WHOLE, GIVEN, FAMILY, ALIAS = "whole", "given", "family", "alias"


def forms_of(card: Character) -> dict[str, str]:
    """Each way a story's words may say this card's name, and which it is:
    the whole name (one of a single word is said as a first name is: "John
    hears of it"), its given and family names (a middle name is nobody's to
    say alone), and the aliases that are names rather than epithets ("Ellie",
    not "the medic")."""
    whole = card.name.strip()
    parts = _name_parts(whole)
    found: dict[str, str] = {}
    if whole:
        found[whole] = WHOLE if len(whole.split()) > 1 else GIVEN
    if len(parts) > 1:
        found.setdefault(parts[0], GIVEN)
        found.setdefault(parts[-1], FAMILY)
    elif parts:
        # A name of one part with a title before it is a family name
        # ("Captain Thorne" is Thorne), as after an initial or a "Van"; with
        # an epithet after it, a given name ("Calix the Unbound" is Calix).
        first = whole.split()[0]
        family = first != parts[0] and (
            not _is_name(first)
            or _INITIAL.fullmatch(first) is not None
            or first.strip(".").casefold() in _BEGINNING
        )
        found.setdefault(parts[0], FAMILY if family else GIVEN)
    for alias in card.aliases:
        alias = alias.strip()
        if alias and _is_name(alias.split()[0]):
            found.setdefault(alias, ALIAS)
    return {form: how for form, how in found.items() if len(form) >= 2 or form == whole}


def _said_as(name: str, how: str) -> str:
    """A name said `how`: its given name for a given name, its family name
    for a family name. One that isn't a given name and a family name is said
    by the one word of it that is a name ("Captain Vex" is Vex), or whole
    ("The Wanderer", "Unit K-7"): never by an article or an epithet."""
    whole = name.strip()
    parts = _name_parts(whole)
    if how == WHOLE or not parts or not all(_WORD.fullmatch(p) for p in (parts[0], parts[-1])):
        return whole
    return parts[-1] if how == FAMILY else parts[0]


def said_for(card: Character, form: str, how: str) -> str:
    """What the story's words say of `card` where they said `form` of
    whoever had the part when they were written; `form` itself while it is
    a name of theirs."""
    return form if forms_of(card).get(form) == how else _said_as(card.name, how)


def words_of_names(cards: Sequence[Character]) -> set[str]:
    """Every word of these cards' names and aliases, casefolded: a word of
    someone else's name is no one's to rename."""
    return {
        word.casefold()
        for card in cards
        for name in (card.name, *card.aliases)
        for word in name.split()
    }


def name_pairs(
    original: Character, newcomer: Character, others: Sequence[Character] = ()
) -> list[tuple[str, str]]:
    """What the story's words should say instead of what: each form of the
    original's name (`forms_of`), a part of it only when it is no one else's
    ("Elena" of "Elena Ruiz", not "Captain" nor a surname a sister shares),
    with the same form of the new name. Longest first, each looked for once."""
    shared = words_of_names(others)
    whole = original.name.strip()
    newcomer = Character(name=newcomer.name)
    pairs = {
        form: said_for(newcomer, form, how)
        for form, how in forms_of(original).items()
        if form == whole or form.casefold() not in shared
    }
    return sorted(
        ((old, new) for old, new in pairs.items() if old != new),
        key=lambda pair: len(pair[0]),
        reverse=True,
    )


GENDERS = ("male", "female")
ROLES = ("they", "them", "their", "theirs", "themselves")
WORDS = {
    "male": ("he", "him", "his", "his", "himself"),
    "female": ("she", "her", "her", "hers", "herself"),
}
PLACEHOLDER = re.compile(r"\{([^{}\n:]{1,80}?)(?::([A-Za-z]+))?\}")
# A name a swap found in a story's own words (engine/swap.py), kept in that
# text's template as whose it is and how it was said, `{@<card id>:given:Elena}`,
# so a later swap fills it again and never takes it for someone else's. Never
# in a plot file: `PLACEHOLDER` doesn't match one.
_FOUND = r"\{@([^{}:\n]+):(whole|given|family|alias):([^{}\n]+)\}"
TOKEN = re.compile(_FOUND + "|" + PLACEHOLDER.pattern)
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
    ("male", "female", or None for "they"), and their aliases."""

    original: Character
    name: str
    gender: str | None
    aliases: Sequence[str] = ()
    # The name the story's words last had for them, where a swap put it in.
    was: str | None = None

    def says(self, form: str, how: str) -> str:
        """What the story's words say of them where they said `form`."""
        return _says(self.name, tuple(self.aliases), form, how)

    def now(self) -> Character:
        return Character(name=self.name, aliases=list(self.aliases))

    def keys_now(self) -> list[str]:
        """The names a placeholder may hold for whoever plays the part now,
        when that isn't the card the plot was written with."""
        return [] if self.name == self.original.name else keys_of(self.now())

    def how(self, key: str) -> str:
        """How a placeholder holding `key` says the name."""
        for card in (self.original, self.now()):
            for form, how in forms_of(card).items():
                if form.casefold() == key.casefold():
                    return how
        return WHOLE


@lru_cache(maxsize=4096)
def _says(name: str, aliases: tuple[str, ...], form: str, how: str) -> str:
    return said_for(Character(name=name, aliases=list(aliases)), form, how)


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
    return bool(text) and PLACEHOLDER.search(text) is not None


def keys_of(card: Character) -> list[str]:
    """The names a placeholder may hold for this part, longest first: the
    whole name, its given and family names, and aliases that are names."""
    keys = {card.name.strip(), *_name_parts(card.name)}
    keys |= {alias.strip() for alias in card.aliases if alias.strip()[:1].isupper()}
    return sorted((key for key in keys if key), key=lambda key: (-len(key), key))


def _capitalised(word: str, like: str) -> str:
    return word[:1].upper() + word[1:] if like[:1].isupper() else word


def found_mark(card: Character, form: str, how: str) -> str | None:
    """A name found in the story's own words as its template keeps it (see
    `TOKEN`); None for a name no mark can hold."""
    if any(c in form for c in "{}\n"):
        return None
    return f"{{@{quote(card.id, safe='')}:{how}:{form}}}"


def by_key(players: Sequence[Player]) -> dict[str, Player]:
    """Whose part each name a placeholder may hold is: a name of the card
    the plot was written with, else one of whoever plays the part now (a
    text written since a swap: the story shows no other name)."""
    lookup = {key.casefold(): player for player in players for key in player.keys_now()}
    lookup |= {key.casefold(): player for player in players for key in keys_of(player.original)}

    # A whole name is decisive even if another card uses it as a surname or alias.
    lookup.update((player.original.name.strip().casefold(), player) for player in players)
    return lookup


def parts_named(text: str, players: Sequence[Player]) -> set[str]:
    """The parts (their cards' ids) `text` has a name placeholder for: their
    names are written as placeholders there, and the same word left plain
    ("{Will} runs the ferry. Will anyone cross?") is not their name."""
    if "{" not in text:
        return set()
    lookup = by_key(players)
    held = (
        lookup.get(match.group(1).strip().casefold())
        for match in PLACEHOLDER.finditer(text)
        if match.group(2) is None
    )
    return {player.original.id for player in held if player is not None}


def fill(text: str, players: Sequence[Player], *, others_later: bool = False) -> str:
    """Every placeholder of `text` filled for whoever plays each part, and
    every name a swap found in it; one naming no part of `players` is left
    as it is. One pass: what is filled in is never read again. A name found
    of someone not in `players` (taken out of the story since) is said as it
    was, or with `others_later` stays to be filled."""
    if not text or "{" not in text:
        return text
    lookup = by_key(players)
    by_id = {quote(player.original.id, safe=""): player for player in players}

    def one(match: re.Match) -> str:
        found, how, form, key, role = match.groups()
        if found is not None:
            player = by_id.get(found)
            if player is None:
                return match.group(0) if others_later else form
            return player.says(form, how)
        key = key.strip()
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
        return player.says(key, player.how(key))

    return TOKEN.sub(one, text)


def _said_then(mark: re.Match, players: Sequence[Player], lookup: dict[str, Player]) -> set[str]:
    """What the story's words can say where `mark` is, if its author has left
    them as they were filled: the name last put in, or any pronoun."""
    found, _how, form, key, role = mark.groups()
    if found is not None:
        return {form}  # kept as it was last said (`as_named_now`)
    if role is not None:
        if role.casefold() not in ROLES:
            return set()
        at = ROLES.index(role.casefold())
        return {_capitalised(words[at], role) for words in (ROLES, *WORDS.values())}
    player = lookup.get(key.strip().casefold())
    if player is None:
        return {key.strip()}  # of someone renamed who was never swapped
    if player.was is None:
        return set()
    how = player.how(key.strip())
    return {_says(player.was, names, key.strip(), how) for names in ((), tuple(player.aliases))}


def by_names_now(template: str, text: str, players: Sequence[Player]) -> str | None:
    """`text`, which is `template` as it was last filled, before someone in it
    was renamed by hand, with the names people have now; None when it is
    anything else. Never told by the words around the names alone: an author who
    wrote "Married to Sam, who owes her money." over "Married to Sam." had the
    end of it taken for a name, and lost it. A pronoun stays as it says, and so
    does the name of someone the story can no longer tell."""
    marks = list(TOKEN.finditer(template))
    if not marks:
        return text if template == text else None
    at = marks[0].start()
    if text[:at] != template[:at]:
        return None
    lookup = by_key(players)
    now = [text[:at]]
    for mark, following in zip(marks, [*marks[1:], None], strict=True):
        words = template[mark.end() : following.start() if following else len(template)]
        filled = fill(mark.group(0), players)
        for said in sorted(_said_then(mark, players, lookup) | {filled}, key=len, reverse=True):
            ends = at + len(said)
            goes_on = text.startswith(words, ends) if following else text[ends:] == words
            if text.startswith(said, at) and goes_on:
                break
        else:
            return None
        # (Unfilled: it names nobody now.)
        now += [said if mark.group(5) or filled == mark.group(0) else filled, words]
        at = ends + len(words)
    return "".join(now)


def by_first_names(text: str, players: Sequence[Player]) -> str:
    """`text`, written since a swap, as a template keeps it: a placeholder
    holding a name of whoever plays the part now would name nobody once
    someone else does, so a name is kept as one a swap found, and a pronoun
    by the name the plot was written with."""
    if "{" not in text or not any(player.keys_now() for player in players):
        return text
    first = {key.casefold() for player in players for key in keys_of(player.original)}
    lookup = by_key(players)

    def one(match: re.Match) -> str:
        key, role = match.group(1).strip(), match.group(2)
        player = lookup.get(key.casefold())
        if player is None or key.casefold() in first:
            return match.group(0)
        if role is not None:
            return f"{{{player.original.name.strip()}:{role}}}"
        return found_mark(player.original, key, player.how(key)) or match.group(0)

    return PLACEHOLDER.sub(one, text)


def for_document(template: str, players: Sequence[Player]) -> str:
    """`template` as a plot file made of the story writes it, which reads as
    the story does: each placeholder by the name of whoever has the part now
    (the file knows no other), in plain words where that name is another's
    too, and each name a swap found, plain."""
    if "{" not in template:
        return template
    lookup = by_key(players)
    held = Counter(key.casefold() for player in players for key in keys_of(player.now()))

    def one(match: re.Match) -> str:
        key, role = match.group(4), match.group(5)
        player = lookup.get(key.strip().casefold()) if key is not None else None
        if key is not None and (player is None or not player.keys_now()):
            return match.group(0)
        said = fill(match.group(0), players)
        name = player.name.strip() if role else said
        if key is None or held[name.casefold()] != 1 or set(name) & set("{}:\n"):
            return said
        return "{" + name + (f":{role}" if role else "") + "}"

    return TOKEN.sub(one, template)


def as_named_now(template: str, players: Sequence[Player]) -> str:
    """`template` with each name a swap found in it kept as it is said of
    whoever has the part now: it fills the same, and holds no name of anyone
    who had the part before and has gone."""

    by_id = {quote(player.original.id, safe=""): player for player in players}

    def one(match: re.Match) -> str:
        found, how, form, _key, _role = match.groups()
        if found not in by_id:
            return match.group(0)
        now = by_id[found].says(form, how)
        return match.group(0) if set(now) & set("{}\n") else f"{{@{found}:{how}:{now}}}"

    return TOKEN.sub(one, template)


def only_named_now(template: str, players: Sequence[Player]) -> str | None:
    """`as_named_now`, or None when a name in it can't be: one no mark can
    hold ("M{a}e"), which left the name before it there."""
    named = as_named_now(template, players)
    by_id = {quote(player.original.id, safe=""): player for player in players}
    for match in TOKEN.finditer(named):
        found, how, form, _key, _role = match.groups()
        if found in by_id and by_id[found].says(form, how) != form:
            return None
    return named if fill(named, players) == fill(template, players) else None


_HE = re.compile(r"\b(?:he|him|his|himself)\b", re.IGNORECASE)
_SHE = re.compile(r"\b(?:she|her|hers|herself)\b", re.IGNORECASE)


def guess_gender(card: Character) -> str | None:
    """Whose pronouns a card's own words use for them: the gender it says,
    else "he" or "she" by how often its summary, description, personality
    and voice use each (twice as often as the other, and at least twice), else
    None."""
    if card.gender in WORDS:
        return card.gender
    words = " ".join(
        text or ""
        for text in (card.summary, card.full_description, card.personality, card.voice_notes)
    )
    he, she = len(_HE.findall(words)), len(_SHE.findall(words))
    if he >= 2 and he >= 2 * she:
        return "male"
    if she >= 2 and she >= 2 * he:
        return "female"
    return None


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
    """Whether a brace opened before `start`, within what a placeholder may
    hold, is still open."""
    before = max(0, start - 120)
    return text.rfind("{", before, start) > text.rfind("}", before, start)


def mark(
    text: str, card: Character, gender: str | None, others: Sequence[Character] = ()
) -> list[Mark]:
    """Where `text` names this part (sure), and where a he or she of their
    gender in a sentence naming them, or after one that does, may mean them
    (sure only when the two sentences name nobody among `others` who could
    be meant: anyone of the same gender or of none said). A part of their
    name that is in the name of one of `others` too is nobody's to mark ("the
    Ruiz place", with an Elena and a Marcus Ruiz), nor is one within another's
    whole name. Nothing already a placeholder is marked again."""
    if not text:
        return []
    marks: list[Mark] = []
    others = [other for other in others if other.id != card.id]
    whole = card.name.strip()
    shared = words_of_names(others)
    shared |= {name.strip().casefold() for o in others for name in (o.name, *o.aliases)}
    keys = [key for key in keys_of(card) if key == whole or key.casefold() not in shared]
    # Which letters are marked, or another's.
    taken = bytearray(len(text))
    for other in others:
        name = other.name.strip()
        if name != whole and any(
            key in name and re.search(rf"(?<!\w){re.escape(key)}(?!\w)", name) for key in keys
        ):
            for found in re.finditer(rf"(?<!\w){re.escape(name)}(?!\w)", text):
                taken[found.start() : found.end()] = b"\1" * (found.end() - found.start())
    for key in keys:
        pattern = re.compile(rf"(?<![\w{{]){re.escape(key)}(?![\w}}])")
        for found in pattern.finditer(text):
            start, end = found.span()
            if any(taken[start:end]) or _inside_braces(text, start):
                continue
            taken[start:end] = b"\1" * (end - start)
            marks.append(Mark(start, end, found.group(0), "{" + key + "}", True))
    if gender in WORDS:
        short = (_name_parts(whole) or [whole])[0]
        short = short if short in keys else whole
        words = set(WORDS[gender])
        rivals = [o for o in others if getattr(o, "gender", None) in (None, gender)]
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


# --- a plot document's texts, for the plot editor ---------------------------------

# A text in the document: read it, write it back.
Text = tuple[Callable[[], "str | None"], Callable[[str], None]]


def _field(owner, name: str) -> Text:
    return (lambda: getattr(owner, name), lambda value: setattr(owner, name, value))


def _item(items: list, index: int) -> Text:
    def write(value: str) -> None:
        items[index] = value

    return (lambda: items[index], write)


@dataclass(frozen=True)
class Proposal:
    """A sentence the plot editor may make placeholders in: in the text
    `label` names (the `index`th the document has), from `start` to `end`,
    `before` as it says now and `after` with every mark found in it made.
    `sure`: every mark in it is."""

    label: str
    index: int
    start: int
    end: int
    before: str
    after: str
    sure: bool


def document_texts(
    document: PlotDocument, leave_out: CharacterDoc | None = None
) -> list[tuple[str, Text]]:
    """Every text of a plot document that may speak of a character, with
    what to call it, but `leave_out`'s own card (theirs is replaced whole by
    whoever plays them). Titles and names aren't here: the plot refers to
    events, places and facts by them."""
    texts: list[tuple[str, Text]] = [
        ("World", _field(document, "world")),
        ("Story description", _field(document, "description")),
        ("Storyteller's notes", _field(document, "storyteller_notes")),
        ("Opening: location", _field(document.opening, "location")),
        ("Opening: situation", _field(document.opening, "situation")),
        ("Opening", _field(document.opening, "notes")),
    ]
    for character in document.characters:
        if character is leave_out:
            continue
        for label, name in (
            ("summary", "summary"),
            ("voice", "voice"),
            ("description", "description"),
        ):
            texts.append((f"{character.name}: {label}", _field(character, name)))
    for entry in (*document.places, *document.lore):
        texts.append((f"{entry.name}", _field(entry, "description")))
        for index in range(len(entry.keywords)):
            texts.append((f"{entry.name}: keyword", _item(entry.keywords, index)))
    for fact in document.facts:
        texts.append((f"Fact {fact.name}", _field(fact, "meaning")))
    for event in document.events:
        title = event.title or "(untitled)"
        for label, name in (("trigger", "trigger"), ("tell", "tell"), ("aftermath", "aftermath")):
            texts.append((f"{title}: {label}", _field(event, name)))
        for variant in event.variants:
            for label, name in (("trigger", "trigger"), ("tell", "tell")):
                texts.append((f"{title} / {variant.title}: {label}", _field(variant, name)))
    return texts


def _card_of(doc: CharacterDoc, key: str) -> Character:
    return Character(id=key, name=doc.name, aliases=list(doc.aliases), gender=doc.gender)


def _others(document: PlotDocument, leave_out: CharacterDoc | None = None) -> list[Character]:
    return [
        _card_of(other, str(index))
        for index, other in enumerate(document.characters)
        if other is not leave_out and other.name.strip()
    ]


def _sentence_span(text: str, item: Mark) -> tuple[int, int]:
    """Where the sentence a mark stands in begins and ends in `text`."""
    start = max(text.rfind(end, 0, item.start) for end in (". ", "! ", "? ", "\n"))
    start = 0 if start < 0 else start + (1 if text[start] == "\n" else 2)
    stops = [text.find(end, item.end) for end in (". ", "! ", "? ", "\n")]
    stop = min((stop + 1 for stop in stops if stop >= 0), default=len(text))
    return start, stop


def document_proposals(document: PlotDocument, character: CharacterDoc) -> list[Proposal]:
    """Each sentence of the document with something to make a placeholder for
    `character`: their names and, given their gender, a he or she that may
    mean them (others' genders say whom else it could be), shown made."""
    card = _card_of(character, "this")
    others = _others(document, character)
    proposals = []
    for index, (label, (read, _write)) in enumerate(document_texts(document, character)):
        text = read() or ""
        spans: dict[tuple[int, int], list[Mark]] = {}
        for item in mark(text, card, character.gender, others):
            spans.setdefault(_sentence_span(text, item), []).append(item)
        for (start, end), marks in spans.items():
            moved = [Mark(m.start - start, m.end - start, m.old, m.new, m.sure) for m in marks]
            before = text[start:end]
            proposals.append(
                Proposal(
                    label,
                    index,
                    start,
                    end,
                    before,
                    apply(before, moved),
                    all(m.sure for m in marks),
                )
            )
    return proposals


def convert(
    document: PlotDocument, character: CharacterDoc, taken: Sequence[tuple[Proposal, str]]
) -> int:
    """Each sentence taken, as the author left it, in place of what it says
    (if it still says it); how many."""
    texts = document_texts(document, character)
    made = 0
    for index in sorted({proposal.index for proposal, _after in taken}):
        read, write = texts[index][1]
        text = read() or ""
        mine = sorted(
            ((p, after) for p, after in taken if p.index == index),
            key=lambda pair: pair[0].start,
            reverse=True,
        )
        for proposal, after in mine:
            if text[proposal.start : proposal.end] == proposal.before and after != proposal.before:
                text = text[: proposal.start] + after + text[proposal.end :]
                made += 1
        if text != (read() or ""):
            write(text)
    return made


def part_keys(characters: Sequence[Character]) -> dict[str, list[Character]]:
    """Whose each name a placeholder may hold is (casefolded): two of them,
    for one they share."""
    keys: dict[str, list[Character]] = {}
    for card in characters:
        for key in {key.casefold() for key in keys_of(card)}:
            keys.setdefault(key, []).append(card)
    return keys


def placeholder_problems(
    text: str, characters: Sequence[Character] | dict[str, list[Character]]
) -> list[str]:
    """What is wrong with the placeholders in `text`, in words: one naming
    nobody among `characters` (or their `part_keys`) or two of them, or a
    pronoun role that isn't one."""
    if not text or ("{" not in text and "}" not in text):
        return []
    keys = characters if isinstance(characters, dict) else part_keys(characters)
    problems = []
    for found in PLACEHOLDER.finditer(text):
        key, role = found.group(1).strip(), found.group(2)
        around = text[: found.start()][-1:] + text[found.end() :][:1]
        if around == "{}" and role is None and key.casefold() in ("user", "char"):
            continue  # {{user}} and {{char}} are the story's (placeholders.py), no part's
        names = [card.name.strip() for card in keys.get(key.casefold(), [])]
        if not names:
            problems.append(f"{found.group(0)} names nobody in the plot")
        elif len(names) > 1 and key.casefold() not in {name.casefold() for name in names}:
            problems.append(
                f"{found.group(0)} could be {' or '.join(names)}: write the whole name in it"
            )
        elif role is not None and role.casefold() not in ROLES:
            problems.append(
                f"{found.group(0)}: a pronoun is they, them, their, theirs or themselves"
            )
    for stray in re.finditer(r"\{[^{}\n]*$|^[^{}\n]*\}", text, re.M):
        if "{" in stray.group(0) or "}" in stray.group(0):
            problems.append(f"a brace not closed: “{stray.group(0).strip()[:40]}”")
            break
    return problems


def parts_held(text: str, keys: dict[str, list[Character]]) -> list[Character]:
    """Whose name `text` has a placeholder for, by their `part_keys`."""
    found: dict[str, Character] = {}
    for match in PLACEHOLDER.finditer(text) if "{" in text else ():
        key = match.group(1).strip().casefold()
        if match.group(2) is None and (cards := keys.get(key)):
            # A whole name is decisive; else as `by_key` has it, the last.
            whole = [card for card in cards if card.name.strip().casefold() == key]
            card = (whole or cards)[-1]
            found[card.id] = card
    return list(found.values())


def left_plain(text: str, named: Sequence[Character], characters: Sequence[Character]) -> list[str]:
    """Names written plainly in a text that has a placeholder for that same
    person's name (`named`, by `parts_held`), in words: a swap leaves them
    (`parts_named`)."""
    return [
        f"“{plain[0].old}” is also written plainly in this text, which has a placeholder for "
        "their name: when someone else plays the part, only the placeholders change. Make it "
        "one too if it means them"
        for card in named
        if (plain := mark(text, card, None, characters))
    ]


def document_characters(document: PlotDocument) -> list[Character]:
    """The document's characters as the placeholders know them."""
    return _others(document)
