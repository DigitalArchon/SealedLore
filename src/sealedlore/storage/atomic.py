"""Atomic JSON file writes and append-only JSONL.

Every story file except api_log.jsonl is fully rewritten on save; the write
goes to a temp file first, flushed to the disk, and is swapped in with
os.replace so a crash or a power cut never leaves a half-written file. Bytes
the file already holds are not written again. `keep_backup` additionally
retains one `.bak` of the previous version (used for nodes.json, rewritten
on every turn).

Two threads write here: the worker after each turn, and the GUI thread for
config and pictures. Every write takes one lock and uses its own temp file,
so two saves of the same file can't race each other through one `.tmp`; a
JSONL append is one write of record-plus-newline, so two records can't land
on one line. Other processes are kept out by the data folder's lock
(storage/folder_lock.py).
"""

from __future__ import annotations

import errno
import hashlib
import io
import json
import math
import os
import re
import shutil
import stat
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any, BinaryIO

# One lock a file (`_held`), not one for every file of the app's: a story's
# save fsyncs, and a picture, a backup, a card exported to a folder of the
# author's (which may be a network share) all waited behind any other write,
# the window's config.json among them, on its thread. Two writes to one file
# still go one at a time.
_LOCKS_LOCK = threading.Lock()
_LOCKS: dict[str, list[Any]] = {}  # path → [its lock, how many hold or wait for it]
# The temp files being written now, by path: `sweep_temps` leaves them.
_WRITING: set[str] = set()


_WHY = {
    errno.ENOSPC: "the disk is full",
    errno.EDQUOT: "your share of the disk is full",
    errno.EROFS: "the disk can only be read, not written",
    errno.EACCES: "SealedLore isn't allowed to write there",
    errno.EPERM: "SealedLore isn't allowed to write there",
    errno.EIO: "the disk reported an error",
}


def is_the_disks(exc: OSError) -> bool:
    """Whether it is the disk that refused, for a reason `save_problem` has
    words for."""
    return exc.errno in _WHY


# The same for a file that couldn't be opened to be read.
_WHY_UNREAD = _WHY | dict.fromkeys(
    (errno.EACCES, errno.EPERM), "SealedLore isn't allowed to open it"
)


def save_problem(exc: BaseException, *, writing: bool = True) -> str:
    """Why something couldn't be written (or, not `writing`, read), in words
    for the author."""
    if isinstance(exc, shutil.Error):
        # A list of (from, to, why), one for each file of a folder's copy.
        first = exc.args[0][0] if exc.args and isinstance(exc.args[0], list) else ()
        return str(first[2]) if len(first) == 3 else "some of its files couldn't be copied"
    if isinstance(exc, OSError):
        why = _WHY if writing else _WHY_UNREAD
        return why.get(exc.errno, exc.strerror or str(exc) or type(exc).__name__)
    if isinstance(exc, RecursionError):
        return "something in it is nested too deep"
    # Its first line: a model's own complaint runs to many.
    return next(iter(str(exc).splitlines()), "")[:200] or type(exc).__name__


@contextmanager
def _held(*paths: Path) -> Iterator[None]:
    """Each path's own lock, taken in one order (two at once never wait on
    each other), for as long as the block runs."""
    keys = sorted({os.path.abspath(path) for path in paths})
    with _LOCKS_LOCK:
        entries = []
        for key in keys:
            entry = _LOCKS.setdefault(key, [threading.Lock(), 0])
            entry[1] += 1
            entries.append((key, entry))
    taken = []
    try:
        for _key, entry in entries:
            entry[0].acquire()
            taken.append(entry)
        yield
    finally:
        for entry in reversed(taken):
            entry[0].release()
        with _LOCKS_LOCK:
            for key, entry in entries:
                entry[1] -= 1
                if entry[1] == 0:
                    del _LOCKS[key]


def _writing(path: Path, add: bool) -> None:
    with _LOCKS_LOCK:
        if add:
            _WRITING.add(os.path.abspath(path))
        else:
            _WRITING.discard(os.path.abspath(path))


def _let_go() -> bool:
    """Whether the thread asking was let go of (`threads.let_go_of`): a job
    the window couldn't stop in time, whose writes are dropped."""
    from sealedlore.threads import let_go_here

    return let_go_here()


# Deeper than anything SealedLore keeps nests: a card's own JSON is taken to
# 100 levels (tavern_cards.MAX_NESTING), and sits a few levels down in a
# character, a backup or a scenario. Past this, what was read couldn't be
# saved or copied (json.dumps recursed too far from about 990 levels, a deep
# copy from about 490), so a file someone else made that deep is refused as
# it is read (`nests_deeper`), not after half of it is written.
MAX_NESTING = 200


# Half of a pair of UTF-16 surrogates on its own: JSON may write one ("\ud83d",
# what a JavaScript program leaves when it cuts a string in the middle of an
# emoji) and Python's json reads it, but nothing can write it as UTF-8. A
# lorebook holding one, added to a story, left the story unsaveable: every
# save raised, with no word, and no turn played after reached the disk (Nov
# 2026). It is read as U+FFFD, as any decoder reads a broken character.
_LONE_SURROGATE = re.compile("[\ud800-\udfff]")


def _whole(text: str) -> str:
    return _LONE_SURROGATE.sub("\ufffd", text) if _LONE_SURROGATE.search(text) else text


# What json.loads makes that holds neither a string nor anything nested: a
# list or object of nothing else needs no look inside (asked in C, `map`).
_PLAIN = frozenset({int, float, bool, type(None)})
_PLAIN_OR_TEXT = _PLAIN | {str}


def whole_characters(value: Any) -> Any:
    """`value` (as json.loads made it) with every lone surrogate in its
    strings and keys replaced by U+FFFD: changed in place, and returned.
    Walked, never recursed into, and with no copy made of what it walks: a
    file of a few kilobytes that unpacked to millions of empty lists was
    copied a list at a time here, and held the window for seconds."""
    if isinstance(value, str):
        return _whole(value)
    stack: list[Any] = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            for key in [k for k in item if isinstance(k, str) and _LONE_SURROGATE.search(k)]:
                item[_whole(key)] = item.pop(key)
            if _PLAIN.issuperset(map(type, item.values())):
                continue
            pairs: Any = item.items()  # values are replaced, never keys: its size stands
        elif isinstance(item, list):
            if _PLAIN.issuperset(map(type, item)):
                continue
            pairs = enumerate(item)
        else:
            continue
        for key, child in pairs:
            if isinstance(child, str):
                if _LONE_SURROGATE.search(child):
                    item[key] = _whole(child)
            elif child and isinstance(child, dict | list):
                stack.append(child)
    return value


def utf8(text: str) -> bytes:
    """`text` as UTF-8, a lone surrogate (which has no UTF-8) as U+FFFD:
    what is saved is never an error for one character that isn't one."""
    try:
        return text.encode("utf-8")
    except UnicodeEncodeError:
        return _LONE_SURROGATE.sub("\ufffd", text).encode("utf-8")


def _may_hold_surrogates(data: str | bytes | bytearray) -> bool:
    """Whether JSON text could give a lone surrogate: by an escape, or as it
    stands (json reads bytes with surrogates passed through)."""
    if isinstance(data, str):
        return "\\u" in data or _LONE_SURROGATE.search(data) is not None
    return b"\\u" in data or b"\xed" in data or b"\x00" in data[:4]


def nests_deeper(data: Any, limit: int = MAX_NESTING) -> bool:
    """Whether `data` (as json.loads made it) nests past `limit` levels.
    Walked a level at a time, never recursed into, and only into what holds
    something nested."""
    level = [data] if isinstance(data, dict | list) else []
    for _depth in range(limit):
        below: list[Any] = []
        for item in level:
            if not item:
                continue
            children = item.values() if isinstance(item, dict) else item
            if not _PLAIN_OR_TEXT.issuperset(map(type, children)):
                below += [child for child in children if isinstance(child, dict | list)]
        if not below:
            return False
        level = below
    return True


class NestedTooDeep(json.JSONDecodeError):
    """JSON from outside nested past `MAX_NESTING` (`outside_json`): a
    JSONDecodeError, so every reader's own handling of JSON it can't read
    takes it, and a reader with words of its own for it can catch it first."""

    def __init__(self, limit: int) -> None:
        super().__init__(f"nested deeper than {limit} levels", "", 0)


# The most lists and objects JSON from outside may hold. Every limit on what
# is read from outside was on its bytes, and an empty list is three of them
# in the text and sixty-odd once read: a 20 KB zip, card or picture unpacked
# to JSON of nothing but millions of them took over a gigabyte and held the
# window for ten seconds (and by the same rate four gigabytes and forty at
# the most a member may be), before any count of what it held was looked at.
# Counted in the text, in C, before it is read; brackets inside strings count
# too, so it is set where no real file comes near (a backup of a thousand
# characters with a lorebook of hundreds of entries each is under a million).
CONTAINERS_MOST = 4_000_000
# And of anything but a whole backup (a card, a lorebook, a prompt set, an
# endpoint's reply, a phone's request): what `outside_json` reads. Four
# million of the smallest objects are still a gigabyte and seconds once read;
# a card with a lorebook of ten thousand entries holds a tenth of this.
CONTAINERS_USUAL = 1_000_000


class TooManyItems(json.JSONDecodeError):
    """JSON from outside holding more lists and objects than `CONTAINERS_MOST`
    (`loads`): a JSONDecodeError, so every reader's own handling of JSON it
    can't read takes it."""

    def __init__(self) -> None:
        super().__init__(
            "millions of lists or objects, more than anything of its kind holds", "", 0
        )


# The most values, by its commas, that a small file of someone else's may
# hold where its reader asks (a card, a lorebook, a scenario; a backup of
# characters four times it). Lists and objects alone let a file of nothing
# but two-letter strings through: 47 KB, read to half a gigabyte.
VALUES_USUAL = 2_000_000


# A string of JSON, to its closing quotation mark or, with none, to the end.
# (Nothing in it is ever given back to be tried again, and one with no end
# takes the rest of the text at once: a megabyte of strokes and quotation
# marks would otherwise be read again from each of them.) And as many of them,
# with what stands between, as are gone through at a time.
_STRING = r'"[^"\\]*+(?:\\.[^"\\]*+)*+"?'
_JSON_STRING = re.compile(_STRING, re.DOTALL)
_SOME_STRINGS = re.compile(rf'(?:[^"]*+{_STRING}){{1,50000}}+', re.DOTALL)


def _too_many_items(data: str | bytes | bytearray, most: int, values: int | None = None) -> bool:
    """Whether JSON holds more lists and objects than `most`, or more commas
    than `values`. Counted as the text stands first, which costs nothing;
    where that is too many, again without what its strings hold: a story's
    log of pasted tables and lists has millions of both in its own words,
    and its backup was refused as no backup."""
    plain = isinstance(data, str)
    held = [0, 0]

    def over(text: str | bytes | bytearray, *marks: str | bytes) -> bool:
        """Whether there are too many, with `text`'s."""
        begins, another, comma = marks
        held[0] += text.count(begins) + text.count(another)
        held[1] += text.count(comma)
        return held[0] > most or (values is not None and held[1] > values)

    # (Each takes a character at least.)
    if len(data) <= min(most, most if values is None else values):
        return False
    if not over(data, *(("[", "{", ",") if plain else (b"[", b"{", b","))):
        return False
    if not plain:
        # As json reads bytes: a quotation mark of UTF-16 is two of them.
        data = data.decode(json.detect_encoding(data), "replace")
    held = [0, 0]
    at = 0
    while (some := _SOME_STRINGS.match(data, at)) is not None:
        if over(_JSON_STRING.sub("", some[0]), "[", "{", ","):
            return True
        at = some.end()
    return over(data[at:], "[", "{", ",")


class NumberTooLong(json.JSONDecodeError):
    """JSON holding a whole number of more digits than Python reads (4,300:
    `sys.get_int_max_str_digits`). json says so with a bare ValueError,
    which no reader of a file expects (File → Import… did nothing); as a
    JSONDecodeError every reader's handling of JSON it can't read takes it."""

    def __init__(self) -> None:
        super().__init__("a whole number of thousands of digits, more than can be read", "", 0)


def loads(
    data: str | bytes | bytearray, most: int = CONTAINERS_MOST, values: int | None = None
) -> Any:
    """`json.loads`, with the one error of its own that isn't a
    JSONDecodeError made one (`NumberTooLong`), and never read when it holds
    more lists and objects than `most` (`TooManyItems`: by default what a
    whole backup may hold), or, where `values` is given, more commas than
    that. For a reader with words of its own for nesting; any other reads
    with `outside_json`."""
    if _too_many_items(data, most, values):
        raise TooManyItems()
    try:
        return json.loads(data)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise
    except ValueError:
        raise NumberTooLong() from None


def outside_json(
    data: str | bytes | bytearray,
    limit: int = MAX_NESTING,
    most: int = CONTAINERS_USUAL,
    values: int | None = None,
) -> Any:
    """JSON that came from outside the app (an endpoint's reply, a stream's
    event, a file someone else made, a phone's request), parsed and held to
    `limit` levels. Past them, or too deep for Python's parser to read at all
    (3.11 gives up at about 1,000 levels with a RecursionError, where 3.12
    reads on), it is `NestedTooDeep`: what was read could otherwise be
    walked, copied or saved into a RecursionError later, far from here, and
    crash whatever thread met it. Bytes are read as json.loads reads them
    (UTF-8, -16 or -32 by their first bytes). A lone surrogate comes back as
    U+FFFD (`whole_characters`). A whole number of thousands of digits is
    `NumberTooLong`, a JSONDecodeError too, and more than `most` lists and
    objects `TooManyItems`, unread. (The DA apps' standard: depth at most
    200, never a crash.)"""
    try:
        value = loads(data, most, values)
    except RecursionError:
        raise NestedTooDeep(limit) from None
    if nests_deeper(value, limit):
        raise NestedTooDeep(limit)
    return whole_characters(value) if _may_hold_surrogates(data) else value


def read_json(path: Path, default: Any = None, *, remember: bool = True) -> Any:
    """One of the app's own files, `default` when there is none. What was
    read is remembered for a save to come (`_KNOWN`), unless not `remember`
    (the Stories list, which saves nothing and would only pay for the hash)."""
    try:
        with open(path, "rb") as handle:
            data = handle.read()
            if remember:
                _remember(path, data, os.fstat(handle.fileno()))
    except (FileNotFoundError, NotADirectoryError):
        return default
    return json.loads(data.decode("utf-8"))


def whole_records(path: Path) -> list:
    """The whole records a list that isn't JSON begins with: each object in
    turn after its "[", as far as they read. A list cut short (the likeliest
    damage: a disk that filled, a copy that stopped) kept none of them,
    though all but the last were whole: pictures that are paid for, and a
    video still being made, whose job was then named nowhere but in the
    file set aside."""
    try:
        text = path.read_bytes().decode("utf-8", "replace")
    except OSError:
        return []
    at = text.find("[")
    if at < 0 or text[:at].strip():
        return []
    decoder = json.JSONDecoder()
    found: list = []
    at += 1
    while True:
        while at < len(text) and text[at] in " \t\r\n,":
            at += 1
        if at >= len(text) or text[at] != "{":
            return found
        try:
            item, at = decoder.raw_decode(text, at)
        except (ValueError, RecursionError):
            return found
        if nests_deeper(item):
            return found  # no record SealedLore wrote
        found.append(item)


# What this process last wrote to each file, or read from it: a hash of its
# bytes, and the file as it stood then (`_standing`). A save of the same bytes
# to a file still standing as it was is skipped (`_write_atomic`): a story's
# save rewrites every file it has, and a turn changes one or two, and the
# config is saved after nearly everything the window does. Anything that has
# touched the file since (another program, a hand edit, a copy over it)
# changes how it stands, and the bytes are written again.
_KNOWN: dict[str, tuple[bytes, tuple[int, ...]]] = {}


def _standing(info: os.stat_result) -> tuple[int, ...]:
    """A file as it stands: which file it is, its size and when it last
    changed. (Windows' st_ctime is when it was made, so it is left out there.)"""
    standing = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
    return standing if sys.platform == "win32" else (*standing, info.st_ctime_ns)


def standing_of(path: Path) -> tuple[int, ...] | None:
    """How the file at `path` stands now (`_standing`), None when there is
    none: a file replaced, written or touched since stands otherwise."""
    try:
        return _standing(os.stat(path))
    except OSError:
        return None


def _remember(path: Path, data: bytes, info: os.stat_result) -> None:
    # Unlocked: a reader's own handle says how the file it read stood, so a
    # write swapping another file in meanwhile leaves this entry naming a
    # file no longer there, which only costs that save a write.
    _KNOWN[os.path.abspath(path)] = (hashlib.sha256(data).digest(), _standing(info))


def _unchanged(path: Path, digest: bytes, mode: int | None) -> bool:
    known = _KNOWN.get(os.path.abspath(path))
    if known is None or known[0] != digest:
        return False
    try:
        info = os.stat(path)
    except OSError:
        return False
    if mode is not None and sys.platform != "win32" and stat.S_IMODE(info.st_mode) != mode:
        return False  # the file's mode is part of what is asked for
    return known[1] == _standing(info)


def stands_as_written(path: Path, digest: bytes) -> bool:
    """Whether the file at `path` is still the one this process last wrote
    (or read) with bytes of that `digest`, untouched since: what a save that
    finds nothing changed needs to know to leave it alone
    (storage/record_files.py)."""
    return _unchanged(path, digest, None)


def json_for_others(data: Any, **how: Any) -> str:
    """`data` as JSON any program reads: a number that is no number (NaN, an
    infinity) written as null, as JavaScript's JSON.stringify writes one.

    Python writes them as the bare words NaN and Infinity, and reads them
    back; no other JSON reader does. A card with `1e999` somewhere in it
    (read as an infinity) was exported as a file SillyTavern refuses whole.
    For what is written for other programs (a card, a lorebook): SealedLore's
    own files keep the words, which it reads, so a number saved is the
    number loaded. `how`: json.dumps's own arguments."""
    try:
        return json.dumps(data, ensure_ascii=False, allow_nan=False, **how)
    except ValueError:
        # One is in there somewhere: looked for in a copy, never recursing.
        mended = json.loads(json.dumps(data, ensure_ascii=False))
        stack: list[Any] = [mended]
        while stack:
            item = stack.pop()
            for key, child in list(item.items() if isinstance(item, dict) else enumerate(item)):
                if isinstance(child, float) and not math.isfinite(child):
                    item[key] = None
                elif isinstance(child, dict | list):
                    stack.append(child)
        return json.dumps(mended, ensure_ascii=False, allow_nan=False, **how)


def atomic_write_json(
    path: Path,
    data: Any,
    *,
    keep_backup: bool = False,
    mode: int | None = None,
    for_others: bool = False,
    inside: Path | None = None,
) -> None:
    """Write `data` as JSON to `path`, all or nothing.

    `mode` sets the file's permissions (the config file, which holds the API
    key, is written 0600); otherwise the process's umask decides.
    `for_others`: a file another program is to read (`json_for_others`).
    `inside`: a folder that must be there (`make_folders`).
    """
    if for_others:
        text = json_for_others(data, indent=2)
    else:
        text = json.dumps(data, indent=2, ensure_ascii=False)
    _write_atomic(path, utf8(text), keep_backup=keep_backup, mode=mode, inside=inside)


def atomic_write_bytes(path: Path, data: bytes, *, inside: Path | None = None) -> None:
    """Write `data` to `path`, all or nothing (a picture, a record from a
    backup), readable by its owner alone. `inside`: as `atomic_write_json`'s."""
    _write_atomic(path, data, inside=inside)


def atomic_write_encoded(
    path: Path, data: bytes, *, keep_backup: bool = False, inside: Path | None = None
) -> bytes:
    """JSON already made into bytes, written to `path` as `atomic_write_json`
    writes it; the digest of the bytes the file now holds."""
    return _write_atomic(path, data, keep_backup=keep_backup, inside=inside)


def make_folders(folder: Path, inside: Path | None) -> None:
    """`folder` made, with what it is in, where it isn't there. `inside`: a
    story's own folder, which is never made here: FileNotFoundError when it has
    gone. A write that comes late (a disk that held it up, a call that took its
    time) finds the story deleted then, and leaves it so; asking first whether
    it was still there left a moment between the two, and a story deleted in
    it came back with nothing in it but a line of its log."""
    if inside is None:
        folder.mkdir(parents=True, exist_ok=True)
        return
    here = inside
    for part in folder.relative_to(inside).parts:
        here /= part
        with suppress(FileExistsError):
            os.mkdir(here)


# How much is read, or held to be written, at a time (`append_jsonl_file`,
# `atomic_stream`).
_COPY_PIECE = 1 << 20


@contextmanager
def atomic_stream(path: Path) -> Iterator[BinaryIO]:
    """A file written a piece at a time, swapped in at `path` whole once the
    block ends, flushed to the disk first as `_write_atomic` flushes one: for
    what is too big to make in memory first (a story backup holds the whole
    log and every picture). An error in the block leaves `path` as it was,
    and the temp file is removed. Readable by its owner alone."""
    if _let_go():
        yield io.BytesIO()  # a job let go of writes nothing
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=TEMP_SUFFIX, dir=path.parent)
    tmp_path = Path(tmp_name)
    _writing(tmp_path, True)
    try:
        with os.fdopen(fd, "wb", buffering=_COPY_PIECE) as handle:
            yield handle
            if DURABLE:
                handle.flush()
                os.fsync(handle.fileno())
        with _held(path):
            replace(tmp_path, path)
            _KNOWN.pop(os.path.abspath(path), None)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    finally:
        _writing(tmp_path, False)
    if DURABLE:
        sync_folder(path.parent)


# Whether a write reaches the disk before it is swapped in (`_write_atomic`).
# Only the tests turn it off, for speed; what it does is tested with it on.
DURABLE = True

# How every temp file here ends, so `sweep_temps` knows its own from any
# other file ending in .tmp (a card's own file may).
TEMP_SUFFIX = ".sealedlore.tmp"


def sweep_temps(folder: Path, *, recursive: bool = True) -> list[Path]:
    """The temp files a write cut short left in `folder` (a crash, a kill,
    a power cut before the swap), removed; which.

    Only for a process holding the data folder's lock (storage/folder_lock.py),
    so no other process is writing there; one this process is writing now
    (`_WRITING`) is left: every other temp file found was left by a writer
    gone. Our own
    are told by `TEMP_SUFFIX`; older versions' by the file they stood in
    for, there beside them (`p.png.tmp`, `nodes.json.bak.tmp`,
    `story.json.k3j4h5g6.tmp`), except among a card's own files, which keep
    the names the card gave them ("notes" and "notes.tmp" may both be the
    card's). Any other file is left alone."""
    removed: list[Path] = []
    found = folder.rglob("*.tmp") if recursive else folder.glob("*.tmp")
    for path in found:
        with _LOCKS_LOCK:
            if os.path.abspath(path) in _WRITING:
                continue
        if not _left_by_a_write(path, among_card_files=_card_file(folder, path)):
            continue
        try:
            if path.is_file() and not path.is_symlink():
                path.unlink()
                removed.append(path)
        except OSError:
            continue  # in use, or not ours to remove: left for next time
    return removed


# Where a card's own files are kept (storage/images.py ASSETS_DIR, which
# imports this module), under a story's folder or Your characters'.
_CARD_FILES = ("images", "assets")


def _card_file(folder: Path, path: Path) -> bool:
    try:
        parts = path.relative_to(folder).parts
    except ValueError:
        return False
    return parts[: len(_CARD_FILES)] == _CARD_FILES


def _left_by_a_write(path: Path, *, among_card_files: bool = False) -> bool:
    if path.name.endswith(TEMP_SUFFIX):
        return True
    if among_card_files:
        # A name an older version's temp file could have had may be the
        # card's own: only our own suffix is certain there.
        return False
    stem = path.name.removesuffix(".tmp")
    for stood_for in (stem, stem.removesuffix(".bak")):
        if stood_for and (path.parent / stood_for).exists():
            return True  # p.png.tmp, nodes.json.bak.tmp
    # story.json.k3j4h5g6.tmp: the eight letters tempfile makes a name of,
    # after a JSON file's (only those were written so).
    head, _dot, made = stem.rpartition(".")
    return (
        head.endswith(".json")
        and _MKSTEMP_NAME.fullmatch(made) is not None
        and (path.parent / head).exists()
    )


_MKSTEMP_NAME = re.compile(r"[a-z0-9_]{8}")


def _write_atomic(
    path: Path,
    data: bytes,
    *,
    keep_backup: bool = False,
    mode: int | None = None,
    inside: Path | None = None,
) -> bytes:
    """`data` swapped in at `path` whole, through a temp file of its own.

    A rename alone isn't enough: on a file system that allocates late (ext4,
    XFS, F2FS, NTFS) a power cut soon after can leave the renamed file empty,
    its bytes never written. So the temp file is flushed to the disk before
    it replaces anything, and the folder after, so that the rename itself is
    kept and comes before any later file's.

    The same bytes as the file already holds are not written again
    (`_unchanged`), nor its backup moved on: the backup stays the version
    before the last change. Returns the bytes' digest."""
    digest = hashlib.sha256(data).digest()
    if _let_go():
        return digest  # a job let go of writes nothing
    with _held(path):
        if _unchanged(path, digest, mode):
            return digest
        make_folders(path.parent, inside)
        fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=TEMP_SUFFIX, dir=path.parent)
        tmp_path = Path(tmp_name)
        _writing(tmp_path, True)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                if DURABLE:
                    handle.flush()
                    os.fsync(handle.fileno())
            if mode is not None:
                os.chmod(tmp_path, mode)
            if keep_backup and path.exists():
                _keep_backup(path)
            replace(tmp_path, path)
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            _KNOWN.pop(os.path.abspath(path), None)
            raise
        finally:
            _writing(tmp_path, False)
        if DURABLE:
            sync_folder(path.parent)
        try:
            _KNOWN[os.path.abspath(path)] = (digest, _standing(os.stat(path)))
        except OSError:
            _KNOWN.pop(os.path.abspath(path), None)
    return digest


def _keep_backup(path: Path) -> None:
    """The file as it stands, kept as `<name>.bak` before it is replaced.

    Linked, not moved: moving would leave no live file until the replace,
    and a crash in between would read as an empty story. A second name for
    the same bytes also costs no copy, and nothing more to flush: they were
    flushed when they were written. A copy where links can't be made (FAT,
    some network shares)."""
    backup_path = path.with_name(path.name + ".bak")
    backup_tmp = path.with_name(f"{path.name}.bak.{os.getpid()}.{time.time_ns()}{TEMP_SUFFIX}")
    try:
        os.link(path, backup_tmp)
    except OSError:
        shutil.copy2(path, backup_tmp)
        if DURABLE:
            with open(backup_tmp, "r+b") as handle:
                os.fsync(handle.fileno())
    try:
        replace(backup_tmp, backup_path)
    except BaseException:
        backup_tmp.unlink(missing_ok=True)
        raise


def sync_folder(folder: Path) -> None:
    """A folder's entries (a rename into it) flushed to the disk. POSIX
    only: Windows can't open a folder for this, and NTFS journals the rename
    itself."""
    if sys.platform == "win32":
        return
    try:
        fd = os.open(folder, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass  # a file system that can't (some network ones): nothing more to do
    finally:
        os.close(fd)


# Windows: a virus scanner or the search indexer holds a file just written
# open for a moment, and replacing it then fails with PermissionError.
REPLACE_TRIES = 10
REPLACE_WAIT = 0.1


def replace(source: Path, target: Path) -> None:
    """`Path.replace`, waited out on Windows while another process has the
    target open. Elsewhere it is `Path.replace` and nothing more."""
    if sys.platform != "win32":
        source.replace(target)
        return
    for _ in range(REPLACE_TRIES - 1):
        try:
            source.replace(target)
            return
        except PermissionError:
            time.sleep(REPLACE_WAIT)
    source.replace(target)


# Every file here is the author's alone: a story's log holds every prompt
# sent for it. The temp file `mkstemp` makes is 0600 already; an append or a
# picture opened here gets the same, whatever the umask. (On Windows the mode
# only sets the read-only flag; the data folder's ACL does this job there,
# `storage/winacl.py`.)
FILE_MODE = 0o600

# Windows opens a raw descriptor in text mode, which turns every 0x0A byte
# written through it into 0x0D 0x0A: a picture's bytes, and a log's lines.
# The flag doesn't exist elsewhere.
_O_BINARY = getattr(os, "O_BINARY", 0)


def open_private(path: Path, flags: int) -> int:
    """`os.open` with the file created readable by its owner only, in binary."""
    return os.open(path, flags | os.O_CREAT | _O_BINARY, FILE_MODE)


def append_jsonl(
    path: Path,
    record: Any,
    *,
    still: Callable[[], bool] | None = None,
    inside: Path | None = None,
) -> bool:
    """One record on a line of its own. A file whose last line a crash cut
    short (no newline after it) gets one first: written straight on, the
    record would join that half line and be lost with it to every reader.
    `still`: asked just before the folder and the file are touched, and with
    a no nothing is (the story was left meanwhile). `inside`: a folder that must
    be there (`make_folders`). Whether it was written."""
    line = utf8(json.dumps(record, ensure_ascii=False) + "\n")
    if _let_go():
        return False  # a job let go of writes nothing
    with _held(path):
        if still is not None and not still():
            return False
        make_folders(path.parent, inside)
        fd = open_private(path, os.O_RDWR | os.O_APPEND)
        with os.fdopen(fd, "r+b", buffering=0) as handle:
            end = handle.seek(0, os.SEEK_END)
            if end > 0:
                handle.seek(end - 1)
                if handle.read(1) != b"\n":
                    line = b"\n" + line
            view = memoryview(line)
            while view:
                view = view[handle.write(view) :]
    return True


def append_jsonl_file(path: Path, source: Path) -> None:
    """Every line of the JSONL file at `source` appended to `path` as it
    stands, byte for byte: a story's log copied with the story. A piece at a
    time, never held whole (read and appended record by record, a 54 MB log
    took 0.7 s and 240 MB, and a line that wasn't JSON was dropped without a
    word), and under both files' locks, so that no record being appended to
    either is caught half written. A last line a crash cut short in `path`
    is ended first, as `append_jsonl` ends one; one in `source` is copied as
    it is, and the next record appended ends it."""
    if _let_go():
        return  # a job let go of writes nothing
    with _held(path, source):
        try:
            reader = open(source, "rb")
        except FileNotFoundError:
            return
        with reader:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd = open_private(path, os.O_RDWR | os.O_APPEND)
            with os.fdopen(fd, "r+b", buffering=0) as handle:
                end = handle.seek(0, os.SEEK_END)
                ended = end == 0
                if not ended:
                    handle.seek(end - 1)
                    ended = handle.read(1) == b"\n"
                while piece := reader.read(_COPY_PIECE):
                    if not ended:
                        piece, ended = b"\n" + piece, True
                    view = memoryview(piece)
                    while view:
                        view = view[handle.write(view) :]


def iter_jsonl(path: Path) -> Iterator[Any]:
    """Every record in the file, one at a time and never held whole. A line
    that isn't JSON (a crash mid-write, a hand edit) is skipped rather than
    costing every reader the whole log, and so is one cut short inside a
    character: a byte that isn't UTF-8 is read as U+FFFD. Read strictly, one
    append a full disk cut in the middle of an "é" and the whole log could
    never be read again.

    A record ends at its newline and nowhere else: `str.splitlines` also
    breaks at U+2028, U+2029 and U+0085, which JSON leaves unescaped inside a
    string, and would cut such a record into pieces that parse as nothing. A
    file read in binary is split at the newline alone."""
    try:
        handle = path.open("rb")
    except (FileNotFoundError, NotADirectoryError):
        return
    with handle:
        for line in handle:
            yield from parse_jsonl_lines([line.decode("utf-8", errors="replace")])


def read_jsonl(path: Path) -> list[Any]:
    """Every record in the file, as `iter_jsonl` reads them."""
    return list(iter_jsonl(path))


def parse_jsonl_lines(lines: list[str]) -> list[Any]:
    records: list[Any] = []
    for line in lines:
        if not line.strip():
            continue
        try:
            records.append(json.loads(line))
        except (ValueError, RecursionError):
            # Not JSON, a number of more digits than Python reads, or nested
            # past what it reads (a story backup's log is whoever made it's).
            continue
    return records
