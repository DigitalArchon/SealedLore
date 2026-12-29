"""What a reading of the files no review had read turned up (Dec 29 2026):
the counting of tokens, the plot editor's reading and Model trouble's price.
Each fails on the code as it was."""

from __future__ import annotations

from pathlib import Path

import pytest

from sealedlore.engine import tokens
from sealedlore.engine.host_check import Candidate, estimate
from sealedlore.engine.plot_file import read_plot_document, render_plot_markdown
from sealedlore.engine.tokens import TokenEstimator, fallback_counter
from sealedlore.models.config import ModelPrice

PLOT = """---
title: The ferry
start: day 1, 08:00
---

# World

A river town.

# Characters

## Anna Holt
- role: player

A pilot.

## Elena Ruiz
- hidden: yes
- aliases: the surgeon

A doctor.

# Places

## The Old Mill
- hidden: yes

A mill.

## The quay

A quay.

# Lore

## The Flood
- hidden: yes

It took the lower town.

# Opening

At the quay.

# Facts

- door_open: no (yes, no)

# Events

## The surgeon comes
- brings: elena ruiz
- reveals: the old mill, THE FLOOD
- at: The Quay
- tell: She steps off the ferry.

### By night
- brings: The Surgeon
- tell: She comes with a lamp.
"""


# --- counting -----------------------------------------------------------------------------


@pytest.mark.parametrize("marker", ["<|endoftext|>", "<|endofprompt|>"])
def test_a_models_own_marker_in_a_storys_text_is_counted_as_text(marker: str):
    """A model let one slip into a reply, and nothing could be sent after it."""
    if tokens.vocabulary("o200k_base").get() is None:
        pytest.skip("no vocabulary here")
    estimator = TokenEstimator()
    text = f"The ferry leaves at dusk.{marker}"
    assert estimator.raw_count(text) > estimator.raw_count("The ferry leaves at dusk.")
    assert estimator.rough_counts == 0, "exactly"


def test_a_text_the_tokenizer_cant_split_is_counted_roughly(monkeypatch):
    class Stuck:
        def encode(self, _text, **_options):
            raise ValueError("Max stack size exceeded for backtracking")

    class Loaded:
        def get(self):
            return Stuck()

    monkeypatch.setattr(tokens, "vocabulary", lambda _name: Loaded())
    estimator = TokenEstimator()
    assert estimator.raw_count("word " * 40) == fallback_counter("word " * 40)
    assert estimator.rough_counts == 1


# --- the plot editor ----------------------------------------------------------------------


def test_an_event_names_people_and_places_as_the_file_declares_them(tmp_path: Path):
    """Written in another case the importer took them, and a rename in the
    editor left them behind: the check then said nobody was called that."""
    document = read_plot_document(PLOT).document
    (event,) = document.events
    assert event.brings == ["Elena Ruiz"]
    assert event.reveals == ["The Old Mill", "The Flood"]
    assert event.at == "The quay"
    assert event.variants[0].brings == ["Elena Ruiz"], "by an alias too"
    document.rename_character("Elena Ruiz", "Elena Marsh")
    document.characters[1].name = "Elena Marsh"
    assert event.brings == event.variants[0].brings == ["Elena Marsh"]
    assert "brings: Elena Marsh" in render_plot_markdown(document).text


def test_a_characters_own_name_comes_before_another_ones_alias():
    """As the importer has it: saved unchanged, an event brought someone else."""
    text = PLOT.replace("- aliases: the surgeon", "- aliases: the surgeon, Harl").replace(
        "# Places", "## Harl\n- hidden: yes\n\nHer brother.\n\n# Places", 1
    )
    text = text.replace("brings: elena ruiz", "brings: harl").replace(
        "- tell: She steps", "- requires: Harl at The quay\n- tell: She steps"
    )
    document = read_plot_document(text).document
    assert document.events[0].brings == ["Harl"]
    assert document.events[0].requires[0].who == "Harl"


def test_a_name_nobody_has_is_kept_as_it_was_written():
    text = PLOT.replace("brings: elena ruiz", "brings: old Bram")
    assert read_plot_document(text).document.events[0].brings == ["old Bram"]


# --- Model trouble ------------------------------------------------------------------------


def test_another_model_is_counted_at_its_own_price():
    now = Candidate("", "Your model now", {})
    other = Candidate("model:TEE/glm-5.3", "TEE/glm-5.3", {}, model="TEE/glm-5.3")
    listed = ModelPrice(prompt=1, completion=3)
    prices = {"TEE/glm-5.3": ModelPrice(prompt=2, completion=8)}
    alone, _most, _known = estimate([now], 2000, 3, listed=listed)
    likely, _most, known = estimate([now, other], 2000, 3, listed=listed, prices=prices)
    assert known and likely - alone == pytest.approx(3 * (2000 * 2 + 700 * 8) / 1e6)
    assert not estimate([now, other], 2000, 3, listed=listed)[2], "and said when it isn't known"
