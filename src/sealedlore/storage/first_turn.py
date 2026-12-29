"""The opening turn of a story started from the author's own text
(engine/paste_start.py): theirs to send, so it is no message of the story's
and no opening of its setup, and it waits in the message box. What is typed in
the box is kept in memory only; this was sorted out of what the author pasted,
which nothing else has once the app closes, so it is kept beside the story and
put back in the box each time the story is opened, until it has a message."""

from __future__ import annotations

from pathlib import Path

from sealedlore.storage.atomic import atomic_write_json, read_json
from sealedlore.storage.paths import story_dir

FIRST_TURN_FILE = "first_turn.json"


def keep_first_turn(story_id: str, text: str, root: Path | None = None) -> None:
    atomic_write_json(story_dir(story_id, root) / FIRST_TURN_FILE, {"text": text})


def first_turn(story_id: str, root: Path | None = None) -> str:
    """The turn kept for a story; "" when it has none, or it can't be read."""
    try:
        kept = read_json(story_dir(story_id, root) / FIRST_TURN_FILE, {})
    except (OSError, ValueError):
        return ""
    text = kept.get("text") if isinstance(kept, dict) else None
    return text if isinstance(text, str) else ""
