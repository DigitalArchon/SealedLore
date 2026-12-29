"""What a third review found in the fixes of the second (tests named
test_review_3_6_again*): each fails on 99031681 but where it says it is a guard."""

from __future__ import annotations

import gc
import json
import shutil
import threading
import weakref
from pathlib import Path

import pytest

from sealedlore import threads
from sealedlore.engine import session as session_module
from sealedlore.engine.session import StorySession
from sealedlore.models.config import Config, ProviderConfig, rebind_keys
from sealedlore.models.node import Node
from sealedlore.models.story import Story
from sealedlore.providers.mock import MockChatProvider
from sealedlore.storage import atomic, keychain, repository
from sealedlore.storage.paths import story_dir
from sealedlore.storage.repository import (
    StoryBundle,
    copy_config,
    delete_story,
    keep_refilled,
    load_config,
    load_story_bundle,
    read_api_log,
    refill_keys,
    save_config,
    save_story_bundle,
)
from sealedlore.storage.scenario import fresh_playthrough
from tests.test_review_3_6_again import A, B, C, endpoint, shared, waiting_story
from tests.test_review_3_6_plots import story, swap

# --- the settings, changed while another thread is saving them ----------------------------


def pairs(config: Config) -> dict[str, tuple[str, str]]:
    """Each endpoint's address, and the key that would be sent there."""
    return {p.name: (p.base_url, p.sendable().api_key) for p in config.providers}


def on_the_disk(root: Path) -> dict[str, tuple[str, str]]:
    """What a start with the keychain open would find, this process's own
    memory of the keychain left as it is."""
    kept = {
        name: getattr(keychain, name).copy()
        for name in ("_known", "_only_read", "_absent", "_refused", "_aside")
    }
    keychain.forget()
    found = pairs(load_config(root))
    keychain.forget()
    for name, held in kept.items():
        getattr(keychain, name).update(held)
    return found


def put_in(config: Config, providers: list[ProviderConfig], renamed=None) -> None:
    """The endpoints as Settings puts them in the settings in use: checked
    and bound on a copy, then the list replaced."""
    typed = copy_config(config)
    typed.providers = providers
    rebind_keys(config, typed, renamed)
    with repository.changing_config():
        config.providers[:] = typed.providers


def moved(config: Config) -> None:
    put_in(config, [endpoint("one", C, "NEW-c"), endpoint("two", B, "OLD-b")])


def swapped(config: Config) -> None:
    put_in(
        config,
        [endpoint("two", A, "OLD-a"), endpoint("one", B, "OLD-b")],
        {"one": "two", "two": "one"},
    )


def replaced(config: Config) -> None:
    put_in(config, [endpoint("two", C, "NEW-c")])


def emptied(config: Config) -> None:
    put_in(config, [endpoint("one", A, ""), endpoint("two", B, "OLD-b")])


CHANGES = [moved, swapped, replaced, emptied]


def test_a_save_another_thread_has_begun_never_takes_a_change_made_since(
    tmp_path, monkeypatch, memory_keychain
):
    """As the review ran it: the keychain takes the old key while Settings
    changes the address and the key together, and the window's own save times
    out behind it."""
    monkeypatch.setattr(keychain, "ANSWER_SECONDS", 20.0)
    config = Config(providers=[endpoint("one", A, "OLD-a"), endpoint("two", B, "OLD-b")])
    store = memory_keychain.set_password

    def refusing(*_a) -> None:
        raise RuntimeError("no")

    monkeypatch.setattr(memory_keychain, "set_password", refusing)
    save_config(config, tmp_path)
    before = pairs(config)
    assert on_the_disk(tmp_path) == before
    began, release = threading.Event(), threading.Event()

    def slow(*args) -> None:
        began.set()
        release.wait(10)
        store(*args)

    monkeypatch.setattr(memory_keychain, "set_password", slow)
    keychain.try_again()
    behind = threading.Thread(target=save_config, args=(config, tmp_path), daemon=True)
    behind.start()
    assert began.wait(5)
    moved(config)
    assert not save_config(config, tmp_path, wait=0.05)
    release.set()
    behind.join(10)
    assert on_the_disk(tmp_path) == before
    assert save_config(config, tmp_path)
    assert (
        on_the_disk(tmp_path)
        == pairs(config)
        == {
            "one": ("https://c.example.org/v1", "NEW-c"),
            "two": ("https://b.example.org/v1", "OLD-b"),
        }
    )


@pytest.mark.parametrize("change", CHANGES)
@pytest.mark.parametrize("first", ["new", "a changed key"])
@pytest.mark.parametrize("step", range(8))
def test_a_change_at_any_step_of_a_save_waits_for_the_next(
    tmp_path, monkeypatch, memory_keychain, step: int, first: str, change
):
    config = Config(providers=[endpoint("one", A, "OLD-a"), endpoint("two", B, "OLD-b")])
    if first == "a changed key":
        # This save has two passes: a key the file names is never written over.
        config.providers[0].api_key = "OLDER-a"
        save_config(config, tmp_path)
        config.providers[0].api_key = "OLD-a"
    saved = pairs(config)
    steps = [0]

    def before(real):
        def stepped(*args, **how):
            here, steps[0] = steps[0], steps[0] + 1
            if here == step:
                change(config)
            return real(*args, **how)

        return stepped

    with monkeypatch.context() as patched:
        patched.setattr(atomic, "replace", before(atomic.replace))
        patched.setattr(keychain, "_set", before(keychain._set))
        patched.setattr(keychain, "_delete", before(keychain._delete))
        assert save_config(config, tmp_path)
    if steps[0] <= step:
        change(config)
    now = pairs(config)
    assert now != saved
    assert on_the_disk(tmp_path) == saved
    assert save_config(config, tmp_path)
    assert on_the_disk(tmp_path) == now == pairs(config)
    names = {name for _service, name in memory_keychain.store}
    keyed = [p for p in config.providers if p.api_key]
    assert {n.split(" @ ")[0] for n in names} == {f"provider:{p.name}" for p in keyed}


def test_a_key_unlocked_in_the_middle_of_a_save_is_never_taken_for_an_emptied_one(
    tmp_path, monkeypatch, memory_keychain
):
    config = Config(providers=[endpoint("one", A, "OLD-a"), endpoint("two", B, "OLD-b")])
    save_config(config, tmp_path)
    before = pairs(config)
    keychain.forget()

    def refused(*_a, **_k) -> None:
        raise keychain.Locked()

    with monkeypatch.context() as locked:
        locked.setattr(keychain, "_may_ask", refused)
        config = load_config(tmp_path)
    assert [p.api_key for p in config.providers] == ["", ""]
    # Read at Unlock, and put in the settings in use at each point of a save.
    refilled, _note = refill_keys(copy_config(config), tmp_path)
    real = repository._copy_of
    taken: list[int] = []

    def copied(of: Config) -> Config:
        copy = real(of)
        if of is config and not taken:
            taken.append(1)
            thread = threading.Thread(target=keep_refilled, args=(config, refilled, tmp_path))
            thread.start()
            thread.join(0.3)  # it may have to wait for the copy to be done
            taken.append(thread)
        return copy

    monkeypatch.setattr(repository, "_copy_of", copied)
    config.text_scale = 1.25
    save_config(config, tmp_path)
    taken[1].join(5)
    assert pairs(config) == before
    assert on_the_disk(tmp_path) == before
    save_config(config, tmp_path)
    assert on_the_disk(tmp_path) == before


@pytest.mark.parametrize("new", ["", "ONION-2"], ids=["phone access off", "a new key at once"])
@pytest.mark.parametrize("when", ["in the middle of a save", "with a save that fails", "alone"])
def test_a_key_let_go_of_leaves_the_keychain_with_the_save_that_leaves_it_out(
    tmp_path, monkeypatch, memory_keychain, when, new
):
    """Phone access's old key, for a new address: whoever has it is at the
    address every phone was told to forget."""
    config = Config(providers=[endpoint("one", A, "OLD-a")])
    config.phone.onion.api_key = "ONION"
    save_config(config, tmp_path)
    real, done = atomic.replace, []

    def let_go() -> None:
        with repository.changing_config():
            config.phone.onion.api_key = ""
            repository.forget_key(config, "phone", tmp_path)
        with repository.changing_config():
            config.phone.onion.api_key = new

    def during(*args) -> None:
        if not done:
            done.append(1)
            if when == "with a save that fails":
                raise OSError(28, "No space left on device")
            let_go()
        real(*args)

    if when != "in the middle of a save":
        let_go()
    if when != "alone":
        monkeypatch.setattr(atomic, "replace", during)
    config.text_scale = 1.25
    if when == "with a save that fails":
        with pytest.raises(OSError):
            save_config(config, tmp_path)
        assert "ONION" in memory_keychain.store.values()  # the file still names it
    else:
        save_config(config, tmp_path)
    save_config(config, tmp_path)
    listed = json.loads((tmp_path / "config.json").read_text())["keychain_slots"]
    assert ("phone" in listed) == ("phone" in config.keychain_slots) == bool(new)
    kept = set(memory_keychain.store.values())
    assert kept == {"OLD-a", new} - {""}
    assert not keychain.going(tmp_path)


# --- a name the author replaced by hand, in the templates a swap keeps ------------------------

FARM = """---
title: The Farm
---
# World
John keeps chickens. He sells the eggs to Elena.

# Characters
## John Reed
- role: player

John mends fences beside Elena.
## Elena Ruiz
- role: player

A medic who trusts John.

# Opening
- location: The barn
- mode: as written

John waits for Elena.
"""


def renamed_by_hand(bundle: StoryBundle, was: str, now: str) -> None:
    """A card renamed on the Cast page, and the story's words with it."""
    card = next(c for c in bundle.cast if was in c.name)
    card.name = card.name.replace(was, now)
    story_ = bundle.story
    story_.world_bible = story_.world_bible.replace(was, now)
    story_.setup.opening_text = story_.setup.opening_text.replace(was, now)
    for other in bundle.cast:
        for field in ("summary", "full_description", "voice_notes", "personality"):
            setattr(other, field, (getattr(other, field) or "").replace(was, now))


@pytest.mark.parametrize("which", ["the newcomer", "someone never swapped"])
def test_a_name_changed_by_hand_isnt_shared_as_it_was(which: str):
    from sealedlore.models.character import Character

    bundle = story(FARM)
    swap(bundle, "John Reed", Character(name="Annette Hollis"))
    was, now = ("Annette", "Mae") if which == "the newcomer" else ("Elena", "Zoe")
    renamed_by_hand(bundle, was, now)
    before = dict(bundle.story.part_templates)
    raw, theirs = shared(bundle)
    assert was not in raw
    assert bundle.story.part_templates == before  # the story's own is left alone
    # The words still follow whoever plays the part next.
    old = "Mae Hollis" if which == "the newcomer" else "Zoe Ruiz"
    swap(theirs, old, Character(name="Tom Vale"))
    others = {
        "the newcomer": "Tom waits for Elena.",
        "someone never swapped": "Annette waits for Tom.",
    }
    assert theirs.story.setup.opening_text == others[which]


def test_a_parts_own_card_says_the_name_someone_was_given_by_hand():
    """Shown nowhere for the author to put right, and shared with the story;
    another swap after the renaming made the old name plain words in it."""
    from sealedlore.models.character import Character

    bundle = story(FARM)
    swap(bundle, "John Reed", Character(name="Annette Hollis"))
    renamed_by_hand(bundle, "Elena", "Zoe")
    raw, theirs = shared(bundle)
    (record,) = theirs.story.swaps
    assert record.original.full_description == "John mends fences beside Zoe."
    assert "Elena" not in raw
    swap(bundle, "Annette Hollis", Character(name="Mae Hollis"))
    (record,) = bundle.story.swaps
    assert record.original.full_description == "John mends fences beside Zoe."
    assert "Elena" not in shared(bundle)[0]


def test_a_name_no_mark_can_hold_is_in_no_shared_template():
    from sealedlore.models.character import Character

    bundle = story(FARM)
    swap(bundle, "John Reed", Character(name="Annette"))
    renamed_by_hand(bundle, "Annette", "M{a}e")
    raw, theirs = shared(bundle)
    assert "Annette" not in raw
    assert theirs.story.world_bible.startswith("M{a}e keeps chickens.")


def test_an_entry_brought_by_a_card_isnt_shared_under_a_name_nobody_has():
    from sealedlore.models.character import Character
    from sealedlore.models.lore import LoreEntry
    from sealedlore.storage.tavern_lore import their_lorebook

    cast = [Character(name="Mae Hollis"), Character(name="Elena Ruiz")]
    lore = [
        LoreEntry(title=title, content="A place.", of_character=whose, came_from=came_from)
        for title, whose, came_from in (
            ("The mill", cast[0].id, their_lorebook("Annette Hollis")),
            ("The weir", "gone", their_lorebook("Annette Hollis")),
            ("The ford", cast[1].id, their_lorebook("Elena Ruiz")),
            ("The inn", None, "the lorebook Farms.json"),
        )
    ]
    raw, theirs = shared(StoryBundle(story=Story(title="The Farm"), lore=lore, cast=cast))
    assert "Annette" not in raw
    assert [entry.came_from for entry in theirs.lore] == [
        their_lorebook("Mae Hollis"),
        "",
        their_lorebook("Elena Ruiz"),
        "the lorebook Farms.json",
    ]
    assert lore[0].came_from == their_lorebook("Annette Hollis")


# The parts of a story its author is shown nowhere in it.
TOLD = FARM.replace(
    "- role: player\n\nA medic", "- role: player\n- choose: start\n\nA medic"
).replace(
    "# Opening",
    """## Ben Reed
- role: player
- choose: start

Ben owes John and is afraid of him.
## Sam Ward
- role: supporting
- part: John's oldest friend

Sam hunts.

# Facts
- trust: yes (yes, no) — whether John trusts Sam

# Optional Events
## John comes home
- trigger: John is at the barn.
- tell: John Reed comes in from the cold and Sam pours him a drink.
## The barn burns
- trigger: John is in the barn.
- tell: The barn burns.

# Opening""",
)


def test_what_the_author_isnt_shown_says_the_name_they_gave(tmp_path: Path):
    from sealedlore.models.character import Character

    bundle = story(TOLD)
    ben = next(card for card in bundle.cast if card.name == "Ben Reed")
    swap(bundle, "John Reed", Character(name="Annette Hollis"))
    bundle.cast.remove(ben)  # Elena is played: he is set aside (`set_aside_unchosen`)
    bundle.story.setup.set_aside.append(ben)
    renamed_by_hand(bundle, "Annette", "Mae")
    own = bundle.model_dump_json()
    raw, theirs = shared(bundle)
    assert "Annette" not in raw
    assert bundle.model_dump_json() == own  # the story's own is left alone
    event = theirs.story.plot.events[0]
    assert event.title == "Mae comes home"
    assert event.tell == "Mae Hollis comes in from the cold and Sam pours him a drink."
    assert theirs.story.plot.facts[0].meaning == "whether Mae trusts Sam"
    assert next(c for c in theirs.supporting.characters).part == "Mae's oldest friend"
    ben = next(card for card in theirs.cast if card.name == "Ben Reed")
    assert ben.full_description == "Ben owes Mae and is afraid of him."
    # And whoever plays the part next is who they all name.
    swap(theirs, "Mae Hollis", Character(name="Tom Vale"))
    assert event.trigger == "Tom is at the barn."
    assert ben.full_description == "Ben owes Tom and is afraid of him."
    # Another playthrough of the story has him back in the cast as well.
    again = fresh_playthrough(bundle, "The Farm")
    ben = next(card for card in again.cast if card.name == "Ben Reed")
    assert ben.full_description == "Ben owes Mae and is afraid of him."


def test_a_part_swapped_after_a_rename_by_hand_is_followed_out_of_sight_too():
    from sealedlore.models.character import Character

    bundle = story(TOLD)
    swap(bundle, "John Reed", Character(name="Annette Hollis"))
    renamed_by_hand(bundle, "Annette", "Mae")
    swap(bundle, "Mae Hollis", Character(name="Tom Vale"))
    assert bundle.story.plot.events[0].trigger == "Tom is at the barn."


def test_the_plots_words_from_the_plot_editor_are_shared_and_followed(tmp_path: Path):
    """Those the author wrote there, a word beside a name among them, not the
    ones the swap had filled; and a card renamed after it is followed in them."""
    from sealedlore.engine.story_plot import apply_document, document_from_story
    from sealedlore.models.character import Character

    bundle = story(TOLD)
    swap(bundle, "John Reed", Character(name="Annette Hollis"))
    before = document_from_story(bundle, whole=True)
    document = before.model_copy(deep=True)
    event = next(e for e in document.events if e.title == "The barn burns")
    event.trigger = "Annette Hollis is in the barn."
    assert apply_document(document, bundle, before=before) == []
    renamed_by_hand(bundle, "Hollis", "Vane")
    _raw, theirs = shared(bundle)
    assert theirs.story.plot.events[1].trigger == "Annette Vane is in the barn."
    assert theirs.story.plot.events[0].title == "Annette comes home"
    assert "Annette Vane comes in" in theirs.story.plot.events[0].tell


@pytest.mark.parametrize(
    ("template", "text", "now"),
    [
        ("{@1:given:Annette} waits.", "Annette waits.", "Mae waits."),
        (
            "{John} waits for {John Reed}.",
            "Annette waits for Annette Hollis.",
            "Mae waits for Mae Hollis.",
        ),
        ("{Ben:They} and {@1:whole:Annette Hollis}", "He and Annette Hollis", "He and Mae Hollis"),
        ("{Sam} and {John}, {John:they}", "Sam and Annette, he", "Sam and Mae, he"),
        ("{Sam} and {John}, {Ben}", "Sam and Mae, Ben", "Sam and Mae, Ben"),
        ("{John}{@1:family:Hollis} waits.", "AnnetteHollis waits.", "MaeHollis waits."),
        ("No one waits.", "No one waits.", "No one waits."),
        # The author's own words, where a name was or beside one.
        ("Married to {John}.", "Married to Annette, who owes her money.", None),
        ("Married to {John}.", "Married to nobody.", None),
        ("Married to {John}.", "Married to John.", None),
        ("Married to {Ben}.", "Married to Sam, and then to Ben.", None),
        ("{John} waits.", "Annette quietly waits.", None),
        ("{John} waits.", "Annette waits. He sits.", None),
        ("So {John} waits.", "And Annette waits.", None),
        ("{Ben:They} and {John}", "Nobody and Annette", None),
        ("{John} waits.", " waits.", None),
        ("No one waits.", "Nobody waits.", None),
    ],
)
def test_a_text_behind_only_by_its_names_catches_up(template: str, text: str, now: str | None):
    """Whoever `{Sam}` was is called something else now, and was never swapped."""
    from sealedlore.engine.part_words import Player, by_names_now
    from sealedlore.models.character import Character

    mae = Player(Character(id="1", name="John Reed"), "Mae Hollis", "female", was="Annette Hollis")
    ben = Player(Character(id="2", name="Ben Ward"), "Ben Ward", "male")
    assert by_names_now(template, text, [mae, ben]) == now


WRITTEN = [
    "Ben owes John, who has forgotten it, and is afraid of him.",
    "Ben owes nobody and is afraid of him.",
    "Ben owes John and is afraid of him. He hides it well.",
]


@pytest.mark.parametrize("words", WRITTEN)
def test_words_the_author_wrote_over_a_name_are_never_put_back(words: str):
    """In a card out of sight since Start, one swapped out, and the plot."""
    from sealedlore.models.character import Character

    def ben_of(told: StoryBundle):
        return next(card for card in told.cast if card.name == "Ben Reed")

    placeholders = TOLD.replace("Ben owes John", "Ben owes {John}")
    aside = story(placeholders)
    card = ben_of(aside)
    assert card.full_description == "Ben owes John and is afraid of him."
    card.full_description = words
    aside.cast.remove(card)
    aside.story.setup.set_aside.append(card)
    assert ben_of(fresh_playthrough(aside, "The Farm")).full_description == words
    assert ben_of(shared(aside)[1]).full_description == words

    out = story(placeholders)
    ben_of(out).full_description = words
    swap(out, "Ben Reed", Character(name="Zoe Quinn"))
    assert out.story.swaps[0].original.full_description == words

    plot = story(
        TOLD.replace("- tell: The barn burns.", "- tell: Ben owes {John} and is afraid of him.")
    )
    event = plot.story.plot.events[1]
    event.tell = words  # as 3.6.0rc2's plot editor left it, its template as it was
    assert f"event {event.id}: tell" in plot.story.part_templates
    assert shared(plot)[1].story.plot.events[1].tell == words
    swap(plot, "John Reed", Character(name="Tom Vale"))
    assert plot.story.plot.events[1].tell == words.replace("John", "Tom")


def test_the_plot_editors_new_story_names_people_as_they_are_called_now():
    from sealedlore.engine.story_plot import apply_document, document_from_story
    from sealedlore.models.character import Character

    bundle = story(TOLD)
    swap(bundle, "John Reed", Character(name="Annette Hollis"))
    renamed_by_hand(bundle, "Annette", "Mae")
    own = bundle.model_dump_json()
    before = document_from_story(bundle, whole=True)
    assert before.events[0].title == "Mae comes home"  # what the editor shows
    sam = next(card for card in before.characters if card.name == "Sam Ward")
    assert sam.part == "Mae's oldest friend"
    new = fresh_playthrough(bundle, "The Farm")
    assert apply_document(before.model_copy(deep=True), new, before=before) == []
    assert new.story.plot.events[0].title == "Mae comes home"
    assert new.supporting.characters[0].part == "Mae's oldest friend"
    raw, _theirs = shared(new)
    assert "Annette" not in raw
    assert bundle.model_dump_json() == own


def test_the_plot_editor_shows_someone_set_aside_as_the_new_story_has_them():
    from sealedlore.engine.story_plot import document_from_story
    from sealedlore.models.character import Character

    bundle = story(TOLD)
    swap(bundle, "John Reed", Character(name="Annette Hollis"))
    ben = next(card for card in bundle.cast if card.name == "Ben Reed")
    bundle.cast.remove(ben)
    bundle.story.setup.set_aside.append(ben)
    renamed_by_hand(bundle, "Annette", "Mae")
    shown = document_from_story(bundle, whole=True).characters
    assert next(c for c in shown if c.name == "Ben Reed").description.startswith("Ben owes ")
    assert "Annette" not in str(shown)


def test_someone_taken_out_of_the_story_leaves_no_name_in_the_shared_file():
    from sealedlore.models.character import Character

    bundle = story(FARM)
    swap(bundle, "John Reed", Character(name="Annette Hollis"))
    renamed_by_hand(bundle, "Annette", "Mae")
    bundle.cast[:] = [card for card in bundle.cast if card.name != "Mae Hollis"]
    assert "Annette" not in shared(bundle)[0]


def test_a_name_changed_by_hand_twice_and_in_an_opened_scenario_is_followed():
    from sealedlore.models.character import Character

    bundle = story(TOLD.replace("John is in the barn", "{John} is in the barn"))
    swap(bundle, "John Reed", Character(name="Annette Hollis"))
    for was, now in (("Annette", "Mae"), ("Mae", "Ivy")):
        renamed_by_hand(bundle, was, now)
        swap(bundle, "Elena Ruiz", Character(name=f"Zoe {now}son"))
        bundle.cast[1].name = "Elena Ruiz"
        assert bundle.story.plot.events[1].trigger == f"{now} is in the barn."
    raw, theirs = shared(bundle)
    assert "Annette" not in raw and "Mae" not in raw.replace("Maeson", "")
    renamed_by_hand(theirs, "Ivy", "Una")
    raw, again = shared(theirs)
    assert "Ivy" not in raw.replace("Ivyson", "")
    assert again.story.plot.events[1].trigger == "Una is in the barn."


def test_a_card_swapped_out_of_sight_says_the_name_the_author_gave_another():
    """Found by random histories: its words, seen until then, went out of sight
    with the name the author had taken out of the other card."""
    from sealedlore.models.character import Character

    bundle = story(FARM)
    swap(bundle, "John Reed", Character(name="Annette Hollis"))
    next(card for card in bundle.cast if card.name == "Annette Hollis").name = "Mae"
    swap(bundle, "Elena Ruiz", Character(name="Zoe Quinn"))
    elena = next(s.original for s in bundle.story.swaps if s.original.name == "Elena Ruiz")
    assert elena.full_description == "A medic who trusts Mae."


def test_a_surname_someone_swapped_in_has_too_isnt_taken_for_anothers():
    """Found by random histories: the shared copy, whose templates had been made
    again, took "Reed" for John's though Elena's part is played by a Reed."""
    from sealedlore.models.character import Character

    bundle = story(FARM)
    swap(bundle, "Elena Ruiz", Character(name="Jo Reed"))
    bundle.story.world_bible = "Reed keeps chickens."
    _raw, theirs = shared(bundle)
    for told in (bundle, theirs):
        told.story.part_templates["world"] = "Reed keeps chickens."
        swap(told, "John Reed", Character(name="Tom Vale"))
        assert told.story.world_bible == "Reed keeps chickens."


def test_a_lorebook_of_nobody_known_isnt_named_in_the_shared_file():
    from sealedlore.models.lore import LoreEntry

    bundle = story(FARM)
    bundle.lore = [
        LoreEntry(title="A", content="a", came_from="Annette Hollis's lorebook"),
        LoreEntry(title="B", content="b", came_from="Elena Ruiz's lorebook"),
        LoreEntry(title="C", content="c", came_from="the lorebook Smith's lorebook"),
    ]
    _raw, theirs = shared(bundle)
    assert [entry.came_from for entry in theirs.lore] == [
        "",
        "Elena Ruiz's lorebook",
        "the lorebook Smith's lorebook",
    ]


# --- a write that comes too late for a story that is gone ----------------------------------------


@pytest.mark.parametrize("way", ["close", "let_go"])
def test_an_entry_past_its_last_check_never_brings_a_deleted_story_back(
    tmp_path: Path, monkeypatch, way: str
):
    monkeypatch.setattr(session_module, "CLOSE_LOG_SECONDS", 0.2)
    bundle = StoryBundle(story=Story(title="The Farm"))
    save_story_bundle(bundle, root=tmp_path)
    folder = story_dir(bundle.story.id, tmp_path)
    told: list[object] = []
    session = StorySession(
        bundle,
        Config(),
        MockChatProvider([""]),
        root=tmp_path,
        on_saving=lambda _s, _w, exc: told.append(exc),
    )
    at, go = threading.Event(), threading.Event()
    for name in ("mkdir", "open"):  # wherever it first touches the disk
        real = getattr(atomic.os, name)

        def held_up(path, *args, real=real, **how):
            if threading.current_thread() is late and str(path).startswith(str(folder)):
                at.set()
                go.wait(10)
            return real(path, *args, **how)

        monkeypatch.setattr(atomic.os, name, held_up)
    late = threading.Thread(target=lambda: session._log("image_response", {}), daemon=True)
    late.start()
    assert at.wait(5)
    getattr(session, way)()
    delete_story(bundle.story.id, root=tmp_path)
    go.set()
    late.join(5)
    assert not late.is_alive() and not folder.exists()
    assert not told  # a story that is gone has nothing left to save


@pytest.mark.parametrize("what", ["log", "log_paid", "write", "keep", "add_images"])
def test_a_picture_for_a_story_deleted_meanwhile_never_brings_it_back(tmp_path: Path, what: str):
    from sealedlore.storage.picture_store import DiskPictures

    bundle = StoryBundle(story=Story(title="The Farm"))
    save_story_bundle(bundle, root=tmp_path)
    store = DiskPictures(bundle.story.id, tmp_path)
    delete_story(bundle.story.id, root=tmp_path)
    does = {
        "log": lambda: store.log("image_response", {}),
        "log_paid": lambda: store.log_paid("image_response", {}),
        "write": lambda: store.write("images/a.png", b"x"),
        "keep": lambda: store.keep("images/a.png", b"x"),
        "add_images": lambda: store.add_images([]),
    }[what]
    if what in ("log_paid", "keep"):
        does()
        assert not store._waiting  # nothing is held for a story that is gone
    else:
        with pytest.raises(FileNotFoundError):
            does()
    assert not story_dir(bundle.story.id, tmp_path).exists()


def test_a_save_let_go_of_never_brings_a_deleted_story_back(tmp_path: Path, monkeypatch):
    """A Stop let go of a job whose save the disk held up at its first step."""
    bundle = StoryBundle(story=Story(title="The Farm"))
    save_story_bundle(bundle, root=tmp_path)
    folder = story_dir(bundle.story.id, tmp_path)
    at, go = threading.Event(), threading.Event()
    real = atomic.os.mkdir

    def held_up(path, *args, **how):
        if threading.current_thread() is late and str(path) == str(folder):
            at.set()
            go.wait(10)
        return real(path, *args, **how)

    monkeypatch.setattr(atomic.os, "mkdir", held_up)

    def save() -> None:
        try:
            save_story_bundle(bundle, root=tmp_path)
        except OSError:
            pass

    late = threading.Thread(target=save, daemon=True)
    late.start()
    assert at.wait(5)
    threads.let_go_of(late.ident)
    delete_story(bundle.story.id, root=tmp_path)
    go.set()
    late.join(5)
    threads.forget_let_go(late.ident)
    assert not late.is_alive() and not folder.exists()


def test_a_story_whose_folder_was_taken_away_while_open_is_saved_again_whole(tmp_path: Path):
    """A guard: not deleted from here, so what is open goes back on the disk."""
    bundle = StoryBundle(story=Story(title="The Farm"))
    save_story_bundle(bundle, root=tmp_path)
    session = StorySession(
        bundle, Config(), MockChatProvider([""]), root=tmp_path, on_saving=lambda *_a: None
    )
    delete_story(bundle.story.id, root=tmp_path)
    session._log("turn_request", {})
    assert session.save()
    assert load_story_bundle(bundle.story.id, root=tmp_path).story.title == "The Farm"
    assert [e["kind"] for e in read_api_log(bundle.story.id, tmp_path)] == ["turn_request"]


def test_what_holds_a_left_storys_pictures_doesnt_keep_the_story(tmp_path: Path):
    """A picture that failed holds the store until it is dismissed: the story's
    words, a private scene's among them, aren't kept in memory with it."""
    bundle = StoryBundle(story=Story(title="The Farm"))
    save_story_bundle(bundle, root=tmp_path)
    session = StorySession(bundle, Config(), MockChatProvider([""]), root=tmp_path)
    store, left = session.pictures, weakref.ref(session)
    shutil.rmtree(story_dir(bundle.story.id, tmp_path))
    assert store.alive()  # open: it is written again
    session.close()
    assert not store.alive()
    del session
    gc.collect()
    assert left() is None and not store.alive()


# --- an opening turn whose file couldn't be taken away ----------------------------------


@pytest.mark.parametrize("again", ["at once", "never"])
def test_an_opening_turn_once_answered_never_comes_back_though_its_file_stays(
    tmp_path: Path, monkeypatch, again: str
):
    from sealedlore.storage.first_turn import FIRST_TURN_FILE

    bundle = waiting_story(tmp_path)
    file = story_dir(bundle.story.id, tmp_path) / FIRST_TURN_FILE
    session = StorySession(bundle, Config(), MockChatProvider(["Rain."]), root=tmp_path)
    unlink = Path.unlink

    def held(path: Path, *args, **how) -> None:
        if path.name == FIRST_TURN_FILE:
            raise PermissionError(13, "in use")
        unlink(path, *args, **how)

    with monkeypatch.context() as in_use:
        in_use.setattr(Path, "unlink", held)
        session.nodes.append(Node(id="u1", kind="user", speaker_id="ada", content="Out."))
        session.nodes.append(
            Node(id="a1", kind="assistant", speaker_id="", parent_id="u1", content="Rain.")
        )
        session.nodes[0].children = ["a1"]
        session.story.active_leaf_id = "a1"
        assert session.save() and file.exists()
        if again == "never":
            session.delete_from(session.nodes[0].id)
            assert file.exists()
            assert load_story_bundle(bundle.story.id, root=tmp_path).first_turn == ""
            return
    session.delete_from(session.nodes[0].id)
    assert session.nodes == [] and not file.exists()
    assert load_story_bundle(bundle.story.id, root=tmp_path).first_turn == ""


def test_an_opening_turn_that_couldnt_be_read_isnt_taken_away(tmp_path: Path, monkeypatch):
    """A guard: held by another program as the story was opened, it is there
    the next time."""
    from sealedlore.storage import first_turn as module

    bundle = waiting_story(tmp_path)
    turn = bundle.first_turn
    real = module.read_json

    def held(path, *args, **how):
        if path.name == module.FIRST_TURN_FILE:
            raise PermissionError(13, "in use")
        return real(path, *args, **how)

    with monkeypatch.context() as in_use:
        in_use.setattr(module, "read_json", held)
        opened = load_story_bundle(bundle.story.id, root=tmp_path)
        assert opened.first_turn == ""
        save_story_bundle(opened, root=tmp_path)
    assert load_story_bundle(bundle.story.id, root=tmp_path).first_turn == turn
