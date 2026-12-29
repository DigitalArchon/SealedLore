"""One of the player's own characters in the place of one of the story's (the
author, Dec 10 2026: a plot's best friend or love interest, or its main
character, played by "their own personal favorite character, while still
playing the same story" — a wizard in the survival story).

The player's character takes the original's id, so everything the story ties
to the part by id holds for them: an event that brings them in, a condition
on where they are, the opening scene, a "play one of these". What the story
says of the part in words follows them: a text written with placeholders
for the part (engine/part_words.py) is filled for them, exactly, its name
and its pronouns; every other text that names the original by their name, a
distinctive part of it or an alias that is a name, is renamed. The original
card is kept on the story (`Story.swaps`).

Whose each name in the story's words is, is settled at the first swap, for
everyone in the story at once: a text that names anyone is kept as a
template (`Story.part_templates`) with those names marked in it, and a swap
fills the templates again. So several swaps come out the same in any order,
as if made at once: a name one of them put in ("Jane Marsh", in John's part)
is never taken by the next for the story's own Jane.

Pure: the window makes the player's character the story's (a linked copy,
their pictures copied in) before handing it over.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Collection, Sequence

from sealedlore.engine.part_words import (
    FAMILY,
    PLACEHOLDER,
    TOKEN,
    Player,
    as_named_now,
    by_first_names,
    by_key,
    by_names_now,
    fill,
    for_document,
    forms_of,
    found_mark,
    has_placeholders,
    keys_of,
    name_pairs,
    only_named_now,
    parts_named,
    words_of_names,
)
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


def _as_words(names: Collection[str]) -> str:
    """A pattern for any of `names` as a whole word, the longest first:
    "Elena's" holds Elena, "Elenara" does not."""
    longest = sorted(names, key=len, reverse=True)
    return r"(?<!\w)(?P<name>" + "|".join(re.escape(name) for name in longest) + r")(?!\w)"


def _word_goes_on(match: re.Match) -> bool:
    """Whether a letter's mark follows (an accent or a vowel sign written as
    a character of its own): the word is a longer one, though no letter is
    next to it."""
    after = match.string[match.end() : match.end() + 1]
    return bool(after) and unicodedata.category(after).startswith("M")


def renamer(pairs: Sequence[tuple[str, str]]) -> Callable[[str], str]:
    """A function giving a text with every name of `pairs` changed, in one
    pass (so a new name is never renamed again), as a whole word: "Elena's"
    is renamed, "Elenara" is not."""
    if not pairs:
        return lambda text: text
    lookup = dict(pairs)
    pattern = re.compile(_as_words(lookup))

    def one(match: re.Match) -> str:
        return match.group(0) if _word_goes_on(match) else lookup[match.group("name")]

    return lambda text: pattern.sub(one, text)


class _Finder:
    """Whose names a story's own words say: `mark` keeps each as a template
    does (`part_words.TOKEN`), so it can be filled for whoever plays them.

    `cards` are whose names are looked for; `beside` others whose names are
    theirs all the same (a surname two share is nobody's to rename). A part
    of a name that is also a place's name, or a family name that is also a
    lore entry's title, is left alone, and so is a longer title with one in
    it ("Thorne Manor"): titles stay as they are, since the plot finds its
    places by them, and a text would no longer say the same place. One that
    says whose it is ("Elena's clinic") is the person's all the same, but in
    a `location`, which must go on naming the place."""

    def __init__(
        self,
        bundle: StoryBundle,
        cards: Sequence[Character],
        beside: Sequence[Character] = (),
        *,
        location: bool = False,
    ) -> None:
        plot = bundle.story.plot
        places = {place.name.strip().casefold() for place in (plot.places if plot else ())}
        titles = {entry.title.strip() for entry in bundle.lore if entry.title.strip()}
        titled = {title.casefold() for title in titles}
        everyone = Counter(word for card in (*cards, *beside) for word in words_of_names([card]))
        # Each form's card, its mark and how it says the name; None to leave
        # the words as they are.
        self.found: dict[str, tuple[str, str, str] | None] = {}
        left: set[str] = set()
        for card in cards:
            mine = words_of_names([card])
            for form, how in forms_of(card).items():
                whole, word = form == card.name.strip(), form.casefold()
                if not whole and (
                    everyone[word] > (word in mine)
                    or word in places
                    or (how == FAMILY and word in titled)
                ):
                    continue
                mark = found_mark(card, form, how)
                if mark is not None and (whole or form not in self.found):
                    self.found[form] = (card.id, mark, how)
        if self.found:
            names = re.compile(_as_words(self.found) + r"(?P<whose>['’]s\b)?")
            for title in titles:
                place = title.casefold() in places
                named = names.search(title)
                if named is None or (named.group("whose") and not location):
                    continue
                if title in self.found:
                    # Someone of a place's name: in a location, the place.
                    leave = place and location
                else:
                    rest = (title[: named.start()] + title[named.end() :]).split()
                    leave = place or (
                        self.found[named.group("name")][2] == FAMILY
                        and any(word.strip(".,").casefold() not in TITLES for word in rest)
                    )
                if leave:
                    left.add(re.sub(r"^[Tt]he\s+", "", title))
            self.found.update(dict.fromkeys(left))
        self.pattern = re.compile(
            TOKEN.pattern + ("|" + _as_words(self.found) if self.found else "|(?P<name>(?!))")
        )

    def mark(self, text: str, leave: Collection[str] = ()) -> str:
        """`text` with each name found marked, but those of the cards in
        `leave`; its placeholders and marks are left as they are."""

        def one(match: re.Match) -> str:
            name = match.group("name")
            found = self.found[name] if name is not None else None
            if found is None or found[0] in leave or _word_goes_on(match):
                return match.group(0)
            return found[1]

        return self.pattern.sub(one, text)


def _field(owner, name: str) -> Text:
    return (lambda: getattr(owner, name), lambda value: setattr(owner, name, value))


def _item(items: list, index: int) -> Text:
    def write(value: str) -> None:
        items[index] = value

    return (lambda: items[index], write)


def story_texts(bundle: StoryBundle, leave_out: Collection[str] = ()) -> dict[str, Text]:
    """Every text of the story that may name someone, by a key that holds
    while the names in it change (ids, not titles: "world", "card <id>:
    description", "event <id>: tell"), but the cards in `leave_out` (a
    swapped-in character's words are theirs; what part they have is the
    story's). Lore and place titles aren't texts here: the plot names its
    places by them."""
    texts: dict[str, Text] = {}
    story = bundle.story
    for key, owner, name in (
        ("world", story, "world_bible"),
        ("storyteller's notes", story, "storyteller_notes"),
        ("story description", story.setup, "description"),
        ("opening", story.setup, "opening_text"),
        ("style notes", story.style, "notes"),
    ):
        texts[key] = _field(owner, name)
    for where, scene in (("starting scene", story.setup.starting_scene), ("scene", story.scene)):
        texts[f"{where}: location"] = _field(scene, "location")
        texts[f"{where}: time"] = _field(scene, "time_of_day")
        texts[f"{where}: situation"] = _field(scene, "situation")
        for index in range(len(scene.still_open)):
            texts[f"{where}: still open {index + 1}"] = _item(scene.still_open, index)
        for index, offstage in enumerate(scene.offstage_but_nearby):
            texts[f"{where}: nearby {index + 1}"] = _field(offstage, "note")
    for card in (*bundle.cast, *bundle.supporting.characters):
        texts[f"card {card.id}: part"] = _field(card, "part")
        if card.id in leave_out:
            continue
        # (A condensed version is of the text before: out of date now, it is
        # written again, as after any edit.)
        for key, name in CARD_FIELDS:
            texts[f"card {card.id}: {key}"] = _field(card, name)
    for record in story.swaps:
        # Each part as it was, for its backstory: the original's own name in
        # it, and everyone else's as they are now.
        for key, name in CARD_FIELDS:
            texts[f"part {record.original.id}: {key}"] = _field(record.original, name)
    for entry in bundle.lore:
        texts[f"lore {entry.id}: content"] = _field(entry, "content")
        for index in range(len(entry.keywords)):
            texts[f"lore {entry.id}: keyword {index + 1}"] = _item(entry.keywords, index)
    plot = story.plot
    if plot is not None:
        for fact in plot.facts:
            texts[f"fact {fact.name}: meaning"] = _field(fact, "meaning")
        for event in plot.events:
            for name in ("title", "trigger", "tell", "aftermath"):
                texts[f"event {event.id}: {name}"] = _field(event, name)
            for index, variant in enumerate(event.variants):
                for name in ("title", "trigger", "tell"):
                    texts[f"event {event.id} / {index + 1}: {name}"] = _field(variant, name)
    return texts


# A card's texts, by what a key calls them and the field they are.
CARD_FIELDS = (
    ("summary", "summary"),
    ("description", "full_description"),
    ("voice", "voice_notes"),
    ("personality", "personality"),
    ("canon", "canon"),
)


def players(bundle: StoryBundle) -> list[Player]:
    """Who plays each of the story's characters now, for the placeholders:
    the card the plot was written with (a swapped part's first original)
    and the name and gender of whoever plays it (the original's gender when
    theirs isn't said, so the story's words stay whole)."""
    first: dict[str, Character] = {}
    was: dict[str, str | None] = {}
    for record in bundle.story.swaps:
        first.setdefault(record.original.id, record.original)
        was[record.original.id] = dict(record.renamed).get(record.original.name.strip())
    found = []
    for card in (*bundle.cast, *bundle.supporting.characters):
        original = first.get(card.id, card)
        gender = card.gender or original.gender
        found.append(Player(original, card.name, gender, card.aliases, was.get(card.id)))
    return found


def has_placeholders_for(bundle: StoryBundle, card: Character) -> bool:
    """Whether the story keeps placeholders for this part: whether their
    gender, when someone else plays it, changes anything."""
    original = next(
        (swap.original for swap in bundle.story.swaps if swap.original.id == card.id), card
    )
    keys = {key.casefold() for key in keys_of(original)}
    return any(
        found.group(1).strip().casefold() in keys
        for template in bundle.story.part_templates.values()
        for found in PLACEHOLDER.finditer(template)
    )


def settle_templates(bundle: StoryBundle, only: tuple[str, ...] | None = None) -> bool:
    """Each text holding placeholders kept as written (`Story.part_templates`)
    and filled for whoever plays each part. True when anything was filled.
    `only`: the texts whose keys begin so."""
    who = players(bundle)
    templates = bundle.story.part_templates
    finder: _Finder | None = None
    settled = False
    for key, (read, write) in story_texts(bundle).items():
        if only is not None and not key.startswith(only):
            continue
        text = read() or ""
        if not has_placeholders(text):
            continue
        if key in templates and fill(templates[key], who) == text:
            # Filled already: what is left names nobody in the story.
            continue
        template = text
        if bundle.story.swaps:
            # Written since a swap: whom its other names mean is who plays
            # each part now, not whoever a later swap finds there.
            finder = finder or _Finder(bundle, _cards(bundle))
            template = finder.mark(by_first_names(text, who), parts_named(text, who))
        filled = fill(template, who)
        if filled != text:
            templates[key] = template
            write(filled)
            settled = True
    return settled


# The keys of a plot's own texts.
_PLOT_TEXTS = ("fact ", "event ")


def settle_plot(bundle: StoryBundle, people: Sequence[Character] = ()) -> None:
    """The texts of a plot just given to the story, filled for whoever plays
    each part now, as the story's own were when it was opened. `people`: the
    cards of the file it was read from, if it was one: what the file says of
    a part someone else has had since a swap is said of them, in plain words
    too, and someone the story hasn't got is called what the file calls them."""
    story = bundle.story
    for key in [key for key in story.part_templates if key.startswith(_PLOT_TEXTS)]:
        del story.part_templates[key]
    if not people:
        settle_templates(bundle, _PLOT_TEXTS)
        return
    who = players(bundle)
    known = by_key(who)
    theirs = [Player(card, card.name, card.gender, card.aliases) for card in people]
    named = {card.name.strip().casefold(): card for card in people}
    gone = []
    for player in who:
        if player.keys_now() and named.pop(player.original.name.strip().casefold(), None):
            gone.append(player.original)
    finders = [_Finder(bundle, gone, list(named.values()))] if gone else []
    if story.swaps:
        finders.append(_Finder(bundle, _cards(bundle)))

    def one(match: re.Match) -> str:
        ours = match.group(1).strip().casefold() in known
        return match.group(0) if ours else fill(match.group(0), theirs)

    for key, (read, write) in story_texts(bundle).items():
        text = read() or ""
        if not text or not key.startswith(_PLOT_TEXTS):
            continue
        template = by_first_names(PLACEHOLDER.sub(one, text), who)
        for finder in finders:
            template = finder.mark(template, parts_named(text, who))
        filled = fill(template, who)
        if filled != text:
            write(filled)
        if TOKEN.search(template):
            story.part_templates[key] = template


def as_written(bundle: StoryBundle) -> StoryBundle:
    """The story with its placeholders back in every text that still reads
    as it was filled (one the author has changed since is theirs), for a plot
    file made of it: its parts then follow whoever plays them there too. What
    the story shows its author nowhere names everyone as they are called now.
    The story itself is left alone."""
    templates = bundle.story.part_templates
    if not templates:
        return bundle
    who = players(bundle)
    genders = {player.original.id: player.gender for player in who}
    written = bundle.model_copy(
        update={
            "story": bundle.story.model_copy(deep=True),
            "cast": [card.model_copy(deep=True) for card in bundle.cast],
            "supporting": bundle.supporting.model_copy(deep=True),
            "lore": [entry.model_copy(deep=True) for entry in bundle.lore],
        }
    )
    follow_unseen(written)
    written.story.setup.set_aside = set_aside_now(bundle)
    for key, (read, write) in story_texts(written).items():
        template = templates.get(key)
        if template is not None and fill(template, who) == read():
            write(for_document(template, who))
    for card in _cards(written):
        # The pronouns the story uses of them, where their card says none.
        card.gender = genders.get(card.id, card.gender)  # type: ignore[assignment]
    return written


def _cards(bundle: StoryBundle) -> list[Character]:
    return [*bundle.cast, *bundle.supporting.characters]


def _as_templates(bundle: StoryBundle, texts: dict[str, Text]) -> dict[str, str]:
    """Each of `texts` that says anything, with whose names it says marked."""
    who = players(bundle)
    cards = _cards(bundle)
    first = {player.original.id: player.original for player in who}
    swapped = {record.original.id for record in bundle.story.swaps}
    kept = [card for card in cards if card.id not in swapped]
    others = [first[i] for i in swapped if i in first]
    others += [card for card in cards if card.id in swapped]
    finders: dict[tuple[str, bool], _Finder] = {}

    def marked(which: str, key: str, text: str) -> str:
        if key.endswith(": canon"):
            return text  # a work's title: a name in it is no one's to change
        location = key.endswith(": location")
        if (which, location) not in finders:
            finders[which, location] = {
                # A template a swap has marked, or one just filled: only
                # someone not swapped can still be named in its own words, and
                # not by a name someone swapped had, or has.
                "kept": lambda: _Finder(bundle, kept, others, location=location),
                # A text of its own: whoever plays each part now.
                "now": lambda: _Finder(bundle, cards, location=location),
                # One renamed before swaps marked anything (3.6.0rc2 and
                # earlier): whoever had each part when it was written.
                "first": lambda: _Finder(bundle, list(first.values()), location=location),
            }[which]()
        leave = parts_named(text, who)
        if key.startswith("part "):
            leave.add(key.removeprefix("part ").rsplit(": ", 1)[0])
        return finders[which, location].mark(text, leave)

    found = {}
    for key, (read, _write) in texts.items():
        text = read() or ""
        if not text:
            continue
        template = bundle.story.part_templates.get(key)
        if template is not None and fill(template, who) == text:
            found[key] = marked("kept", key, template)
            continue
        if template is not None and swapped:
            earlier = marked("first", key, template)
            if fill(earlier, who) == text:
                found[key] = earlier
                continue
        # Never a template, or the story's own edit since it was filled.
        found[key] = marked("now", key, text)
    return found


def texts_kept(bundle: StoryBundle) -> dict[str, str]:
    """What each text that has a template says now, for `rewritten`."""
    texts = story_texts(bundle)
    return {k: texts[k][0]() or "" for k in bundle.story.part_templates if k in texts}


def rewritten(bundle: StoryBundle, before: dict[str, str]) -> None:
    """The author has changed the story's texts in the plot editor. The
    templates of those that say something else than `before` (`texts_kept`),
    and no longer have their words, go; and a plot's texts without one (an
    event's key is made of its title) are marked again, as a plot's just given
    to the story are (`settle_plot`): nothing in the story shows them, so whom
    they name is followed for the author."""
    who, now = players(bundle), texts_kept(bundle)
    templates = bundle.story.part_templates
    for key, was in before.items():
        if key in templates and now.get(key) != was and fill(templates[key], who) != now.get(key):
            del templates[key]
    if bundle.story.swaps:
        texts = story_texts(bundle)
        new = {k: texts[k] for k in texts if k.startswith(_PLOT_TEXTS) and k not in templates}
        found = _as_templates(bundle, new)
        templates.update((key, marked) for key, marked in found.items() if TOKEN.search(marked))


def _out_of_sight(key: str) -> bool:
    """Whether the text is shown nowhere in the story for its author to change:
    a plot's, what part a character has, and the card a part was written with."""
    return key.startswith(("part ", *_PLOT_TEXTS)) or key.endswith(": part")


def _follow_names(bundle: StoryBundle, texts: dict[str, Text]) -> None:
    """Each of `texts` that has fallen behind only by a name, since the author
    renamed someone's card by hand, says the name they have now."""
    who = players(bundle)
    for key, (read, write) in texts.items():
        template = bundle.story.part_templates.get(key)
        text = read() or ""
        if template is None or not text:
            continue
        said = by_names_now(template, text, who)
        if said is not None and said != text:
            write(said)


def follow_unseen(bundle: StoryBundle) -> None:
    """`_follow_names`, in all the story shows its author nowhere."""
    texts = story_texts(bundle)
    _follow_names(bundle, {key: text for key, text in texts.items() if _out_of_sight(key)})


def called_now(bundle: StoryBundle) -> None:
    """Each swap's record says the names the story's words have now, which have
    just been filled with them: what tells a text left behind by a later rename
    from one the author has written over (`by_names_now`). None of someone taken
    out of the story since."""
    cards = _cards(bundle)
    for record in bundle.story.swaps:
        playing = next((card for card in cards if card.id == record.original.id), None)
        others = [card for card in cards if card.id != record.original.id]
        record.renamed = name_pairs(record.original, playing, others) if playing else []


def set_aside_now(bundle: StoryBundle) -> list[Character]:
    """Copies of whoever a "play one of these" set aside, as they come back for
    another playthrough: they were out of the author's sight meanwhile, and
    name everyone as they are called now."""
    cards = [card.model_copy(deep=True) for card in bundle.story.setup.set_aside]
    back = StoryBundle(
        story=bundle.story, cast=[*bundle.cast, *cards], supporting=bundle.supporting
    )
    theirs = tuple(f"card {card.id}: " for card in cards)
    if theirs:
        texts = story_texts(back)
        _follow_names(back, {key: texts[key] for key in texts if key.startswith(theirs)})
    return cards


def make_shareable(bundle: StoryBundle) -> None:
    """The story's templates, in a copy of it made to be shared, as the file may
    carry them: each says what its text says now and no more, by the names
    people have now. One whose text the author has changed since still held the
    words they took out; where someone has been swapped in, whose names the new
    words say is marked in its place, as the next swap would. A name found in a
    text is kept beside whose it is, and stayed as it was when the author
    renamed the card by hand, though the text said the new one. A text they
    aren't shown (`_out_of_sight`) couldn't be changed with it, and says the
    name in the file."""
    story = bundle.story
    texts, who = story_texts(bundle), players(bundle)
    follow_unseen(bundle)
    kept: dict[str, str] = {}
    stale: dict[str, Text] = {}
    for key, template in story.part_templates.items():
        if key not in texts:
            continue
        if fill(template, who) == (texts[key][0]() or ""):
            kept[key] = template
        else:
            stale[key] = texts[key]
    if story.swaps and stale:
        marked = _as_templates(bundle, stale)
        kept.update((key, found) for key, found in marked.items() if TOKEN.search(found))
    named = {key: only_named_now(template, who) for key, template in kept.items()}
    story.part_templates = {key: found for key, found in named.items() if found is not None}
    called_now(bundle)


def swap_in(bundle: StoryBundle, original_id: str, newcomer: Character) -> Swap:
    """Put `newcomer` (already the story's: a linked copy, its pictures in)
    in the place of the story's card `original_id`, under its id. It keeps
    what is the story's of the part: whether the author may play them, whom
    only the author writes, whether the plot keeps them hidden, the part and
    whether they may be swapped (again, before the story begins). Every text
    naming the original names the newcomer now, but the cards of other
    swapped-in characters, whose words are theirs. Returns the record, which
    is kept on the story, one a part: the card the story was written with,
    whoever else had the part since. KeyError when the story has no such
    card."""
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
    first = next((r.original for r in bundle.story.swaps if r.original.id == original.id), original)
    newcomer = newcomer.model_copy(deep=True)
    newcomer.id = original.id
    newcomer.is_player_available = original.is_player_available
    newcomer.author_only = original.author_only
    newcomer.plot_hidden = original.plot_hidden
    newcomer.swappable = original.swappable
    newcomer.player_fills = original.player_fills
    newcomer.part = original.part
    # Who plays them, of the story's choices, is chosen after the swap.
    newcomer.forget_own_model()
    if cards is supporting:
        # A supporting card has no skills, as one moved there has none.
        newcomer.competence.tiers = {}
    settle_templates(bundle)
    # What the author isn't shown names everyone as they are called now, the
    # card going out of sight with this swap among it.
    unseen = {
        key: text
        for key, text in story_texts(bundle).items()
        if _out_of_sight(key) or key.startswith(f"card {original.id}: ")
    }
    _follow_names(bundle, unseen)
    story = bundle.story
    others = [card for card in _cards(bundle) if card.id != original.id]
    record = Swap(original=first.model_copy(deep=True), renamed=name_pairs(first, newcomer, others))
    swapped = {r.original.id for r in story.swaps}
    # Whose names each text says, settled before anyone's change.
    templates = _as_templates(bundle, story_texts(bundle, swapped))
    themselves = [player for player in players(bundle) if player.original.id == original.id]
    for key, _name in CARD_FIELDS:
        story.part_templates.pop(f"card {original.id}: {key}", None)
        words = templates.pop(f"card {original.id}: {key}", None)
        if words is not None:
            # The words of the card taken out go on as the part's, about
            # whoever had it then.
            templates[f"part {original.id}: {key}"] = fill(words, themselves, others_later=True)
    cards[index] = newcomer
    story.swaps = [*(r for r in story.swaps if r.original.id != original.id), record]
    who = players(bundle)
    texts = story_texts(bundle, swapped | {original.id})
    new_names = re.compile(_as_words(forms_of(newcomer))) if newcomer.name.strip() else None
    for key, template in templates.items():
        read, write = texts[key]
        filled = fill(template, who)
        if filled != read():
            write(filled)
            record.texts_changed += 1
        # Kept while it says anyone's name, or a word that is the
        # newcomer's by chance, which a later swap would take for theirs.
        if TOKEN.search(template) or (new_names and new_names.search(template)):
            story.part_templates[key] = as_named_now(template, who)
        else:
            story.part_templates.pop(key, None)
    called_now(bundle)
    if cards is supporting:
        # On the roster by name: their place there is the newcomer's.
        keep = {card.name.strip().casefold() for card in others if card.name.strip()}
        for scene in (story.setup.starting_scene, story.scene):
            rename_in_scene(scene, original, newcomer.name, keep=keep)
    return record
