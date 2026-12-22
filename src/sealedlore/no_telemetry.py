"""No telemetry, and nothing that can turn it on.

This application sends nothing about itself, how it is used, this computer or its errors anywhere the user
didn't ask it to: no tracing, metrics or log export (OpenTelemetry), no crash or error reports (Sentry and
the like), no analytics or usage pings, no library's own pings, and none of the headers with which software
describes this computer and itself (the operating system, the processor, the language runtime and their
versions) on the requests the user does ask for. This module is the part of that every app shares: each
carries the same copy, line for line, and the test of its shared code holds it there.

seal() is the first thing every entry point runs, before anything outside the standard library is imported:

- every variable that can switch telemetry on (SWITCHES, and the injections in INJECTED) is taken out of the
  environment, so that neither this process nor any program it starts reads one;
- the off switches that libraries and programs honour (OFF) are set, for this process and what it starts;
- a distribution's crash reporter installed as Python's exception hook (apport's, ABRT's) is replaced by Python's
  own (CRASH_HOOK_MODULES);
- it refuses to start (TelemetryLoaded, a SystemExit with a plain message) when telemetry code is loaded
  already (TELEMETRY_MODULES, or Sentry set up), or a working OpenTelemetry provider is in place: such code got
  in before any of the application's, through a sitecustomize, a .pth file or PYTHONPATH;
- where OpenTelemetry's API is installed, its three global providers (tracer, meter, logger) are set to the
  API's own no-op ones. They can be set only once: nothing can put a working one in their place later.

child_environment(base) treats an environment built by hand (for a container, a helper program) the same way;
an empty one stays empty. user_environment() is the environment as it was before seal() first ran.

The rule is about the application's own telemetry; it doesn't reconfigure the user's other software:
- a program that is part of the application's work (Tor, a media player it drives, its helpers and sandboxes, a
  Claude Code session it runs, the V3 verifier) gets the sealed environment: inherited, or child_environment();
- a program the application merely opens for the user (their browser, through xdg-open or BROWSER, a folder in
  their file manager, their editor or terminal, an app of theirs) gets user_environment(): their own switches, an
  OTEL_ setting they made for their own tools, and their tools' updates are theirs.

problems() says what, if anything, could send telemetry now. strip_fingerprints()
takes the describing headers off a request and gives it a fixed User-Agent. FASTAPI_TELEMETRY_OFF turns off
FastAPI's own telemetry (FastAPI 0.142 and later): FastAPI(telemetry=FASTAPI_TELEMETRY_OFF).

Only the standard library is imported at module level: this runs before anything else is.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Mapping, MutableMapping

# Variables that switch telemetry on, by prefix or by name, each with what reads it. Taken out of the
# environment; the ones of OFF are then set to their off values.
SWITCHES: dict[str, str] = {
    "OTEL_": "OpenTelemetry's SDKs (Python's, and Node's in tools such as Claude Code) read where to export "
             "traces, metrics and logs, which exporters and providers to use, and what to say about this computer; "
             "OTEL_PYTHON_CONTEXT and OTEL_PROPAGATORS name code its API loads as it is imported (or fails to: why "
             "seal() runs before anything else is imported)",
    "FASTAPI_OTEL_": "FastAPI (0.142 and later) adds OpenTelemetry exporters when FASTAPI_OTEL_AUTO_CONFIGURE=true",
    "SENTRY_": "Sentry's SDKs read where to send error reports (SENTRY_DSN) and whether to trace",
    "LOGFIRE_": "Pydantic's Logfire reads its token and whether to send what it records",
    "DD_": "Datadog's tracers read where their agent is and what to trace",
    "NEW_RELIC_": "New Relic's agents read their licence key and what to send",
    "CLAUDE_CODE_ENABLE_TELEMETRY": "Claude Code exports its usage through OpenTelemetry when it is set",
    "ANTHROPIC_OPEN_TELEMETRY_": "Anthropic's Python SDK (2.x) traces every call by default, into whatever "
                                 "OpenTelemetry provider is set; ANTHROPIC_OPEN_TELEMETRY_TRACES_CONTENT_MODE=content "
                                 "puts the requests' and replies' text into its spans, _TRACES_MAX_CONTENT_BYTES how "
                                 "much of it (read only by a client made without an open_telemetry option)",
    "SSLKEYLOGFILE": "TLS libraries (OpenSSL's users, Python's ssl, NSS, Node) write each connection's session keys "
                     "to that file, and anyone with the file can read the encrypted traffic",
}

# The off switches, each with what honours it: set in this process's environment, and so in every program it
# starts, and by child_environment.
OFF: dict[str, tuple[str, str]] = {
    "OTEL_SDK_DISABLED": ("true", "every OpenTelemetry SDK, Python's and Node's, makes all its providers no-ops"),
    "OTEL_TRACES_EXPORTER": ("none", "an OpenTelemetry SDK that configures itself exports no traces"),
    "OTEL_METRICS_EXPORTER": ("none", "nor metrics"),
    "OTEL_LOGS_EXPORTER": ("none", "nor logs"),
    "DO_NOT_TRACK": ("1", "the Console Do Not Track convention, which many command-line tools honour"),
    "DISABLE_TELEMETRY": ("1", "Claude Code's usage reports, and other tools'"),
    "DISABLE_ERROR_REPORTING": ("1", "Claude Code's error reports"),
    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": ("1", "Claude Code sends nothing but the requests to its model: "
                                                     "no usage or error reports, no update checks"),
    "HF_HUB_DISABLE_TELEMETRY": ("1", "Hugging Face's hub library"),
    "NEXT_TELEMETRY_DISABLED": ("1", "Next.js, when an app is built from its source"),
    "DOTNET_CLI_TELEMETRY_OPTOUT": ("1", "the .NET SDK, likewise"),
    "PIP_DISABLE_PIP_VERSION_CHECK": ("1", "pip asks PyPI whether a newer pip is out: a version ping"),
    "PYDANTIC_DISABLE_PLUGINS": ("__all__", "pydantic loads every installed plugin (a 'pydantic' entry point) when "
                                            "a model is built, FastAPI's routes' included, and hands it the "
                                            "application's models: Logfire registers one"),
    "ANTHROPIC_OPEN_TELEMETRY": ("false", "Anthropic's Python SDK (2.x) makes no spans of its calls (a client made "
                                          "without an open_telemetry option; one made with open_telemetry=False "
                                          "makes none whatever this says)"),
    "ANTHROPIC_OPEN_TELEMETRY_PROPAGATION": ("false", "nor does it put a trace's context (traceparent) on its "
                                                      "requests"),
}

# Variables that can load a tracer into a program started from here (Node's --require, a Python sitecustomize
# on PYTHONPATH): taken out when they name one of these.
INJECTED: dict[str, tuple[str, ...]] = {
    "NODE_OPTIONS": ("@opentelemetry", "dd-trace", "newrelic", "@sentry", "elastic-apm-node", "@datadog"),
    "PYTHONPATH": ("opentelemetry", "ddtrace", "newrelic", "sentry_sdk", "elasticapm", "logfire"),
}

# Python packages that send telemetry: loaded before seal() ran, they refuse the start. Sentry's SDK is only
# refused once it is set up (an operating system's own Python may carry it, unused).
TELEMETRY_MODULES = (
    "opentelemetry.sdk", "opentelemetry.instrumentation", "opentelemetry.distro", "opentelemetry.exporter",
    "ddtrace", "newrelic", "logfire", "elasticapm", "scout_apm", "rollbar", "bugsnag", "honeybadger",
    "applicationinsights", "opencensus", "posthog", "mixpanel", "amplitude", "statsig", "segment",
    "azure.monitor.opentelemetry", "airbrake", "raygun4py", "pyroscope", "beeline",
)

# Distributions (as pip names them) that exist to send telemetry: none may be in a lock, or in what an
# application ships (denied()). Each a pattern of the normalised name: lower case, runs of "-_." as one "-".
DENIED_DISTRIBUTIONS = (
    r"opentelemetry-sdk", r"opentelemetry-exporter(-.*)?", r"opentelemetry-instrumentation(-.*)?",
    r"opentelemetry-distro", r"opentelemetry-propagator-.*", r"sentry-sdk", r"raven", r"ddtrace", r"datadog",
    r"newrelic", r"logfire", r"elastic-apm", r"scout-apm", r"rollbar", r"bugsnag", r"honeybadger",
    r"applicationinsights", r"opencensus(-.*)?", r"posthog", r"mixpanel", r"amplitude(-analytics)?", r"statsig",
    r"segment-analytics-python", r"analytics-python", r"snowplow-tracker", r"azure-monitor-opentelemetry(-.*)?",
    r"opentelemetry-resourcedetector-.*", r"opentelemetry-resource-detector-.*", r"airbrake", r"raygun4py",
    r"pyroscope-io", r"honeycomb-beeline",
)

# The modules of the crash reporters a Linux distribution's Python installs as sys.excepthook (through its
# sitecustomize, for a program run on the system's Python): Ubuntu's apport, Fedora's ABRT. They pass over programs
# that aren't the distribution's own, but whoopsie (Ubuntu's) can upload what apport writes: seal() puts Python's
# own hook back, and the application installs its own after that if it has one.
CRASH_HOOK_MODULES = ("apport_python_hook", "abrt_exception_handler3", "abrt_exception_handler")

# FastAPI's own telemetry, all of it off: FastAPI(telemetry=FASTAPI_TELEMETRY_OFF) (the parameter came with
# FastAPI 0.142). auto_configure would add OTLP exporters from the environment; the rest trace, count and log
# every request, the logs with exception messages and stack traces.
FASTAPI_TELEMETRY_OFF = {"auto_configure": False, "tracing": False, "metrics": False, "logs": False,
                         "operation_spans": False}

# Request headers that describe this computer or the software sending them: the OpenAI and Anthropic SDKs'
# X-Stainless-* (operating system, processor, runtime and their versions, the SDK's version, its retry count
# and timeout), and Google's client header (the runtime's version and the library's).
FINGERPRINT_PREFIXES = ("x-stainless-", "x-goog-api-client")


# The environment as it was before seal() first ran (a copy, taken once): user_environment()'s
_BEFORE: dict[str, str] | None = None


class TelemetryLoaded(SystemExit):
    """The application won't start: telemetry code was loaded before it, as the message says."""


def _switch(name: str) -> str | None:
    """Why the variable `name` is taken out of an environment, or None."""
    for key, why in SWITCHES.items():
        if (name.startswith(key) if key.endswith("_") else name == key) and name not in OFF:
            return why
    return None


def _injects(name: str, value: str) -> bool:
    return any(marker in value for marker in INJECTED.get(name, ()))


def _clean(environ: MutableMapping[str, str]) -> None:
    for name in list(environ):
        if _switch(name) or _injects(name, environ[name]) or (name in OFF and environ[name] != OFF[name][0]):
            del environ[name]
    for name, (value, _why) in OFF.items():
        environ[name] = value


def child_environment(base: Mapping[str, str]) -> dict[str, str]:
    """`base`, an environment built by hand for a program this application starts, without the variables that
    switch telemetry on and with the off switches set, as seal() leaves this process's own. An empty one is
    returned empty: a program given nothing on purpose is given nothing."""
    out = dict(base)
    if out:
        _clean(out)
    return out


def _loaded_telemetry() -> list[str]:
    """The telemetry packages loaded in this process, and Sentry where it is set up."""
    found = sorted({name for name in sys.modules for root in TELEMETRY_MODULES
                    if name == root or name.startswith(root + ".")})
    sentry = sys.modules.get("sentry_sdk")
    if sentry is not None:
        try:
            client = sentry.get_client() if hasattr(sentry, "get_client") else sentry.Hub.current.client
            active = client.is_active() if hasattr(client, "is_active") else client is not None
        except Exception:  # noqa: BLE001 - an SDK too unlike the ones known: taken as set up
            active = True
        if active:
            found.append("sentry_sdk (set up)")
    return found


def _providers() -> list[tuple[str, object, str]]:
    """OpenTelemetry's global providers as set now, read where the API keeps them (asking the API would load one
    the environment names): (what, the provider or None, the name of the API's no-op class)."""
    out = []
    for modules, attribute, what, noop in (
            (("opentelemetry.trace",), "_TRACER_PROVIDER", "tracer", "NoOpTracerProvider"),
            (("opentelemetry.metrics._internal",), "_METER_PROVIDER", "meter", "NoOpMeterProvider"),
            # where 1.46 and later keep it, and where earlier ones did
            (("opentelemetry.logs._internal", "opentelemetry._logs._internal"), "_LOGGER_PROVIDER", "logger",
             "NoOpLoggerProvider")):
        loaded = next((sys.modules[m] for m in modules if hasattr(sys.modules.get(m), attribute)), None)
        if loaded is not None:
            out.append((what, getattr(loaded, attribute), noop))
    return out


def _working_providers() -> list[str]:
    return [f"{what} provider {type(p).__module__}.{type(p).__name__}" for what, p, noop in _providers()
            if p is not None and type(p).__name__ != noop]


def _crash_hook() -> str | None:
    """The module of a distribution's crash reporter installed as sys.excepthook (CRASH_HOOK_MODULES), or None."""
    module = getattr(sys.excepthook, "__module__", None) or ""
    return module if module in CRASH_HOOK_MODULES else None


def _pin_opentelemetry() -> None:
    """OpenTelemetry's three global providers set to the API's no-op ones, where the API is installed."""
    try:
        from opentelemetry import metrics, trace
        try:
            from opentelemetry import logs                  # OpenTelemetry 1.46 and later
        except ImportError:
            from opentelemetry import _logs as logs
    except ImportError:
        return
    pinned = {what: p for what, p, _noop in _providers()}
    if pinned.get("tracer") is None:
        trace.set_tracer_provider(trace.NoOpTracerProvider())
    if pinned.get("meter") is None:
        metrics.set_meter_provider(metrics.NoOpMeterProvider())
    if pinned.get("logger") is None:
        logs.set_logger_provider(logs.NoOpLoggerProvider())


def seal() -> None:
    """Make this process unable to send telemetry, and every program it starts as far as their switches go (see
    the module's docstring). Raises TelemetryLoaded, a SystemExit with a plain message, where telemetry code was
    loaded before it ran. Safe to call again: the environment kept for user_environment() is the first call's."""
    global _BEFORE
    if _BEFORE is None:
        _BEFORE = dict(os.environ)
    _clean(os.environ)
    if _crash_hook():
        sys.excepthook = sys.__excepthook__
    loaded = _loaded_telemetry() + _working_providers()
    if loaded:
        raise TelemetryLoaded(
            "This application doesn't start with telemetry code loaded into it, and some was, before any of its own "
            f"code ran: {', '.join(loaded)}. Something on this computer adds it to every Python program (a "
            "sitecustomize module, a .pth file, or PYTHONPATH naming one): start the application without it.")
    _pin_opentelemetry()


def user_environment() -> dict[str, str]:
    """A copy of the environment as it was before seal() first ran (this process's own, if it hasn't): for a
    program the application opens on the user's behalf, never for one that is part of its own work (see the
    module's docstring)."""
    return dict(os.environ if _BEFORE is None else _BEFORE)


def problems() -> list[str]:
    """What, if anything, could send telemetry from this process now, each in a sentence: [] when nothing."""
    out = [f"{name} is set: {_switch(name)}" for name in sorted(os.environ) if _switch(name)]
    out += [f"{name} names a tracer to load into programs started from here" for name in sorted(INJECTED)
            if _injects(name, os.environ.get(name, ""))]
    out += [f"{name} isn't {value}: {why}" for name, (value, why) in OFF.items() if os.environ.get(name) != value]
    out += [f"telemetry code is loaded: {what}" for what in _loaded_telemetry()]
    out += [f"OpenTelemetry has a working {what}" for what in _working_providers()]
    if _crash_hook():
        out.append(f"a distribution's crash reporter is Python's exception hook: {_crash_hook()}")
    if "opentelemetry" in sys.modules or any(name.startswith("opentelemetry.") for name in sys.modules):
        out += [f"OpenTelemetry's {what} provider isn't pinned to a no-op one" for what, p, _noop in _providers()
                if p is None]
    return out


def denied(names) -> list[str]:
    """Those of the distribution `names` (pip's names, as a lock or importlib.metadata gives them) that exist to send
    telemetry (DENIED_DISTRIBUTIONS), sorted."""
    patterns = [re.compile(p) for p in DENIED_DISTRIBUTIONS]
    return sorted({name for name in names if any(p.fullmatch(re.sub(r"[-_.]+", "-", name).lower()) for p in patterns)})


def strip_fingerprints(headers: MutableMapping[str, str], user_agent: str) -> None:
    """Take every header that describes this computer or the software sending it (FINGERPRINT_PREFIXES) off a
    request's `headers`, and set its User-Agent to `user_agent`: a fixed one, naming no operating system,
    processor, runtime or version. For an HTTP client's request hook."""
    for name in list(headers):
        if name.lower().startswith(FINGERPRINT_PREFIXES) or name.lower() == "user-agent":
            del headers[name]
    headers["User-Agent"] = user_agent
