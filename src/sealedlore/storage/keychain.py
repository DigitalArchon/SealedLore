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
"""

from __future__ import annotations

import queue
import sys
import threading
from collections.abc import Callable, Iterator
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


# Why the last save couldn't put the keys in the keychain (they stayed in
# config.json), or None: for Settings to say.
last_problem: str | None = None

# What this process read from or wrote to the keychain, account → key: a
# save that finds the same key writes nothing, and a key is deleted only
# when it is known (the author emptied the field), never when it couldn't
# be read.
_known: dict[str, str] = {}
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
            if call.given_up:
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
        if late and call.error is None:
            # It answers again (unlocked at last): what it refused while it
            # didn't may be asked again. What this call brought is let go.
            with _lock:
                _refused.clear()
        call.done.set()


def _ask(work: Callable[[], Any]) -> Any:
    """`work()` on the keychain's own thread: what it returned or raised, or
    NotAnswering when it hasn't answered in ANSWER_SECONDS, or a call before
    it is still waiting for an answer."""
    global _asker
    call = _Call(work)
    with _asking:
        if _current is not None and _current.given_up:
            raise NotAnswering()
        _calls.put(call)
        if _asker is None:
            _asker = BackgroundThread(target=_answer, args=(_calls,), name="keychain")
            _asker.start()
    if not call.done.wait(ANSWER_SECONDS):
        with _asking:
            call.given_up = True
        if not call.done.is_set():
            raise NotAnswering()
    if call.error is not None:
        raise call.error
    return call.value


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
    global _backend, _problem, _calls, _asker, _current
    with _asking:
        _backend, _problem = backend, None
        _calls, _asker, _current = queue.SimpleQueue(), None, None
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
        return account(slot, root) in _known


def absent(slot: str, root: Path | None) -> bool:
    """This process asked the keychain for the slot and it answered that it
    has no such entry: gone from it, not merely out of reach (locked, or no
    keychain to ask), which raises instead."""
    with _lock:
        return account(slot, root) in _absent


def read(slot: str, root: Path | None) -> str | None:
    """The key, or None when the keychain has none. Raises KeychainError."""
    name = account(slot, root)
    try:
        value = _ask(lambda: _keyring().get_password(SERVICE, name))
    except KeychainError:
        raise
    except Exception as exc:  # noqa: BLE001 - keyring raises many kinds
        raise KeychainError(str(exc) or type(exc).__name__) from exc
    with _lock:
        _refused.clear()  # it answers: what it refused may be asked again
        if value is None:
            _absent.add(name)
        else:
            _known[name] = value
            _absent.discard(name)
    return value


def write(slot: str, root: Path | None, value: str) -> None:
    """Raises KeychainError. Nothing is sent when the keychain has it already,
    nor when it refused this very key this run and hasn't answered anything
    since (`try_again`): its refusal is raised again at once."""
    name = account(slot, root)
    with _lock:
        if _known.get(name) == value:
            return
        refused = _refused.get(name)
        if refused is not None and refused[0] == value:
            raise KeychainError(refused[1])
    try:
        _ask(lambda: _keyring().set_password(SERVICE, name, value))
    except Exception as exc:  # noqa: BLE001 - keyring raises many kinds
        why = str(exc) or type(exc).__name__
        with _lock:
            _refused[name] = (value, why)
        if isinstance(exc, KeychainError):
            raise
        raise KeychainError(why) from exc
    with _lock:
        _known[name] = value
        _absent.discard(name)
        _refused.pop(name, None)


def remove(slot: str, root: Path | None) -> None:
    """Best effort: a key left behind is harmless, a failed save is not."""
    name = account(slot, root)
    with _lock:
        _known.pop(name, None)
        _refused.pop(name, None)
    try:
        _ask(lambda: _keyring().delete_password(SERVICE, name))
    except Exception:  # noqa: BLE001, S110 - absent already, or unreachable
        pass


def try_again() -> None:
    """The author saved Settings: a write the keychain refused earlier this
    run is asked again at the next save, once."""
    with _lock:
        _refused.clear()


def forget() -> None:
    """Forget what this process knows (tests)."""
    with _lock:
        _known.clear()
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
