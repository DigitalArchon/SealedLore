"""XDG path resolution and the on-disk story layout.

Note: §1 says config lives "under XDG config dir" but §2.1's concrete layout
places config.json under $XDG_DATA_HOME/sealedlore/ alongside stories/. We
follow §2.1 (the literal, unambiguous tree) here; flagged for the user to
confirm or correct.
"""

from __future__ import annotations

import os
import re
import sys
from contextlib import suppress
from pathlib import Path

from sealedlore.threads import let_go_here

APP_DIR_NAME = "sealedlore"
WINDOWS_APP_DIR_NAME = "SealedLore"

# A story id becomes a folder name, and an imported archive supplies its own:
# "../x" or "/abs/path" would put the story's files outside stories/.
_SAFE_STORY_ID = re.compile(r"[A-Za-z0-9_-]+")


def data_home() -> Path:
    """The app's directory, e.g. ~/.local/share/sealedlore.

    On Windows, %LOCALAPPDATA%\\SealedLore unless XDG_DATA_HOME is set: Local,
    not Roaming, so a domain's roaming profile never copies the stories and
    the API key to a server."""
    xdg_data_home = os.environ.get("XDG_DATA_HOME")
    if sys.platform == "win32" and not xdg_data_home:
        local = os.environ.get("LOCALAPPDATA")
        if local:
            return Path(local) / WINDOWS_APP_DIR_NAME
    base = Path(xdg_data_home) if xdg_data_home else Path.home() / ".local" / "share"
    return base / APP_DIR_NAME


# The Microsoft Store's Python is installed as a package whose folder is named
# PythonSoftwareFoundation.Python.3.12_3.12.2800.0_x64__qbz5n2kfra8p0.
STORE_PYTHON = "PythonSoftwareFoundation.Python."


def store_python_family(base_prefix: str | None = None) -> str | None:
    """The package family name ("PythonSoftwareFoundation.Python.3.12_
    qbz5n2kfra8p0") when this runs on the Microsoft Store's Python, else None."""
    if sys.platform != "win32":
        return None
    folder = Path(base_prefix if base_prefix is not None else sys.base_prefix).name
    if not folder.startswith(STORE_PYTHON) or "__" not in folder:
        return None
    return f"{folder.split('_', 1)[0]}_{folder.rsplit('__', 1)[1]}"


def hidden_by_store_python(
    folder: Path, environ: dict[str, str] | None = None, base_prefix: str | None = None
) -> Path | None:
    """Where the Microsoft Store's Python really keeps `folder`, when this
    runs on that Python and Windows has put it there; else None.

    Windows gives a Store package a private copy of AppData: a folder it
    creates there lands in the package's own LocalCache, seen at the usual
    path only from inside, and deleted with the package. So a SealedLore run
    on it keeps the stories where the manual doesn't say, File Explorer
    doesn't look, and uninstalling Python removes them. A folder that was
    already there (made by python.org's Python) is written in place, and its
    copy in LocalCache never exists: nothing to say then (both seen on
    Windows 11, Nov 10 2026). The package can see its own LocalCache. The
    README's steps use python.org's Python, which doesn't do this."""
    family = store_python_family(base_prefix)
    if family is None:
        return None
    env = os.environ if environ is None else environ
    for variable, kind in (("LOCALAPPDATA", "Local"), ("APPDATA", "Roaming")):
        base = env.get(variable)
        if not base:
            continue
        try:
            inside = Path(folder).relative_to(Path(base))
        except ValueError:
            continue
        local = env.get("LOCALAPPDATA") or str(Path(base).parent / "Local")
        hidden = Path(local) / "Packages" / family / "LocalCache" / kind / inside
        return hidden if hidden.is_dir() else None
    return None


def samples_dir() -> Path | None:
    """The sample plot files and their format guide: `$SEALEDLORE_SAMPLES`
    (the AppImage sets it), else the checkout's `SampleStories/`, else None."""
    from_env = os.environ.get("SEALEDLORE_SAMPLES")
    if from_env and Path(from_env).is_dir():
        return Path(from_env)
    checkout = Path(__file__).resolve().parents[3] / "SampleStories"
    return checkout if checkout.is_dir() else None


# The Markdown files in the samples folder that aren't stories: what a plot
# file may hold, and how to word one so it plays as its author meant.
PLOT_FORMAT_GUIDE = "PLOT_FORMAT.md"
PLOT_WRITING_GUIDE = "WRITING_PLOTS.md"
GUIDES = (PLOT_FORMAT_GUIDE, PLOT_WRITING_GUIDE)


def sample_stories(folder: Path | None = None) -> list[tuple[str, Path]]:
    """The sample stories offered by File → New story from a sample, as
    (name, path), sorted by name: every plot file (.md) in the samples folder
    but the guides, named after the file ("Doomsville.md" is
    "Doomsville", "Dust_Road.md" "Dust Road"). A file dropped into
    SampleStories/ is offered with no other change: the AppImage build copies
    every .md there. Read afresh on each call, never cached."""
    folder = samples_dir() if folder is None else folder
    if folder is None:
        return []
    found = [
        (path.stem.replace("_", " "), path)
        for path in folder.glob("*.md")
        if path.is_file() and path.name not in GUIDES
    ]
    return sorted(found, key=lambda item: item[0].casefold())


DATA_DIR_MODE = 0o700


def ensure_data_home(root: Path | None = None) -> Path:
    """The data folder, created if need be and kept to its owner alone.

    It holds the API key (config.json) and every prompt ever sent (each
    story's api_log.jsonl); the folder's mode covers them all, whatever the
    umask gave each file.
    """
    folder = root or data_home()
    folder.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        _restrict_on_windows(folder)
        return folder
    try:
        os.chmod(folder, DATA_DIR_MODE)
    except OSError:
        pass  # not ours to change (a read-only mount); the files still get 0600
    return folder


# Folders given their ACL in this process: it is carried down the whole tree,
# and the data folder is ensured on every save.
_restricted: set[Path] = set()


def _restrict_on_windows(folder: Path) -> None:
    """Windows' 0700 (`storage/winacl.py`), once per folder per run."""
    resolved = folder.resolve()
    if resolved in _restricted:
        return
    from sealedlore.storage import winacl

    try:
        winacl.restrict_to_owner(resolved)
    except OSError:
        return  # a drive with no ACLs (FAT, exFAT), or not ours to change
    _restricted.add(resolved)


def config_file(root: Path | None = None) -> Path:
    return (root or data_home()) / "config.json"


def listing_file(field: str, root: Path | None = None) -> Path:
    """An endpoint's model listing, kept a day beside config.json, named by
    its field of Config: image_models.json (`Config.image_models`, the
    pictures'), video_models.json (`Config.video_models`)."""
    return (root or data_home()) / f"{field}.json"


def stories_dir(root: Path | None = None) -> Path:
    return (root or data_home()) / "stories"


# The author's own characters (storage/collection.py) are kept in a folder laid
# out as a story's, beside the stories rather than among them, so no list of
# stories ever shows it: its id names that folder and is never a story's.
COLLECTION_ID = "your-characters"


def collection_dir(root: Path | None = None) -> Path:
    return (root or data_home()) / "characters"


def is_plain_id(value: str) -> bool:
    """An id that is one plain path component, as every id SealedLore makes
    is: one of Your characters' names their folder of card files."""
    return bool(_SAFE_STORY_ID.fullmatch(value))


def is_safe_story_id(story_id: str) -> bool:
    """One plain path component: nothing that could leave the stories folder,
    and never the author's own characters' id (an archive naming it is given
    a fresh one, as one whose id is taken)."""
    return story_id != COLLECTION_ID and is_plain_id(story_id)


def story_dir(story_id: str, root: Path | None = None) -> Path:
    if story_id == COLLECTION_ID:
        return collection_dir(root)
    if not is_safe_story_id(story_id):
        raise ValueError(f"not a valid story id: {story_id!r}")
    return stories_dir(root) / story_id


def ensure_story_dir(story_id: str, root: Path | None = None) -> Path:
    """The story's folder, made if need be: by a save of the story, and by
    nothing else that writes into it (`kept_folder`)."""
    ensure_data_home(root)
    path = story_dir(story_id, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.mkdir()
    except FileExistsError:
        if not path.is_dir():
            raise
        return path
    if let_go_here():
        # A job's save that was let go of while the disk held it up here: the
        # story may have been deleted since, and nothing goes into the folder.
        with suppress(OSError):
            path.rmdir()
    return path


def has_folder(story_id: str, root: Path | None = None) -> bool:
    """Whether the story has been saved; never an error."""
    return is_safe_story_id(story_id) and story_dir(story_id, root).is_dir()


def kept_folder(story_id: str, root: Path | None = None) -> Path | None:
    """The story's folder, for a write into it that must find it there
    (`atomic.make_folders`): one that comes late never brings a deleted story
    back. None for Your characters', which nothing deletes: a picture may be
    drawn for them before anything else is kept there."""
    return None if story_id == COLLECTION_ID else story_dir(story_id, root)
