"""Install Tinfoil's V3 verifier for a source install of SealedLore.

Tinfoil's own API is attested with Tinfoil's V3 format, which tinfoil 0.16.1
reads; SealedLore keeps tinfoil 0.15.0 for NanoGPT's relay, and the two can't
share a process, so 0.16.1 goes in a folder of its own, which the app's
verifier process puts first on its path (src/sealedlore/providers/tinfoil_v3.py).
The AppImage carries that folder; a source install makes it with this:

    python tools/install_tinfoil_v3.py            # into SealedLore's data folder
    python tools/install_tinfoil_v3.py --folder DIR

Run it with the Python that runs SealedLore (the one its virtual environment
has). It installs tinfoil 0.16.1 alone, from packaging/appimage/tinfoil-v3.lock,
checked by its hash, with pip; checks the result on a recorded V3 document
(tests/data/tinfoil/); and only then puts it in place of any folder there
before. Its requirements are the app's own packages, installed with SealedLore.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "packaging" / "appimage" / "tinfoil-v3.lock"
CAPTURE = ROOT / "tests" / "data" / "tinfoil"
PIP_SECONDS = 600


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--folder", help="where to put it (default: SealedLore's data folder)")
    args = parser.parse_args()
    try:
        from sealedlore.providers import tinfoil_v3
        from sealedlore.providers.tinfoil_direct import verifier_folder
    except ImportError as exc:
        raise SystemExit(
            f"SealedLore isn't importable here ({exc}): run this with the Python that runs it"
        ) from exc
    folder = Path(args.folder).expanduser() if args.folder else verifier_folder()
    folder = folder.resolve()
    fresh = folder.with_name(folder.name + ".new")
    shutil.rmtree(fresh, ignore_errors=True)
    command = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--isolated",
        "--disable-pip-version-check",
        "--no-input",
        "--no-deps",
        "--only-binary=:all:",
        "--require-hashes",
        "--target",
        str(fresh),
        "-r",
        str(LOCK),
    ]
    print(f"Installing tinfoil {tinfoil_v3.TINFOIL_VERSION} from {LOCK} …", flush=True)
    try:
        subprocess.run(command, check=True, timeout=PIP_SECONDS)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        shutil.rmtree(fresh, ignore_errors=True)
        raise SystemExit(f"pip didn't install it: {exc}") from exc
    problem = tinfoil_v3.folder_problem(fresh)
    if problem:
        shutil.rmtree(fresh, ignore_errors=True)
        raise SystemExit(f"the folder pip made isn't right: {problem}")
    # The recorded document, verified as of when it was received: the folder
    # and this Python's packages work together before anything is replaced.
    record = json.loads((CAPTURE / "v3_capture.json").read_text(encoding="utf-8"))
    try:
        facts = tinfoil_v3.verify(
            (CAPTURE / "v3_document.json").read_bytes(),
            bytes.fromhex(record["nonce"]),
            fresh,
            at=dt.datetime.fromisoformat(record["received_at"]),
        )
    except tinfoil_v3.V3Error as exc:
        shutil.rmtree(fresh, ignore_errors=True)
        raise SystemExit(f"it doesn't verify the recorded document: {exc}") from exc
    old = folder.with_name(folder.name + ".old")
    shutil.rmtree(old, ignore_errors=True)
    if folder.exists():
        folder.rename(old)
    fresh.rename(folder)
    shutil.rmtree(old, ignore_errors=True)
    print(f"Installed in {folder}; the recorded document verified ({facts.code_tag}).")
    if args.folder:
        print(f"SealedLore looks there when SEALEDLORE_TINFOIL_V3={folder}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
