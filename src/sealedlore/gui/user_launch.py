"""What SealedLore opens for the user, in the user's own environment.

A link in their browser, a folder in their file manager, a video in their
player, a guide in their viewer: programs SealedLore only opens on the
user's behalf, not part of its own work. They get the environment as it was
before SealedLore sealed its own (no_telemetry.user_environment), so the
user's own settings, an OTEL_ one they made for their own tools among them,
stay theirs. What SealedLore runs for its own work (tor, the share reader,
Tinfoil's V3 verifier) keeps the sealed environment (no_telemetry).

On Linux and the BSDs it goes to xdg-open, started detached with that
environment, less what the AppImage set for SealedLore itself
(`launch_environment`): Qt's own opener would hand xdg-open the app's
sealed one. Where there is no xdg-open, and on Windows, whose opener
(ShellExecute) takes no environment, Qt's own opener is used, and what it
opens gets the sealed environment.
"""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Mapping
from pathlib import Path

from PySide6.QtCore import QProcess, QProcessEnvironment, QUrl
from PySide6.QtGui import QDesktopServices

from sealedlore import no_telemetry

# What the AppImage runtime sets, describing its own mount: nothing to the
# programs opened for the user (another AppImage started from one would
# misread them).
APPIMAGE_RUNTIME = ("APPIMAGE", "APPDIR", "ARGV0", "OWD", "APPIMAGE_EXTRACT_AND_RUN")
# Lists of folders AppRun may have put the mount's in (its X11 helper
# libraries lead LD_LIBRARY_PATH): those entries go, the user's stay.
FOLDER_LISTS = ("LD_LIBRARY_PATH", "PATH")
OPENS_WITH_XDG = ("linux", "freebsd", "openbsd", "netbsd")


def appimage_mount() -> str | None:
    """The AppImage's mount when SealedLore runs from one, else None."""
    mount = os.environ.get("APPDIR")
    if not mount or not _inside(sys.executable, mount):
        return None
    return mount


def _inside(value: str, mount: str) -> bool:
    root = mount.rstrip("/")
    return value == root or value.startswith(root + "/")


def launch_environment(
    base: Mapping[str, str] | None = None, mount: str | None = None
) -> dict[str, str]:
    """The environment for a program opened for the user: `base` (the user's
    own, no_telemetry.user_environment(), by default) less, from an AppImage
    (`mount`, appimage_mount() by default), the runtime's variables, any that
    point into the mount (AppRun's tor, samples, vocabulary, V3 verifier,
    certifi's bundle) and the mount's folders in FOLDER_LISTS."""
    env = dict(no_telemetry.user_environment() if base is None else base)
    mount = appimage_mount() if mount is None and base is None else mount
    if not mount:
        return env
    out: dict[str, str] = {}
    for name, value in env.items():
        if name in APPIMAGE_RUNTIME:
            continue
        if name in FOLDER_LISTS:
            kept = [p for p in value.split(os.pathsep) if p and not _inside(p, mount)]
            if kept:
                out[name] = os.pathsep.join(kept)
            continue
        if _inside(value, mount):
            continue
        out[name] = value
    return out


def open_for_user(url: QUrl) -> bool:
    """Open `url`, a link or a local file or folder, in the program the
    desktop opens it with, in the user's own environment (see the module's
    note). False when nothing could be started: the caller says where it is."""
    if sys.platform.startswith(OPENS_WITH_XDG):
        env = launch_environment()
        opener = shutil.which("xdg-open", path=env.get("PATH") or os.defpath)
        if opener is not None:
            if url.isLocalFile():
                target = str(Path(url.toLocalFile()))
            else:
                target = bytes(url.toEncoded()).decode("ascii")
            return _launch(opener, [target], env)
    return _open_with_qt(url)


def _launch(program: str, arguments: list[str], env: Mapping[str, str]) -> bool:
    """`program` started detached (never waited for), with `env` alone."""
    process = QProcess()
    process.setProgram(program)
    process.setArguments(arguments)
    environment = QProcessEnvironment()
    for name, value in env.items():
        environment.insert(name, value)
    process.setProcessEnvironment(environment)
    started = process.startDetached()
    return bool(started[0] if isinstance(started, tuple) else started)


def _open_with_qt(url: QUrl) -> bool:
    return bool(QDesktopServices.openUrl(url))
