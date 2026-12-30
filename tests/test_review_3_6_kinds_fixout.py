"""What a review by kind of fault found outside the window (Dec 30 2026): the
terminal, the phones' server and page, the files the command line takes in,
and the release's workflow. Each fails on 80d55912 but where it says it is a
guard."""

from __future__ import annotations

import base64
import builtins
import hashlib
import io
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import zlib
from importlib import resources
from pathlib import Path

import pytest

from sealedlore import cli
from sealedlore.engine.plot_md import parse_plot_markdown
from sealedlore.models.character import Character
from sealedlore.models.config import Config
from sealedlore.models.image import GeneratedImage, ImageRef
from sealedlore.models.lore import LoreEntry
from sealedlore.models.story import Story, new_story_style
from sealedlore.models.video import GeneratedVideo
from sealedlore.providers.mock import MockChatProvider
from sealedlore.storage.archive import archive_data, read_archive
from sealedlore.storage.images import load_generated_images, load_videos
from sealedlore.storage.repository import (
    StoryBundle,
    load_story_bundle,
    save_config,
    save_new_story,
)
from sealedlore.storage.scenario import bundle_from_scenario, read_scenario, scenario_from_bundle

REPO = Path(__file__).resolve().parents[1]
EXTENDED = REPO / "tests" / "data" / "doomsville_extended.md"
STATIC = resources.files("sealedlore.phone") / "static"


def _page_script() -> str:
    return (STATIC / "app.js").read_text(encoding="utf-8")


def _function(script: str, name: str) -> str:
    """The text of one of the page's functions, to its closing brace."""
    start = script.index(f"function {name}(")
    return script[start : script.index("\n  }\n", start)]


needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node isn't installed")


def _in_node(names: tuple[str, ...], call: str):
    """`call`'s value, with these functions of the page run by node as they
    are written (tests/test_review_3_6_phone.py does the same)."""
    script = _page_script()
    functions = [
        re.search(rf"^  function {name}\(.*?^  }}$", script, re.S | re.M).group(0) for name in names
    ]
    done = subprocess.run(
        ["node", "-e", "\n".join(functions) + f"\nconsole.log(JSON.stringify({call}))"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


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


def test_the_page_has_a_story_s_words_for_private_models():
    """A story whose every model is an encrypted one is tagged for the page as
    a chat on a private model is; the page's words for that said "This chat"."""
    script = _page_script()
    for table in ("PRIVATE_WORDS", "PRIVATE_PICTURE", "PRIVATE_NOTICE"):
        body = script[script.index(f"const {table} = {{") :]
        body = body[: body.index("};")]
        assert "tee_story:" in body, table
        assert "chat" not in body.split("tee_story:")[1], table
    assert "wordsOf(PRIVATE_WORDS, kind, openStoryRow())" in _function(script, "renderBanner")
    assert "wordsOf(PRIVATE_NOTICE, kind, openStoryRow())" in _function(script, "askToShow")
    assert "wordsOf(words, kind, openStoryRow())" in _function(script, "privatePlaceholder")


@needs_node
def test_the_page_says_story_of_a_story_and_chat_of_a_chat():
    words = '{scene: "a scene", tee: "a chat", tee_story: "a story"}'

    def said(kind: str, story: str, table: str = words) -> str:
        return _in_node(("wordsOf",), f'wordsOf({table}, "{kind}", {story})')

    assert said("tee", "{chat: false}") == "a story"
    assert said("tee", "{chat: true}") == "a chat"
    assert said("tee", "null") == "a chat"
    assert said("scene", "{chat: false}") == "a scene"
    # Where a story's words are a chat's too, there is one entry.
    assert said("tee", "{chat: false}", '{tee: "on a private model"}') == "on a private model"


# --- what the page holds of a private scene, once the scene has ended --------------------------

# The page's own functions with stand-ins for what they touch: a box to type
# in, a note open under a passage, and the redraws they ask for.
_PAGE_HOLDING_A_SCENE = """
const box = { value: "typed in the scene" };
const redrawn = [];
const S = {
  state: null,
  suggestions: { options: ["its model's words"], private: "scene" },
  returned: { text: "a turn written in the scene", private: "scene" },
  noting: { field: { value: "a note typed in the scene" } },
};
const $ = (id) => (id === "turn" ? box : null);
function renderSuggestions() { redrawn.push("suggestions"); }
function renderMessages() { redrawn.push("messages"); }
function syncSendButton() { redrawn.push("send"); }
const said = [];
function toast(text) { said.push(text); }
const held = () => ({
  suggestions: S.suggestions, returned: S.returned, box: box.value, noting: S.noting,
  said: said.length,
});
"""


def _scene_page(steps: str):
    """What the page holds after it takes in these states, one after another."""
    script = _page_script()
    functions = [
        re.search(rf"^  function {name}\(.*?^  }}$", script, re.S | re.M).group(0)
        for name in ("leftScene", "dropSceneText", "leftStory", "dropOffers", "takeState")
    ]
    done = subprocess.run(
        [
            "node",
            "-e",
            _PAGE_HOLDING_A_SCENE
            + "\n".join(functions)
            + f"\n{steps}\nconsole.log(JSON.stringify(held()))",
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@needs_node
def test_the_page_lets_go_of_a_private_scene_s_text_when_the_scene_ends():
    """Suggestions asked for in a private scene, a turn of the scene's that
    came back, and whatever was typed in the box while it was open stayed on
    the page after the scene ended: sent then, they went to the story's own
    model, as the desktop's own draft and choices no longer do."""
    # All of it gone, and the page says so, once.
    nothing = {"suggestions": None, "returned": None, "box": "", "noting": None, "said": 1}
    in_scene = '{story: {id: "s"}, shared: true, private: "scene", scene: "span-1"}'
    ended = '{story: {id: "s"}, shared: true, private: null, scene: null}'
    kept = _scene_page(f"takeState({in_scene});")
    assert kept["box"] == "typed in the scene" and kept["suggestions"] and kept["returned"]
    assert kept["noting"] and kept["said"] == 0
    assert _scene_page(f"takeState({in_scene}); takeState({in_scene});") == kept
    assert _scene_page(f"takeState({in_scene}); takeState({ended});") == nothing
    # A memory-only chat's own tag is "memory" in a scene and out of it: told
    # by the scene, not by the tag.
    memory_in = '{shared: true, private: "memory", scene: "span-1"}'
    memory_out = '{shared: true, private: "memory", scene: null}'
    assert _scene_page(f"takeState({memory_in}); takeState({memory_out});") == nothing
    # Another scene is another model's: nothing of the first goes to it.
    another = '{shared: true, private: "scene", scene: "span-2"}'
    assert _scene_page(f"takeState({in_scene}); takeState({another});") == nothing
    # The story no longer shared, or closed, while its scene was open.
    gone = "{story: null, shared: false}"
    assert _scene_page(f"takeState({in_scene}); takeState({gone});") == nothing
    # A guard: outside a scene nothing typed is ever dropped by a state.
    public = "{shared: true, private: null, scene: null}"
    assert _scene_page(f"takeState({public}); takeState({in_scene});") == kept
    assert _scene_page(f"takeState({public}); takeState({public});") == kept


@needs_node
def test_another_story_opened_takes_the_last_one_s_offers_and_leaves_what_was_typed():
    """A model's suggestions for a turn, and a turn held back until its kind
    is acknowledged, stood over the next story's box: a tap and Send, and
    they went to that story's own model. What was typed stays, as the manual
    says."""
    one = '{story: {id: "s"}, shared: true, private: null, scene: null}'
    other = one.replace('"s"', '"t"')
    before = _scene_page(f"takeState({one});")
    assert before["suggestions"] and before["returned"]
    # The same story again: nothing goes.
    assert _scene_page(f"takeState({one}); takeState({one});") == before
    after = {**before, "suggestions": None, "returned": None, "said": 1}
    assert after["box"] == "typed in the scene"
    unshared = "{story: null, shared: false}"
    closed = '{story: {id: "s"}, shared: false}'
    for then in (other, unshared, closed):
        assert _scene_page(f"takeState({one}); takeState({then});") == after, then
    # Said only of a turn that was held: suggestions are the model's words.
    quiet = _scene_page(f"S.returned = null; takeState({one}); takeState({other});")
    assert (quiet["suggestions"], quiet["said"]) == (None, 0)
    # A guard: nothing was shown before, so nothing is let go of.
    assert _scene_page(f"takeState({unshared}); takeState({one});") == before


def test_every_state_the_page_takes_in_goes_through_the_scene_s_check():
    """Read from the page (a browser drive is the real check): the state is
    set in one place, which lets go of a scene's text when the scene is left."""
    script = _page_script()
    taking = _function(script, "takeState")
    assert script.count("S.state = ") == 1 and "S.state = state" in taking
    assert "if (leftScene(before, state)) dropSceneText();" in taking
    dropping = _function(script, "dropSceneText")
    for gone in ("S.suggestions = null", "S.returned = null", 'box.value = ""', "S.noting = null"):
        assert gone in dropping, gone
    events = _function(script, "onEvent")
    assert (
        "takeState(data)" in events[events.index('case "state"') : events.index('case "changed"')]
    )
    assert "takeState(answer.data)" in _function(script, "refreshAll")


# --- what a paired phone may send ----------------------------------------------------------


def test_a_step_between_takes_is_a_whole_minus_one_or_one():
    """`{"step": -1.0}` passed the check for -1 or 1 and reached the story as
    a float: an Internal Server Error for the phone and a traceback on the
    desktop, where every other wrong value is refused in words."""
    from tests.test_phone_api import answer, make

    api, backend = make()
    for step in (1.0, -1.0, True, False, "1", None, [1], {"step": 1}, 2, 0, 10**30, 1e300):
        status, body = answer(api, "POST", "/api/take", {"node_id": "n1", "step": step})
        assert (status, body) == (400, {"error": "step is -1 or 1"}), step
    # As a phone could write it, never as json.dumps would.
    raw = b'{"node_id": "n1", "step": 1e0, "story": "shared", "scene": null}'
    assert answer(api, "POST", "/api/take", raw)[0] == 400
    assert not [call for call in backend.calls if call[0] == "take"]
    for step in (1, -1):  # a guard
        assert answer(api, "POST", "/api/take", {"node_id": "n1", "step": step})[0] == 200
        assert backend.calls[-1] == ("take", "n1", step) and type(backend.calls[-1][2]) is int


# --- tor's files, wherever the data folder is ----------------------------------------------------


# Phone access, and so its torrc, is Linux's for now (phone/torrc.py).
linux_only = pytest.mark.skipif(sys.platform == "win32", reason="phone access is Linux only")


@linux_only
def test_a_data_folder_with_a_hash_in_its_path_keeps_tor_s_sockets_elsewhere(monkeypatch):
    """Tor reads a torrc value that doesn't begin with a quote only up to the
    first "#": with one in the data folder's path the control socket's line
    was cut there, tor stopped three times with exit code 1, and phone access
    said only that tor stopped. Such a path's sockets go to the runtime
    folder, as a path with a space's do."""
    from sealedlore.phone.torrc import onion_target, phone_paths, render_torrc

    # Only worked out here, never made: short, as a socket's path must be.
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/user/1234")
    home = Path("/home/me/Stories#2/sealedlore")
    paths = phone_paths(home)
    assert paths.sockets.parent == Path("/run/user/1234")
    control = next(
        line for line in render_torrc(paths, 4242).splitlines() if line.startswith("ControlPort")
    )
    assert "#" not in control and control == f'ControlPort unix:"{paths.control}"'
    assert "#" not in onion_target(paths)
    # Its own files stay in the data folder: tor reads a value that begins
    # with a quote whole, a "#" and all.
    assert paths.data == home / "phone" / "tor"
    assert f'DataDirectory "{home}/phone/tor"' in render_torrc(paths, 4242)
    # A guard: a path with nothing tor reads specially keeps its sockets.
    plain = phone_paths(Path("/home/me/.local/share/sealedlore"))
    assert plain.sockets == plain.folder


@linux_only
def test_a_line_break_in_the_data_folder_s_path_is_written_as_tor_reads_one(monkeypatch):
    """The one other thing the real tor refused of every character a folder's
    name can hold: a line break inside a quoted value, which it takes only
    written as an escape."""
    from sealedlore.phone.torrc import phone_paths, render_torrc

    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/user/1234")
    text = render_torrc(phone_paths(Path("/home/me/two\nlines")), 4242)
    assert 'DataDirectory "/home/me/two\\nlines/phone/tor"\n' in text
    assert len(text.splitlines()) == 7, "one line a setting"


# --- a terminal that isn't UTF-8 -----------------------------------------------------------------


def _terminal_in(monkeypatch, encoding: str) -> io.BytesIO:
    """Standard output as Python opens it for a terminal or a pipe in this
    encoding: a character it lacks raises."""
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding=encoding, newline=""))
    return raw


def _story_with_arrows(root: Path) -> Story:
    story = Story(title="West → the river", style=new_story_style())
    save_new_story(StoryBundle(story=story), root=root)
    return story


def test_a_character_the_terminal_cant_show_never_ends_the_reply(tmp_path: Path, monkeypatch):
    """With output that isn't UTF-8 (piped or redirected on Windows, a
    Latin-1 locale) the first character of the model's text the encoding
    lacked ended `chat` in a traceback mid-reply, the passage cut off there
    and paid for; `list` stopped at the first title it couldn't print."""
    story = _story_with_arrows(tmp_path)
    reply = "The road ends → ✓ done."
    monkeypatch.setattr(cli, "build_provider", lambda _config, mock: MockChatProvider([reply]))
    raw = _terminal_in(monkeypatch, "cp1252")
    _inputs(monkeypatch, ["I walk on."])
    assert cli.main(["--data-dir", str(tmp_path), "chat", "--mock", story.id]) == 0
    sys.stdout.flush()
    said = raw.getvalue().decode("cp1252")
    assert "The road ends ? ? done." in said, "what it can't show is a ?, and the rest is there"
    assert load_story_bundle(story.id, root=tmp_path).nodes[-1].content == reply

    raw = _terminal_in(monkeypatch, "ascii")  # its banner's long dash, too
    assert cli.main(["--data-dir", str(tmp_path), "list"]) == 0
    sys.stdout.flush()
    assert f"{story.id}  West ? the river  (2 messages)" in raw.getvalue().decode("ascii")


def test_a_utf8_terminal_is_written_to_as_before(tmp_path: Path, monkeypatch):
    """A guard: nothing changes for a terminal that takes every character."""
    story = _story_with_arrows(tmp_path)
    raw = _terminal_in(monkeypatch, "utf-8")
    assert cli.main(["--data-dir", str(tmp_path), "list"]) == 0
    sys.stdout.flush()
    assert raw.getvalue().decode("utf-8") == f"{story.id}  West → the river  (0 messages)\n"


# --- smaller things the terminal said, or didn't -----------------------------------------------


def test_list_says_a_story_was_saved_by_a_newer_sealedlore(tmp_path: Path, capsys):
    """`sealedlore list` left such a story out without a word, where `chat`
    on it says why it isn't opened."""
    story = Story(title="From the future", style=new_story_style())
    save_new_story(StoryBundle(story=story), root=tmp_path)
    file = tmp_path / "stories" / story.id / "story.json"
    saved = json.loads(file.read_text(encoding="utf-8"))
    file.write_text(json.dumps({**saved, "format_version": 99}), encoding="utf-8")
    plain = Story(title="Of today", style=new_story_style())
    save_new_story(StoryBundle(story=plain), root=tmp_path)

    assert cli.main(["--data-dir", str(tmp_path), "list"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert f"{plain.id}  Of today  (0 messages)" in lines
    newer = next(line for line in lines if line.startswith(story.id))
    assert "From the future" in newer and "saved by a newer SealedLore" in newer
    assert "format 99" in newer


@pytest.mark.parametrize(
    "command",
    [
        ["new", "A story"],
        ["list"],
        ["configure", "--api-key", "k"],
        ["chat", "--mock", "some-story"],
        ["generate", "--mock", "a premise"],
        ["import", "a.json"],
        ["export", "some-story", "out.json"],
        ["scenario", "import", "a.json"],
        ["scenario", "export", "some-story", "out.json"],
        ["duplicate", "some-story"],
        ["delete", "some-story", "--yes"],
    ],
)
def test_a_data_folder_that_is_a_file_is_refused_in_a_sentence(
    tmp_path: Path, capsys, command: list[str]
):
    """`sealedlore --data-dir <a file> new X` ended in a FileExistsError
    traceback, and `list` said there were no stories yet."""
    file = tmp_path / "notes.txt"
    file.write_text("mine", encoding="utf-8")
    for given in (file, file / "under" / "it"):
        assert cli.main(["--data-dir", str(given), *command]) == 1, given
        said = capsys.readouterr()
        assert f"{file} is a file, not a folder" in said.err, said
        assert "Traceback" not in said.err and said.out == ""
    assert file.read_text(encoding="utf-8") == "mine"
    # A guard: a folder that isn't there yet is made, as before.
    fresh = tmp_path / "not" / "yet"
    assert cli.main(["--data-dir", str(fresh), "list"]) == 0


def test_a_chat_s_prompt_in_the_terminal_says_whose_turn_it_is(tmp_path: Path, monkeypatch):
    """It read "[Unknown · contested]": a chat has a user, not a speaker the
    cast has to answer for, and no outcome mode."""
    prompts: list[str] = []

    def answer(prompt: str = "") -> str:
        prompts.append(prompt)
        raise EOFError

    monkeypatch.setattr(builtins, "input", answer)
    chat = Story(title="A chat", mode="chat")
    save_new_story(StoryBundle(story=chat), root=tmp_path)
    assert cli.main(["--data-dir", str(tmp_path), "chat", "--mock", chat.id]) == 0
    story = Story(title="A story", style=new_story_style())
    save_new_story(StoryBundle(story=story), root=tmp_path)
    assert cli.main(["--data-dir", str(tmp_path), "chat", "--mock", story.id]) == 0
    mode = story.defaults.agency_mode
    assert prompts == ["[You] ", f"[Narrator · {mode}] "]  # the second a guard


# --- pictures the command line can't clean -------------------------------------------------------


def _png_chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def _png(mark: bytes) -> bytes:
    """A one-pixel PNG with a comment: storage strips it in place."""
    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", header)
        + _png_chunk(b"tEXt", b"Comment\x00" + mark)
        + _png_chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00"))
        + _png_chunk(b"IEND", b"")
    )


# Pictures only a re-encode cleans, which takes the window's Qt: each with
# hidden data of its own.
GIF = (
    b"GIF89a\x01\x00\x01\x00\x00\x00\x00"
    + b"!\xfe\x08GIFCMARK\x00"  # a comment
    + b",\x00\x00\x00\x00\x01\x00\x01\x00\x00;"
    + b"TRAILMARK"  # and whatever follows the picture
)
BMP = b"BM" + struct.pack("<IHHI", 70, 0, 0, 54) + struct.pack("<I", 40) + bytes(36) + b"BMPTRAIL"
TIFF = b"II*\x00\x08\x00\x00\x00\x00\x00TIFFMARK"
MP4 = b"\x00\x00\x00\x10ftypisom\x00\x00\x00\x00" + b"\x00\x00\x00\x08mdat"
MARKS = (b"GIFCMARK", b"TRAILMARK", b"BMPTRAIL", b"TIFFMARK", b"TEXTMARK")


def _marks_under(folder: Path) -> dict[str, list[str]]:
    """Every file under `folder` that holds one of the marks, and which."""
    found = {}
    for path in sorted(folder.rglob("*")):
        if path.is_file():
            marks = [mark.decode() for mark in MARKS if mark in path.read_bytes()]
            if marks:
                found[path.relative_to(folder).as_posix()] = marks
    return found


def _someone_elses_story() -> tuple[StoryBundle, dict[str, bytes]]:
    """A story with a picture of every kind on a card, a lore entry, the story
    itself and among those it drew."""
    ann = Character(
        name="Ann",
        reference_images=[
            ImageRef(id="r-gif", file="images/refs/r-gif.gif"),
            ImageRef(id="r-png", file="images/refs/r-png.png"),
        ],
    )
    mill = LoreEntry(
        title="The mill",
        content="A mill.",
        reference_images=[ImageRef(id="r-tiff", file="images/refs/r-tiff.tiff")],
    )
    story = Story(title="Theirs", images_cleaned=True, background_image="images/background.bmp")
    story.reference_images = [ImageRef(id="r-own", file="images/refs/r-own.gif")]
    files = {
        "images/refs/r-gif.gif": GIF,
        "images/refs/r-png.png": _png(b"TEXTMARK"),
        "images/refs/r-tiff.tiff": TIFF,
        "images/refs/r-own.gif": GIF,
        "images/background.bmp": BMP,
        "images/drawn.gif": GIF,
        "images/drawn.png": _png(b"TEXTMARK"),
    }
    return StoryBundle(story=story, cast=[ann], lore=[mill]), files


LEFT_OUT = (
    "images/refs/r-gif.gif",
    "images/refs/r-tiff.tiff",
    "images/refs/r-own.gif",
    "images/background.bmp",
    "images/drawn.gif",
)


def test_the_command_line_s_import_leaves_out_a_picture_it_can_t_clean(tmp_path: Path, capsys):
    """`sealedlore import` kept a GIF, BMP or TIFF from someone else's backup
    with its comment and whatever followed the picture (the window's import
    draws them again with Qt; the command line has none), and a backup made
    of the story carried them out again, with nothing said."""
    bundle, files = _someone_elses_story()
    drawn = [
        GeneratedImage(id="g-gif", file="images/drawn.gif", prompt="p", model="m", size="1k"),
        GeneratedImage(id="g-png", file="images/drawn.png", prompt="p", model="m", size="1k"),
    ]
    files["images.json"] = json.dumps([image.model_dump() for image in drawn]).encode()
    # A video is no picture and stays; its poster is one.
    film = GeneratedVideo(
        id="v1",
        status="done",
        file="images/videos/v1.mp4",
        poster="images/videos/v1.gif",
        prompt="p",
        model="m",
        api="nanogpt",
        base_url="https://nano-gpt.com/api/v1",
    )
    files |= {"images/videos/v1.mp4": MP4, "images/videos/v1.gif": GIF}
    files["videos.json"] = json.dumps([film.model_dump()]).encode()
    backup = tmp_path / "theirs.sealedlore-archive.json"
    backup.write_text(json.dumps(archive_data(bundle, [], files)), encoding="utf-8")
    root = tmp_path / "data"

    assert cli.main(["--data-dir", str(root), "import", str(backup)]) == 0
    said = capsys.readouterr().out
    for relative in (*LEFT_OUT, "images/videos/v1.gif"):
        assert said.count(f"Left out the picture {relative}: ") == 1, relative
    assert said.count("Left out") == len(LEFT_OUT) + 1
    assert "it isn't a JPEG, PNG or WebP picture" in said, "and why"
    assert said.count("import the file in the app (File → Import…)") == 1, "and the way to keep it"

    story_id = bundle.story.id
    folder = root / "stories" / story_id
    assert _marks_under(folder) == {}
    assert sorted(p.name for p in (folder / "images").rglob("*") if p.is_file()) == [
        "drawn.png",
        "r-png.png",
        "v1.mp4",
    ]
    # Nothing is left pointing at a picture that isn't there.
    saved = load_story_bundle(story_id, root=root)
    assert [ref.id for ref in saved.cast[0].reference_images] == ["r-png"]
    assert saved.lore[0].reference_images == [] and saved.story.reference_images == []
    assert saved.story.background_image is None
    assert [image.id for image in load_generated_images(story_id, root)] == ["g-png"]
    (video,) = load_videos(story_id, root)
    assert (video.file, video.poster) == ("images/videos/v1.mp4", "")

    # And a backup of it carries none of it out.
    again = tmp_path / "again.sealedlore-archive.json"
    assert cli.main(["--data-dir", str(root), "export", story_id, str(again)]) == 0
    carried = json.loads(again.read_text(encoding="utf-8"))["files"]
    assert sorted(carried) == [
        "images.json",
        "images/drawn.png",
        "images/refs/r-png.png",
        "images/videos/v1.mp4",
        "videos.json",
    ]
    assert not [m for data in carried.values() for m in MARKS if m in base64.b64decode(data)]

    # A guard: read as the window reads it, everything is there for the window
    # to draw again, as before.
    whole, _log = read_archive(backup)
    assert set(LEFT_OUT) <= set(whole.pending_files) and whole.notices == []
    assert [ref.id for ref in whole.cast[0].reference_images] == ["r-gif", "r-png"]


def test_the_command_line_s_scenario_import_leaves_out_a_picture_it_can_t_clean(
    tmp_path: Path, capsys
):
    """`sealedlore scenario import`, the same: a scenario is someone else's
    file more often than not."""
    bundle, files = _someone_elses_story()
    del files["images/drawn.gif"], files["images/drawn.png"]  # a scenario has no drawn ones
    scenario = scenario_from_bundle(bundle, files)
    file = tmp_path / "theirs.sealedlore-scenario.json"
    # Not through `write_scenario`, which refuses to write what it can't clean.
    file.write_text(json.dumps(scenario.model_dump()), encoding="utf-8")
    root = tmp_path / "data"

    assert cli.main(["--data-dir", str(root), "scenario", "import", str(file)]) == 0
    said = capsys.readouterr().out
    for relative in LEFT_OUT[:4]:
        assert said.count(f"Left out the picture {relative}: ") == 1, relative
    assert said.count("Left out") == 4

    (folder,) = (root / "stories").iterdir()
    assert _marks_under(folder) == {}
    saved = load_story_bundle(folder.name, root=root)
    assert [ref.id for ref in saved.cast[0].reference_images] == ["r-png"]
    assert saved.lore[0].reference_images == [] and saved.story.reference_images == []
    assert saved.story.background_image is None

    # A guard: built as the window builds it, the pictures are there to be
    # drawn again.
    whole = bundle_from_scenario(read_scenario(file))
    assert set(LEFT_OUT[:4]) <= set(whole.pending_files) and whole.notices == []
    assert whole.story.background_image == "images/background.bmp"


# --- the release's workflow ----------------------------------------------------------------------

RELEASE = REPO / ".github" / "workflows" / "release.yml"


def _jobs() -> tuple[str, str]:
    """release.yml's build job (with what is above it) and its release job."""
    build, release = RELEASE.read_text(encoding="utf-8").split("\n  release:\n")
    return build, release


def _step_script(job: str, name: str) -> str:
    """The shell a step of the workflow runs, as written."""
    step = job[job.index(f"      - name: {name}\n") :]
    lines = []
    for line in step.split("        run: |\n", 1)[1].splitlines():
        if line.strip() and not line.startswith(" " * 10):
            break
        lines.append(line[10:])
    return "\n".join(lines)


CHECK = "The file is the one the build job built"


def test_the_release_attests_only_the_file_the_build_job_built():
    """Artifacts belong to a whole run, and the tests' jobs run in it with
    whatever PyPI gives that day: one of them could put another file under
    the artifact's name after the build, and the release job attested and
    attached whatever it downloaded, held only to a checksum that came in
    the same artifact."""
    build, release = _jobs()
    # The build job says what it built, from the file itself, as a job output.
    assert "      sha256: ${{ steps.build.outputs.sha256 }}\n" in build
    built = build.index("packaging/appimage/build.sh\n")
    summed = build.index('sha256="$(sha256sum "dist/$appimage" | cut -d\' \' -f1)"')
    told = build.index('echo "sha256=$sha256" >> "$GITHUB_OUTPUT"')
    assert built < summed < told < build.index("actions/upload-artifact@")
    # The release job holds what it downloaded to that before it attests.
    downloaded = release.index("actions/download-artifact@")
    checked = release.index(f"      - name: {CHECK}\n")
    attested = release.index("actions/attest@")
    assert downloaded < checked < attested < release.index("gh release create")
    step = release[checked:attested]
    assert "          BUILT: ${{ needs.build.outputs.sha256 }}\n" in step
    assert "          APPIMAGE: ${{ needs.build.outputs.appimage }}\n" in step
    # A guard: every action is still pinned by its commit.
    for used in re.findall(r"uses: (\S+)", build + release):
        assert used.startswith("./") or re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", used), used


@pytest.mark.skipif(sys.platform == "win32", reason="the workflow's shell is the Linux runner's")
def test_the_release_s_check_stops_at_a_file_the_build_job_didn_t_build(tmp_path: Path):
    """The step itself, run as the workflow has it."""
    script = _step_script(_jobs()[1], CHECK)
    name = "SealedLore-9.9.9-x86_64.AppImage"
    (tmp_path / "dist").mkdir()
    file = tmp_path / "dist" / name
    file.write_bytes(b"what the build job built")
    built = hashlib.sha256(file.read_bytes()).hexdigest()

    def run(told: str) -> subprocess.CompletedProcess:
        env = {"PATH": os.environ["PATH"], "APPIMAGE": name, "BUILT": told}
        return subprocess.run(
            ["bash", "-euo", "pipefail", "-c", script],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )

    assert run(built).returncode == 0
    file.write_bytes(b"put there by another job of the run")
    swapped = run(built)
    assert swapped.returncode == 1
    assert "isn't the file the build job built" in swapped.stderr and built in swapped.stderr
    assert "nothing is attested or released" in swapped.stderr
    # No sum from the build job at all is no release either.
    assert run("").returncode == 1
