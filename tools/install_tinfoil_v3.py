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
(tests/data/tinfoil/); and only then puts it in place. Its requirements are the
app's own packages, installed with SealedLore.

It never deletes anything it didn't make:
- the folder it is to fill must be new, empty, or an earlier install of the
  verifier (a tinfoil package and its dist-info, nothing else): anything else
  in it, and it stops before pip runs, changing nothing;
- pip fills a folder made for this run beside it (mkdtemp), never one with a
  fixed name another program could have made;
- the earlier install is moved aside into another folder made for this run,
  the new one renamed into its place, and only then is the earlier one
  removed; if the rename fails, the earlier one is moved back, as it was.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "packaging" / "appimage" / "tinfoil-v3.lock"
CAPTURE = ROOT / "tests" / "data" / "tinfoil"
PIP_SECONDS = 600


def refusal(folder: Path) -> str | None:
    """Why `folder` mustn't be replaced by an install, or None: it isn't
    there, it is empty, or it holds an earlier install of the verifier alone
    (a `tinfoil` package and `tinfoil-<version>.dist-info`, nothing else)."""
    try:
        if not folder.exists() and not folder.is_symlink():
            return None
        if folder.is_symlink() or not folder.is_dir():
            return f"{folder} is there and isn't a folder"
        names = sorted(p.name for p in folder.iterdir())
        folders = all((folder / n).is_dir() for n in names)
    except OSError as exc:
        # On Windows, one this tool made from an administrator's window before
        # 3.6.0 is the administrators' alone.
        return f"{folder} can't be read ({exc.strerror or exc})" + (
            ". Run this again from a PowerShell window opened as administrator, which "
            "puts one there that you can read"
            if sys.platform == "win32"
            else ""
        )
    if not names:
        return None
    infos = [n for n in names if n.startswith("tinfoil-") and n.endswith(".dist-info")]
    others = [n for n in names if n != "tinfoil" and n not in infos]
    if infos and not others and folders:
        return None
    shown = ", ".join((others or names)[:5]) + (" …" if len(others or names) > 5 else "")
    return (
        f"{folder} holds what isn't the verifier's ({shown}): it is left as it is. "
        "Name a new or empty folder with --folder"
    )


def place(fresh: Path, folder: Path) -> None:
    """`fresh` (this run's) renamed into `folder`'s place. An earlier install
    there is moved aside into a folder made for this run, and removed only
    once the new one is in place; if the rename fails it goes back, as it was,
    and SystemExit says so."""
    aside = None
    if folder.exists():
        aside = Path(
            tempfile.mkdtemp(prefix=f".{folder.name}.", suffix=".before", dir=folder.parent)
        )
        folder.rename(aside / folder.name)
    try:
        fresh.rename(folder)
    except OSError as exc:
        if aside is not None:
            (aside / folder.name).rename(folder)
            aside.rmdir()
        shutil.rmtree(fresh, ignore_errors=True)
        raise SystemExit(f"it couldn't be put in place ({exc}); {folder} is as it was") from exc
    if aside is not None:
        shutil.rmtree(aside, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--folder", help="where to put it (default: SealedLore's data folder)")
    args = parser.parse_args()
    try:
        from sealedlore.providers import tinfoil_v3
        from sealedlore.providers.tinfoil_direct import verifier_folder
        from sealedlore.storage.paths import data_home, ensure_data_home
    except ImportError as exc:
        raise SystemExit(
            f"SealedLore isn't importable here ({exc}): run this with the Python that runs it"
        ) from exc
    folder = Path(args.folder).expanduser() if args.folder else verifier_folder()
    folder = folder.absolute()
    problem = refusal(folder)
    if problem:
        raise SystemExit(f"Nothing was installed: {problem}.")
    if folder.parent == data_home().absolute():
        ensure_data_home()  # the data folder, kept to its owner as the app keeps it
    else:
        folder.parent.mkdir(parents=True, exist_ok=True)
    fresh = Path(tempfile.mkdtemp(prefix=f".{folder.name}.", suffix=".new", dir=folder.parent))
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
    problem = refusal(folder)  # as it is now: it may have changed while pip ran
    if problem:
        shutil.rmtree(fresh, ignore_errors=True)
        raise SystemExit(f"Nothing was installed: {problem}.")
    if sys.platform == "win32":
        # Everything in it readable by the user running this, whatever window it
        # runs in: from one opened as administrator, what pip and mkdtemp make
        # is the administrators' alone, and the app, run normally, couldn't read
        # its own verifier.
        from sealedlore.storage import winacl

        try:
            winacl.restrict_to_owner(fresh)
        except OSError as exc:
            # A drive that keeps no access lists, where anyone can read it; or it
            # couldn't be done, which the app says when it tries to.
            print(f"(Who may read {folder} couldn't be set: {exc})")
    place(fresh, folder)
    print(f"Installed in {folder}; the recorded document verified ({facts.code_tag}).")
    if args.folder:
        print(f"SealedLore looks there when SEALEDLORE_TINFOIL_V3={folder}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
