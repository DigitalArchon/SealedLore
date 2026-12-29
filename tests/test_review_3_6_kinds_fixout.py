"""What a review by kind of fault found outside the window (Dec 30 2026): the
terminal, the phones' server and page, the files the command line takes in,
and the release's workflow. Each fails on 80d55912 but where it says it is a
guard."""

from __future__ import annotations

import builtins
from importlib import resources
from pathlib import Path

from sealedlore import cli
from sealedlore.engine.plot_md import parse_plot_markdown
from sealedlore.models.config import Config
from sealedlore.storage.repository import (
    StoryBundle,
    load_story_bundle,
    save_config,
    save_new_story,
)
from sealedlore.storage.scenario import bundle_from_scenario

REPO = Path(__file__).resolve().parents[1]
EXTENDED = REPO / "tests" / "data" / "doomsville_extended.md"
STATIC = resources.files("sealedlore.phone") / "static"


def _page_script() -> str:
    return (STATIC / "app.js").read_text(encoding="utf-8")


def _function(script: str, name: str) -> str:
    """The text of one of the page's functions, to its closing brace."""
    start = script.index(f"function {name}(")
    return script[start : script.index("\n  }\n", start)]


def _inputs(monkeypatch, lines: list[str]) -> None:
    """The terminal's lines, then the end of input."""
    queue = list(lines)

    def answer(_prompt: str = "") -> str:
        if not queue:
            raise EOFError
        return queue.pop(0)

    monkeypatch.setattr(builtins, "input", answer)


def _terminal(root: Path, monkeypatch, capsys, story_id: str, lines: list[str]) -> str:
    """What `sealedlore chat --mock` prints for these lines."""
    _inputs(monkeypatch, lines)
    assert cli.main(["--data-dir", str(root), "chat", "--mock", story_id]) == 0
    return capsys.readouterr().out


# --- the terminal and what a plot hides ----------------------------------------------------


def _plot_story(root: Path) -> StoryBundle:
    """The extended Doomsville: five people and three entries its plot keeps
    hidden until an event brings them in."""
    scenario = parse_plot_markdown(EXTENDED.read_text(encoding="utf-8")).scenario
    bundle = bundle_from_scenario(scenario)
    save_new_story(bundle, root=root)
    return bundle


HIDDEN_PEOPLE = ("Mara Voss", "Rory Vance", "Aaron Brennan", "Hana Okafor", "Evan Stevens")
HIDDEN_LORE = ("Fort Garrow", "The Relay Tower", "The old frequency")


def test_the_terminal_names_nobody_the_plot_is_hiding(tmp_path: Path, monkeypatch, capsys):
    """/cast and /lore listed who is coming and where the story will go, and
    /speaker, /hold, /npc and /begin took a hidden character by name, on an
    install where Show plot is off."""
    bundle = _plot_story(tmp_path)
    out = _terminal(
        tmp_path,
        monkeypatch,
        capsys,
        bundle.story.id,
        [
            "/cast",
            "/lore",
            "/speaker Mara Voss",
            "/speaker Nobody Atall",
            "/hold Colonel Vance",
            "/npc Father Brennan",
            "/begin Hana Okafor",
            "/present Jane Moss, Evan Stevens",
        ],
    )
    assert "  Jane Moss" in out and "  Hellsville" in out, "what the story shows is listed"
    for name in (*HIDDEN_PEOPLE, *HIDDEN_LORE, "Garrow"):
        lines = [line for line in out.splitlines() if name in line]
        # Named only where the author typed the name, and answered as a name
        # nobody has.
        allowed = (f"  no character named {name!r}", "  present: Jane Moss, Evan Stevens")
        assert all(line in allowed for line in lines), (name, lines)
    assert "  no character named 'Mara Voss'" in out
    assert "  no character named 'Nobody Atall'" in out
    for asked in ("Colonel Vance", "Father Brennan", "Hana Okafor"):
        assert f"  no character named {asked!r}" in out
    assert "speaker:" not in out and "holding" not in out and "npc scope" not in out

    saved = load_story_bundle(bundle.story.id, root=tmp_path)
    assert not saved.nodes, "nothing began with a hidden character played"
    evan = next(c for c in saved.cast if c.name == "Evan Stevens")
    jane = next(c for c in saved.cast if c.name == "Jane Moss")
    # A hidden name typed into /present is a name as written, as any the
    # story has no card for.
    assert saved.story.scene.present_character_ids == [jane.id]
    assert evan.id not in saved.story.scene.present_character_ids
    assert saved.story.scene.present_others == ["Evan Stevens"]


def test_the_terminal_shows_the_plot_s_people_with_show_plot_on(
    tmp_path: Path, monkeypatch, capsys
):
    """A guard: with Show plot ticked in the app, the terminal lists and takes
    everyone, as the window's pages do."""
    save_config(Config(show_plot_spoilers=True), root=tmp_path)
    bundle = _plot_story(tmp_path)
    out = _terminal(
        tmp_path, monkeypatch, capsys, bundle.story.id, ["/cast", "/lore", "/speaker Mara Voss"]
    )
    for name in (*HIDDEN_PEOPLE, *HIDDEN_LORE):
        assert f"  {name}" in out
    assert "  speaker: Mara Voss" in out


# --- the phones' page ----------------------------------------------------------------------
# A browser drive of the page is the real check (the kit beside the design
# notes); these hold the page to the rule by reading it, as tests/test_phone_page.py does.


def test_the_page_asks_the_desktop_nothing_for_the_story_already_open():
    """Its menu lists the open story as a button like the others: tapped, the
    desktop was asked to open it, and read it again from disk."""
    opening = _function(_page_script(), "openStory")
    assert opening.index("S.state.story.id === id") < opening.index('call("POST"')
