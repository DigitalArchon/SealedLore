"""Placeholders for a swappable part's name and pronouns (engine/part_words.py):
filled for whoever plays it, found in a text to be made, kept with a story
and filled again at a swap (engine/swap.py)."""

from __future__ import annotations

import pytest

from sealedlore.engine.part_words import Player, apply, fill, keys_of, mark
from sealedlore.engine.plot_md import parse_plot_markdown
from sealedlore.engine.swap import settle_templates, swap_in
from sealedlore.models.character import Character
from sealedlore.storage.scenario import bundle_from_scenario

ELENA = Character(id="e", name="Elena Ruiz", aliases=["Ellie", "the medic"], gender="female")
MARCUS = Character(id="m", name="Marcus Webb", gender="male")
JANE = Character(id="j", name="Jane Moss")


def test_a_placeholder_holds_the_whole_name_its_parts_and_alias_names():
    assert keys_of(ELENA) == ["Elena Ruiz", "Elena", "Ellie", "Ruiz"]


def test_names_are_filled_form_for_form_and_pronouns_by_gender_and_role():
    text = (
        "{Elena Ruiz} keeps the clinic. {Elena:They} tells them {Elena:their} brother is "
        "gone, and {Ruiz} asks it of {Elena:them}. The choice is {Elena:theirs}; "
        "{Elena} blames {Elena:themselves}."
    )
    as_written = fill(text, [Player(ELENA, "Elena Ruiz", "female")])
    assert as_written == (
        "Elena Ruiz keeps the clinic. She tells them her brother is gone, and Ruiz asks it "
        "of her. The choice is hers; Elena blames herself."
    )
    swapped = fill(text, [Player(ELENA, "Grak Bonebreaker", "male")])
    assert swapped == (
        "Grak Bonebreaker keeps the clinic. He tells them his brother is gone, and "
        "Bonebreaker asks it of him. The choice is his; Grak blames himself."
    )
    # Nobody said: the "they" word, as written.
    assert fill("{Elena:They} waits.", [Player(ELENA, "Kay", None)]) == "They waits."


def test_a_placeholder_naming_no_part_is_left_as_it_is():
    text = "{Bram} and {Elena:the} and {Elena}"
    assert fill(text, [Player(ELENA, "Grak", "male")]) == "{Bram} and {Elena:the} and Grak"


def test_names_are_found_sure_and_pronouns_by_the_sentences_around_them():
    text = (
        "Elena Ruiz keeps the clinic. She tells them her brother is gone, and Marcus thanks "
        "her for it. Later, Jane finds her alone. Ruiz's lamp is lit."
    )
    marks = mark(text, ELENA, "female", [MARCUS, JANE])
    made = apply(text, marks)
    assert made == (
        "{Elena Ruiz} keeps the clinic. {Elena:They} tells them {Elena:their} brother is gone, "
        "and Marcus thanks {Elena:them} for it. Later, Jane finds her alone. {Ruiz}'s lamp is lit."
    )
    by_word = {(m.old, m.start): m.sure for m in marks}
    # Marcus is a man: no one else the "her" could be.
    assert all(sure for (word, _), sure in by_word.items() if word in ("She", "her"))
    # Jane's gender isn't said, and the sentence before doesn't name Elena:
    # the "her" after it isn't offered at all.
    assert "Jane finds her alone" in made


def test_a_pronoun_beside_someone_of_the_same_gender_is_offered_unsure():
    lena = Character(id="l", name="Lena Hart", gender="female")
    marks = mark("Elena meets Lena. She smiles.", ELENA, "female", [lena])
    she = next(m for m in marks if m.old == "She")
    assert not she.sure and she.new == "{Elena:They}"
    names = [m for m in marks if m.old == "Elena"]
    assert names and names[0].sure


@pytest.mark.parametrize(
    ("text", "placeholder"),
    [
        ("Elena packs. She gives her the key.", "{Elena:them}"),
        ("Elena packs. He waits for her to finish.", "{Elena:them}"),
        ("Elena packs her bag.", "{Elena:their}"),
        ("Elena packs; the bag is hers.", "{Elena:theirs}"),
    ],
)
def test_her_is_told_apart_by_the_word_after_it(text, placeholder):
    found = [m.new for m in mark(text, ELENA, "female") if m.old.casefold() in ("her", "hers")]
    assert found and found[-1] == placeholder


def test_nothing_already_a_placeholder_is_marked_again():
    text = "{Elena} keeps the clinic. {Elena:They} waits."
    assert mark(text, ELENA, "female") == []


PLOT = """---
title: The clinic
---

# World
{Elena Ruiz} keeps the clinic in town. {Elena:They} trusts nobody.

# Characters

## John
- role: player

A former soldier.

## Elena Ruiz
- role: supporting
- swap: yes
- gender: female
- part: the town's doctor

A medic.

## Marcus Webb
- role: supporting

The town's leader. He relies on {Elena} and pays {Elena:them} in bread.

# Facts
- town: standing (standing, fallen)

# Events

## The fall
- tell: The town is attacked. {Elena} flees east, and {Elena:they} warns the player's character.
"""


def story():
    return bundle_from_scenario(parse_plot_markdown(PLOT).scenario)


def test_a_story_reads_as_written_and_a_swap_fills_the_placeholders_for_the_newcomer():
    bundle = story()
    assert settle_templates(bundle)
    assert bundle.story.world_bible == "Elena Ruiz keeps the clinic in town. She trusts nobody."
    marcus = next(c for c in bundle.supporting.characters if c.name == "Marcus Webb")
    assert marcus.full_description.endswith("He relies on Elena and pays her in bread.")
    assert "world" in bundle.story.part_templates
    elena = next(c for c in bundle.supporting.characters if c.name == "Elena Ruiz")
    record = swap_in(
        bundle,
        elena.id,
        Character(name="Grak Bonebreaker", gender="male", full_description="An orc."),
    )
    assert (
        bundle.story.world_bible == "Grak Bonebreaker keeps the clinic in town. He trusts nobody."
    )
    assert marcus.full_description.endswith("He relies on Grak and pays him in bread.")
    tell = bundle.story.plot.events[0].tell
    assert tell == "The town is attacked. Grak flees east, and he warns the player's character."
    assert record.texts_changed >= 3
    # Settled again (a story opened again), nothing changes: the texts hold
    # no placeholders now, and the templates stay for another swap.
    assert not settle_templates(bundle)
    assert "world" in bundle.story.part_templates


def test_a_text_changed_since_it_was_filled_is_left_to_the_renaming():
    bundle = story()
    settle_templates(bundle)
    bundle.story.world_bible = "Elena Ruiz keeps the clinic. She was born here."
    elena = next(c for c in bundle.supporting.characters if c.name == "Elena Ruiz")
    swap_in(bundle, elena.id, Character(name="Grak", gender="male"))
    # The name follows; the pronoun, written by hand, stays as the author wrote it.
    assert bundle.story.world_bible == "Grak keeps the clinic. She was born here."


def test_swapped_again_the_placeholders_fill_for_the_latest():
    bundle = story()
    settle_templates(bundle)
    elena = next(c for c in bundle.supporting.characters if c.name == "Elena Ruiz")
    swap_in(bundle, elena.id, Character(name="Grak", gender="male"))
    swap_in(bundle, elena.id, Character(name="Mara Kellen", gender="female"))
    assert bundle.story.world_bible == "Mara Kellen keeps the clinic in town. She trusts nobody."


def test_gender_is_read_and_written_and_anything_else_refused():
    parsed = parse_plot_markdown(PLOT)
    elena = next(c for c in parsed.scenario.supporting if c.name == "Elena Ruiz")
    assert elena.gender == "female"
    bad = parse_plot_markdown(PLOT.replace("- gender: female", "- gender: robot"))
    assert any(p.error and "gender" in p.message for p in bad.problems)
