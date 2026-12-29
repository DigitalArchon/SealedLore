"""The opening turn of a story started from the author's own text
(engine/paste_start.py): theirs to send, so it is no message of the story's
and no opening of its setup, and it waits in the message box. What is typed in
the box is kept in memory only; this was sorted out of what the author pasted,
which nothing else has once the app closes, so it is kept with the story
(`StoryBundle.first_turn`) in a file of its own, and put back in the box each
time the story is opened. A copy of the story and a story backup have it too,
a scenario never: it is a message not yet sent, not part of the base story.

It is there until the story has been answered once, whatever was sent in its
place, and then gone for good. Kept past that, it came back as if new when the
story's messages had all been deleted; dropped any sooner, a first turn whose
passage never came (no connection, a Stop) would take it along. The story
itself says when that was (`Story.first_turn_answered`): the file may be held
by another program just then, and with the messages gone nothing else said the
turn in it was done with."""

from __future__ import annotations

import contextlib
from collections.abc import Iterable
from pathlib import Path

from sealedlore.models.node import Node
from sealedlore.storage.atomic import atomic_write_json, read_json
from sealedlore.storage.paths import story_dir
from sealedlore.threads import let_go_here

FIRST_TURN_FILE = "first_turn.json"


def waits(nodes: Iterable[Node]) -> bool:
    """Whether a story with these messages has yet to be answered."""
    return not any(node.kind == "assistant" for node in nodes)


def keep_first_turn(story_id: str, text: str, root: Path | None = None) -> None:
    if first_turn(story_id, root) != text:
        folder = story_dir(story_id, root)
        atomic_write_json(folder / FIRST_TURN_FILE, {"text": text}, inside=folder)


def forget_first_turn(story_id: str, root: Path | None = None) -> None:
    """Never the cause of a save that fails: left there, it isn't read again
    (`Story.first_turn_answered`), and the next save tries again."""
    if not let_go_here():
        with contextlib.suppress(OSError):
            (story_dir(story_id, root) / FIRST_TURN_FILE).unlink(missing_ok=True)


def first_turn(story_id: str, root: Path | None = None) -> str:
    """The turn kept for a story; "" when it has none, or it can't be read."""
    try:
        kept = read_json(story_dir(story_id, root) / FIRST_TURN_FILE, {})
    except (OSError, ValueError):
        return ""
    text = kept.get("text") if isinstance(kept, dict) else None
    return text if isinstance(text, str) else ""
