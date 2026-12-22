"""What SealedLore opens for the user (a link in their browser, a folder in
their file manager, a video in their player, a guide in their viewer) gets
the user's own environment, as it was before the app sealed its own; what it
runs for its own work (tor, the share reader, Tinfoil's V3 verifier) keeps
the sealed one (gui/user_launch.py, no_telemetry.user_environment)."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QUrl  # noqa: E402

from sealedlore import no_telemetry  # noqa: E402
from sealedlore.gui import user_launch  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
GUI = ROOT / "src" / "sealedlore" / "gui"
OFF = {name: value for name, (value, _why) in no_telemetry.OFF.items()}
USERS_OWN = {
    "OTEL_EXPORTER_OTLP_ENDPOINT": "https://collector.example:4318",
    "OTEL_SERVICE_NAME": "my-own-tools",
}


def _fake_xdg_open(folder: Path, seen: Path) -> None:
    """An xdg-open that writes down what it was started with, whole."""
    folder.mkdir(parents=True, exist_ok=True)
    script = folder / "xdg-open"
    script.write_text(
        f"#!{sys.executable}\n"
        + textwrap.dedent(
            f"""
            import json, os, sys
            out = {str(seen)!r}
            with open(out + ".tmp", "w") as f:
                json.dump({{"args": sys.argv[1:], "env": dict(os.environ)}}, f)
            os.replace(out + ".tmp", out)
            """
        ),
        encoding="utf-8",
    )
    script.chmod(0o755)


def _wait_for(path: Path, seconds: float = 20.0) -> dict:
    deadline = time.monotonic() + seconds
    while not path.exists():
        assert time.monotonic() < deadline, f"{path} never came"
        time.sleep(0.05)
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="xdg-open is Linux's")
def test_the_users_own_settings_reach_what_is_opened_for_them_and_never_the_apps_own_work(
    tmp_path,
):
    """SealedLore started with an OTEL_ setting of the user's own (for their
    own tools): the browser it opens a link in gets it, and none of the app's
    off switches; SealedLore itself, and tor, the share reader and the V3
    verifier it runs, have neither the setting nor anything but the sealed
    environment."""
    seen = tmp_path / "seen.json"
    _fake_xdg_open(tmp_path / "bin", seen)
    code = textwrap.dedent(
        """
        import sealedlore
        import json, os
        from pathlib import Path
        from PySide6.QtCore import QCoreApplication, QUrl
        app = QCoreApplication([])
        from sealedlore.gui import user_launch
        from sealedlore.phone.torrc import tor_environment
        from sealedlore.providers.tinfoil_direct import _runner_environment
        from sealedlore.storage.disk import _environment
        assert user_launch.open_for_user(QUrl("https://example.org/a?b=c"))
        print(json.dumps({"own": dict(os.environ), "tor": tor_environment(Path("/x/tor")),
                          "reader": _environment(), "verifier": _runner_environment()}))
        """
    )
    env = {
        **USERS_OWN,
        "PATH": str(tmp_path / "bin"),
        "HOME": str(tmp_path),
        "LC_ALL": "C.UTF-8",
        "PYTHONPATH": str(ROOT / "src"),
        "QT_QPA_PLATFORM": "offscreen",
        "PYTHON_KEYRING_BACKEND": "keyring.backends.fail.Keyring",
    }
    out = subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert out.returncode == 0, out.stdout + out.stderr
    app = json.loads(out.stdout.splitlines()[-1])
    opened = _wait_for(seen)
    assert opened["args"] == ["https://example.org/a?b=c"]
    assert {name: opened["env"].get(name) for name in USERS_OWN} == USERS_OWN
    assert not [name for name in OFF if name in opened["env"]]
    for sealed in (app["own"], app["tor"]):
        assert not [name for name in USERS_OWN if name in sealed]
        assert {name: sealed.get(name) for name in OFF} == OFF
    assert app["reader"] == {} and app["verifier"] == {}


def test_from_an_appimage_what_it_set_for_itself_stays_behind():
    """The runtime's variables, AppRun's paths into the mount (tor, the
    samples, the vocabulary, the V3 verifier, certifi's bundle) and its X11
    helpers at the head of LD_LIBRARY_PATH go; the user's own stay, an OTEL_
    one included, and so do AppRun's picks among the host's own files."""
    mount = "/tmp/.mount_SealedXYZ"
    users = {
        **USERS_OWN,
        "APPIMAGE": "/home/me/Apps/SealedLore.AppImage",
        "APPDIR": mount,
        "ARGV0": "./SealedLore.AppImage",
        "OWD": "/home/me",
        "LD_LIBRARY_PATH": f"{mount}/usr/lib/x11{os.pathsep}/opt/mine/lib",
        "PATH": f"/usr/local/bin{os.pathsep}/usr/bin",
        "SEALEDLORE_TOR": f"{mount}/usr/lib/tor/tor",
        "SEALEDLORE_TINFOIL_V3": f"{mount}/usr/lib/tinfoil-v3",
        "TIKTOKEN_CACHE_DIR": f"{mount}/usr/share/sealedlore/tiktoken",
        "SSL_CERT_FILE": "/etc/ssl/certs/ca-certificates.crt",
        "HOME": "/home/me",
        "MOUNTAIN": f"{mount}x",
    }
    env = user_launch.launch_environment(users, mount)
    assert env == {
        **USERS_OWN,
        "LD_LIBRARY_PATH": "/opt/mine/lib",
        "PATH": f"/usr/local/bin{os.pathsep}/usr/bin",
        "SSL_CERT_FILE": "/etc/ssl/certs/ca-certificates.crt",
        "HOME": "/home/me",
        "MOUNTAIN": f"{mount}x",
    }
    only_ours = dict(users, LD_LIBRARY_PATH=f"{mount}/usr/lib/x11")
    assert "LD_LIBRARY_PATH" not in user_launch.launch_environment(only_ours, mount)
    assert user_launch.launch_environment(users, None) == users  # not from an AppImage


def test_it_goes_to_xdg_open_with_the_users_environment(tmp_path, monkeypatch):
    _fake_xdg_open(tmp_path / "bin", tmp_path / "unused.json")
    monkeypatch.setattr(sys, "platform", "linux")
    users = {**USERS_OWN, "PATH": str(tmp_path / "bin"), "HOME": str(tmp_path)}
    monkeypatch.setattr(no_telemetry, "_BEFORE", users)
    started: list[tuple] = []
    monkeypatch.setattr(user_launch, "_launch", lambda *call: started.append(call) or True)
    folder = tmp_path / "a story's folder"
    assert user_launch.open_for_user(QUrl.fromLocalFile(str(folder)))
    assert user_launch.open_for_user(QUrl("https://example.org/a b?x=é"))
    opener = str(tmp_path / "bin" / "xdg-open")
    assert started == [
        (opener, [str(folder)], users),
        (opener, ["https://example.org/a%20b?x=%C3%A9"], users),
    ]


@pytest.mark.parametrize("platform, has_opener", [("win32", True), ("linux", False)])
def test_without_xdg_open_and_on_windows_qt_opens_it(tmp_path, monkeypatch, platform, has_opener):
    """Windows' opener takes no environment, and a desktop with no xdg-open
    has Qt's own ways: Qt's opener, as before."""
    if has_opener:
        _fake_xdg_open(tmp_path / "bin", tmp_path / "unused.json")
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(no_telemetry, "_BEFORE", {"PATH": str(tmp_path / "bin")})
    started: list = []
    monkeypatch.setattr(user_launch, "_launch", lambda *call: started.append(call) or True)
    monkeypatch.setattr(user_launch, "_open_with_qt", lambda url: started.append(url) or True)
    url = QUrl("https://example.org/")
    assert user_launch.open_for_user(url) and started == [url]


def test_everything_opened_for_the_user_goes_through_it():
    """Qt's own opener, called anywhere else or by a label's own links, would
    hand the app's sealed environment to the user's programs."""
    for path in sorted(GUI.glob("*.py")):
        if path.name == "user_launch.py":
            continue
        text = path.read_text(encoding="utf-8")
        assert "QDesktopServices" not in text, path.name
        assert not re.search(r"setOpenExternalLinks\(\s*True", text), path.name
    assert os.path.basename(user_launch.__file__) == "user_launch.py"
