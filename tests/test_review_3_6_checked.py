"""What the check of the review by kind of fault found (Dec 30 2026), outside
the video cleaner (test_review_3_6_checked_video.py): the backup of a long
story is one again, a file refused for how much it holds says so, and tests
for four fixes that none noticed being taken out."""

from __future__ import annotations

import base64
import json
import time
import tracemalloc
import zipfile
from pathlib import Path

import pytest

from sealedlore.messages import ContentPart, PromptMessage
from sealedlore.models.node import Node
from sealedlore.models.story import Story
from sealedlore.providers.endpoints import EndpointsProvider
from sealedlore.providers.wire import to_wire_messages
from sealedlore.storage import (
    archive,
    atomic,
    prompt_sets,
    scenario,
    tavern_cards,
    tavern_lore,
)
from sealedlore.storage.png_text import with_text
from sealedlore.storage.repository import StoryBundle
from sealedlore.tree import path_to
from tests.test_endpoints import Made, two_endpoints
from tests.test_private import MARKER, build, enter, play, turn
from tests.test_tavern import png_card, v2

# More lists than any card, lorebook or scenario may hold, in 3 MB.
LISTS = "[" + "[]," * (atomic.CONTAINERS_USUAL + 10) + "[]]"


def _values(most: int) -> str:
    """A list of more values than that: what a reader told how many counts too."""
    return "[" + "1," * (most + 10) + "1]"


def _requests(count: int, turns: int):
    """Requests as the API log keeps them, of a story played on Claude."""
    said = "She set the lantern down by the door and listened to the wind outside. " * 3
    messages = [PromptMessage(role="system", parts=[ContentPart(text=said * 4)])]
    for _ in range(turns):
        messages.append(PromptMessage(role="user", parts=[ContentPart(text=said[:80])]))
        messages.append(PromptMessage(role="assistant", parts=[ContentPart(text=said)]))
    wire = to_wire_messages(messages, use_cache_control=True, ttl="1h")
    for number in range(count):
        yield {"id": f"r{number}", "kind": "request", "model": "m", "messages": wire}


def _backup(path: Path, log) -> Path:
    story = Story(title="A long story")
    node = Node(role="user", kind="user", content="Hello.", speaker_id="director")
    story.active_leaf_id = node.id
    archive.write_archive(path, StoryBundle(story=story, nodes=[node]), log, {})
    return path


def test_a_long_storys_backup_is_a_backup_however_much_its_log_holds(tmp_path, monkeypatch):
    """Told by reading it whole at a card's limits, the backup of a story of
    a thousand turns was no backup: Import… took it for a scenario, and said
    it wasn't valid JSON. And its own reader held it to a fixed most."""
    path = _backup(tmp_path / "long.sealedlore-archive.json", _requests(40, 30))
    text = path.read_text(encoding="utf-8")
    holds = text.count("[") + text.count("{")
    # The same, with what is let through whatever the length as far under it.
    monkeypatch.setattr(archive, "CONTAINERS_USUAL", holds // 4)
    monkeypatch.setattr(archive, "VALUES_USUAL", holds // 16)
    assert archive.file_format(path) == archive.ARCHIVE_FORMAT
    bundle, log = archive.read_archive(path)
    assert (bundle.story.title, len(log)) == ("A long story", 40)


def test_the_least_wordy_backup_is_well_inside_what_one_of_its_length_may_hold(tmp_path):
    """One word a message, with Claude's cache marks, is the most lists and
    objects a letter that SealedLore writes."""
    story = Story(title="Terse")
    nodes = [
        Node(role="user", kind="user", content="Yes.", speaker_id="director") for _ in range(300)
    ]
    messages = [
        PromptMessage(role=role, parts=[ContentPart(text="Yes.")])
        for _ in range(300)
        for role in ("user", "assistant")
    ]
    wire = to_wire_messages(messages, use_cache_control=True, ttl="1h")
    log = [{"id": str(n), "kind": "request", "messages": wire} for n in range(20)]
    path = tmp_path / "terse.sealedlore-archive.json"
    archive.write_archive(path, StoryBundle(story=story, nodes=nodes), log, {})
    text = path.read_text(encoding="utf-8")
    assert (text.count("[") + text.count("{")) * 1.5 < len(text) // 32
    assert text.count(",") * 1.5 < len(text) // 8


PASTED = {
    # A table, and rows as a program prints them: their commas and brackets
    # are the story's own words, once more in each request logged after.
    "a table": "\n".join(",".join(str((r * c * 7) % 97) for c in range(1, 25)) for r in range(300)),
    "rows of json": json.dumps(
        [{"at": [r % 97, r % 89], "said": 'He "left"\\'} for r in range(900)]
    ),
}


@pytest.mark.parametrize("what", list(PASTED))
def test_what_a_story_says_is_not_counted_as_what_its_backup_holds(tmp_path, monkeypatch, what):
    """A backup made by Export, of a chat about a pasted table, was refused
    by Import… as holding "far more lists, objects or values than any story
    backup of its size"."""
    log = [
        {"id": str(n), "kind": "request", "messages": [{"role": "user", "content": PASTED[what]}]}
        for n in range(12)
    ]
    path = _backup(tmp_path / "pasted.sealedlore-archive.json", log)
    text = path.read_text(encoding="utf-8")
    monkeypatch.setattr(archive, "CONTAINERS_USUAL", 1000)
    monkeypatch.setattr(archive, "VALUES_USUAL", 1000)
    lists, values = archive._may_hold(text)
    assert text.count("[") + text.count("{") > lists or text.count(",") > values
    bundle, back = archive.read_archive(path)
    assert (bundle.story.title, back) == ("A long story", log)
    assert archive.file_format(path) == archive.ARCHIVE_FORMAT


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16", "utf-32"])
@pytest.mark.parametrize(
    "before",
    ['"\\"", ', '"\\\\", ', '"\\u005b\\\\\\"", ', '"", ', '"\n", "é\u201c", '],
)
def test_no_string_hides_the_lists_after_it(before, encoding):
    """Only what a string holds is left out of the count, however it ends
    and whatever the text is written in."""
    data = f"[{before}{'[],' * 40}[]]"
    for given in (data, data.encode(encoding)):
        if isinstance(given, str) and encoding != "utf-8":
            continue
        with pytest.raises(atomic.TooManyItems):
            atomic.loads(given, 30)
        with pytest.raises(atomic.TooManyItems):
            atomic.loads(given, 1000, 30)
    inside = json.dumps(["[]," * 40, '"' + "[]," * 40 + "\\"], ensure_ascii=False)
    for given in (inside, inside.encode(encoding)):
        assert atomic.loads(given, 30, 30) == json.loads(inside)


def test_counting_a_made_file_takes_no_time_to_speak_of():
    """A string that never ends, of nothing but strokes and quotation marks:
    read again from each of them, a megabyte took minutes, with the whole
    app held (`re` lets nothing else run)."""
    for made in (
        '"' + '\\"' * 1_000_000,
        '"' * 2_000_000,
        '["' + "\\" * 2_000_001,
        "[" * 2_000_000,
    ):
        began = time.process_time()
        with pytest.raises((json.JSONDecodeError, RecursionError)):
            atomic.loads(made + "," * 100, 50, 50)
        assert time.process_time() - began < 3


def test_strings_are_counted_past_a_stretch_at_a_time():
    """Millions of short strings were taken out of the text at once: a list of
    as many pieces, seven times the text's size."""
    text = "[" + '"a[",' * 1_500_000 + "[],[]]"
    tracemalloc.start()
    try:
        assert not atomic._too_many_items(text, 3)
        _now, most = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert most < 3 * len(text)
    assert atomic._too_many_items(text, 2)
    assert not atomic._too_many_items(text, 3, 1_500_001)
    assert atomic._too_many_items(text, 3, 1_500_000)


def test_a_backup_written_again_in_another_order_is_still_told(tmp_path):
    path = _backup(tmp_path / "a.sealedlore-archive.json", _requests(2, 2))
    data = json.loads(path.read_text(encoding="utf-8"))
    kind = data.pop("format")
    last = json.dumps(data)[:-1] + f', "format": "{kind}"}}'
    assert archive.format_of(last.encode()) == archive.ARCHIVE_FORMAT
    longer = last[:-1] + f', "more": {LISTS}}}'
    assert archive.format_of(longer.encode()) == archive.ARCHIVE_FORMAT
    # And one that isn't ours is nothing of ours, whatever it holds.
    assert archive.format_of(f'{{"entries": {LISTS}}}'.encode()) is None
    quoted = json.dumps({"text": '"format": "sealedlore-archive"'})[:-1]
    assert archive.format_of(f'{quoted}, "more": {LISTS}}}'.encode()) is None


def test_a_file_of_nothing_but_lists_is_no_backup_a_reader_takes(tmp_path, monkeypatch):
    """A file says what it is, and is held to what one of its length holds:
    with four million of them let through whatever its length, 22 MB saying
    it was a backup took half a gigabyte to read."""
    path = tmp_path / "bomb.sealedlore-archive.json"
    path.write_text(f'{{"format": "sealedlore-archive", "version": 1, "x": {LISTS}}}')
    said = "far more lists, objects or values than any story"
    with pytest.raises(archive.ArchiveError, match=said):
        archive.read_archive(path)
    monkeypatch.setattr(archive, "VALUES_USUAL", 1000)
    path.write_text(f'{{"format": "sealedlore-archive", "version": 1, "x": {_values(100_000)}}}')
    with pytest.raises(archive.ArchiveError, match=said):
        archive.read_archive(path)


@pytest.mark.parametrize("kind", ["lists", "values"])
def test_a_file_refused_for_how_much_it_holds_says_so(tmp_path, kind):
    """ "It isn't valid JSON" sent the author looking for a mistake in a file
    that has none. The limit on values: each reader's own."""

    def held(most: int) -> str:
        return LISTS if kind == "lists" else _values(most)

    def file(name: str, text: str) -> Path:
        path = tmp_path / name
        path.write_text(text, encoding="utf-8")
        return path

    usual = held(atomic.VALUES_USUAL)
    many = "holds far more lists, objects or values than any"
    with pytest.raises(scenario.ScenarioError, match=f"{many} scenario"):
        text = f'{{"format": "sealedlore-scenario", "x": {held(4 * atomic.VALUES_USUAL)}}}'
        scenario.read_scenario(file("s.json", text))
    with pytest.raises(tavern_lore.LorebookError, match=f"{many} lorebook"):
        tavern_lore.open_lorebook(file("l.json", f'{{"entries": {{}}, "x": {usual}}}'))
    card = tmp_path / "c.charx"
    with zipfile.ZipFile(card, "w", zipfile.ZIP_DEFLATED) as zipped:
        zipped.writestr("card.json", f'{{"spec": "chara_card_v3", "data": {{"x": {usual}}}}}')
    with pytest.raises(tavern_cards.CardError, match=f"card.json {many} card"):
        tavern_cards.read_card(card)
    # A card's own JSON, in a picture or a file, by a link too. (A .json isn't
    # told apart when it can't be read: called a card, whose reader says why.)
    text = f'{{"spec": "chara_card_v2", "data": {{"name": "Elena", "x": {usual}}}}}'
    either = f"{many} card or lorebook"
    picture = png_card(tmp_path, {"chara": v2()})
    whole = base64.b64encode(text.encode()).decode("ascii")
    picture.write_bytes(with_text(picture.read_bytes(), {"chara": whole}))
    plain = file("elena.json", text)
    assert tavern_cards.tavern_kind(plain) == "card"
    for path in (picture, plain):
        with pytest.raises(tavern_cards.CardError, match=either):
            tavern_cards.read_card(path)
        with path.open("rb") as opened:
            with pytest.raises(tavern_cards.CardError, match=either):
                tavern_cards.tavern_from_file(opened, path.name)


def test_a_prompt_set_of_nothing_but_lists_says_so(tmp_path):
    path = tmp_path / "p.sealedlore-prompts.json"
    path.write_text(f'{{"format": "sealedlore-prompts", "version": 1, "x": {LISTS}}}')
    with pytest.raises(prompt_sets.PromptSetError, match="far more lists and objects than any"):
        prompt_sets.read_prompt_set(path)


# --- fixes no test noticed being taken out --------------------------------------------------


class _GrowsWhenLookedAt(list):
    """A story's messages, with one attached by another thread as soon as
    they have been gone through once."""

    def __init__(self, nodes, attach) -> None:
        super().__init__(nodes)
        self._attach = attach

    def __iter__(self):
        yield from list.__iter__(self)
        if self._attach is not None:
            attach, self._attach = self._attach, None
            attach()


def test_a_scenes_message_attached_during_a_saves_look_is_in_nothing_it_writes(tmp_path):
    """The look at a story is itself some moments long: a memory-only
    scene's first message attached during it was written in clear, or left
    the file's leaf naming a message that isn't in it."""
    session, _main, held = build(tmp_path)
    play(session, turn(held, "I walk down the street."))
    span = enter(session, "memory") and session.open_span
    before = session.story.active_leaf_id
    parent = next(node for node in session.bundle.nodes if node.id == before)
    said = Node(
        role="user", kind="user", content=f"I whisper {MARKER}.", speaker_id=held, parent_id=before
    )
    said.meta.private_span = span.id

    def attach() -> None:
        session.bundle.nodes.append(said)
        parent.children.append(said.id)
        session.story.active_leaf_id = said.id

    session.bundle.__dict__["nodes"] = _GrowsWhenLookedAt(session.bundle.nodes, attach)
    taken = session.bundle_to_save()
    assert said in session.bundle.nodes, "it was attached during the look"
    assert MARKER not in taken.model_dump_json()
    ids = {node.id for node in taken.nodes}
    assert said.id not in ids and taken.story.active_leaf_id == before
    assert all(child in ids for node in taken.nodes for child in node.children)
    assert path_to(taken.nodes, taken.story.active_leaf_id)


def test_a_stop_before_a_second_line_exists_reaches_it_whatever_the_endpoint():
    """The story's own client is the one that chooses among endpoints: a
    Stop pressed just before the reads after a passage first asked for their
    second line stopped the first read alone."""
    provider = EndpointsProvider(two_endpoints(), make=Made())
    provider.cancel()
    assert provider.sibling()._cancelled
    provider.reset_cancel()
    assert not provider.sibling()._cancelled
    # A guard: work in the background is no part of what a Stop stops.
    provider.cancel()
    assert not provider.detached()._cancelled


def test_a_list_of_millions_of_numbers_is_counted_before_it_is_read():
    """Counted by lists and objects alone, a card of 4 MB holding one list
    of two million numbers was read whole: 60 MB of them."""
    many = _values(atomic.VALUES_USUAL)
    with pytest.raises(atomic.TooManyItems):
        atomic.outside_json(many, values=atomic.VALUES_USUAL)
    # Where nobody asked for a count of them, and for a text full of commas
    # that is one value, it is read as before.
    assert len(atomic.outside_json(many)) == atomic.VALUES_USUAL + 11
    words = json.dumps({"text": "a, b, " * 10})
    assert atomic.outside_json(words, values=atomic.VALUES_USUAL)["text"].startswith("a, b")
