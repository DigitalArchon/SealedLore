"""Files of the author's own choosing (an import, an export, a plot file and
the pictures beside it), on a disk or on a network share that may have gone.

A share that has gone doesn't answer: a read, a write, even a look at
whether a file is there waits until it does, and in the app's own process
nothing can end that wait, not even quitting. So which mount a path is on is
read from what the system answers itself, never from the share (`remote`:
/proc/self/mountinfo on Linux; on Windows a UNC path or a mapped network
drive; a link on this computer that leads to one is followed to it), and a
path on a network share (SMB, NFS, or FUSE: gvfs, sshfs, rclone, kio-fuse) is
read, written or looked at by a Python of its own (`_child`), which is ended
if it says nothing for SHARE_SECONDS (a share that is there answers in a
fraction of a second) or if the caller is cancelled (`cancel`), and is then
given END_SECONDS to go and not waited for after.
A path on this computer's own disks is read and written as it always was.
(DA Media Browser's core/disk.py and core/procs.py, Nov 2026.)
"""

from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from typing import BinaryIO

from sealedlore.no_telemetry import child_environment
from sealedlore.threads import BackgroundThread

# A share that hasn't answered in this long counts as gone.
SHARE_SECONDS = 10.0
# How long a remembered folder on a share is given before a file dialog
# starts somewhere else (`start_folder`): it is asked on the window's thread.
START_SECONDS = 1.0
# How long a Python ended for not answering is waited for before it is left.
END_SECONDS = 2.0
# How much moves through a pipe at a time.
_PIECE = 1 << 16
# What is written goes to the child in pieces, each after its length in four
# bytes, and this after the last (`sent`, in the child).
_ALL_SENT = bytes(4)
# The child's exit code when the system said the share can't be reached
# (Windows: the network path or name is gone), which its own words for it
# ("No such file or directory") said as a missing file.
_GONE = 4

# Filesystems that reach over the network, or through a program (FUSE) that
# may: a look at them can wait. fuseblk is a local disk through FUSE (NTFS).
_REMOTE = {
    "cifs",
    "smb3",
    "smbfs",
    "nfs",
    "nfs4",
    "9p",
    "ceph",
    "glusterfs",
    "afs",
    "davfs",
    "ncpfs",
    "autofs",
    "fuse",
    "sshfs",
}

# The child's work: standard library only, isolated (-I -S), so it starts in
# a few tens of milliseconds and runs nothing of ours.
_CHILD = r"""
import json, os, sys, time
op, path = sys.argv[1], sys.argv[2]
out = sys.stdout.buffer
# Windows' words for a share that has gone (the network path or name, the
# server, the connection): said as that, never as a missing file.
GONE = {51, 53, 54, 59, 64, 67, 121, 1222, 1231, 1232, 1236, 2250}
# A temp file of an earlier write this long untouched is a leftover.
STALE = 600
try:
    if op == "ask":
        found = [os.path.isdir(path), os.path.isdir(os.path.dirname(path)), os.path.isfile(path)]
        # A look at a file or folder is answered from the client's cache for
        # a while after a share has gone; the space left on it is asked of
        # the server itself (statvfs; Windows' GetDiskFreeSpaceEx), so a
        # share that has gone doesn't answer this, and the child is ended.
        if found[0] or found[1]:
            folder = path if found[0] else os.path.dirname(path)
            if hasattr(os, "statvfs"):
                os.statvfs(folder)
            else:
                import shutil
                shutil.disk_usage(folder)
        out.write(json.dumps(found).encode())
    elif op == "read":
        most = int(sys.argv[3])
        if len(sys.argv) > 4:
            # Only a file in this folder: a link in it may lead anywhere.
            base = os.path.normcase(os.path.realpath(sys.argv[4]))
            real = os.path.normcase(os.path.realpath(path))
            if not real.startswith(base.rstrip(os.sep) + os.sep):
                sys.exit(6)
        try:
            f = open(path, "rb")
        except FileNotFoundError as missing:
            # Windows' open() keeps only the C runtime's errno: a share Windows
            # has given up on comes back as a missing file, with no winerror.
            # Its stat carries the system's own error (53 and kin).
            if sys.platform == "win32":
                try:
                    os.stat(path)
                except OSError as exc:
                    if getattr(exc, "winerror", None) in GONE:
                        raise exc from None
            raise missing
        with f:
            got = 0
            while True:
                piece = f.read(65536)
                if not piece:
                    break
                got += len(piece)
                if most >= 0 and got > most:
                    sys.stderr.write("too big"); sys.exit(3)
                out.write(piece); out.flush()
    elif op == "list":
        out.write(json.dumps(os.listdir(path)).encode())
    elif op == "write":
        folder = os.path.dirname(path) or "."
        os.makedirs(folder, exist_ok=True)
        own = "." + os.path.basename(path) + "."
        # What an earlier write of this file left when it was ended (a share
        # that went): its temp file, not touched for STALE seconds.
        for name in os.listdir(folder):
            middle = name[len(own):-4]
            if name.startswith(own) and name.endswith(".tmp") and middle.isdigit():
                try:
                    if time.time() - os.stat(os.path.join(folder, name)).st_mtime > STALE:
                        os.unlink(os.path.join(folder, name))
                except OSError:
                    pass
        tmp = os.path.join(folder, own + str(os.getpid()) + ".tmp")
        source = sys.stdin.buffer
        def sent(count):
            # The app gone (killed, crashed) closes the pipe, which looks just
            # as a pipe closed after the last of it does: only its own mark for
            # the end (an empty piece) says that all of the file has come.
            # Taken for the end, half a file took the good one's place.
            data = source.read(count)
            if len(data) < count:
                sys.stderr.write("it stopped before all of it had come"); sys.exit(5)
            return data
        try:
            with open(tmp, "wb") as f:
                unsaid = 0
                while True:
                    left = int.from_bytes(sent(4), "big")
                    if not left:
                        break
                    while left:
                        piece = sent(min(left, 65536))
                        left -= len(piece)
                        f.write(piece)
                        unsaid += len(piece)
                        if unsaid >= 65536:
                            unsaid = 0
                            out.write(b"."); out.flush()
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        out.write(b"!")
except OSError as exc:
    if getattr(exc, "winerror", None) in GONE:
        sys.stderr.write("gone"); sys.exit(4)
    sys.stderr.write(exc.strerror or str(exc)); sys.exit(2)
"""


class ShareGone(OSError):
    """The path's share didn't answer in SHARE_SECONDS, or (`said`) the system
    said it can't be reached."""

    def __init__(self, path: str | os.PathLike[str], *, said: bool = False) -> None:
        name = Path(path).name or str(path)
        super().__init__(
            f"{name} is on a network share that isn't answering: the system says it can't be "
            "reached"
            if said
            else f"{name} didn't answer in {SHARE_SECONDS:g} seconds: it is on a network share "
            "that may have gone"
        )


class Outside(OSError):
    """A link leads the file out of the folder it was to be read from."""


class Cancelled(Exception):
    """The caller gave up (Cancel) before the share answered."""


def _unescape(field: str) -> str:
    # mountinfo writes a space, tab, newline and backslash as octal escapes.
    return (
        field.replace("\\040", " ")
        .replace("\\011", "\t")
        .replace("\\012", "\n")
        .replace("\\134", "\\")
    )


def _mounts(text: str) -> list[tuple[str, str]]:
    """(mount point, filesystem type) for each line of a mountinfo."""
    found = []
    for line in text.splitlines():
        fields = line.split(" ")
        try:
            dash = fields.index("-")
        except ValueError:
            continue
        if len(fields) > dash + 1 and len(fields) > 4:
            found.append((_unescape(fields[4]), fields[dash + 1]))
    return found


def _remote_on_windows(path: str) -> bool:
    """A UNC path (\\\\server\\share, \\\\?\\UNC\\…) or a drive Windows says is a
    network one. Asked of Windows, never of the share."""
    import ntpath  # noqa: PLC0415 - Windows' own rules, wherever this is asked

    full = os.path.abspath(path) if sys.platform == "win32" else ntpath.normpath(path)
    if full.startswith("\\\\?\\") and full[5:6] == ":":
        full = full[4:]  # "\\\\?\\Z:\\…", as a link's target is given: a drive's path
    if full.startswith(("\\\\", "//")) and not full.startswith(("\\\\?\\", "\\\\.\\")):
        return True
    if full.upper().startswith("\\\\?\\UNC\\"):
        return True
    drive = ntpath.splitdrive(full)[0]
    if len(drive) != 2 or drive[1] != ":":
        return False
    try:
        import ctypes  # noqa: PLC0415 - Windows only

        drive_remote = 4
        return ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") == drive_remote
    except Exception:  # noqa: BLE001 - unknown: taken as this computer's own
        return False


# The kernel's mount table, read again after this long: a picture list asks
# for each of its files.
_TABLE_SECONDS = 2.0
_table: tuple[float, str] | None = None


def _mount_table() -> str | None:
    global _table
    now = time.monotonic()
    if _table is not None and now - _table[0] < _TABLE_SECONDS:
        return _table[1]
    try:
        with open("/proc/self/mountinfo", encoding="utf-8", errors="replace") as handle:
            text = handle.read()
    except OSError:
        return None
    _table = (now, text)
    return text


def remote(path: str | os.PathLike[str], mountinfo: str | None = None) -> bool:
    """Whether `path` is on a network share (or a FUSE one), itself or
    through a link: by the mount it is under, read from the system's own
    table, never from the share."""
    if sys.platform == "win32":
        if _remote_on_windows(str(path)):
            return True
        # Windows takes ".." away by the words alone, before any link.
        return _leads_away(os.path.abspath(path), _remote_on_windows)
    if mountinfo is None:
        mountinfo = _mount_table()
        if mountinfo is None:
            return False
    mounts = _mounts(mountinfo)

    def away(full: str) -> bool:
        best, kind = "", ""
        for point, fstype in mounts:
            if len(point) >= len(best) and (
                full == point or full.startswith(point.rstrip("/") + "/")
            ):
                best, kind = point, fstype
        family = kind.split(".", 1)[0]
        return kind != "fuseblk" and (kind in _REMOTE or family in _REMOTE)

    return _leads_away(str(path), away)


# As many links as the system itself follows in one path.
_LINKS_MOST = 40


def _leads_away(
    path: str,
    away: Callable[[str], bool],
    readlink: Callable[[str], str] = os.readlink,
    names: ModuleType = os.path,
) -> bool:
    """Whether `path` is under a place `away` names (a network mount), the
    links in it followed: "~/NAS" is often a link to one, and by its own name
    it is in the home folder. Followed a part at a time and `away` asked of
    each before its link is read, so nothing under such a place is ever
    looked at: only links on this computer's own disks are. `names`: how
    paths are written (Windows' own, wherever this is tested)."""
    drive, rest = names.splitdrive(path if names.isabs(path) else names.abspath(path))
    here, parts = drive + names.sep, _parts(rest, names)
    links = 0
    while True:
        if away(here):
            return True
        if not parts:
            return False
        part = parts.pop(0)
        if part == names.pardir:
            here = names.dirname(here)  # no link in it: they are followed already
            continue
        step = names.join(here, part)
        if away(step):
            return True
        try:
            target = readlink(step)
        except (OSError, ValueError):
            here = step  # no link, or nothing there
            continue
        links += 1
        if links > _LINKS_MOST:
            return False  # a loop: it leads nowhere
        drive, rest = names.splitdrive(target)
        if drive or rest.startswith(("/", names.sep)):
            here = (drive or names.splitdrive(here)[0]) + names.sep
        parts = _parts(rest, names) + parts


def _parts(path: str, names: ModuleType) -> list[str]:
    plain = path.replace(names.altsep, names.sep) if names.altsep else path
    return [part for part in plain.split(names.sep) if part and part != names.curdir]


def _environment() -> dict[str, str]:
    """The child's environment: nothing of the app's (it is isolated), but
    what Windows needs to start a Python at all, with telemetry's off
    switches beside it (no_telemetry; empty stays empty)."""
    if sys.platform != "win32":
        return {}
    kept = {name: os.environ[name] for name in ("SYSTEMROOT", "SystemRoot") if name in os.environ}
    return child_environment(kept)


def _sent(piece: bytes) -> bytes:
    """A piece of a file as the child writing it reads one: never empty,
    which is the end's mark (`_ALL_SENT`)."""
    return len(piece).to_bytes(4, "big") + piece


def _end(proc: subprocess.Popen) -> None:
    """Kill `proc` and wait END_SECONDS at most: one waiting on a share that
    has gone can't go until the share answers, and is left (Popen reaps it
    when it does)."""
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.wait(END_SECONDS)
    except subprocess.TimeoutExpired:
        pass


def _child(
    op: str,
    path: str | os.PathLike[str],
    *extra: str,
    data: bytes | None = None,
    source: str | os.PathLike[str] | None = None,
    cancel: threading.Event | None = None,
    seconds: float | None = None,
) -> bytes:
    """What the child doing `op` on `path` printed. Raises ShareGone when it
    said nothing for `seconds` (SHARE_SECONDS), Cancelled when `cancel` was
    set, OSError with its words when it failed."""
    seconds = SHARE_SECONDS if seconds is None else seconds
    proc = subprocess.Popen(
        [sys.executable, "-I", "-S", "-c", _CHILD, op, str(path), *extra],
        stdin=subprocess.PIPE if data is not None or source is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=_environment(),
    )
    heard = [time.monotonic()]
    pieces: list[bytes] = []
    unread: list[OSError] = []
    done = threading.Event()

    def listen() -> None:
        try:
            while True:
                piece = proc.stdout.read1(_PIECE)  # type: ignore[union-attr]
                if not piece:
                    return
                pieces.append(piece)
                heard[0] = time.monotonic()
        except (OSError, ValueError):
            return
        finally:
            done.set()

    def pieces_of() -> Iterator[bytes]:
        if source is None:
            assert data is not None
            for start in range(0, len(data), _PIECE):
                yield data[start : start + _PIECE]
            return
        try:
            with open(source, "rb") as handle:
                while piece := handle.read(_PIECE):
                    yield piece
        except OSError as exc:
            # Said as what it is; the end is never marked, so the child
            # leaves what stands at `path` as it was.
            unread.append(exc)
            raise

    def speak() -> None:
        try:
            for piece in pieces_of():
                proc.stdin.write(_sent(piece))  # type: ignore[union-attr]
                heard[0] = time.monotonic()
            proc.stdin.write(_ALL_SENT)  # type: ignore[union-attr]
            proc.stdin.close()  # type: ignore[union-attr]
        except (OSError, ValueError):
            # The child went first (it refused, or was ended): this thread is the
            # pipe's only writer, so it closes it here. Left open with unsent
            # bytes, the collector closed it later and printed a BrokenPipeError.
            _close_quietly(proc.stdin)

    BackgroundThread(target=listen, name="share-read").start()
    if data is not None or source is not None:
        BackgroundThread(target=speak, name="share-write").start()
    while not done.wait(0.05):
        if cancel is not None and cancel.is_set():
            _end(proc)
            raise Cancelled()
        if time.monotonic() - heard[0] > seconds:
            _end(proc)
            raise ShareGone(path)
    try:
        proc.wait(END_SECONDS)
    except subprocess.TimeoutExpired:
        _end(proc)
        raise ShareGone(path) from None
    # The child has ended and its output has been read to the end: its pipes
    # are closed here (never while a reader may still be blocked on one: a
    # child let go of above keeps its pipes until it ends on its own).
    said = ""
    try:
        if proc.returncode != 0 and proc.stderr is not None:
            said = proc.stderr.read(400).decode("utf-8", "replace")
    finally:
        for pipe in (proc.stdout, proc.stderr):
            _close_quietly(pipe)
    if proc.returncode != 0:
        if unread:
            raise unread[0]
        if proc.returncode == 3:
            raise OSError(f"{Path(path).name} is larger than any file of its kind")
        if proc.returncode == 6:
            raise Outside(f"{Path(path).name} is a link that leads out of its folder")
        if proc.returncode == _GONE:
            raise ShareGone(path, said=True)
        raise OSError(said or f"{Path(path).name} couldn't be reached")
    return b"".join(pieces)


def _close_quietly(pipe) -> None:
    """Close one of a child's pipes; one whose other end has gone may still
    say so (a writer's unsent bytes), which changes nothing here."""
    if pipe is None:
        return
    try:
        pipe.close()
    except (OSError, ValueError):
        pass


def ask(path: str | os.PathLike[str], timeout: float) -> tuple[bool, bool, bool] | None:
    """(whether `path` is a folder, whether its parent is, whether it is a
    file), asked without waiting on the share; None when it didn't answer in
    `timeout` seconds."""
    try:
        from sealedlore.storage.atomic import outside_json  # noqa: PLC0415

        is_dir, parent_is_dir, is_file = outside_json(_child("ask", path, seconds=timeout))
    except (OSError, ValueError, Cancelled):
        return None
    return bool(is_dir), bool(parent_is_dir), bool(is_file)


def start_folder(folder: str | os.PathLike[str] | None) -> str:
    """Where a file dialog that would start in `folder` starts. The dialog
    looks at its start folder as it opens, on the window's thread: one on a
    share that has gone (a folder remembered from before) froze the window.
    So one on a network share is asked first (`ask`), and if it doesn't
    answer in START_SECONDS, or isn't a folder, the dialog starts in the home
    folder instead. A folder on this computer's own disks is left as it is."""
    folder = str(folder or "")
    if not folder or not remote(folder):
        return folder
    found = ask(folder, START_SECONDS)
    if found is None or not found[0]:
        return str(Path.home())
    return folder


def read_bytes(
    path: str | os.PathLike[str],
    *,
    cancel: threading.Event | None = None,
    limit: int | None = None,
    within: str | os.PathLike[str] | None = None,
) -> bytes:
    """The file's bytes; one on a network share read by a Python of its own
    (see the module's note). `limit`: refused (OSError) past this many bytes.
    `within`: one on a share is read only if it is in this folder once its
    links are followed (Outside), which that Python looks at; one on this
    computer the caller has looked at itself."""
    if not remote(path):
        if limit is None:
            return Path(path).read_bytes()
        with Path(path).open("rb") as handle:
            data = handle.read(limit + 1)  # one past it, never all of a huge file
        if len(data) > limit:
            raise OSError(f"{Path(path).name} is larger than any file of its kind")
        return data
    only = () if within is None else (str(within),)
    return _child("read", path, str(-1 if limit is None else limit), *only, cancel=cancel)


def write_bytes(
    path: str | os.PathLike[str],
    data: bytes | None = None,
    *,
    source: str | os.PathLike[str] | None = None,
    cancel: threading.Event | None = None,
) -> None:
    """`data`, or the file at `source` (on this computer), swapped in at
    `path` whole: a temp file beside it, flushed, then renamed; on a network
    share by a Python of its own. Nothing, from a thread let go of
    (`threads.let_go_of`): what it would still save isn't."""
    from sealedlore.threads import let_go_here  # noqa: PLC0415

    if let_go_here():
        return
    target = Path(path)
    if not remote(target):
        tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            if source is not None:
                import shutil  # noqa: PLC0415

                shutil.copyfile(source, tmp)
            else:
                tmp.write_bytes(data or b"")
            os.replace(tmp, target)
        finally:
            tmp.unlink(missing_ok=True)
        return
    if source is None and data is None:
        data = b""
    said = _child("write", target, data=data, source=source, cancel=cancel)
    if not said.endswith(b"!"):
        raise OSError(f"{target.name} wasn't written whole")


def names_in(folder: str | os.PathLike[str], *, cancel: threading.Event | None = None) -> list[str]:
    """The names in a folder on a network share, asked by a Python of its own
    (ShareGone, Cancelled or OSError, as `read_bytes` raises)."""
    from sealedlore.storage.atomic import outside_json  # noqa: PLC0415

    found = outside_json(_child("list", folder, cancel=cancel))
    return [str(name) for name in found] if isinstance(found, list) else []


def is_file(path: str | os.PathLike[str], timeout: float = START_SECONDS) -> bool:
    """Whether `path` is a file: on a network share asked as `ask` asks, and
    False when it doesn't answer in `timeout`."""
    if not remote(path):
        return Path(path).is_file()
    found = ask(path, timeout)
    return found is not None and found[2]


class _Pipe:
    """What `writing` yields: bytes for the child to write, handed through a
    few pieces' room to a thread of its own that puts them into the pipe.
    A write into the pipe waits while the child doesn't read, and an ended
    child doesn't always close it: on Windows a venv's python.exe is a
    launcher that runs the real Python as a process of its own, which keeps
    the pipe open, waiting on the share, after the launcher is ended (a
    backup to a share cut a moment before said so after 20 seconds, not ten:
    Windows 11 lab, Nov 29 2026). So a write here waits only while `why` is
    empty, and the thread left in the pipe is let go of. The thread ends once
    `over` is set (`writing` is done, however it ended) with nothing left to
    hand on."""

    _ROOM = 4

    def __init__(
        self,
        proc: subprocess.Popen,
        heard: list[float],
        why: list[BaseException],
        over: threading.Event,
    ) -> None:
        self._proc = proc
        self._heard = heard
        self._why = why
        self._over = over
        self._pieces: queue.Queue[bytes | None] = queue.Queue(self._ROOM)
        self._failed: list[BaseException] = []
        BackgroundThread(target=self._feed, name="share-feed").start()

    def _feed(self) -> None:
        try:
            while True:
                try:
                    piece = self._pieces.get(timeout=0.05)
                except queue.Empty:
                    if self._over.is_set() or self._why:
                        return
                    continue
                if piece is None:
                    break
                self._proc.stdin.write(_sent(piece))  # type: ignore[union-attr]
                self._heard[0] = time.monotonic()
            self._proc.stdin.write(_ALL_SENT)  # type: ignore[union-attr]
            self._proc.stdin.close()  # type: ignore[union-attr]
        except (OSError, ValueError) as exc:
            self._failed.append(exc)
            # This thread is the pipe's only writer: closed here, not left with
            # unsent bytes for the collector (a BrokenPipeError printed then).
            _close_quietly(self._proc.stdin)

    def _put(self, piece: bytes | None) -> None:
        while True:
            if self._why:
                raise self._why[0]
            if self._failed:
                raise self._failed[0]
            try:
                self._pieces.put(piece, timeout=0.05)
                return
            except queue.Full:
                continue

    def write(self, data: bytes) -> int:
        if data:  # an empty piece is the end's mark
            self._put(bytes(data))
        return len(data)

    def flush(self) -> None:
        """Nothing is held here to flush (a zip being written asks)."""

    def finish(self) -> None:
        """All of it handed on: the end is marked and the pipe closed once it
        is in."""
        self._put(None)


@contextmanager
def writing(
    path: str | os.PathLike[str], *, cancel: threading.Event | None = None
) -> Iterator[BinaryIO]:
    """A file on a network share written a piece at a time by a Python of
    its own, and swapped in whole once the block ends (as `atomic.atomic_stream`
    writes one here): the child is ended if it takes nothing for
    SHARE_SECONDS (ShareGone) or on `cancel` (Cancelled), and an error in the
    block leaves `path` as it was."""
    proc = subprocess.Popen(
        [sys.executable, "-I", "-S", "-c", _CHILD, "write", str(path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=_environment(),
    )
    heard = [time.monotonic()]
    said: list[bytes] = []
    ended = threading.Event()  # the child said all it will
    over = threading.Event()  # the block, and the wait after it, are done
    why: list[BaseException] = []

    def listen() -> None:
        try:
            while piece := proc.stdout.read1(_PIECE):  # type: ignore[union-attr]
                said.append(piece)
                heard[0] = time.monotonic()
        except (OSError, ValueError):
            pass
        finally:
            ended.set()

    def watch() -> None:
        while not over.wait(0.05):
            if cancel is not None and cancel.is_set():
                why.append(Cancelled())
            elif time.monotonic() - heard[0] > SHARE_SECONDS:
                why.append(ShareGone(path))
            else:
                continue
            _end(proc)
            return

    BackgroundThread(target=listen, name="share-read").start()
    BackgroundThread(target=watch, name="share-watch").start()
    try:
        try:
            pipe = _Pipe(proc, heard, why, over)
            yield pipe  # type: ignore[misc]
            pipe.finish()
        except BaseException:
            _end(proc)
            raise
        while not ended.wait(0.05):
            if why:
                break
        if not why:
            try:
                proc.wait(END_SECONDS)
            except subprocess.TimeoutExpired:
                _end(proc)
                why.append(ShareGone(path))
    except OSError as exc:
        if why and exc is not why[0]:
            raise why[0] from exc
        raise
    finally:
        over.set()
    if why:
        raise why[0]
    # The child has ended (waited for above) and said all it will: its pipes are
    # closed here. One given up on above keeps them until it ends on its own.
    whole = proc.returncode == 0 and b"".join(said).endswith(b"!")
    words = ""
    try:
        if not whole and proc.returncode != _GONE and proc.stderr is not None:
            words = proc.stderr.read(400).decode("utf-8", "replace")
    finally:
        for pipe in (proc.stdout, proc.stderr):
            _close_quietly(pipe)
    if proc.returncode == _GONE:
        raise ShareGone(path, said=True)
    if not whole:
        raise OSError(words or f"{Path(path).name} wasn't written whole")
