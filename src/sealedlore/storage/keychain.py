"""API keys in the system keychain, config.json as the fallback.

The author (Oct 2026): keys belong in the keychain, in plain text only on a
machine that has none, and the author is told where a key goes as they enter
it. Through `keyring`, as the author's DAToolkit does: on Linux the Secret
Service (GNOME Keyring, KWallet), on Windows the Credential Manager. Without
a session bus it fails at once, where libsecret hung (Oct 2 2026).

The rest of the app never sees this: `repository.load_config` fills each
key in from the keychain and `save_config` takes it out again, leaving ""
in config.json and the key's slot in `Config.keychain_slots`. A key the
keychain couldn't give back is never deleted from it, since nothing here
knows what it was.

`Config.key_storage = "file"` keeps keys in config.json by choice: for the
CLI and test setups (the author's call).

A password written into an endpoint's address (https://user:pass@host/v1) is
as secret as a key, and goes the same way (`address_slots`): config.json
has the address without it (`models.config.without_password`), the keychain
the address as typed, under the slot's name with "address:" before it.
`load_config` puts the two together again only while the file's address is
that one less its password, so a password goes to no address but the one it
was typed for, whatever the file is edited to. (DA Assistant's, Nov 2026:
until then the address went into config.json as typed, password and all.)

**Each key has two entries to be in, and config.json says which** (`ASIDE`):
its slot's own, and another beside it that is used only while a key is being
changed. An entry config.json names is never written over, so whatever stops a
save (a full disk, a crash, a keychain that refuses), the settings on the disk
and the keys they name belong together, and none is lost: the new key goes in
the entry nothing names yet, and the settings replaced whole are the one step
that changes which is used (`repository.save_config`). Written over in place, a
save cut short left one endpoint's key under another's name, or a key under
a name no settings had any more (the review of the fixes, Dec 2026).

**The keychain is never waited for long.** A locked one asks for its
password and waits for the answer (keyring's Secret Service unlock: a
prompt with no timeout), for good when nobody is there to give it: no
prompt shown (an autologin session, a desktop whose keychain isn't its own)
or one nobody sees. It is asked from the window's thread, before the window
shows and at nearly every save. So the keychain is asked on a thread of its
own, one call at a time (`_ask`), and a call it hasn't answered in
ANSWER_SECONDS fails as a locked keychain does: the keys stay where the
answer would have left them (unread keys listed and never deleted, a key
that couldn't be written kept in config.json for that save). While a call
it hasn't answered still waits, the calls after it fail at once rather than
wait behind it; one given up before it began is never made late; and what a
given-up call brings back is never used. A write the keychain refused (or
didn't answer) isn't asked again with every later save, which would put its
prompt up again after every action: only once it has answered something
since, or when Settings is saved (`try_again`). (DA Media Browser's creds.py,
Nov 2026.)

**A locked keychain is asked to unlock only for what the author does**
(`users_own`: Settings saved, a command in a terminal). Its unlock prompt is
the desktop keyring's, not the app's: it stays up after the call that raised
it was given up on, and after the app has quit, and each call that asks while
the keychain is locked queues another. Until Nov 2026 the start read the keys
and raised one at every start (KDE Wallet showed them one after another, 14
after 12 starts of another DA app). Nor can a prompt be taken back:
Prompt.Dismiss leaves KDE's dialog up, and closes GNOME Keyring 50's by
bringing its whole daemon down (seen live, Nov 2026). So whether the keychain
is locked is found first, without unlocking it (the collection's Locked
property, which raises no prompt), and a call that may not unlock it fails at
once (Locked): the start says the keychain is locked instead. While one prompt
waits for its password, the calls after it fail at once (Unlocking): never a
second.

**Unlock** (`unlock`, from the start's note and Settings): the prompt raised
on the keychain's thread with nobody waiting for it, so the window's thread
never does, and `answered` told once the author has given the password (or
cancelled): the keys are read then, with no restart (`repository.refill_keys`).
One already up is waited for instead of raising a second.
"""

from __future__ import annotations

import contextlib
import contextvars
import queue
import sys
import threading
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Any, Protocol

from sealedlore.models.config import Config, without_password
from sealedlore.storage.paths import data_home
from sealedlore.threads import BackgroundThread

SERVICE = "SealedLore"


class KeychainError(Exception):
    """The keychain is missing, locked and not unlocked, or refused."""


# How long the keychain is given to answer one call (see the module's note).
ANSWER_SECONDS = 2.0


class NotAnswering(KeychainError):
    """The keychain didn't answer in time: as good as locked."""

    def __init__(self) -> None:
        super().__init__(
            f"it didn't answer within {ANSWER_SECONDS:g} seconds, and may be locked, "
            "waiting for its password"
        )


class Unlocking(NotAnswering):
    """The keychain is locked, and its prompt for the password (raised by
    something the author did) hasn't been answered yet."""

    def __init__(self) -> None:
        KeychainError.__init__(
            self, "it is locked and asks for its password: unlock it, then try again"
        )


class Locked(KeychainError):
    """The keychain is locked, and nothing the author did needed it unlocked:
    it wasn't asked to (no prompt), and nothing was read, stored or removed."""

    def __init__(self) -> None:
        super().__init__("it is locked")


# Set while something the author did is being done (`users_own`): a locked
# keychain may be asked to unlock then.
_users_own: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "sealedlore_users_own", default=False
)


@contextlib.contextmanager
def users_own() -> Iterator[None]:
    """What is done inside is something the author did that needs the
    keychain (Settings saved, a command in a terminal): a locked one is asked
    to unlock, raising its prompt for the password, once. Outside it (the
    start, a save after anything else), never."""
    token = _users_own.set(True)
    try:
        yield
    finally:
        _users_own.reset(token)


class HasKey(Protocol):
    api_key: str


class HasAddress(Protocol):
    base_url: str


# Before an address's slot: the keychain holds the address as typed there.
ADDRESS = "address:"


def slots(config: Config) -> Iterator[tuple[str, HasKey]]:
    """Every key the config holds, by slot: the name it has in the keychain."""
    for slot, holder, _address in config.key_holders():
        yield slot, holder
    # Not an API key, but as secret: whoever holds it can be the phones' server.
    yield "phone", config.phone.onion


def address_slots(config: Config) -> Iterator[tuple[str, HasAddress]]:
    """Every address the config holds, by the slot its password is kept
    under in the keychain (`ADDRESS` and the key's own slot)."""
    for provider in config.providers:
        yield f"{ADDRESS}provider:{provider.name}", provider
    if config.embedding_provider is not None:
        yield f"{ADDRESS}embeddings", config.embedding_provider
    yield f"{ADDRESS}images", config.image_endpoint
    yield f"{ADDRESS}videos", config.video_endpoint
    if config.private_provider is not None:
        yield f"{ADDRESS}private", config.private_provider


# Before a slot in config.json's `keychain_slots`, and before its name in the
# keychain: the key is in its other entry. Only between the two writes of a save
# that changes a key, or after one that was stopped there: the next one puts
# it back in the slot's own. In memory `keychain_slots` has the slot alone, and
# which of them are aside is kept here (`put_aside`), by data folder.
ASIDE = "new:"
_aside: dict[str, frozenset[str]] = {}


def aside(root: Path | None) -> frozenset[str] | None:
    """The slots whose key is in its other entry, as config.json on the disk has
    it; None when it hasn't been read this run."""
    return _aside.get(account("", root))


def put_aside(root: Path | None, slots: Iterable[str]) -> None:
    _aside[account("", root)] = frozenset(slots)


# The slots whose keys the settings have let go of (`repository.forget_key`),
# until the save that no longer names them has taken them out of the keychain;
# each with a mark of its own, by which a save knows one let go of after it had
# taken the settings from one it was told of. By data folder.
_going: dict[str, dict[str, object]] = {}


def going(root: Path | None) -> dict[str, object]:
    return _going.setdefault(account("", root), {})


def keys_in_file(config: Config) -> bool:
    """Keys config.json still holds though the keychain is chosen: from
    before the keychain, or a save it refused. A password written into an
    address counts as one."""
    if config.key_storage != "keychain":
        return False
    return any(
        holder.api_key and slot not in config.keychain_slots for slot, holder in slots(config)
    ) or any(
        without_password(holder.base_url) != holder.base_url and slot not in config.keychain_slots
        for slot, holder in address_slots(config)
    )


def account(slot: str, root: Path | None) -> str:
    """The slot's name in the keychain. Another data folder (a test setup,
    `--data-dir`) has its own, so it can never overwrite the real keys."""
    if root is None:
        return slot
    try:
        if Path(root).resolve() == data_home().resolve():
            return slot
        return f"{slot} @ {Path(root).resolve()}"
    except OSError:
        return f"{slot} @ {root}"


def _entry(slot: str, root: Path | None, other: bool | None = None) -> str:
    """The slot's entry in the keychain: the one config.json names, or
    (`other`) its other one, or not."""
    if other is None:
        other = slot in (aside(root) or ())
    name = account(slot, root)
    return f"{ASIDE}{name}" if other else name


# Why the last save couldn't put the keys in the keychain (they stayed in
# config.json), or None: for Settings to say.
last_problem: str | None = None

# What this process read from or wrote to the keychain, account → key: a
# save that finds the same key writes nothing, and a key is deleted only
# when it is known (the author emptied the field), never when it couldn't
# be read.
_known: dict[str, str] = {}
# What was read from it and isn't in the config in use yet (`now_in_use`).
_only_read: dict[str, str] = {}
# What this process asked the keychain for and was told it hasn't got.
_absent: set[str] = set()
_lock = threading.Lock()


# What this process asked to write and the keychain refused, or didn't
# answer, account → (key, why): not asked again (`write`) until it has
# answered something since, or Settings is saved (`try_again`).
_refused: dict[str, tuple[str, str]] = {}


_backend: Any = None
_problem: tuple[str | None] | None = None


class _Call:
    """One call for the keychain's own thread to make."""

    def __init__(self, work: Callable[[], Any]) -> None:
        self.work = work
        self.done = threading.Event()
        self.value: Any = None
        self.error: BaseException | None = None
        self.given_up = False
        self.unlocking = False  # it found the keychain locked, and asked it to unlock
        # Made though nobody waits for it (`unlock`), and told when answered:
        # called on the keychain's thread with whether it is unlocked now.
        self.keep = False
        self.answered: list[Callable[[bool], object]] = []


# The calls waiting for the keychain's thread, which takes them one at a
# time and ends once there are none (`_answer`); the one it is making.
_asking = threading.Lock()
_calls: queue.SimpleQueue[_Call] = queue.SimpleQueue()
_asker: BackgroundThread | None = None
_current: _Call | None = None


def _answer(calls: queue.SimpleQueue[_Call]) -> None:
    """The keychain's thread: each call in turn, until none is waiting."""
    global _asker, _current
    while True:
        with _asking:
            if calls is not _calls:
                return  # another backend put in meanwhile (tests)
            try:
                call = calls.get_nowait()
            except queue.Empty:
                _asker = None
                return
            if call.given_up and not call.keep:
                continue  # its caller went on without it: never made late
            _current = call
        try:
            call.value = call.work()
        except BaseException as exc:  # noqa: BLE001 - handed to the caller
            call.error = exc
        with _asking:
            if _current is call:
                _current = None
            late = call.given_up
            told = list(call.answered)
        if late and call.error is None:
            # It answers again (unlocked at last): what it refused while it
            # didn't may be asked again. What this call brought is let go.
            with _lock:
                _refused.clear()
        call.done.set()
        if told:
            # Whether it is unlocked now: asked again, without unlocking it (a
            # cancelled prompt leaves it locked).
            try:
                state = _seen[0] = _state(_keyring())
            except Exception:  # noqa: BLE001 - as if still locked
                state = LOCKED
            unlocked = state != LOCKED
            for answered in told:
                try:
                    answered(unlocked)
                except Exception as exc:  # noqa: BLE001 - never this thread's end
                    print(f"[keychain] {exc!r}", file=sys.stderr)


def _ask(work: Callable[[], Any]) -> Any:
    """`work()` on the keychain's own thread: what it returned or raised, or
    NotAnswering when it hasn't answered in ANSWER_SECONDS, or a call before
    it is still waiting for an answer."""
    global _asker
    call = _Call(work)
    with _asking:
        if _current is not None and _current.given_up:
            raise _unanswered(_current)
        _calls.put(call)
        if _asker is None:
            _asker = BackgroundThread(target=_answer, args=(_calls,), name="keychain")
            _asker.start()
    if not call.done.wait(ANSWER_SECONDS):
        with _asking:
            call.given_up = True
        if not call.done.is_set():
            raise _unanswered(call)
    if call.error is not None:
        raise call.error
    return call.value


def _unanswered(call: _Call) -> NotAnswering:
    return Unlocking() if call.unlocking else NotAnswering()


# What the Secret Service collection the keys are kept in was found to be.
OPEN, LOCKED, NONE, UNKNOWN = "open", "locked", "none", "unknown"
DEFAULT_COLLECTION = "/org/freedesktop/secrets/aliases/default"
# keyring's backends that keep secrets in a Secret Service collection
# (KWallet's: the same wallet, which KDE's ksecretd serves as one).
_SECRET_SERVICE = (
    "keyring.backends.SecretService",
    "keyring.backends.libsecret",
    "keyring.backends.kwallet",
)


def _collection_of(backend: Any) -> str | None:
    """The Secret Service collection `backend` keeps secrets in (a chain of
    backends: the first of them that does), or None for one that keeps none
    there (Windows', macOS')."""
    for one in getattr(backend, "backends", None) or [backend]:
        if type(one).__module__ in _SECRET_SERVICE:
            return getattr(one, "preferred_collection", None) or DEFAULT_COLLECTION
    return None


def _state(backend: Any) -> str:
    """Whether the collection `backend` keeps secrets in is OPEN or LOCKED, or
    NONE when there's none (keyring would make one, asking for a password for
    it), found without unlocking it: its Locked property, which neither KDE
    Wallet nor GNOME Keyring raises a prompt for. UNKNOWN for a backend that
    keeps nothing in the Secret Service, or one that can't be asked: its own
    call says why."""
    path = _collection_of(backend)
    if path is None:
        return UNKNOWN
    try:
        import secretstorage  # noqa: PLC0415
        from secretstorage.exceptions import ItemNotFoundException  # noqa: PLC0415
    except ImportError:
        return UNKNOWN
    try:
        bus = secretstorage.dbus_init()
    except Exception:  # noqa: BLE001 - no session bus: the backend's call says so
        return UNKNOWN
    try:
        return LOCKED if secretstorage.Collection(bus, path).is_locked() else OPEN
    except ItemNotFoundException:
        return NONE
    except Exception:  # noqa: BLE001 - not answering: the backend's call says so
        return UNKNOWN
    finally:
        bus.close()


_seen = [UNKNOWN]  # what _state last found


def found_locked() -> bool:
    """Whether the keychain was found locked the last time it was looked at,
    or asks for its password now (asks nothing)."""
    with _asking:
        if _current is not None and _current.unlocking:
            return True
    return _seen[0] == LOCKED


def _may_ask(unlock: bool, making: bool = False) -> str:
    """On the keychain's thread, before a call that would unlock a locked
    keychain: what its collection was found to be. Raises Locked when it is
    locked (or, `making` an entry, not there yet: making one asks for a
    password too) and the call may not unlock it; marks the call as unlocking
    when it may."""
    state = _seen[0] = _state(_keyring())
    if state == LOCKED or (state == NONE and making):
        if not unlock:
            raise Locked()
        with _asking:
            if _current is not None:
                _current.unlocking = True
    return state


ASKED, WAITING, OPEN_ALREADY = "asked", "waiting", "open"
_unlocking: _Call | None = None  # the last Unlock's call


def unlock(answered: Callable[[bool], object]) -> str:
    """Unlock, the author's own doing: the keychain asked to unlock on its own
    thread, raising its prompt for the password, with nobody waiting for it
    (never on the window's thread). `answered(unlocked)` is called on the
    keychain's thread once the prompt is answered: unlocked, or cancelled.
    WAITING when a prompt is up already (its answer is told too, and no second
    is raised), OPEN_ALREADY when it isn't locked (the keys can be read now:
    `answered` isn't called), else ASKED."""
    global _asker, _unlocking
    with _asking:
        if _unlocking is not None and not _unlocking.done.is_set():
            _unlocking.answered.append(answered)  # Unlock pressed again
            return WAITING
        if _current is not None and (_current.unlocking or _current.given_up):
            _current.answered.append(answered)
            return WAITING
        if _seen[0] != LOCKED:
            return OPEN_ALREADY
        call = _unlocking = _Call(_unlock_now)
        # Nobody waits for it: the calls after it fail at once while its
        # prompt is up (Unlocking), as after any call given up on.
        call.given_up = call.keep = True
        call.answered.append(answered)
        _calls.put(call)
        if _asker is None:
            _asker = BackgroundThread(target=_answer, args=(_calls,), name="keychain")
            _asker.start()
    return ASKED


def _unlock_now() -> None:
    """On the keychain's thread: the collection the keys are kept in asked to
    unlock, if it is locked (keyring's own unlock: the prompt, waited for)."""
    if _may_ask(True) != LOCKED:
        return
    backend = _keyring()
    collection = backend.get_preferred_collection()
    collection.connection.close()


def _get(name: str, unlock: bool) -> str | None:
    if _may_ask(unlock) == NONE:
        return None  # nowhere anything is kept yet (none is made to read from)
    return _keyring().get_password(SERVICE, name)


def _set(name: str, value: str, unlock: bool) -> None:
    _may_ask(unlock, making=True)
    _keyring().set_password(SERVICE, name, value)


def _delete(name: str, unlock: bool) -> None:
    if _may_ask(unlock) != NONE:
        _keyring().delete_password(SERVICE, name)


def _keyring() -> Any:
    """The platform's own backend, named rather than discovered: keyring's
    discovery reads every installed package's entry points, ~40 ms of the
    ~110 ms reading a key cost before the first paint (Oct 2 2026)."""
    global _backend
    if _backend is None:
        # Imported only when a key is read or written: ~60 ms.
        if sys.platform == "win32":
            from keyring.backends import Windows  # noqa: PLC0415

            _backend = Windows.WinVaultKeyring()
        elif sys.platform == "darwin":
            from keyring.backends import macOS  # noqa: PLC0415

            _backend = macOS.Keyring()
        else:
            from keyring.backends import SecretService  # noqa: PLC0415

            _backend = SecretService.Keyring()
    return _backend


def use_backend(backend: Any) -> None:
    """Put another backend in place (tests: never the real keychain). A call
    the last one still hasn't answered is left to it."""
    global _backend, _problem, _calls, _asker, _current, _unlocking
    with _asking:
        _backend, _problem = backend, None
        _calls, _asker, _current, _unlocking = queue.SimpleQueue(), None, None, None
        _seen[0] = UNKNOWN
    forget()


def problem() -> str | None:
    """Why no keychain can be used here, or None when one can (or may: one
    that doesn't answer). Asked once a process: the Secret Service's answer
    opens a connection each time."""
    global _problem
    if _problem is None:
        try:
            priority = _ask(lambda: _keyring().priority)
        except NotAnswering:
            # There, but not answering: each key's own call then fails at
            # once and says so, leaving that key where it was (a key known
            # to be in the keychain stays there, never written out to the
            # file). Not remembered: once it answers, it is asked again.
            return None
        except Exception as exc:  # noqa: BLE001 - any backend failure is reportable
            _problem = (f"no system keychain was found ({exc})",)
        else:
            _problem = (None if priority >= 1 else "no system keychain was found",)
    return _problem[0]


def where(*, opening: bool = False) -> str:
    """Where a key goes on this machine, in the author's words; `opening`, to
    begin a sentence with (only its first letter made a capital: GNOME and
    KWallet keep theirs)."""
    if sys.platform == "win32":
        said = "Windows Credential Manager"
    elif sys.platform == "darwin":
        said = "the macOS Keychain"
    else:
        said = "the system keychain (GNOME Keyring or KWallet)"
    return said[:1].upper() + said[1:] if opening else said


def known(slot: str, root: Path | None) -> bool:
    with _lock:
        return _entry(slot, root) in _known


def held(slot: str, root: Path | None, *, other: bool | None = None) -> str | None:
    """What this process last read from the keychain or put there under the
    slot (in its `other` entry, or not: `_entry`); None when it has done
    neither. Nothing is asked."""
    with _lock:
        return _known.get(_entry(slot, root, other))


def absent(slot: str, root: Path | None) -> bool:
    """This process asked the keychain for the slot and it answered that it
    has no such entry: gone from it, not merely out of reach (locked, or no
    keychain to ask), which raises instead."""
    with _lock:
        return _entry(slot, root) in _absent


def read(slot: str, root: Path | None, *, in_use: bool = True) -> str | None:
    """The key, or None when the keychain has none. Raises KeychainError.
    `in_use`: it goes straight into the config in use, so from here on a save
    that finds it blank there deletes it (`known`: the author emptied it).
    Without, it is only read: `now_in_use` says when it is there."""
    name = _entry(slot, root)
    unlock = _users_own.get()  # the caller's, not the keychain thread's
    try:
        value = _ask(lambda: _get(name, unlock))
    except KeychainError:
        raise
    except Exception as exc:  # noqa: BLE001 - keyring raises many kinds
        raise KeychainError(str(exc) or type(exc).__name__) from exc
    with _lock:
        _refused.clear()  # it answers: what it refused may be asked again
        if value is None:
            _absent.add(name)
        else:
            (_known if in_use else _only_read)[name] = value
            _absent.discard(name)
    return value


def now_in_use(slot: str, root: Path | None) -> None:
    """What was read with `in_use` off is in the config in use now, or was
    changed there by the author meanwhile. Nothing for a slot that wasn't read:
    a key typed before was once taken for what the keychain had, so it was
    never written there, and the file left it to the old one."""
    with _lock:
        name = _entry(slot, root)
        value = _only_read.pop(name, None)
        if value is not None:
            _known.setdefault(name, value)


def write(slot: str, root: Path | None, value: str, *, other: bool | None = None) -> None:
    """Raises KeychainError. Nothing is sent when the keychain has it already,
    nor when it refused this very key this run and hasn't answered anything
    since (`try_again`): its refusal is raised again at once. `other`: in the
    slot's other entry, or not (`_entry`)."""
    name = _entry(slot, root, other)
    with _lock:
        if _known.get(name) == value:
            return
        refused = _refused.get(name)
        if refused is not None and refused[0] == value:
            raise KeychainError(refused[1])
    unlock = _users_own.get()
    try:
        _ask(lambda: _set(name, value, unlock))
    except Exception as exc:  # noqa: BLE001 - keyring raises many kinds
        why = str(exc) or type(exc).__name__
        with _lock:
            _refused[name] = (value, why)
            # It may be there all the same: a call given up on is still made.
            # What was known to be there went to the settings' old address,
            # with the key that had taken its place.
            _known.pop(name, None)
        if isinstance(exc, KeychainError):
            raise
        raise KeychainError(why) from exc
    with _lock:
        _known[name] = value
        _absent.discard(name)
        _refused.pop(name, None)
        _only_read.pop(name, None)


def remove(slot: str, root: Path | None, *, other: bool | None = None) -> None:
    """Best effort: a key left behind is harmless, a failed save is not."""
    name = _entry(slot, root, other)
    with _lock:
        _known.pop(name, None)
        _refused.pop(name, None)
        _only_read.pop(name, None)
    unlock = _users_own.get()
    try:
        _ask(lambda: _delete(name, unlock))
    except Exception:  # noqa: BLE001, S110 - absent already, or unreachable
        pass


def try_again() -> None:
    """The author saved Settings: a write the keychain refused earlier this
    run is asked again at the next save, once."""
    with _lock:
        _refused.clear()


def forget() -> None:
    """Forget what this process knows (tests)."""
    _aside.clear()
    _going.clear()
    with _lock:
        _known.clear()
        _only_read.clear()
        _absent.clear()
        _refused.clear()


# Not a key the author types: tor made it, and only Phone devices… → New
# address… replaces it (gui/window_phone.py, KEY_MISSING).
PHONE = "phone"


def gone(config: Config, root: Path | None, slot: str) -> bool:
    """A listed slot that is no use listing any more: the keychain answered
    that it has nothing under it, and nothing is there to keep (its key field
    blank, or its address without a password). Never the phone's."""
    if slot == PHONE or slot not in config.keychain_slots or not absent(slot, root):
        return False
    for name, holder in slots(config):
        if name == slot:
            return not holder.api_key
    for name, address in address_slots(config):
        if name == slot:
            return without_password(address.base_url) == address.base_url
    return False


def let_go_of_gone(config: Config, root: Path | None) -> list[str]:
    """The author has saved Settings with each such key left blank: the
    answer to "enter it again in Settings" for one that needs no key any
    more. They are no longer looked for, nor said to be missing at every
    start. One the keychain couldn't be asked about (locked) stays listed:
    it may come back. The slots let go of."""
    let_go = [slot for slot in config.keychain_slots if gone(config, root, slot)]
    config.keychain_slots = [slot for slot in config.keychain_slots if slot not in let_go]
    return let_go
