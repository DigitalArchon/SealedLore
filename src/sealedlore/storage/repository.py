"""Load/save the on-disk representation of the app config and a story bundle.

A story is split across several JSON files; this
module is the only place that knows how those files map onto the domain
models, and the only place that reads or writes them.
"""

from __future__ import annotations

import copy
import json
import os
import shutil
import threading
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from sealedlore.ids import new_id, utc_now_iso
from sealedlore.models.aside import Aside
from sealedlore.models.authoring import ReviewRecord
from sealedlore.models.character import Character
from sealedlore.models.config import (
    UNREAD_ADDRESS,
    UNREAD_PLACE,
    Config,
    address_unread,
    bind_unbound_keys,
    key_origin,
    key_withheld,
    without_password,
)
from sealedlore.models.embedding import EmbeddingCacheEntry
from sealedlore.models.lore import LoreEntry
from sealedlore.models.memory import Recollection
from sealedlore.models.node import Node
from sealedlore.models.prompt_edit import PromptEdit
from sealedlore.models.story import Story
from sealedlore.models.summary import Summary
from sealedlore.models.supporting import SupportingCast
from sealedlore.storage import folder_lock, keychain
from sealedlore.storage.atomic import (
    append_jsonl,
    append_jsonl_file,
    atomic_write_json,
    iter_jsonl,
    nests_deeper,
    open_private,
    parse_jsonl_lines,
    read_json,
    read_jsonl,
    save_problem,
    sweep_temps,
)
from sealedlore.storage.first_turn import first_turn, forget_first_turn, keep_first_turn, waits
from sealedlore.storage.formats import (
    CONFIG_FORMAT,
    STORY_FORMAT,
    NewerStory,
    format_of,
    newer_config_words,
    unread_config_words,
    with_format,
)
from sealedlore.storage.images import (
    RECORD_FILES,
    copy_image_files,
    what_it_holds,
    why_unread,
    write_record_file,
    write_story_file,
)
from sealedlore.storage.paths import (
    config_file,
    ensure_data_home,
    ensure_story_dir,
    is_safe_story_id,
    kept_folder,
    listing_file,
    stories_dir,
    story_dir,
)
from sealedlore.storage.record_files import write_record, write_records
from sealedlore.threads import let_go_here
from sealedlore.tree import mend, standing_leaf


class StoryBundle(BaseModel):
    story: Story
    cast: list[Character] = Field(default_factory=list)
    lore: list[LoreEntry] = Field(default_factory=list)
    nodes: list[Node] = Field(default_factory=list)
    summaries: list[Summary] = Field(default_factory=list)
    embeddings: list[EmbeddingCacheEntry] = Field(default_factory=list)
    asides: list[Aside] = Field(default_factory=list)
    supporting: SupportingCast = Field(default_factory=SupportingCast)
    reviews: list[ReviewRecord] = Field(default_factory=list)
    # What characters played by their own model remember (models/memory.py).
    memories: list[Recollection] = Field(default_factory=list)
    # The author's opening turn, waiting to be sent (storage/first_turn.py);
    # emptied by the first save of a story that has been answered.
    first_turn: str = Field(default="", exclude=True)
    # Image files to write with the bundle (a path relative to the story
    # folder, to its bytes): the pictures an imported archive or scenario, or
    # a restart, brings with it. Written by `save_story_bundle`, then cleared.
    pending_files: dict[str, bytes] = Field(default_factory=dict, exclude=True)
    # What loading had to do to get here (a file read from its backup), for
    # the window to tell the author. Never saved.
    notices: list[str] = Field(default_factory=list, exclude=True)
    # The story's files this bundle was made without reading: "nodes.json"
    # when the disk wouldn't open it and the messages came from its backup.
    # Such a file may hold what the bundle doesn't, so it is never written
    # over: the first save moves it beside itself (`save_story_bundle`) and
    # takes its name out of here. One set for the bundle and every copy of
    # it (`model_copy` shares it), so the copy a session saves
    # (`bundle_to_save`) settles it for the session's own.
    unread: set[str] = Field(default_factory=set, exclude=True)


# API keys may still be in config.json (no keychain, or kept there by
# choice: storage/keychain.py), so the file belongs to its owner alone.
CONFIG_FILE_MODE = 0o600


# The config is one object shared by every thread: the window changes and
# saves it on the GUI thread, and what the engine learns (each model's token
# correction factor, its listed prices, its reasoning facts) is put in it and
# saved on the worker's thread or whichever thread a reply came back on. A
# save reads the whole config and writes the whole file, so two at once could
# land an older reading last, and a value put in meanwhile broke the copy
# ("dictionary changed size during iteration"). So a save holds this lock from
# its first look at the config to the file being in place, and whatever the
# engine puts in the config off the GUI thread is put in under it.
# Re-entrant, so a change under it may save.
CONFIG_LOCK = threading.RLock()

# The window doesn't wait for a save (it lasts as long as the disk and the
# keychain take), so it changes the config in the middle of one. A save writes
# the settings as they were at one moment (`_taken`), never as they are by the
# time each part is reached: the keys chosen first and the addresses written
# after, a change between the two put the old key beside the new address. This
# lock makes that moment one: it is held while they are copied, and by whatever
# changes more than one thing that belong together (`changing_config`), for
# work in memory alone, so nobody waits long for it.
_CHANGING = threading.RLock()


@contextmanager
def changing_config() -> Iterator[None]:
    """Held round a change of the config of several steps (Settings' own, a
    key and what it is for), so that no save takes half of it. Nothing inside
    may wait for the disk, the keychain or the author."""
    with _CHANGING:
        yield


def save_config(config: Config, root: Path | None = None, *, wait: float | None = None) -> bool:
    """Written with each key the keychain holds left blank. A key the
    keychain refuses stays in the file this time, never lost; the next save
    tries again (`keychain.last_problem` says why). `wait`: how long another
    thread's save (CONFIG_LOCK) is waited for, after which nothing is saved
    this time (the window as it closes, behind a job let go of); without it,
    for as long as that save takes. Whether it was saved (or stood as
    saved). Raises OSError when the file can't be written."""
    if not CONFIG_LOCK.acquire(timeout=-1 if wait is None else max(0.0, wait)):
        return False
    try:
        if config_newer(root) is not None or config_unread(root) is not None:
            # A newer SealedLore's settings stand until the author says
            # otherwise (`save_over_newer`): written here, what only it knows
            # would be gone. So do settings that couldn't be opened
            # (`save_over_unread`): these are the defaults, and all of it
            # would be gone.
            return True
        if let_go_here():
            return False  # a job let go of writes nothing, the keychain included
        ensure_data_home(root)
        _keep_damaged(root)
        # One moment's settings, whatever is changed from here on: that waits
        # for a save of its own, which whoever changed it makes.
        settings, keys = _taken(config, root)
        _write_settings(config, settings, keys, root)
        if keychain.aside(root):
            # Saved. A changed key goes into its slot's own entry too, which
            # nothing on the disk names now, and the settings name that one:
            # stopped or refused here, they are as good as they were, and the
            # next save tries again.
            with suppress(OSError):
                _write_settings(config, settings, keys.again(), root)
        for field in LISTINGS:
            try:
                _keep_listing(settings, root, field)
            except OSError:
                pass  # a day's cache, written with a later save: the settings are saved
        return True
    finally:
        CONFIG_LOCK.release()


# config.json files saved by a newer SealedLore, by path, and their format:
# read, never written over this run unless the author says (`save_over_newer`).
_NEWER_CONFIG: dict[Path, int] = {}


def _config_key(root: Path | None) -> Path:
    return config_file(root).resolve()


def config_newer(root: Path | None = None) -> int | None:
    """The format of a config.json a newer SealedLore saved, read this run
    and so not saved over; None when this version may save it."""
    return _NEWER_CONFIG.get(_config_key(root))


def save_over_newer(root: Path | None = None) -> None:
    """The author's yes: from now on the settings are this version's to
    save, and whatever only the newer one knew goes with the next save."""
    _NEWER_CONFIG.pop(_config_key(root), None)


# config.json files that were there at the start and couldn't be opened
# (another account's, held by another program, a disk that reports an error),
# by path, and why. What is in them isn't known, and the settings in use are
# the defaults: saved over them, every endpoint, saved prompt and paired phone
# would be gone, and with them which keys the keychain holds.
_UNREAD_CONFIG: dict[Path, str] = {}

# Damaged ones whose copy couldn't be written beside them at the start (a full
# disk), by path, as they were read: kept there before the first save instead.
_DAMAGED_CONFIG: dict[Path, bytes] = {}


def config_unread(root: Path | None = None) -> str | None:
    """Why this run's config.json couldn't be opened, and so isn't saved
    over; None when it was read, or there was none."""
    return _UNREAD_CONFIG.get(_config_key(root))


def save_over_unread(root: Path | None = None) -> Path | None:
    """The author's yes: the file that couldn't be opened is renamed, beside
    where it was (`config.json.broken`, `_aside_names`), and from now on the
    settings are saved. The name it has now, None when it has gone meanwhile.
    Raises OSError, and still holds, when it can't be renamed."""
    path = config_file(root)
    aside = next(name for name in _aside_names(path) if not os.path.lexists(name))
    try:
        os.rename(path, aside)
    except FileNotFoundError:
        aside = None
    _UNREAD_CONFIG.pop(_config_key(root), None)
    return aside


def _keep_damaged(root: Path | None) -> None:
    """Before the first save over a damaged config.json that couldn't be
    copied aside at the start: the copy, or OSError and no save."""
    raw = _DAMAGED_CONFIG.get(_config_key(root))
    if raw is not None:
        set_aside(config_file(root), raw)
        del _DAMAGED_CONFIG[_config_key(root)]


# The old default of `Config.lore_retrieval_k`, which every config.json saved
# before CONFIG_FORMAT 2 holds whether it was chosen or not.
_OLD_LORE_K = 3


def _settle_older(config: Config, data: Any) -> None:
    """What a config.json saved before this version's format means now: the
    lore's best-match count of 3 was the default every file wrote down, and
    is the new default (5) unless the file is of this format already."""
    if not isinstance(data, dict) or format_of(data) >= 2:
        return
    if data.get("lore_retrieval_k") == _OLD_LORE_K:
        config.lore_retrieval_k = Config.model_fields["lore_retrieval_k"].default


def _note_format(data: Any, root: Path | None) -> str | None:
    """Remembers a newer version's config.json, and says so."""
    found = format_of(data)
    if found <= CONFIG_FORMAT:
        _NEWER_CONFIG.pop(_config_key(root), None)
        return None
    _NEWER_CONFIG[_config_key(root)] = found
    return newer_config_words(found)


# How often a copy is taken again when the GUI thread changed the config
# under it (`_copy_of`); each change is a single step, over in an instant.
_COPY_TRIES = 5


def _copy_of(config: Config) -> Config:
    """A deep copy of the config, taken again should the GUI thread change
    one of its dicts in the middle of it. The window makes its changes
    without CONFIG_LOCK, on its own thread, and saves after each, so a copy
    taken a moment early is only ever followed by the window's own save. (Of
    several steps, a change isn't seen half made: `changing_config`.)

    The model listings are no part of config.json (`LISTINGS`): the copy
    shares them rather than copying them, which was most of the time every
    save took."""
    for _ in range(_COPY_TRIES - 1):
        try:
            return copy.deepcopy(config, _listings_shared(config))
        except RuntimeError as exc:
            if "changed size during iteration" not in str(exc):
                raise
    return copy.deepcopy(config, _listings_shared(config))


def _listings_shared(config: Config) -> dict[int, Any]:
    """A deep copy's memo that leaves each listing's list the config's own."""
    return {id(getattr(config, field)): getattr(config, field) for field in LISTINGS}


def _taken(config: Config, root: Path | None) -> tuple[Config, _KeysMoving]:
    """The settings as they are at this moment, as a copy nothing else changes,
    and what is to become of the keys in them. Both at once: a key read at
    Unlock and put in the settings between the two looked like one the author
    had emptied."""
    if keychain.aside(root) is None:  # saved without having been loaded this run
        keychain.put_aside(root, _aside_among(_entries_named(config, root)))
    problem = keychain.problem()  # asked first: it may take its time to answer
    with changing_config():
        # A key saved with no place recorded is for the address saved beside it.
        bind_unbound_keys(config)
        settings = _copy_of(config)
        keys = _keys_to_keep(settings, root, problem)
        keys.going = dict(keychain.going(root))
        return settings, keys


def forget_key(config: Config, slot: str, root: Path | None) -> None:
    """The key in `slot`, already emptied in `config`, is not looked for or
    waited for any more, and the save that writes the settings without it takes
    it out of the keychain, whichever that is: never before, or a save that
    failed left the file naming a key that was gone; and not by the caller
    after its own save alone, which may not get to be the one."""
    with changing_config():
        if slot in config.keychain_slots or config.key_storage == "keychain":
            keychain.going(root)[slot] = object()
        config.keychain_slots = [listed for listed in config.keychain_slots if listed != slot]


def _write_settings(config: Config, settings: Config, keys: _KeysMoving, root: Path | None) -> None:
    """config.json and the keys it leaves to the keychain (`_KeysMoving`):
    `settings`, taken from `config` (`_taken`), which is only told what the
    file now lists."""
    keys.put(settings, root)
    atomic_write_json(
        config_file(root),
        with_format(_as_written(settings, keys), CONFIG_FORMAT),
        mode=CONFIG_FILE_MODE,
    )
    if let_go_here():
        return  # let go of on the way: the file on the disk may be the old one still
    keys.written(config, settings, root)


class _KeysMoving:
    """What a save does in the keychain round the writing of config.json, so
    that wherever a full disk, a crash or a keychain that refuses stops it, the
    file on the disk and the keys it names belong together, and none is lost:

    - a key the keychain hasn't got goes in before the file is written without
      it, and never over an entry the file on the disk names (`put`): a changed
      one goes in its slot's other entry (`keychain.ASIDE`);
    - the file, replaced whole, is the one step that changes which entries and
      which addresses are used;
    - what the file no longer names goes only after that (`written`): an entry
      emptied, one moved to the file by choice, one of an endpoint renamed, one
      let go of (`forget_key`)."""

    def __init__(self) -> None:
        self.left: list[str] = []  # in the keychain, out of reach: never lost
        self.moving: dict[str, str] = {}  # what the keychain is to have, by slot
        self.unneeded: list[str] = []  # to take out of the keychain afterwards
        self.kept: list[str] = []  # the slots config.json will list
        self.aside: set[str] = set()  # those of them in their other entry
        self.going: dict[str, object] = {}  # let go of before (`forget_key`)

    def again(self) -> _KeysMoving:
        """The same keys for the file's second writing, each to go back in its
        slot's own entry. Never worked out again: what the keychain is known
        to hold may have changed, and these settings haven't."""
        keys = _KeysMoving()
        keys.left, keys.moving, keys.going = self.left, self.moving, self.going
        return keys

    def put(self, config: Config, root: Path | None) -> None:
        aside = keychain.aside(root) or frozenset()
        self.kept = list(self.left)
        self.aside = {slot for slot in self.left if slot in aside}
        if not aside and all(keychain.held(s, root) == v for s, v in self.moving.items()):
            self.kept += self.moving
            return  # nearly every save: no key has changed
        named = _entries_named(config, root)
        for slot, value in self.moving.items():
            is_aside = f"{keychain.ASIDE}{slot}" in named
            is_own = not is_aside and slot in named
            if not is_own or keychain.held(slot, root, other=False) != value:
                try:
                    keychain.write(slot, root, value, other=is_own)
                except keychain.KeychainError as exc:
                    if not is_aside or keychain.held(slot, root, other=True) != value:
                        what = "the key"
                        if slot.startswith(keychain.ADDRESS):
                            what = "an address's password"
                        keychain.last_problem = f"the keychain refused {what} ({exc})"
                        continue  # in the file as typed this time, never lost
                    self.aside.add(slot)  # it is still in the other one
                else:
                    if is_own:
                        self.aside.add(slot)
            self.kept.append(slot)

    def written(self, config: Config, settings: Config, root: Path | None) -> None:
        """config.json on the disk is the one these keys are for: `settings`,
        and `config`, the settings in use, know what it lists."""
        before = keychain.aside(root) or frozenset()
        with changing_config():
            # What was taken off the list meanwhile stays off it, and a key let
            # go of meanwhile (phone access's, for a new address) still has to
            # go: the file just written names it.
            off = set(settings.keychain_slots).difference(config.keychain_slots)
            going = keychain.going(root)
            told = [slot for slot, mark in going.items() if self.going.get(slot) is mark]
            for slot in told:
                del going[slot]
            config.keychain_slots = [s for s in self.kept if s not in off and s not in going]
            settings.keychain_slots = list(self.kept)
            keychain.put_aside(root, self.aside)
        # (One let go of may have a new key by now, which these settings have.)
        gone = [slot for slot in told if slot not in self.kept and slot not in self.unneeded]
        for slot in (*self.unneeded, *gone):
            keychain.remove(slot, root, other=False)
            # And the other entry: a save stopped just here once may have left
            # this key there as well.
            keychain.remove(slot, root, other=True)
        for slot in before.difference(self.aside, self.unneeded, gone):
            keychain.remove(slot, root, other=True)


def _entries_named(config: Config, root: Path | None) -> set[str]:
    """The keychain's entries config.json on the disk names, as it lists them:
    read from the file, whatever else in it can't be."""
    try:
        data = read_json(config_file(root), {}, remember=False)
    except OSError:  # as this run last read or wrote it
        aside = keychain.aside(root) or ()
        return {f"{keychain.ASIDE}{s}" if s in aside else s for s in config.keychain_slots}
    except (ValueError, RecursionError):
        return set()  # damaged: it names nothing any more (`load_config_or_recover`)
    slots = data.get("keychain_slots") if isinstance(data, dict) else None
    return {s for s in slots if isinstance(s, str)} if isinstance(slots, list) else set()


def _note_aside(config: Config, root: Path | None) -> None:
    """The config just read from the disk, its `keychain_slots` with the slots
    alone, and which of them are in their other entry kept by the keychain's
    side (`keychain.ASIDE`): a save was stopped between its two writes."""
    keychain.put_aside(root, _aside_among(config.keychain_slots))
    config.keychain_slots = list(
        dict.fromkeys(slot.removeprefix(keychain.ASIDE) for slot in config.keychain_slots)
    )


def _aside_among(named: Iterable[str]) -> list[str]:
    mark = keychain.ASIDE
    return [entry.removeprefix(mark) for entry in named if entry.startswith(mark)]


def _keys_to_keep(config: Config, root: Path | None, problem: str | None) -> _KeysMoving:
    """What becomes of each key and each address's password in `config`, a
    save's own copy; `problem`: why no keychain can be used (`keychain.problem`).
    Nothing is asked of the keychain here."""
    reachable = problem is None
    use = config.key_storage == "keychain" and reachable
    listed = set(config.keychain_slots)
    present: set[str] = set()
    keys = _KeysMoving()
    keychain.last_problem = None if use or config.key_storage == "file" else problem
    # Keys kept in the file by choice: one the keychain has said it hasn't got
    # has nothing to bring there, and is no longer looked for. One it couldn't
    # be asked about stays listed, to move to the file once it can be read.
    by_choice = config.key_storage == "file"
    for slot, holder in keychain.slots(config):
        present.add(slot)
        value = holder.api_key
        if slot in listed and not value and not keychain.known(slot, root):
            if by_choice and keychain.gone(config, root, slot):
                continue
            keys.left.append(slot)
        elif not use:
            if slot in listed and reachable:
                keys.unneeded.append(slot)  # emptied, or moved to the file by choice
        elif value:
            keys.moving[slot] = value
        elif slot in listed:
            keys.unneeded.append(slot)  # the author emptied the field
    # A password written into an address goes as a key does: the keychain
    # has the address as typed, the file the address without it.
    for slot, holder in keychain.address_slots(config):
        present.add(slot)
        typed = holder.base_url
        if without_password(typed) == typed:
            if slot in listed and not keychain.known(slot, root):
                if not (by_choice and keychain.gone(config, root, slot)):
                    keys.left.append(slot)
            elif slot in listed and reachable:
                keys.unneeded.append(slot)  # the password taken out, or another address
        elif not use:
            if slot in listed and reachable:
                keys.unneeded.append(slot)  # in the file as typed, by choice
        else:
            keys.moving[slot] = typed
    if reachable:
        keys.unneeded += sorted(listed - present)  # a provider renamed or gone
    return keys


def _as_written(settings: Config, keys: _KeysMoving) -> dict[str, Any]:
    """config.json's content, the keys and passwords the keychain has left to it."""
    written = _copy_of(settings)
    written.keychain_slots = [
        f"{keychain.ASIDE}{slot}" if slot in keys.aside else slot for slot in keys.kept
    ]
    for slot, holder in keychain.slots(written):
        if slot in keys.kept:
            holder.api_key = ""
    for slot, holder in keychain.address_slots(written):
        if slot in keys.kept:
            holder.base_url = without_password(holder.base_url)
    return written.model_dump()


# The endpoints' model listings, each a day's cache that config.json is
# saved without and a file of its own beside it holds (`listing_file`): by
# its field of Config, which has `<field>_fetched_at` and `<field>_source`
# beside it. The pictures' was 135 KB of a 203 KB config.json, 60 video
# models 191 KB of 194, and the window saves the config after nearly
# everything.
LISTINGS = ("image_models", "video_models")

# The listing each config file's was last written with, or read with, by
# config file and field: the list itself, which a fetch replaces whole and
# nothing changes in place, when it was fetched, and where from.
_LISTING_SAVED: dict[tuple[Path, str], tuple[list[dict], str | None, str | None]] = {}


def _listing_of(config: Config, field: str) -> tuple[list[dict], str | None, str | None]:
    return (
        getattr(config, field),
        getattr(config, f"{field}_fetched_at"),
        getattr(config, f"{field}_source"),
    )


def _keep_listing(config: Config, root: Path | None, field: str) -> None:
    """An endpoint's listing the config holds (`field`, one of `LISTINGS`),
    with when it was fetched and where from, written to its own file when
    it is not what was last written or read there."""
    held = _listing_of(config, field)
    key = (_config_key(root), field)
    was = _LISTING_SAVED.get(key)
    if was is not None and was[0] is held[0] and was[1:] == held[1:]:
        return
    path = listing_file(field, root)
    models, fetched_at, source = held
    if models or fetched_at or path.exists():
        # Where a listing came from is only ever compared, never used to
        # send: it needs no password in any case (gui/image_jobs.py,
        # video_jobs.py).
        atomic_write_json(
            path,
            {
                "models": models,
                "fetched_at": fetched_at,
                "source": without_password(source) if source else source,
            },
        )
    _LISTING_SAVED[key] = held


def _take_listings(config: Config, root: Path | None) -> None:
    for field in LISTINGS:
        _take_listing(config, root, field)


def _take_listing(config: Config, root: Path | None, field: str) -> None:
    """The listing (`field`) put in the config, just read from config.json,
    from its own file. One config.json holds (saved before the listing had a
    file, or by such a version since) and fetched later than the file's, or
    with no file, is moved there instead; the config's next save leaves it
    out."""
    try:
        kept = read_json(listing_file(field, root))
    except (OSError, ValueError):
        kept = None  # unreadable: fetched again, as one a day old is
    fetched = getattr(config, f"{field}_fetched_at") or ""
    if getattr(config, field) and (
        not isinstance(kept, dict) or fetched > str(kept.get("fetched_at") or "")
    ):
        try:
            _keep_listing(config, root, field)
        except OSError:
            pass  # moved with the next save; the config holds it meanwhile
        return
    models = kept.get("models") if isinstance(kept, dict) else None
    fetched_at = kept.get("fetched_at") if isinstance(kept, dict) else None
    source = kept.get("source") if isinstance(kept, dict) else None
    setattr(
        config,
        field,
        [entry for entry in models if isinstance(entry, dict)] if isinstance(models, list) else [],
    )
    setattr(config, f"{field}_fetched_at", fetched_at if isinstance(fetched_at, str) else None)
    setattr(config, f"{field}_source", source if isinstance(source, str) else None)
    _LISTING_SAVED[(_config_key(root), field)] = _listing_of(config, field)


def _fill_keys(config: Config, root: Path | None, *, in_use: bool = True) -> str | None:
    """Each key the keychain holds, put back, and each address's password;
    what went wrong, if anything. A key saved before the place it is for
    was recorded takes its address's now (`bind_unbound_keys`), and one whose
    address was since edited to another place is said, never sent there.
    `in_use`: `config` is the one the app uses (`keychain.read`)."""
    try:
        notes = [
            _fill_api_keys(config, root, in_use=in_use),
            _fill_addresses(config, root, in_use=in_use),
        ]
    except keychain.Locked:
        # Not asked to unlock by the start (its prompt would stay up): the
        # window offers Unlock beside this, which reads them with no restart.
        notes = [
            f"Your API keys are kept in {keychain.where()}, which is locked, so they "
            "couldn't be read: Unlock keychain… asks for its password, and reads them."
        ]
    except keychain.KeychainError as exc:
        notes = [
            f"Your API keys are kept in {keychain.where()}, which couldn't be read "
            f"({exc}). Unlock it and restart, or enter the keys again in Settings."
        ]
    bind_unbound_keys(config)
    notes.append(_withheld_note(config))
    return " ".join(note for note in notes if note) or None


def keys_held_back(config: Config, root: Path | None) -> bool:
    """Keys or an address's password this run couldn't read because the
    keychain is locked: listed as kept there, and not known."""
    return keychain.found_locked() and any(
        slot in config.keychain_slots and not keychain.known(slot, root)
        for slot, _holder in (*keychain.slots(config), *keychain.address_slots(config))
    )


def copy_config(config: Config) -> Config:
    """A copy of `config` nothing else holds (its listings shared, as a save's
    copy has them): made on the window's thread, for `refill_keys`."""
    with changing_config():
        return _copy_of(config)


def refill_keys(copy: Config, root: Path | None) -> tuple[Config, str | None]:
    """The keys the keychain held back at the start, read now that it is
    unlocked (Unlock): put into `copy` (`copy_config`) as the start would
    have (`_fill_keys`), with what went wrong, if anything. Off the window's
    thread (each read is the keychain's, ANSWER_SECONDS at most);
    `keep_refilled` puts them into the config in use. Until it has, they are
    still only the keychain's: a save made between the two found them blank,
    took them for keys the author had emptied, and deleted them."""
    return copy, _fill_keys(copy, root, in_use=False)


def keep_refilled(config: Config, refilled: Config, root: Path | None) -> list[str]:
    """On the window's thread: each key `refill_keys` read into the config in
    use, where its field is still empty (a key typed meanwhile stands), and
    each address's password where the address is still the one it was typed
    for, less it. The slots filled."""
    with changing_config():
        return _put_refilled(config, refilled, root)


def _put_refilled(config: Config, refilled: Config, root: Path | None) -> list[str]:
    filled = []
    found = dict(keychain.slots(refilled))
    for slot, holder in keychain.slots(config):
        value = found[slot].api_key if slot in found else ""
        if slot not in config.keychain_slots or not value:
            continue
        if not holder.api_key:
            holder.api_key = value
            filled.append(slot)
        keychain.now_in_use(slot, root)
    addresses = dict(keychain.address_slots(refilled))
    for slot, holder in keychain.address_slots(config):
        stored = addresses[slot].base_url if slot in addresses else ""
        if slot not in config.keychain_slots or without_password(stored) == stored:
            continue
        if stored != holder.base_url and without_password(stored) == holder.base_url:
            holder.base_url = stored
            filled.append(slot)
        keychain.now_in_use(slot, root)
    bind_unbound_keys(config)
    return filled


def _withheld_note(config: Config) -> str | None:
    """What is said of each key that isn't sent because its address names
    another place than it was saved for (config.json edited by hand, or No
    in Settings), or would go over plain http to another machine and hasn't
    been confirmed for it, and of each address that couldn't be read
    (`_drop`; not again for one left blank to take it): once, at start,
    beside the refusal each request makes."""
    said = [
        why
        for slot, holder, address in config.key_holders()
        if (holder.base_url or not address_unread(address))
        and (
            why := key_withheld(
                holder.api_key,
                holder.key_saved_for,
                address,
                _whose(slot),
                holder.key_in_clear_for,
            )
        )
    ]
    return " ".join(said) or None


_SLOTS_SAID = {"images": "pictures", "videos": "video", "private": "private scenes"}


def _whose(slot: str) -> str:
    """A key's slot as said: an endpoint by its name, else what it is for."""
    return _SLOTS_SAID.get(slot, slot.removeprefix("provider:"))


def _fill_api_keys(config: Config, root: Path | None, *, in_use: bool) -> str | None:
    """Each key the keychain holds, put back; what is missing, if anything.
    Raises KeychainError."""
    missing: list[str] = []
    for slot, holder in keychain.slots(config):
        if slot not in config.keychain_slots or holder.api_key:
            continue
        if not in_use and keychain.known(slot, root):
            continue  # read already, and emptied by the author since
        value = keychain.read(slot, root, in_use=in_use)
        if value is None:
            missing.append(slot)
        else:
            holder.api_key = value
    notes = []
    keys = [slot for slot in missing if slot != "phone"]
    if keys:
        notes.append(
            f"{keychain.where(opening=True)} has no key for {', '.join(keys)}: "
            "enter it again in Settings (one that needs no key any more: save Settings with "
            "it left blank)."
        )
    if "phone" in missing:
        # Not a key the author typed: tor made it, and it is the phones'
        # address. A new one is made only when the author asks.
        notes.append(
            f"{keychain.where(opening=True)} has lost phone access's address key: phones "
            "can't reach this computer until it has a new address (File → Phone devices… → "
            "New address…), and then they pair again."
        )
    return " ".join(notes) or None


def _fill_addresses(config: Config, root: Path | None, *, in_use: bool) -> str | None:
    """Each address as it was typed, from the keychain: only while the
    file's address is that one less its password, so the password goes to
    no address but the one it was typed for, however the file is edited.
    One the file has a password in already (kept there by choice, or a save
    the keychain refused) is used as it is. What is lost, if anything;
    raises KeychainError."""
    lost: list[str] = []
    for slot, holder in keychain.address_slots(config):
        written = holder.base_url
        if slot not in config.keychain_slots or without_password(written) != written:
            continue
        if address_unread(written):
            continue  # nothing to hold it to: left there, for the address entered again
        if not in_use and keychain.known(slot, root):
            continue  # read already, and the password taken out by the author since
        stored = keychain.read(slot, root, in_use=in_use)  # KeychainError: as for a key
        if stored is None:
            lost.append(slot.removeprefix(keychain.ADDRESS))
        elif without_password(stored) == written:
            holder.base_url = stored
    if lost:
        return (
            f"{keychain.where(opening=True)} has lost the password written into the address "
            f"for {', '.join(lost)}: type it in again in Settings (one that needs none any "
            "more: save Settings with the address as it is)."
        )
    return None


def _load_config(root: Path | None) -> tuple[Config, str | None]:
    data = read_json(config_file(root), default=None)
    config = Config() if data is None else Config.model_validate(data)
    _settle_older(config, data)
    _take_listings(config, root)
    _note_aside(config, root)
    newer = _note_format(data, root)
    keys = _fill_keys(config, root)
    return config, " ".join(note for note in (newer, keys) if note) or None


def load_config(root: Path | None = None) -> Config:
    """With its keys, from the keychain where they are kept there. A key the
    keychain can't give back is left blank."""
    return _load_config(root)[0]


def load_config_or_recover(root: Path | None = None) -> tuple[Config, str | None]:
    """The config, as much of it as can be read, with a note for what
    couldn't.

    Nothing in the file must keep the app from starting. A value that
    doesn't validate (an older SealedLore reading a newer one's settings: a
    reasoning level or a limit it doesn't know yet, or a hand edit) goes
    back to its default alone, and everything else is kept: the prompt
    edits, saved prompts and paired phones with it. An endpoint's address has
    no default to go back to: nothing is sent there until it is entered again
    (`_unread_endpoint`). A file that isn't JSON
    at all (a torn write) starts over from the defaults. Either way the file
    as it was is kept beside it first (`set_aside`), never over an earlier
    copy, so what was dropped can be copied back by hand. A file that can't
    be opened at all is left alone, and nothing is saved over it this run
    (`config_unread`). A keychain that couldn't give the keys back is noted
    too.
    """
    path = config_file(root)
    _UNREAD_CONFIG.pop(_config_key(root), None)
    _DAMAGED_CONFIG.pop(_config_key(root), None)
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        config = Config()
        _take_listings(config, root)
        _note_aside(config, root)
        return config, _fill_keys(config, root)
    except OSError as exc:
        # Not known to be damaged, only out of reach: left as it is, and
        # nothing saved over it (`save_config`).
        reason = save_problem(exc, writing=False)
        _UNREAD_CONFIG[_config_key(root)] = reason
        return Config(), unread_config_words(path, reason)
    try:
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("not a JSON object")
        if nests_deeper(data):
            raise ValueError("nested far deeper than settings ever are")
    except (ValueError, RecursionError) as exc:  # RecursionError: nesting, on 3.11
        kept = _kept_aside(path, raw, root)
        if kept:
            path.unlink(missing_ok=True)
        return Config(), (
            f"Settings couldn't be read ({_first_line(exc)}); starting with the defaults."
            + (f" The old file is kept as {kept}." if kept else "")
        )
    config, dropped = _what_validates(data)
    if config is not None:
        _settle_older(config, data)
    notes: list[str] = []
    if newer := _note_format(data, root):
        notes.append(newer)
    if dropped:
        name = _kept_aside(path, raw, root)
        kept = f" The file as it was is kept as {name}." if name else ""
        if config is None:
            notes.append(
                "Settings couldn't be read (they may be from a newer SealedLore); starting "
                f"with the defaults.{kept}"
            )
        elif defaults := [where for where in dropped if where]:
            notes.append(
                "Some settings couldn't be read (they may be from a newer SealedLore) and are "
                f"back to their defaults: {', '.join(defaults)}. Everything else is as it was."
                f"{kept}"
            )
        else:  # only what the note on the keys says (`_withheld_note`)
            notes.append(f"Not all of an endpoint's settings could be read.{kept}")
    config = config or Config()
    _take_listings(config, root)
    _note_aside(config, root)
    key_note = _fill_keys(config, root)
    return config, " ".join(note for note in [*notes, key_note] if note) or None


def _first_line(exc: BaseException) -> str:
    return (str(exc).splitlines() or [type(exc).__name__])[0][:200]


# Each round drops one value; a config has nowhere near this many.
_MOST_DROPPED = 500


def _what_validates(data: dict[str, Any]) -> tuple[Config | None, list[str]]:
    """The config from `data`, dropping each value validation names until
    the rest validates, and where each was ("" for one with no default to go
    back to, `_unread_endpoint`). None when even what is left won't (an error
    naming no value)."""
    data = copy.deepcopy(data)
    dropped: list[str] = []
    for _ in range(_MOST_DROPPED):
        try:
            return Config.model_validate(data), dropped
        except ValidationError as exc:
            location = exc.errors()[0]["loc"]
        where = _drop(data, location)
        if where is None:
            return None, dropped or ["all of them"]
        dropped.append(where)
    return None, dropped


def _drop(data: dict[str, Any], location: tuple[Any, ...]) -> str | None:
    """The deepest value along `location` that is in `data`, taken out, so
    that its default stands in; where it was. A value inside a list (a
    provider, say) loses only its own field when the error names one.
    None when not even the first step is there, and "" when its default may
    not stand in (`_unread_endpoint`)."""
    path: list[tuple[Any, Any]] = []
    here: Any = data
    for step in location:
        if isinstance(here, dict) and isinstance(step, str) and step in here:
            path.append((here, step))
            here = here[step]
        elif isinstance(here, list) and isinstance(step, int) and 0 <= step < len(here):
            path.append((here, step))
            here = here[step]
        else:
            break  # a step of the validator's own (a union's member), or missing
    if not path:
        return None
    container, key = path[-1]
    if _unread_endpoint(container, [step for _container, step in path]):
        return ""
    del container[key]
    where = ""
    for _container, step in path:
        where += f"[{step}]" if isinstance(step, int) else (f".{step}" if where else step)
    return where


# The endpoints of a config beside the chat ones, which are in a list.
_ENDPOINTS = ("embedding_provider", "image_endpoint", "video_endpoint", "private_provider")


def _unread_endpoint(container: Any, path: list[Any]) -> bool:
    """An endpoint's address that couldn't be read, the place its key was
    saved for, or an endpoint that is no endpoint at all, made one that
    nothing is sent to: the address is `UNREAD_ADDRESS` until it is entered
    again, and the key, here or in the keychain, stays with the place it was
    for. At the default address it was sent to NanoGPT, whoever's it was.
    False for any other value, whose default may stand in."""
    *parents, field = path
    if not parents and field in _ENDPOINTS:
        container[field] = {"base_url": UNREAD_ADDRESS, "key_saved_for": UNREAD_PLACE}
        if field == "private_provider":
            container[field]["name"] = "private"
        return True
    if not (parents[:1] == ["providers"] and len(parents) == 2) and (
        len(parents) != 1 or parents[0] not in _ENDPOINTS
    ):
        return False
    if field == "base_url":
        text = str(container[field])
        # With a password in it, damaged, where its host begins is a guess.
        place = "" if "@" in text else key_origin(text)
        container[field] = UNREAD_ADDRESS
        if not container.get("key_saved_for"):
            container["key_saved_for"] = place if 0 < len(place) <= 200 else UNREAD_PLACE
        return True
    if field == "key_saved_for":
        container[field] = UNREAD_PLACE
        return True
    return False


def _aside_names(path: Path) -> Iterator[Path]:
    """`config.json.broken`, then `.broken-2` and on."""
    for number in range(1, 1000):
        yield path.with_name(path.name + (".broken" if number == 1 else f".broken-{number}"))


def set_aside(path: Path, raw: bytes) -> Path:
    """The file's bytes as they were, copied beside it as `config.json.broken`,
    or `.broken-2` and on when that is taken: never over an earlier copy,
    which may hold what another start dropped. A copy already holding these
    bytes is used again. Raises OSError when nothing could be written, and
    then leaves no part of a copy."""
    for aside in _aside_names(path):
        try:
            if aside.read_bytes() == raw:
                return aside
            continue
        except FileNotFoundError:
            pass
        except OSError:
            continue
        try:
            fd = open_private(aside, os.O_WRONLY | os.O_EXCL)
        except FileExistsError:
            continue
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(raw)
                handle.flush()
                os.fsync(handle.fileno())
        except OSError:
            aside.unlink(missing_ok=True)
            raise
        return aside
    raise FileExistsError(f"too many copies of {path.name} beside it already")


def _kept_aside(path: Path, raw: bytes, root: Path | None) -> str:
    """A damaged config.json copied beside it: the copy's name, or "" when it
    couldn't be written, and then the first save makes it (`_keep_damaged`)."""
    try:
        return set_aside(path, raw).name
    except OSError:
        _DAMAGED_CONFIG[_config_key(root)] = raw
        return ""


def save_story_bundle(bundle: StoryBundle, root: Path | None = None) -> None:
    """Every file of the story, one after another, in an order that leaves
    each file naming only what is already saved, whichever file a crash
    stops at: pictures before the records and cards that name them, the
    cards before the messages, the messages before what is anchored to
    them, and story.json, which names the current message, last. A turn
    adds messages and moves to the newest, so cut short anywhere it opens
    where it was, the new messages kept. (A deletion the other way round,
    cut short, leaves story.json naming a message that is gone: loading
    finds the nearest, `_repair_leaf`.)"""
    story_id = bundle.story.id
    ensure_story_dir(story_id, root)
    directory = story_dir(story_id, root)

    if not waits(bundle.nodes):
        bundle.story.first_turn_answered = True
    story_json = _story_json(bundle)
    if not (directory / "story.json").exists():
        # A folder without it is no story at all: a first save cut short
        # still leaves one, and the second write below is skipped unless
        # something changed.
        write_record(directory / "story.json", story_json)
    for relative, data in bundle.pending_files.items():
        if relative not in RECORD_FILES:
            write_story_file(story_id, relative, data, root)
    for relative, data in bundle.pending_files.items():
        if relative in RECORD_FILES:
            write_record_file(story_id, relative, data, root)  # a story backup's
    # Each written only as far as it changed (storage/record_files.py): a
    # save comes after nearly everything a session does, and most change
    # one file or none.
    write_records(directory / "cast.json", bundle.cast)
    write_record(directory / "supporting.json", bundle.supporting.model_dump())
    write_records(directory / "lore.json", bundle.lore)
    # A nodes.json this bundle was made without reading (the disk wouldn't
    # open it, and the story came from its backup: `_read_nodes`) may hold
    # what the backup doesn't, so it is never written over: moved beside
    # itself first, whether or not it opens by now. If it can't be moved
    # the save fails and says so, and is tried again. By what the bundle
    # remembers, not by whether the file opens at this moment: a file that
    # couldn't be opened for a moment as the story opened (another program
    # had it) was taken for the story's own by the save after, and its
    # newest messages were in no file; and a save with no file handle to be
    # had moved away a file that had been read.
    nodes_file = directory / "nodes.json"
    if "nodes.json" in bundle.unread:
        if os.path.lexists(nodes_file):
            move_unopened(nodes_file)
        bundle.unread.discard("nodes.json")
    write_records(nodes_file, bundle.nodes, keep_backup=True)
    if bundle.story.first_turn_answered:
        bundle.first_turn = ""
        forget_first_turn(story_id, root)
    elif bundle.first_turn:
        keep_first_turn(story_id, bundle.first_turn, root)
    write_records(directory / "summaries.json", bundle.summaries)
    _write_vectors(directory / "embeddings.json", bundle.embeddings)
    write_records(directory / "asides.json", bundle.asides)
    write_records(directory / "reviews.json", bundle.reviews)
    write_records(directory / "memories.json", bundle.memories)
    write_record(directory / "story.json", story_json)
    bundle.pending_files = {}


def move_unopened(path: Path) -> Path:
    """A file that can't be opened, moved beside itself as
    `nodes.json.unopened` (`-2` and on when that is taken), as it is: a
    rename, which needs no read. Where it is now. Raises OSError when it
    can't be moved."""
    for number in range(1, 1000):
        aside = path.with_name(path.name + (".unopened" if number == 1 else f".unopened-{number}"))
        if not os.path.lexists(aside):
            os.rename(path, aside)
            return aside
    raise OSError(f"{path.name} can't be set aside: too many copies of it are kept already")


# Each embeddings.json that couldn't be read when its story was loaded, by its
# path: the story was opened without its vectors (`_read_vectors`).
_VECTORS_UNREAD: set[str] = set()


def _write_vectors(path: Path, vectors: list[EmbeddingCacheEntry]) -> None:
    """Machine data nobody reads by hand, and the story's biggest file (14 MB
    indented for 500 vectors, 11 compact): written compact. Either reads.

    A file that couldn't be read is left as it is until there are vectors to
    put in its place, and never keeps the story from being saved: they are a
    cache, made again from the lore."""
    key = os.path.abspath(path)
    if key not in _VECTORS_UNREAD:
        write_records(path, vectors, compact=True, fixed=True)
        return
    if not vectors:
        return
    try:
        write_records(path, vectors, compact=True, fixed=True)
    except OSError:
        return  # still in the way: tried with the next save
    _VECTORS_UNREAD.discard(key)


def save_new_story(
    bundle: StoryBundle, root: Path | None = None, *, also: Callable[[], None] | None = None
) -> None:
    """A story that has no folder yet, written whole or not at all: one cut
    short by a full disk was listed, without its cast or its pictures.
    `also`: what else belongs in its folder (the log of the call that made
    it). Failed, the bundle is as it was, to be tried again."""
    files = bundle.pending_files
    try:
        with _new_folder(story_dir(bundle.story.id, root)):
            save_story_bundle(bundle, root=root)
            if also is not None:
                also()
    except BaseException:
        bundle.pending_files = files
        raise


@contextmanager
def _new_folder(folder: Path) -> Iterator[None]:
    """Whatever fails while `folder` is being filled takes it away again,
    unless it was there before."""
    there = folder.exists()
    try:
        yield
    except BaseException:
        if not there:
            shutil.rmtree(folder, ignore_errors=True)
        raise


def _story_json(bundle: StoryBundle) -> dict[str, Any]:
    return with_format(bundle.story.model_dump(), STORY_FORMAT)


# Why a Visual Story is listed and not opened: one played here before the
# visual mode became a game of its own.
VISUAL_ELSEWHERE = "A Visual Story: it is played in its own app now, not in SealedLore."


class UnreadStoryFile(ValueError):
    """One of a story's own files that is there and can't be read: cut short,
    not JSON, holding something of the wrong shape (`damaged`), or refused
    by the disk. `name` is the file's and `why` a line. Its words are the
    author's to act on: the parser's own ("Expecting value: line 1 column 1
    (char 0)", or four lines of the model's ending in a link) named no file
    at all, and a story with a dozen files was shut by one nobody could find."""

    def __init__(self, name: str, why: str, *, damaged: bool = True) -> None:
        advice = UNREAD_ADVICE if damaged else UNOPENED_ADVICE
        super().__init__(f"{name} can't be read: {why.rstrip('.')}.\n{advice}")
        self.name = name
        self.why = why


UNREAD_ADVICE = (
    "Nothing in the folder was changed. Put that file back from a copy of it, or mend it "
    "by hand, and it opens again; Open folder, in the Stories list's right-click menu, "
    "shows where a story's files are."
)
UNOPENED_ADVICE = (
    "Nothing in the folder was changed, and it opens again once that file can be opened."
)


def _unopened(name: str, exc: OSError) -> UnreadStoryFile:
    return UnreadStoryFile(name, save_problem(exc, writing=False), damaged=False)


def _read_file(directory: Path, name: str, default: Any) -> Any:
    """`read_json` of one of the story's files, any failure by the file's name."""
    try:
        return read_json(directory / name, default)
    except OSError as exc:
        raise _unopened(name, exc) from exc
    except (ValueError, RecursionError) as exc:
        raise UnreadStoryFile(name, why_unread(exc)) from exc


def _records_of(name: str, data: Any, model: type[BaseModel]) -> list:
    """What a list file holds, as the story's records. Anything but a list
    is unreadable: `null` or a number there was a TypeError nothing caught
    (the story didn't open and nothing was said), and named values read as
    no records at all."""
    if not isinstance(data, list):
        raise UnreadStoryFile(name, f"it holds {what_it_holds(data)} where a list belongs")
    found = []
    for number, item in enumerate(data, 1):
        try:
            found.append(model.model_validate(item))
        except ValueError as exc:
            raise UnreadStoryFile(name, f"record {number}, {why_unread(exc)}") from exc
    return found


def _read_list(directory: Path, name: str, model: type[BaseModel]) -> list:
    return _records_of(name, _read_file(directory, name, []), model)


def _read_one(name: str, data: Any, model: type[BaseModel]) -> Any:
    try:
        return model.model_validate(data)
    except ValueError as exc:
        raise UnreadStoryFile(name, why_unread(exc)) from exc


def _read_vectors(directory: Path, notices: list[str]) -> list[EmbeddingCacheEntry]:
    """The lore's vectors. They are a cache, made again as the lore is used:
    a file of them that can't be read costs the story nothing but that, where
    it used to keep the whole story shut. The file is left as it is until
    there are new vectors to save (`_write_vectors`)."""
    key = os.path.abspath(directory / "embeddings.json")
    try:
        vectors = _read_list(directory, "embeddings.json", EmbeddingCacheEntry)
    except UnreadStoryFile as exc:
        _VECTORS_UNREAD.add(key)
        notices.append(
            f"embeddings.json, where the lore's vectors are kept, couldn't be read ({exc.why}): "
            "the story opens without them, and they are made again as the lore is used."
        )
        return []
    _VECTORS_UNREAD.discard(key)
    return vectors


def load_story_bundle(
    story_id: str, root: Path | None = None, *, newer_ok: bool = False
) -> StoryBundle:
    """The story folder as this version reads it. One a newer SealedLore saved
    is NewerStory unless `newer_ok` (the author asked, knowing that what this
    version doesn't know of goes with its first save). A file of it that
    can't be read is UnreadStoryFile, by its name."""
    directory = story_dir(story_id, root)

    story_data = _read_file(directory, "story.json", None)
    if story_data is None:
        raise FileNotFoundError(f"no story.json found for story {story_id!r}")
    if isinstance(story_data, dict) and story_data.get("mode") == "visual":
        raise ValueError(VISUAL_ELSEWHERE)
    if (found := format_of(story_data)) > STORY_FORMAT and not newer_ok:
        raise NewerStory(found)
    if folder_lock.held(root):
        # No other process writes here: what writes cut short left can go.
        sweep_temps(directory)

    # Every file that holds the author's work and has no backup first: one
    # that can't be read refuses the story, and nothing is changed for it
    # (the messages' file, read after them, may be set aside for its backup).
    story = _read_one("story.json", story_data, Story)
    cast = _read_list(directory, "cast.json", Character)
    lore = _read_list(directory, "lore.json", LoreEntry)
    summaries = _read_list(directory, "summaries.json", Summary)
    asides = _read_list(directory, "asides.json", Aside)
    supporting = _read_one(
        "supporting.json", _read_file(directory, "supporting.json", {}), SupportingCast
    )
    reviews = _read_list(directory, "reviews.json", ReviewRecord)
    memories = _read_list(directory, "memories.json", Recollection)

    notices: list[str] = []
    unread: set[str] = set()
    nodes = _read_nodes(
        directory,
        notices,
        ours=folder_lock.held(root),
        leaf=story.active_leaf_id,
        unread=unread,
    )
    if story.id != story_id:
        # The folder is the story: one copied or renamed by hand keeps the
        # id of the story it was copied from in its story.json, and saved by
        # that id every change went on to the original's folder.
        if is_safe_story_id(story_id):
            notices.append(
                f"This story's folder ({story_id}) was copied or renamed outside SealedLore: "
                "it is now a story of its own, saved in its own folder, and the story it "
                "came from is left as it was."
            )
        story.id = story_id
    mend_messages(nodes, notices)
    _repair_leaf(story, nodes, directory, notices)

    return StoryBundle(
        story=story,
        cast=cast,
        lore=lore,
        nodes=nodes,
        summaries=summaries,
        embeddings=_read_vectors(directory, notices),
        asides=asides,
        supporting=supporting,
        reviews=reviews,
        memories=memories,
        notices=notices,
        unread=unread,
        first_turn=first_turn(story_id, root)
        if waits(nodes) and not story.first_turn_answered
        else "",
    )


FROM_BACKUP = "the messages come from its backup, which may be a save behind."
# Said of a nodes.json that couldn't be opened, with the above.
NEVER_OVER = "nothing is saved over it: the next save keeps it as nodes.json.unopened"
_NO_FILE: Any = object()  # `read_json`'s answer for no file, told from one holding `null`


def _read_nodes(
    directory: Path,
    notices: list[str],
    *,
    ours: bool,
    leaf: str | None = None,
    unread: set[str] | None = None,
) -> list[Node]:
    """The story's messages: nodes.json, else its backup, and the author told.

    nodes.json is rewritten on every turn, and is the one file with a backup.
    The backup stands in when nodes.json can't be read, and also when it is
    missing beside one (a restore or copy that left it out, a file deleted by
    hand): read as no messages at all, such a story opened empty, and its next
    two saves put that emptiness over the backup too. The same for one that
    holds no messages while the story was at one (`leaf`) and the backup has some.

    A nodes.json that can't be read is set aside (`nodes.json.broken`, as
    config.json's is) and taken away when this process holds the folder (`ours`):
    left where it was, the first save kept it as the backup, over the readable
    one, and a save cut short there left no readable copy at all. One that
    couldn't be opened at all (the disk's refusal, a folder in its place)
    wasn't read, and may hold what the backup doesn't: it is left as it is
    and its name put in `unread`, for the first save of what is read here
    to move it beside itself (`nodes.json.unopened`) and never write over
    it. Not moved here: a story that is only read (a copy made of it, the
    plot editor's look) had its good file set aside for one read that
    failed, and nothing said."""
    primary = directory / "nodes.json"
    backup = directory / "nodes.json.bak"
    take = True  # read, and not the story: set aside once the backup has been
    unopened = False  # never read: never written over (`unread`)
    try:
        raw = read_json(primary, _NO_FILE)
        if raw is _NO_FILE:
            if not backup.exists():
                return []
            why, said, take = "it is missing", "nodes.json is missing", False
        else:
            nodes = _records_of("nodes.json", raw, Node)
            if nodes or not _backup_has_them(backup, leaf):
                return nodes
            why = "it holds no messages, though the story has been played"
            said = "nodes.json holds no messages, though the story has been played"
    except OSError as exc:
        if not backup.exists():
            raise _unopened("nodes.json", exc) from exc
        why = save_problem(exc, writing=False)
        said, take, unopened = f"nodes.json couldn't be opened ({why})", False, True
    except (ValueError, RecursionError) as exc:
        why = exc.why if isinstance(exc, UnreadStoryFile) else why_unread(exc)
        if not backup.exists():
            raise UnreadStoryFile("nodes.json", why) from exc
        said = f"nodes.json couldn't be read ({why[:120]})"
    try:
        nodes = _read_list(directory, backup.name, Node)
    except UnreadStoryFile as exc:
        # Also for a nodes.json with no messages in it: opened so, the next
        # save put its emptiness in the backup's place, and whatever of the
        # backup could still be read by hand was gone.
        raise UnreadStoryFile(
            "nodes.json", f"{why}, and its backup {backup.name} can't be read either ({exc.why})"
        ) from exc
    if take and ours:
        said += _take_away(primary)
    elif unopened:
        if unread is not None:
            unread.add("nodes.json")
        said += f" and is left as it is ({NEVER_OVER})"
    notices.append(f"{said}; {FROM_BACKUP}")
    return nodes


def _backup_has_them(backup: Path, leaf: str | None) -> bool:
    """Whether a nodes.json with no messages in it is not the story: the
    story was at a message (`leaf`), and the backup holds messages. (Read as
    the story, it opened empty, and one turn later the backup held those two
    messages and the rest were in no file.) The backup needn't hold that
    very message: it is a save behind, and in a simple chat every save adds
    the one the story is at. A story whose every message was deleted names
    none, and its empty file is the story."""
    if leaf is None or not backup.exists():
        return False
    try:
        earlier = read_json(backup, [])
    except (OSError, ValueError, RecursionError):
        # It can't be told: read by the caller, which refuses the story
        # when that fails, rather than open it empty over a backup that
        # may hold it.
        return True
    return not isinstance(earlier, list) or bool(earlier)


def _take_away(path: Path) -> str:
    """Set `path` aside and remove it, for `_read_nodes`; what to tell the
    author of it. Removed only once its copy is written."""
    try:
        aside = set_aside(path, path.read_bytes())
        path.unlink()
    except OSError:
        return ""
    return f", and is kept as {aside.name}"


def mend_messages(nodes: list[Node], notices: list[str]) -> None:
    """Messages that follow none the file holds are shown all the same, each
    beginning a line of its own (`tree.mend`), and the author is told."""
    if cut := mend(nodes):
        notices.append(
            "A message of this story follows one that isn't in its file: it begins a line of "
            "its own, under Branch above the story."
            if cut == 1
            else f"{cut} messages of this story follow ones that aren't in its file: each "
            "begins a line of its own, under Branch above the story."
        )


def _repair_leaf(story: Story, nodes: list[Node], directory: Path, notices: list[str]) -> None:
    """A story whose current message isn't among its messages opens at the
    nearest one that is (`tree.standing_leaf`), and says so: never refused.
    It comes of a save cut short between story.json and nodes.json, or of
    nodes.json read from its backup, a save behind."""
    leaf = story.active_leaf_id
    if standing_leaf(nodes, leaf) == leaf:
        return
    earlier: list[Node] = []
    try:
        earlier = _read_list(directory, "nodes.json.bak", Node)
    except ValueError:
        pass  # the newest message stands in instead
    story.active_leaf_id = standing_leaf(nodes, leaf, earlier=earlier)
    notices.append(
        "The message this story was last at wasn't saved (SealedLore may have been closed, "
        "or the computer stopped, in the middle of a save): it opens at the nearest message "
        "that was."
        if story.active_leaf_id is not None
        else "The message this story was last at wasn't saved, nor any it follows from: "
        "it opens at its start."
    )


def append_api_log(
    story_id: str,
    record: dict,
    root: Path | None = None,
    *,
    still: Callable[[], bool] | None = None,
) -> bool:
    """`still`, and what is returned: as `append_jsonl`'s. FileNotFoundError
    when the story has no folder (`kept_folder`): deleted, or never saved."""
    return append_jsonl(
        story_dir(story_id, root) / "api_log.jsonl",
        record,
        still=still,
        inside=kept_folder(story_id, root),
    )


def read_api_log(story_id: str, root: Path | None = None) -> list[dict]:
    return read_jsonl(story_dir(story_id, root) / "api_log.jsonl")


def iter_api_log(story_id: str, root: Path | None = None) -> Iterator[Any]:
    """The story's API log as `read_api_log` reads it, a record at a time
    and never held whole (a story backup writes it out as it goes). A byte
    that isn't UTF-8 is read as U+FFFD, as `read_api_log_since` reads one."""
    return iter_jsonl(story_dir(story_id, root) / "api_log.jsonl")


def read_api_log_since(
    story_id: str,
    offset: int,
    root: Path | None = None,
    *,
    keep: Callable[[Any], Any] | None = None,
) -> tuple[list[Any], int, int]:
    """Entries appended since byte `offset`: (entries, where they were read
    from, the offset to read from next).

    The log is append-only, so a caller keeping the entries it has read need
    only parse what came after them. A half-written last line is left for the
    next read. A file shorter than `offset` (replaced, or a different story)
    reads from the start again.

    Read a line at a time, each entry passed through `keep` as it is parsed,
    so a caller that wants a few fields never holds the log. Cutting the
    entries down after reading it whole saved nothing: the process stayed as
    large as the whole log had made it (~190 MB for a 54 MB log).
    """
    path = story_dir(story_id, root) / "api_log.jsonl"
    entries: list[Any] = []
    try:
        with path.open("rb") as handle:
            handle.seek(0, 2)
            if handle.tell() < offset:
                offset = 0
            handle.seek(offset)
            end = offset
            for line in handle:
                if not line.endswith(b"\n"):
                    break
                end += len(line)
                for record in parse_jsonl_lines([line.decode("utf-8", errors="replace")]):
                    entries.append(record if keep is None else keep(record))
    except FileNotFoundError:
        return [], 0, 0
    return entries, offset, end


def copy_story(story_id: str, *, title: str, root: Path | None = None) -> StoryBundle:
    """A complete copy under a fresh id: every branch, summary, aside and card,
    the vector cache (same machine, still valid), the API log and the images.

    Node, summary and aside ids are scoped to their story's folder, so they
    carry over unchanged; only the story id and title are new.

    All of it or none: a copy that can't be finished (a full disk) is taken
    away again, never listed with half its pictures.
    """
    _a_story(story_id)
    bundle = load_story_bundle(story_id, root=root)
    now = utc_now_iso()
    bundle.story = bundle.story.model_copy(
        update={"id": new_id(), "title": title, "created_at": now, "updated_at": now}
    )
    folder = story_dir(bundle.story.id, root)
    with _new_folder(folder):
        save_story_bundle(bundle, root=root)
        # Its records as they stand: the copy's cost history is the original's.
        append_jsonl_file(folder / "api_log.jsonl", story_dir(story_id, root) / "api_log.jsonl")
        copy_image_files(story_id, bundle.story.id, root)
    return bundle


def delete_story(story_id: str, root: Path | None = None) -> None:
    """Remove a story's folder for good. The app prefers the desktop trash;
    this is for when there is none, and for the terminal."""
    _a_story(story_id)
    shutil.rmtree(story_dir(story_id, root))


def _a_story(story_id: str) -> None:
    """A story's id, never the author's own characters' (whose folder is laid
    out as a story's: storage/collection.py) or anything that could leave
    the stories folder."""
    if not is_safe_story_id(story_id):
        raise ValueError(f"not a story's id: {story_id!r}")


def stories_linking(card_ids: set[str], root: Path | None = None) -> list[str]:
    """The titles of the stories with a character linked to one of
    `card_ids` (Your characters' cards), read from their card files alone,
    so deleting a card can say whose link it breaks. A story that can't be
    read is left out."""
    found: list[str] = []
    directory = stories_dir(root)
    if not directory.exists() or not card_ids:
        return found
    for entry in sorted(directory.iterdir()):
        if not entry.is_dir() or not is_safe_story_id(entry.name):
            continue
        try:
            cast = read_json(entry / "cast.json", [])
            supporting = read_json(entry / "supporting.json", {})
        except (OSError, ValueError, RecursionError):
            # RecursionError: a file nested deeper than Python reads. One
            # such story stopped a card's Delete for every story's sake.
            continue
        try:
            story = read_json(entry / "story.json", {})
        except (OSError, ValueError, RecursionError):
            story = None  # its cards still say whether it links: named by its folder
        cards = [*(cast if isinstance(cast, list) else [])]
        if isinstance(supporting, dict) and isinstance(supporting.get("characters"), list):
            cards += supporting["characters"]
        if any(
            isinstance(card, dict)
            and isinstance(card.get("linked"), dict)
            # Text, as a card's id is: a list or an object there raised
            # (it can't be looked for in a set), and the question stopped.
            and isinstance(card["linked"].get("card_id"), str)
            and card["linked"]["card_id"] in card_ids
            for card in cards
        ):
            title = story.get("title") if isinstance(story, dict) else None
            found.append(str(title or entry.name))
    return found


def stories_with_prompt_edits(
    root: Path | None = None, *, excluding: str | None = None
) -> list[tuple[str, str, dict[str, PromptEdit]]]:
    """(id, title, edits) for every story that has edited prompt texts, read
    from `story.json` alone, for "Copy from another story". A story that
    can't be read is left out."""
    found: list[tuple[str, str, dict[str, PromptEdit]]] = []
    directory = stories_dir(root)
    if not directory.exists():
        return found
    for entry in sorted(directory.iterdir()):
        if entry.name == excluding or not entry.is_dir() or not is_safe_story_id(entry.name):
            continue
        try:
            story = read_json(entry / "story.json")
            raw = story.get("prompt_edits") if isinstance(story, dict) else None
            if not isinstance(raw, dict):
                continue  # none, or a list or text there: it raised for every story
            edits = {str(key): PromptEdit.model_validate(value) for key, value in raw.items()}
        except (OSError, ValueError, RecursionError):
            continue
        if edits:
            found.append((entry.name, str(story.get("title") or entry.name), edits))
    return found
