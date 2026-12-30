"""Story archives (§9): a whole story in one file, for backup or moving machines.

Everything the story is: settings, style, setup, cast, supporting cards, lore,
scene, the complete node tree (every branch), summaries, asides, the full
verbatim API log with usage and cost, and (from version 2) every picture:
reference and generated, as base64, with images.json. The only thing left out is the vector
cache, which is keyed to an embeddings endpoint and rebuilt on first use.

Importing never overwrites: a story whose id is already on disk comes back
under a fresh one. Only the story id needs changing — node, summary and
aside ids are scoped to their story's own folder.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import shutil
from collections.abc import Callable, Iterable, Mapping
from contextlib import AbstractContextManager
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO

from pydantic import ValidationError

from sealedlore.ids import new_id, utc_now_iso
from sealedlore.models.aside import Aside
from sealedlore.models.authoring import ReviewRecord
from sealedlore.models.character import Character
from sealedlore.models.image import GeneratedImage
from sealedlore.models.lore import LoreEntry
from sealedlore.models.memory import Recollection
from sealedlore.models.node import Node
from sealedlore.models.story import Story
from sealedlore.models.summary import Summary
from sealedlore.models.supporting import SupportingCast
from sealedlore.models.video import GeneratedVideo
from sealedlore.storage.atomic import (
    CONTAINERS_USUAL,
    VALUES_USUAL,
    NumberTooLong,
    TooManyItems,
    atomic_stream,
    loads,
    nests_deeper,
    utf8,
    whole_characters,
)
from sealedlore.storage.first_turn import waits
from sealedlore.storage.formats import STORY_FORMAT
from sealedlore.storage.image_meta import stripped_or_same
from sealedlore.storage.images import IMAGES_FILE, RECORD_FILES, VIDEOS_FILE, is_story_file
from sealedlore.storage.paths import is_safe_story_id, story_dir
from sealedlore.storage.repository import (
    StoryBundle,
    append_api_log,
    mend_messages,
    save_story_bundle,
)
from sealedlore.storage.scenario import leave_out_uncleaned

ARCHIVE_FORMAT = "sealedlore-archive"
ARCHIVE_VERSION = 2
ARCHIVE_SUFFIX = ".sealedlore-archive.json"
STORY_FORMAT_KEY = "story_format"


class ArchiveError(ValueError):
    """A file that isn't an archive this version can read, said in plain words."""


def file_format(path: Path) -> str | None:
    """The `format` a SealedLore file declares, or None if it isn't one.

    Lets either import command take either kind of file: a scenario and an
    archive are both `.json`, and nothing in a file dialog tells them apart.
    """
    try:
        return format_of(Path(path).read_bytes())
    except OSError:
        return None


# How each of SealedLore's own files begins: what it is, first thing.
_DECLARED = re.compile(rb'(?:\xef\xbb\xbf)?\s*\{\s*"format"\s*:\s*"([\w-]{1,80})"')
_DECLARED_WITHIN = re.compile(rb'"format"\s*:\s*"(sealedlore-[\w-]{1,80})"')


def format_of(raw: bytes) -> str | None:
    """`file_format` of a file's bytes, read already (one on a network share
    is read off the window's thread, gui/user_files.py)."""
    # Told by its first words, so a backup is known for one whatever it
    # holds: read whole at a card's limits to be told, the backup of a story
    # of a thousand turns (its log holds every request) was no backup, and
    # Import… refused it as a scenario that "isn't valid JSON".
    if declared := _DECLARED.match(raw):
        return declared[1].decode("ascii")
    try:
        # Only to see what kind of file it says it is: at no more than any
        # card, lorebook or scenario holds (its own reader's limit is asked
        # after; read at a whole backup's first, 32 MB took 0.9 GB).
        data = loads(raw.decode("utf-8"), CONTAINERS_USUAL, 4 * VALUES_USUAL)
    except TooManyItems:
        # A backup another program wrote again, its parts in another order.
        # (In a story's text the quotation marks would each have a stroke.)
        found = _DECLARED_WITHIN.search(raw)
        return found[1].decode("ascii") if found else None
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        # Not text (a picture, a zip), nested past any file of ours, or
        # holding a number no file of ours has: not one of ours.
        return None
    value = data.get("format") if isinstance(data, dict) else None
    return value if isinstance(value, str) else None


def _story_parts(bundle: StoryBundle, exported_at: str) -> dict[str, Any]:
    """Everything in a backup but its log and its files, in the order written."""
    return {
        "format": ARCHIVE_FORMAT,
        "version": ARCHIVE_VERSION,
        # The story folder's own layout (storage/formats.py), which the
        # archive's version doesn't cover: its records are the folder's.
        STORY_FORMAT_KEY: STORY_FORMAT,
        "exported_at": exported_at,
        "story": bundle.story.model_dump(),
        "cast": [character.model_dump() for character in bundle.cast],
        "supporting": bundle.supporting.model_dump(),
        "lore": [entry.model_dump() for entry in bundle.lore],
        "nodes": [node.model_dump() for node in bundle.nodes],
        "summaries": [summary.model_dump() for summary in bundle.summaries],
        "asides": [aside.model_dump() for aside in bundle.asides],
        "reviews": [record.model_dump() for record in bundle.reviews],
        "memories": [memory.model_dump() for memory in bundle.memories],
        # The author's own opening turn, of a story that waits for it.
        **({"first_turn": bundle.first_turn} if bundle.first_turn and waits(bundle.nodes) else {}),
    }


def archive_data(
    bundle: StoryBundle,
    api_log: list[dict[str, Any]],
    files: Mapping[str, bytes] | None = None,
) -> dict[str, Any]:
    """The backup as one object, as `write_archive` writes it. `files` are
    the story's pictures and images.json (`storage.images.all_image_files`)."""
    return {
        **_story_parts(bundle, utc_now_iso()),
        "api_log": api_log,
        "files": {
            relative: base64.b64encode(data).decode("ascii")
            for relative, data in (files or {}).items()
        },
    }


# Read at a time to be written as base64: a multiple of 3, so the pieces'
# base64 put together is the whole's.
_BASE64_PIECE = 3 << 18


def write_archive(
    path: Path,
    bundle: StoryBundle,
    api_log: Iterable[Any],
    files: Mapping[str, bytes] | None = None,
    *,
    opened: Callable[[Path], AbstractContextManager[BinaryIO]] = atomic_stream,
) -> None:
    """The backup, written a piece at a time and swapped in whole
    (`atomic_stream`, or `opened`: storage/disk.py `writing` for a folder on
    a network share): exactly the JSON `archive_data` is, indented, but
    never made in memory. Made whole, the log parsed and every picture as
    base64 in one string, a 57 MB story took 1.1 s and 420 MB. `api_log` is
    read as it is written (`repository.iter_api_log`, or a memory chat's
    own list)."""
    with opened(Path(path)) as handle:

        def put(text: str) -> None:
            handle.write(utf8(text))

        put("{")
        for key, value in _story_parts(bundle, utc_now_iso()).items():
            put(f"\n  {_json(key)}: ")
            if isinstance(value, list):
                _put_list(put, value)
            else:
                put(_json(value, indent=2).replace("\n", "\n  "))
            put(",")
        put('\n  "api_log": ')
        _put_list(put, api_log)
        put(',\n  "files": ')
        if not files:
            put("{}")
        else:
            for number, (relative, data) in enumerate(files.items()):
                put(f'{"," if number else "{"}\n    {_json(relative)}: "')
                view = memoryview(data)
                for start in range(0, len(view), _BASE64_PIECE):
                    handle.write(base64.b64encode(view[start : start + _BASE64_PIECE]))
                put('"')
            put("\n  }")
        put("\n}")


def _json(value: Any, **how: Any) -> str:
    return json.dumps(value, ensure_ascii=False, **how)


def _put_list(put: Callable[[str], None], items: Iterable[Any]) -> None:
    """A list of the backup's, as `json.dumps(backup, indent=2)` writes it,
    an item at a time."""
    opened = False
    for item in items:
        put(",\n    " if opened else "[\n    ")
        put(_json(item, indent=2).replace("\n", "\n    "))
        opened = True
    put("\n  ]" if opened else "[]")


def _decoded_files(raw: Any, name: str) -> dict[str, bytes]:
    """The archive's pictures, dropping any path that could leave the story,
    their hidden data removed where it can be. ArchiveError when its records
    (images.json, videos.json) aren't records, or a file stands where
    another's folder must: either would be found only once half of it was
    written, or when the story was next opened."""
    if not isinstance(raw, dict):
        return {}
    files: dict[str, bytes] = {}
    for relative, text in raw.items():
        if not isinstance(relative, str) or not isinstance(text, str):
            continue
        if not is_story_file(relative):
            continue
        try:
            data = base64.b64decode(text, validate=True)
        except (binascii.Error, ValueError):
            continue
        files[relative] = data if relative in RECORD_FILES else stripped_or_same(data)
    for record, model in ((IMAGES_FILE, GeneratedImage), (VIDEOS_FILE, GeneratedVideo)):
        if record in files and not _records(files[record], model):
            raise ArchiveError(f"{name} is damaged: its {record} can't be read.")
    folders = {
        parent.as_posix() for relative in files for parent in PurePosixPath(relative).parents
    }
    if clash := sorted(folders.intersection(files)):
        raise ArchiveError(f"{name} is damaged: {clash[0]} is both a file and a folder in it.")
    return files


def _records(data: bytes, model: type[GeneratedImage] | type[GeneratedVideo]) -> bool:
    """Whether a backup's images.json or videos.json is a list of records
    this version reads, as the story reads them each time."""
    try:
        records = loads(data.decode("utf-8")) if data else []
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        return False
    if not isinstance(records, list) or nests_deeper(records):
        return False
    try:
        for record in records:
            model.model_validate(record)
    except ValidationError:
        return False
    return True


def _items(data: dict[str, Any], section: str, name: str) -> list[Any]:
    """A section that is a list, or none; ArchiveError for anything else."""
    items = data.get(section)
    if items is None:
        return []
    if not isinstance(items, list):
        raise ArchiveError(f"{name} has invalid content — {section}: not a list")
    return items


def _may_hold(text: str) -> tuple[int, int]:
    """How many lists and objects, and how many values, a backup of this
    length may hold (what its strings say isn't counted: storage/atomic.py).
    A made one is nothing but them, a few letters each, and takes thirty
    times its size once read; one of SealedLore's has twice this many letters
    to each at least, and holds as many as its story is long: a request
    logged is up to three thousand of them, so a fixed most turned away the
    backup of a long story."""
    return max(CONTAINERS_USUAL, len(text) // 32), max(4 * VALUES_USUAL, len(text) // 8)


def read_archive(path: Path, raw: bytes | None = None) -> tuple[StoryBundle, list[dict[str, Any]]]:
    """The backup at `path`, or in `raw`, its bytes read already (from a
    network share, off the window's thread: gui/user_files.py)."""
    name = Path(path).name
    try:
        text = raw.decode("utf-8") if raw is not None else Path(path).read_text(encoding="utf-8")
        data = whole_characters(loads(text, *_may_hold(text)))
    except OSError as exc:
        raise ArchiveError(f"Couldn't read {path}: {exc.strerror or exc}") from exc
    except NumberTooLong as exc:
        raise ArchiveError(
            f"{name} holds a whole number of thousands of digits, which no story backup has, "
            "so it can't be read."
        ) from exc
    except TooManyItems as exc:
        raise ArchiveError(
            f"{name} holds far more lists, objects or values than any story backup of its "
            "size, so it can't be read."
        ) from exc
    except json.JSONDecodeError as exc:
        raise ArchiveError(f"{name} isn't valid JSON (line {exc.lineno}).") from exc
    except UnicodeDecodeError as exc:
        raise ArchiveError(f"{name} isn't a SealedLore story archive (it isn't text).") from exc
    except RecursionError as exc:
        raise ArchiveError(
            f"{name} is nested far deeper than any story backup, so it can't be read."
        ) from exc

    if not isinstance(data, dict) or data.get("format") != ARCHIVE_FORMAT:
        raise ArchiveError(f"{name} isn't a SealedLore story archive.")
    if nests_deeper(data):
        # Read, it couldn't be written back: refused before anything is.
        raise ArchiveError(
            f"{name} is nested far deeper than any story backup, so it can't be read."
        )
    version = data.get("version")
    if not isinstance(version, int) or version > ARCHIVE_VERSION:
        raise ArchiveError(
            f"{name} is archive format version {version}; this SealedLore reads up to "
            f"version {ARCHIVE_VERSION}."
        )
    found = data.get(STORY_FORMAT_KEY)
    if isinstance(found, int) and found > STORY_FORMAT:
        raise ArchiveError(
            f"{name} was made by a newer SealedLore (story format {found}; this version reads "
            f"up to {STORY_FORMAT}): update SealedLore to put it back. Put back here, whatever "
            "this version doesn't know of would be lost."
        )
    # Everything checked before anything is written (`restore_archive`).
    try:
        bundle = StoryBundle(
            story=Story.model_validate(data["story"]),
            cast=[Character.model_validate(c) for c in _items(data, "cast", name)],
            supporting=SupportingCast.model_validate(data.get("supporting") or {}),
            lore=[LoreEntry.model_validate(e) for e in _items(data, "lore", name)],
            nodes=[Node.model_validate(n) for n in _items(data, "nodes", name)],
            summaries=[Summary.model_validate(s) for s in _items(data, "summaries", name)],
            asides=[Aside.model_validate(a) for a in _items(data, "asides", name)],
            reviews=[ReviewRecord.model_validate(r) for r in _items(data, "reviews", name)],
            # Older backups have none.
            memories=[Recollection.model_validate(m) for m in _items(data, "memories", name)],
            pending_files=_decoded_files(data.get("files"), name),
        )
    except KeyError as exc:
        raise ArchiveError(f"{name} has no {exc.args[0]!r} section.") from exc
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
            for error in exc.errors()[:3]
        )
        raise ArchiveError(f"{name} has invalid content — {problems}") from exc
    waiting = data.get("first_turn")
    answered = bundle.story.first_turn_answered or not waits(bundle.nodes)
    if isinstance(waiting, str) and not answered:
        bundle.first_turn = waiting
    # Mended here as well as when a story is opened: a memory-only chat goes
    # from its backup straight into the window.
    mend_messages(bundle.nodes, bundle.notices)
    raw_log = data.get("api_log")
    api_log = [e for e in raw_log if isinstance(e, dict)] if isinstance(raw_log, list) else []
    return bundle, api_log


def import_archive(
    path: Path, root: Path | None = None, *, only_clean: bool = False
) -> StoryBundle:
    """Restore an archive as a story on disk, under a fresh id if needed.
    `only_clean`: without any picture whose hidden data can't be removed
    here, each said in the bundle's notices (storage/scenario.py
    `leave_out_uncleaned`): for the command line, which has no Qt to draw
    such a picture again with as the window's import does."""
    bundle, api_log = read_archive(path)
    if only_clean:
        bundle.notices += leave_out_uncleaned(bundle)
    return restore_archive(bundle, api_log, root)


def restore_archive(
    bundle: StoryBundle, api_log: list[dict[str, Any]], root: Path | None = None
) -> StoryBundle:
    """Write an archive already read (`read_archive`) as a story on disk.

    A chat exported from memory comes back as an ordinary saved chat: one
    loaded from disk and still marked "memory" could never be saved.

    All of it or none: a write that fails part way (a full disk, a name the
    file system won't take) takes away what was written, and is an
    ArchiveError. Left, a story without its pictures or its log was listed
    though the import was said to have failed."""
    bundle.story.chat_keep = "disk"
    if not is_safe_story_id(bundle.story.id):
        # The id names a folder; one that could escape stories/ is replaced.
        bundle.story.id = new_id()
    elif story_dir(bundle.story.id, root).exists():
        bundle.story.id = new_id()
        bundle.story.title = f"{bundle.story.title} (imported)"
    # The vector cache isn't in the archive; entries re-embed on first use.
    for entry in bundle.lore:
        entry.embedding_hash = None
    folder = story_dir(bundle.story.id, root)  # new: no story had it
    try:
        save_story_bundle(bundle, root=root)
        for record in api_log:
            append_api_log(bundle.story.id, record, root=root)
    except (OSError, ValueError) as exc:
        shutil.rmtree(folder, ignore_errors=True)
        reason = exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)
        raise ArchiveError(
            f"The story backup couldn't be written ({reason}), so nothing of it was kept."
        ) from exc
    return bundle
