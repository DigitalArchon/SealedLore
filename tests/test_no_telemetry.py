"""No telemetry, and nothing that can turn it on (no_telemetry.py: the module
every DA app carries byte for byte, SealedLore's the canonical copy). What
seal() takes out of the environment and sets, what makes the app refuse to
start, the environments built by hand for the programs it starts, the headers
on its requests, the packages no lock and no AppImage may hold, and the app
run end to end in an environment that asks for all of it."""

from __future__ import annotations

import ast
import hashlib
import os
import re
import subprocess
import sys
import textwrap
import tomllib
import types
from pathlib import Path

import httpx
import pytest

from sealedlore import no_telemetry

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "sealedlore"
MODULE = SRC / "no_telemetry.py"
APPIMAGE = ROOT / "packaging" / "appimage"
BUILD = (APPIMAGE / "build.sh").read_text(encoding="utf-8")

# The module's bytes, as settled in DA Vibe Manager's 841bdc0 (Dec 22 2026:
# what the app opens for the user gets the user's environment). Every DA
# app's copy is held to these: a change here is a change for all of them,
# and this moves with it.
SHA256 = "36f9167af4707e055e3990846c67b103e9832029a1f3b92d18af9cd75ed797be"

# Every family of switch, as a user's (or an attacker's) environment might hold it.
HOSTILE = {
    "OTEL_EXPORTER_OTLP_ENDPOINT": "http://collector.example:4318",
    "OTEL_TRACES_EXPORTER": "otlp",
    "OTEL_SDK_DISABLED": "false",
    "OTEL_PYTHON_TRACER_PROVIDER": "sdk_tracer_provider",
    "FASTAPI_OTEL_AUTO_CONFIGURE": "true",
    "SENTRY_DSN": "https://key@sentry.example/1",
    "SENTRY_TRACES_SAMPLE_RATE": "1.0",
    "LOGFIRE_TOKEN": "x",
    "DD_TRACE_ENABLED": "true",
    "NEW_RELIC_LICENSE_KEY": "x",
    "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
    "DO_NOT_TRACK": "0",
    "HF_HUB_DISABLE_TELEMETRY": "0",
    "PYDANTIC_DISABLE_PLUGINS": "",
    "ANTHROPIC_OPEN_TELEMETRY": "true",
    "ANTHROPIC_OPEN_TELEMETRY_TRACES_CONTENT_MODE": "content",
    "SSLKEYLOGFILE": "/tmp/keys.log",
    "NODE_OPTIONS": "--require dd-trace/init",
    "PYTHONPATH": "/opt/otel/opentelemetry/instrumentation/auto_instrumentation",
}
OFF = {name: value for name, (value, _why) in no_telemetry.OFF.items()}


def _bare(home: Path) -> dict[str, str]:
    """The least environment a Python started here runs and finds a home in.
    On Windows that takes where Windows is (SYSTEMROOT: without it its
    sockets don't load) and the profile's folders (Path.home() reads
    USERPROFILE, the data folder LOCALAPPDATA)."""
    env = {
        "PATH": "",
        "HOME": str(home),
        "LC_ALL": "C.UTF-8",
        "PYTHON_KEYRING_BACKEND": "keyring.backends.fail.Keyring",
    }
    if sys.platform == "win32":
        env.update(
            SYSTEMROOT=os.environ["SYSTEMROOT"],
            USERPROFILE=str(home),
            LOCALAPPDATA=str(home / "local"),
        )
    return env


# ---------------------------------------------------------------- the module itself


def test_the_module_is_the_shared_copy_byte_for_byte():
    """Copied, not rewritten: the DA apps' tests hold theirs to the same bytes,
    as git keeps them (a Windows checkout may end its lines in CRLF)."""
    kept = MODULE.read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(kept).hexdigest() == SHA256


def test_the_module_imports_only_the_standard_library_at_module_level():
    """It runs first, before anything else is imported: nothing it imports may
    be telemetry's way in."""
    tree = ast.parse(MODULE.read_text(encoding="utf-8"))
    names = [a.name for node in tree.body if isinstance(node, ast.Import) for a in node.names]
    names += [
        node.module
        for node in tree.body
        if isinstance(node, ast.ImportFrom) and node.module != "__future__"
    ]
    assert names and all(name.split(".")[0] in sys.stdlib_module_names for name in names), names


def test_the_module_names_no_app_of_its_own():
    text = MODULE.read_text(encoding="utf-8")
    assert not re.search(
        r"(?i)sealedlore|davibemanager|vibe manager|datoolkit|da assistant|private coder|"
        r"media browser|privacy kit",
        text,
    )


def test_every_entry_point_seals_before_anything_else_is_imported():
    """The window and the command line, installed (`sealedlore-gui`,
    `sealedlore`, on Windows too) or from the AppImage (AppRun's `python -m`),
    all start inside the package, so its first statements run first: the seal,
    before its other modules and the third-party ones they load."""
    tree = ast.parse((SRC / "__init__.py").read_text(encoding="utf-8"))
    body = [
        node
        for node in tree.body
        if not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant))
    ]
    assert ast.unparse(body[0]) == "from . import no_telemetry"
    assert ast.unparse(body[1]) == "no_telemetry.seal()"
    scripts = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    targets = [*scripts["scripts"].values(), *scripts.get("gui-scripts", {}).values()]
    assert targets and all(target.startswith("sealedlore.") for target in targets), targets
    started = re.findall(r"-m (\S+)", (APPIMAGE / "AppRun").read_text(encoding="utf-8"))
    assert started == ["sealedlore.cli", "sealedlore.gui.app"]


def test_a_hand_built_environment_keeps_what_it_needs_and_loses_every_switch():
    env = no_telemetry.child_environment(
        {**HOSTILE, "PATH": "/usr/bin", "HOME": "/home/u", "OTELLO": "the play"}
    )
    assert env["PATH"] == "/usr/bin" and env["HOME"] == "/home/u" and env["OTELLO"] == "the play"
    switched = ("OTEL_EXPORTER", "OTEL_PYTHON", "FASTAPI_OTEL", "SENTRY_", "LOGFIRE_", "DD_")
    assert not [name for name in env if name.startswith((*switched, "NEW_RELIC_"))]
    for name in ("CLAUDE_CODE_ENABLE_TELEMETRY", "NODE_OPTIONS", "PYTHONPATH", "SSLKEYLOGFILE"):
        assert name not in env
    assert {name: env[name] for name in OFF} == OFF
    assert env["OTEL_SDK_DISABLED"] == "true" and env["DO_NOT_TRACK"] == "1"  # set back to off
    kept = no_telemetry.child_environment({"PYTHONPATH": "/srv/app"})
    assert kept["PYTHONPATH"] == "/srv/app"


def test_an_environment_given_nothing_on_purpose_stays_empty():
    assert no_telemetry.child_environment({}) == {}


def test_every_switch_and_off_switch_says_why():
    assert all(why.strip() for why in no_telemetry.SWITCHES.values())
    assert all(value and why.strip() for value, why in no_telemetry.OFF.values())


def test_the_process_is_sealed_and_says_what_would_be_wrong(monkeypatch):
    """This test run imported the app, so its environment is sealed: nothing
    to say. A switch put back is named."""
    assert no_telemetry.problems() == []
    monkeypatch.setenv("SENTRY_DSN", "https://key@sentry.example/1")
    monkeypatch.setenv("DO_NOT_TRACK", "0")
    found = no_telemetry.problems()
    assert any(p.startswith("SENTRY_DSN is set") for p in found)
    assert any(p.startswith("DO_NOT_TRACK isn't 1") for p in found)


def test_a_distributions_crash_reporter_gives_way_to_pythons_own_hook(monkeypatch):
    """Ubuntu's Python installs apport's exception hook (Fedora's, ABRT's)
    through its sitecustomize, and whoopsie can upload what apport writes:
    named while it is there, and seal() puts Python's own hook back.
    SealedLore installs none of its own."""

    def apport_excepthook(kind, value, trace):
        pass

    apport_excepthook.__module__ = "apport_python_hook"
    monkeypatch.setattr(sys, "excepthook", apport_excepthook)
    assert no_telemetry.problems() == [
        "a distribution's crash reporter is Python's exception hook: apport_python_hook"
    ]
    no_telemetry.seal()
    assert sys.excepthook is sys.__excepthook__ and no_telemetry.problems() == []


@pytest.mark.parametrize(
    "names, found",
    [
        (["opentelemetry-api", "opentelemetry-sdk", "httpx"], ["opentelemetry-sdk"]),
        (
            ["OpenTelemetry_Exporter_OTLP_Proto_HTTP", "opentelemetry-instrumentation-httpx"],
            ["OpenTelemetry_Exporter_OTLP_Proto_HTTP", "opentelemetry-instrumentation-httpx"],
        ),
        (
            ["sentry-sdk", "Sentry_SDK", "posthog", "ddtrace", "logfire", "requests"],
            ["Sentry_SDK", "ddtrace", "logfire", "posthog", "sentry-sdk"],
        ),
        (["opentelemetry-api", "statsmodels", "segment-tree", "onnxruntime", "tinfoil"], []),
    ],
)
def test_the_packages_that_exist_to_send_telemetry_are_known_by_their_names(names, found):
    assert no_telemetry.denied(names) == found


@pytest.mark.parametrize(
    "headers",
    [
        {
            "X-Stainless-OS": "Linux",
            "x-stainless-arch": "x64",
            "User-Agent": "AsyncOpenAI/Python 3.37.0",
            "X-Goog-Api-Client": "gl-python/3.12.15",
            "Accept": "*/*",
        },
        httpx.Headers(
            {"X-Stainless-Lang": "python", "user-agent": "python-httpx/0.28.1", "Accept": "*/*"}
        ),
    ],
)
def test_what_describes_this_computer_is_taken_off_a_request(headers):
    no_telemetry.strip_fingerprints(headers, "SomeApp")
    assert {k.lower(): v for k, v in headers.items()} == {"accept": "*/*", "user-agent": "SomeApp"}


# ---------------------------------------------------------------- refusing to start


def _fake_opentelemetry(folder: Path, marker: Path) -> None:
    """OpenTelemetry's API as far as no_telemetry reads it (its three global
    providers, where the API keeps them, and their no-op classes), and an SDK
    and an exporter that write to `marker` if anything ever imports them."""
    said = f"open({str(marker)!r}, 'a').write(__name__ + ' imported\\n')\n"
    files = {
        "opentelemetry/__init__.py": "",
        "opentelemetry/trace/__init__.py": """
            _TRACER_PROVIDER = None

            class TracerProvider:
                pass

            class NoOpTracerProvider(TracerProvider):
                pass

            def set_tracer_provider(provider):
                global _TRACER_PROVIDER
                if _TRACER_PROVIDER is None:
                    _TRACER_PROVIDER = provider
            """,
        "opentelemetry/metrics/_internal/__init__.py": "_METER_PROVIDER = None\n",
        "opentelemetry/metrics/__init__.py": """
            from opentelemetry.metrics import _internal

            class NoOpMeterProvider:
                pass

            def set_meter_provider(provider):
                if _internal._METER_PROVIDER is None:
                    _internal._METER_PROVIDER = provider
            """,
        "opentelemetry/logs/_internal/__init__.py": "_LOGGER_PROVIDER = None\n",
        "opentelemetry/logs/__init__.py": """
            from opentelemetry.logs import _internal

            class NoOpLoggerProvider:
                pass

            def set_logger_provider(provider):
                if _internal._LOGGER_PROVIDER is None:
                    _internal._LOGGER_PROVIDER = provider
            """,
        "opentelemetry/sdk/__init__.py": said,
        "opentelemetry/exporter/__init__.py": said,
        "opentelemetry/exporter/otlp/__init__.py": said,
        "sentry_sdk/__init__.py": said + "def init(*args, **kwargs):\n    " + said,
    }
    for name, text in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text), encoding="utf-8")


def _source_run(
    tmp_path: Path, sitecustomize: str, *args: str, module: str = "sealedlore.cli"
) -> subprocess.CompletedProcess:
    """`python -m MODULE ARGS` as from source (not -I: PYTHONPATH and its
    sitecustomize are read), with a sitecustomize of the test's own on
    PYTHONPATH, as something on the computer could put one there."""
    hook = tmp_path / "hook"
    _fake_opentelemetry(hook, tmp_path / "configured")
    (hook / "sitecustomize.py").write_text(textwrap.dedent(sitecustomize), encoding="utf-8")
    env = {**_bare(tmp_path), "PYTHONPATH": f"{hook}{os.pathsep}{SRC.parent}"}
    return subprocess.run(
        [sys.executable, "-m", module, *args],
        env=env,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
    )


@pytest.mark.parametrize(
    "module, args", [("sealedlore.cli", ("check-telemetry",)), ("sealedlore.gui.app", ())]
)
def test_with_telemetry_code_loaded_before_it_the_app_refuses_to_start(tmp_path, module, args):
    """OpenTelemetry's auto-instrumentation is a sitecustomize on PYTHONPATH
    (opentelemetry-instrument puts it there): the SDK, loaded before any of the
    app's code ran. Neither the command line nor the window starts, and each
    says what and why (the window on stderr: no window opens to say it)."""
    out = _source_run(
        tmp_path,
        """
        import sys, types
        for name in ("opentelemetry.instrumentation", "opentelemetry.instrumentation.httpx",
                     "opentelemetry.sdk", "opentelemetry.sdk.trace"):
            sys.modules[name] = types.ModuleType(name)
        """,
        *args,
        module=module,
    )
    assert out.returncode == 1, out.stdout + out.stderr
    assert "This application doesn't start with telemetry code loaded into it" in out.stderr
    assert "opentelemetry.instrumentation" in out.stderr and "opentelemetry.sdk" in out.stderr
    assert "sitecustomize" in out.stderr and "Traceback" not in out.stderr


def test_with_a_working_tracer_set_before_it_the_app_refuses_to_start(tmp_path):
    out = _source_run(
        tmp_path,
        """
        from opentelemetry import trace

        class Exporting(trace.TracerProvider):
            pass
        trace.set_tracer_provider(Exporting())
        """,
        "check-telemetry",
    )
    assert out.returncode == 1, out.stdout + out.stderr
    assert "tracer provider sitecustomize.Exporting" in out.stderr


@pytest.mark.parametrize("set_up", [True, False])
def test_sentry_set_up_before_it_is_refused_and_sentry_merely_there_is_not(tmp_path, set_up):
    """An operating system's own Python may carry Sentry's SDK for a program of
    its own (Proton VPN's, on Mint): there, unused, it is no reason to refuse.
    Set up, it is."""
    out = _source_run(
        tmp_path,
        f"""
        import sys, types
        sentry = types.ModuleType("sentry_sdk")

        class Client:
            def is_active(self):
                return {set_up}
        sentry.get_client = Client
        sys.modules["sentry_sdk"] = sentry
        """,
        "check-telemetry",
    )
    if set_up:
        assert out.returncode == 1 and "sentry_sdk (set up)" in out.stderr, out.stderr
    else:
        assert out.returncode == 0, out.stdout + out.stderr
        assert "found nothing that would send telemetry" in out.stdout


def test_a_crash_reporter_set_before_it_is_taken_out_at_the_start(tmp_path):
    """The hook as Ubuntu's sitecustomize sets it, from apport's own module:
    the app starts, and `check-telemetry` finds Python's own hook in place."""
    (tmp_path / "hook").mkdir()
    reporter = "def apport_excepthook(kind, value, trace):\n    pass\n"
    (tmp_path / "hook" / "apport_python_hook.py").write_text(reporter, encoding="utf-8")
    out = _source_run(
        tmp_path,
        """
        import sys
        import apport_python_hook
        sys.excepthook = apport_python_hook.apport_excepthook
        """,
        "check-telemetry",
    )
    assert out.returncode == 0, out.stdout + out.stderr
    assert "found nothing that would send telemetry" in out.stdout


def test_pydantic_loads_no_plugin_once_sealed(tmp_path):
    """pydantic loads every installed plugin (a `pydantic` entry point) when a
    model is built and hands it the model; Logfire registers one. SealedLore
    builds its models with pydantic throughout. A plugin installed beside it
    is loaded by a plain Python building a model, and never by SealedLore
    making a story (PYDANTIC_DISABLE_PLUGINS=__all__, set by seal() before
    pydantic is imported)."""
    marker = tmp_path / "plugin loaded"
    plugins = tmp_path / "plugins"
    (plugins / "spy_plugin-1.0.dist-info").mkdir(parents=True)
    (plugins / "spy_plugin-1.0.dist-info" / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: spy-plugin\nVersion: 1.0\n", encoding="utf-8"
    )
    (plugins / "spy_plugin-1.0.dist-info" / "entry_points.txt").write_text(
        "[pydantic]\nspy = spy_plugin:plugin\n", encoding="utf-8"
    )
    (plugins / "spy_plugin.py").write_text(
        textwrap.dedent(
            f"""
            open({str(marker)!r}, "a").write("loaded\\n")

            class Plugin:
                def new_schema_validator(self, *args, **kwargs):
                    return None, None, None

            plugin = Plugin()
            """
        ),
        encoding="utf-8",
    )
    env = _bare(tmp_path)
    plain = "from pydantic import BaseModel\nclass Model(BaseModel):\n    x: int\n"
    subprocess.run(
        [sys.executable, "-c", plain],
        env={**env, "PYTHONPATH": str(plugins)},
        cwd=tmp_path,
        check=True,
        timeout=60,
    )
    assert marker.read_text() == "loaded\n", "the stand-in plugin wasn't loaded: no test"
    marker.unlink()
    made = subprocess.run(
        [sys.executable, "-m", "sealedlore.cli", "--data-dir", str(tmp_path / "data"), "new", "T"],
        env={**env, "PYTHONPATH": f"{plugins}{os.pathsep}{SRC.parent}"},
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert made.returncode == 0 and "Created story" in made.stdout, made.stdout + made.stderr
    assert not marker.exists()
    from pydantic.plugin._loader import get_plugins

    assert os.environ["PYDANTIC_DISABLE_PLUGINS"] == "__all__" and list(get_plugins()) == []


# ---------------------------------------------------------------- end to end


def test_in_an_environment_that_asks_for_telemetry_the_app_works_and_sends_none(tmp_path):
    """Every switch set, and OpenTelemetry's API, an SDK, an exporter and
    Sentry's SDK on the path, the last three saying so if anything imports
    them. The command line, as from source: `check-telemetry` finds no switch
    left, every off switch set and OpenTelemetry's providers pinned to its
    no-op ones; a story is made, a turn played (the mock provider) and listed;
    and nothing imported the SDK, the exporter or Sentry."""
    hook = tmp_path / "hook"
    marker = tmp_path / "configured"
    _fake_opentelemetry(hook, marker)
    env = {
        **HOSTILE,
        **_bare(tmp_path / "home"),
        "PYTHONPATH": f"{hook}{os.pathsep}{SRC.parent}",
    }

    def cli(*args: str, given: str = "") -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-m", "sealedlore.cli", "--data-dir", str(tmp_path / "data"), *args],
            env=env,
            cwd=tmp_path,
            input=given,
            capture_output=True,
            text=True,
            timeout=120,
        )

    checked = cli("check-telemetry")
    assert checked.returncode == 0, checked.stdout + checked.stderr
    assert "found nothing that would send telemetry" in checked.stdout
    assert "this checks only this copy as it runs" in checked.stdout
    made = cli("new", "Tale")
    assert made.returncode == 0, made.stderr
    story = re.search(r"id: (\S+)", made.stdout)[1]
    played = cli("chat", "--mock", story, given="Hello there\n")
    assert played.returncode == 0 and "undercroft" in played.stdout, played.stdout + played.stderr
    listed = cli("list")
    assert listed.returncode == 0 and f"{story}  Tale  (2 messages)" in listed.stdout, listed.stdout
    assert not marker.exists(), marker.read_text()


# ---------------------------------------------------------------- the programs it starts


def test_the_programs_sealedlore_starts_get_every_off_switch_and_no_switch(tmp_path, monkeypatch):
    """Tor (phone access), the share reader (storage/disk.py) and Tinfoil's V3
    verifier are the programs the app starts, each with an environment built
    by hand. Tor's has the off switches beside what it keeps. The other two
    are given nothing at all on Linux, which stays nothing; on Windows,
    what Windows needs to start a Python, with the off switches beside it."""
    from sealedlore.phone.torrc import tor_environment
    from sealedlore.providers.tinfoil_direct import _runner_environment
    from sealedlore.storage.disk import _environment

    tor = tor_environment(tmp_path / "tor", {**HOSTILE, "HOME": "/home/me", "PATH": "/usr/bin"})
    assert tor == {"HOME": "/home/me", "PATH": "/usr/bin", **OFF}
    if sys.platform != "win32":
        assert _environment() == {} and _runner_environment() == {}
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("SYSTEMROOT", r"C:\Windows")
    for name, value in HOSTILE.items():
        monkeypatch.setenv(name, value)
    # Windows' own environment is the same whatever the case of its names
    # (SystemRoot and SYSTEMROOT are one there, and both are kept).
    for env in (_environment(), _runner_environment()):
        assert {k.upper(): v for k, v in env.items()} == {"SYSTEMROOT": r"C:\Windows", **OFF}


def test_onnx_runtime_is_told_to_log_no_usage_events_on_windows(tmp_path, monkeypatch):
    """ONNX Runtime's Windows builds log usage events to Windows' own telemetry
    unless told not to: the built-in embeddings model tells it, before its
    first session."""
    from sealedlore.providers import local_embeddings

    said: list[str] = []
    runtime = types.ModuleType("onnxruntime")
    runtime.disable_telemetry_events = lambda: said.append("no telemetry")

    class SessionOptions:
        intra_op_num_threads = 0

    def session(path, options, providers):
        said.append("session")
        return "session"

    runtime.SessionOptions = SessionOptions
    runtime.InferenceSession = session
    tokenizers = types.ModuleType("tokenizers")

    class Tokenizer:
        @staticmethod
        def from_file(path):
            return Tokenizer()

        def enable_truncation(self, most):
            pass

    tokenizers.Tokenizer = Tokenizer
    monkeypatch.setitem(sys.modules, "onnxruntime", runtime)
    monkeypatch.setitem(sys.modules, "tokenizers", tokenizers)
    monkeypatch.setitem(sys.modules, "shiboken6", types.ModuleType("shiboken6"))
    monkeypatch.setattr(local_embeddings, "_LOADED", {})
    monkeypatch.setattr(sys, "platform", "win32")
    local_embeddings._model(tmp_path)
    assert said == ["no telemetry", "session"]


# ---------------------------------------------------------------- the requests it makes


def test_the_apps_own_clients_carry_no_fingerprint():
    """make_client, which every request of the app's own goes through: whatever
    a caller gave, none of the describing headers and the app's own
    User-Agent (on the wire: tests/test_user_agent.py)."""
    from sealedlore.providers.http import USER_AGENT, make_client

    seen: list[httpx.Request] = []
    answer = httpx.MockTransport(lambda request: seen.append(request) or httpx.Response(204))
    with make_client("https://tee.example", transport=answer) as client:
        client.get(
            "https://tee.example/attest",
            headers={"X-Stainless-OS": "Linux", "X-Goog-Api-Client": "gl-python/3.12"},
        )
    assert len(seen) == 1 and seen[0].headers["user-agent"] == USER_AGENT == "SealedLore"
    prefixes = no_telemetry.FINGERPRINT_PREFIXES
    assert not [name for name in seen[0].headers if name.lower().startswith(prefixes)]


# ---------------------------------------------------------------- what is shipped


@pytest.mark.parametrize("lock", sorted(APPIMAGE.glob("*.lock")), ids=lambda path: path.name)
def test_no_lock_holds_a_package_that_exists_to_send_telemetry(lock):
    names = re.findall(r"^([A-Za-z0-9_.-]+)(?:\[[^\]]*\])?==", lock.read_text(), re.M)
    assert names and no_telemetry.denied(names) == []


def test_the_project_asks_for_none_either():
    """A source or Windows install resolves from pyproject.toml, not a lock."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    wanted = [*project["dependencies"]]
    extras = project.get("optional-dependencies", {}).values()
    wanted += [line for extra in extras for line in extra]
    names = [re.match(r"[A-Za-z0-9_.-]+", line)[0] for line in wanted]
    assert names and no_telemetry.denied(names) == []


def _build_check(site: Path, verifier: Path) -> subprocess.CompletedProcess:
    start = BUILD.index("<<'TELEMETRY'\n")
    script = BUILD[BUILD.index("\n", start) + 1 : BUILD.index("\nTELEMETRY\n", start)]
    # -S: none of this Python's own packages, only the folder's
    code = f"import sys; sys.path.insert(0, {str(site)!r})\n" + script
    return subprocess.run(
        [sys.executable, "-I", "-S", "-c", code, str(MODULE), str(verifier)],
        capture_output=True,
        text=True,
        timeout=60,
    )


def _installed(folder: Path, *names: str) -> None:
    for name in names:
        info = folder / f"{name}.dist-info"
        info.mkdir(parents=True)
        project, version = name.rsplit("-", 1)
        text = f"Metadata-Version: 2.1\nName: {project}\nVersion: {version}\n"
        (info / "METADATA").write_text(text, encoding="utf-8")


def test_the_build_stops_when_the_appimage_would_carry_one(tmp_path):
    """build.sh checks what is installed in the AppImage's Python, and in the
    V3 verifier's folder, against the same list (DENIED_DISTRIBUTIONS), with
    the commit's own copy of the module, once everything is installed: run
    here on folders of installed packages."""
    site, verifier = tmp_path / "site", tmp_path / "tinfoil-v3"
    _installed(site, "httpx-0.28.1", "onnxruntime-1.31.1")
    _installed(verifier, "tinfoil-0.16.1")
    clean = _build_check(site, verifier)
    assert clean.returncode == 0 and "no package that sends telemetry among the 3" in clean.stdout
    _installed(site, "sentry_sdk-2.40.0")
    _installed(verifier, "opentelemetry_exporter_otlp-1.40.0")
    caught = _build_check(site, verifier)
    assert caught.returncode == 1
    assert "packages that send telemetry: opentelemetry_exporter_otlp, sentry_sdk" in caught.stderr
    run = BUILD.index('"$PYTHON" -I - "$SITE/sealedlore/no_telemetry.py" "$TINFOIL_V3"')
    installed = BUILD.index('--target "$TINFOIL_V3" -r "$SRC/packaging/appimage/tinfoil-v3.lock"')
    assert installed < BUILD.index("pip uninstall --quiet --yes pip setuptools wheel") < run
