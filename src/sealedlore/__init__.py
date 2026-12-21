"""SealedLore: collaborative fiction roleplay with an LLM."""

# First, before anything outside the standard library is imported by any entry
# point (the window, the command line, `python -m` either way, on Windows too):
# nothing can switch telemetry on, and telemetry code loaded before this ran
# stops the start (no_telemetry.py).
from . import no_telemetry

no_telemetry.seal()

from importlib.metadata import PackageNotFoundError, version  # noqa: E402

try:
    __version__ = version("sealedlore")
except PackageNotFoundError:  # run from a checkout without an install
    __version__ = "unknown"
