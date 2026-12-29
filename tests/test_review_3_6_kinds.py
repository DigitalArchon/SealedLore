"""What a review by kind of fault found (Dec 30 2026), below the window: each
fails on 80d55912 but where it says it is a guard."""

from __future__ import annotations

import threading
from pathlib import Path

import sealedlore.engine.session as session_module
from sealedlore.storage.repository import save_story_bundle
from tests.test_private import MARKER, build, enter, play, turn

# --- a memory-only scene never reaches the disk, whoever saves beside it -------------------


def on_disk(root: Path, story_id: str) -> str:
    """Every file of the story's folder, as text."""
    folder = root / "stories" / story_id
    return "".join(
        path.read_text(encoding="utf-8", errors="replace")
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    )


def test_what_a_save_took_of_the_story_holds_nothing_a_memory_scene_adds_after(tmp_path: Path):
    """A save looks at the story, then writes it. A memory-only scene's first
    turn, attached in between, was written with the rest: with no message of
    the scene yet, the save had been handed the story's own lists."""
    session, _main, held = build(tmp_path)
    play(session, turn(held, "I walk down the street."))
    enter(session, "memory")
    taken = session.bundle_to_save()  # the save's look at the story
    play(session, turn(held, f"I whisper {MARKER} to her."))  # the scene's first turn
    session.open_span.scene_summary = f"She was told {MARKER}."  # and its condensed part
    save_story_bundle(taken, root=tmp_path)  # ... and the save's writing of it
    assert MARKER not in on_disk(tmp_path, session.story.id)
    session.discard_private()


def test_a_save_beside_the_first_turn_of_a_memory_scene_writes_none_of_it(
    tmp_path: Path, monkeypatch
):
    """The same with two threads, as Ctrl+S did it while a job played the
    turn: the scene's words went to nodes.json, and the job's own save moved
    them to nodes.json.bak, where they stayed after the scene was discarded."""
    session, _main, held = build(tmp_path)
    play(session, turn(held, "I walk down the street."))
    private = enter(session, "memory")
    saving, attached, release = (threading.Event() for _ in range(3))
    real_save = session_module.save_story_bundle
    window_thread = threading.get_ident()

    def held_save(bundle, root=None):
        if threading.get_ident() == window_thread and not saving.is_set():
            saving.set()  # the save has what it will write ...
            assert attached.wait(20)  # ... and the turn is attached before it writes
        return real_save(bundle, root=root)

    monkeypatch.setattr(session_module, "save_story_bundle", held_save)
    real_attach = session._attach

    def attach(node, *, parent):
        real_attach(node, parent=parent)
        attached.set()

    monkeypatch.setattr(session, "_attach", attach)
    real_stream = private.stream

    def gated(request):
        assert release.wait(20)  # the reply waits until the disk has been looked at
        yield from real_stream(request)

    monkeypatch.setattr(private, "stream", gated)

    def job() -> None:
        assert saving.wait(20)
        play(session, turn(held, f"I whisper {MARKER} to her."))

    worker = threading.Thread(target=job)
    worker.start()
    try:
        session.save()
        assert MARKER not in on_disk(tmp_path, session.story.id)
    finally:
        release.set()
        worker.join(30)
    assert not worker.is_alive()
    assert MARKER not in on_disk(tmp_path, session.story.id)
    session.discard_private()
    assert MARKER not in on_disk(tmp_path, session.story.id)


def test_a_story_with_no_scene_open_is_saved_from_its_own_lists(tmp_path: Path):
    """A guard: nothing is copied for a story that has no memory-only scene
    open, the case of nearly every save."""
    session, _main, held = build(tmp_path)
    play(session, turn(held, "I walk down the street."))
    assert session.bundle_to_save() is session.bundle
    enter(session, "memory")
    play(session, turn(held, f"I whisper {MARKER} to her."))
    session.discard_private()
    assert session.bundle_to_save() is session.bundle
