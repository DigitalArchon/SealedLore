"""Image files and images.json.

Every picture lives under its story's `images/` folder: generated ones at the
top, reference pictures in `images/refs/`. Records point at them by a path
relative to the story folder, and every such path is checked to stay inside
it: archives and scenarios carry their own.

images.json has one writer, this module, and is never part of
`save_story_bundle`: a picture finishes on its own thread whenever it
finishes, and a session save rewriting the bundle from memory would drop it.

Pictures are kept with their hidden data removed (`storage.image_meta`);
`clean_story_images` does it for those saved before that was so.
"""

from __future__ import annotations

import shutil
import sys
from collections.abc import Iterable
from pathlib import Path, PurePosixPath

from sealedlore.models.character import Character
from sealedlore.models.image import GeneratedImage, ImageRef
from sealedlore.models.video import GeneratedVideo
from sealedlore.storage.atomic import atomic_write_bytes, atomic_write_json, read_json
from sealedlore.storage.image_meta import MetadataError, strip_metadata
from sealedlore.storage.paths import kept_folder, story_dir

IMAGES_DIR = "images"
REFS_DIR = "images/refs"
IMAGES_FILE = "images.json"
# Videos, their posters and last frames: under images/ so that every path
# check, backup and memory chat that holds pictures holds them too.
VIDEOS_DIR = "images/videos"
VIDEOS_FILE = "videos.json"
# A card's other files, each character's in a folder of their own
# (storage/collection.py).
ASSETS_DIR = "images/assets"
# Records, carried by backups and copies, and never part of a scenario. (A
# story kept from the map's days may still hold a world_art.json: nothing
# reads it, and a backup leaves it behind.)
RECORD_FILES = (IMAGES_FILE, VIDEOS_FILE)
# The images folder's own folders: a file by one of these names would stand
# where the folder belongs, and every picture in it after that fails.
# Compared casefolded, as a file system that ignores case would.
STORE_FOLDERS = frozenset(name.casefold() for name in (REFS_DIR, VIDEOS_DIR, ASSETS_DIR))

MEDIA_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}


def is_safe_relative(relative: str) -> bool:
    """A file inside the story's images folder: what any record (a picture,
    a video, a card's file, the background) may name.

    Never images.json or videos.json, which only this module writes (a
    record naming one, from someone's backup, would have a picture written
    over the story's records, or removed with it), nor one of the images
    folder's own folders, nor a name no file system takes (a NUL in it). On
    Windows a colon is refused too: "images/a:b.png" names stream b.png of a
    file "a" (NTFS), and "images/C:x" a drive-relative path."""
    path = PurePosixPath(relative)
    return (
        not path.is_absolute()
        and "\\" not in relative
        and "\x00" not in relative
        and not (sys.platform == "win32" and ":" in relative)
        and len(path.parts) >= 2
        and path.parts[0] == IMAGES_DIR
        and all(part not in ("", ".", "..") for part in path.parts)
        and path.as_posix().casefold() not in STORE_FOLDERS
    )


def is_story_file(relative: str) -> bool:
    """What a story's backup carries: a file inside its images folder, or one
    of its records (images.json, videos.json)."""
    return relative in RECORD_FILES or is_safe_relative(relative)


def story_path(story_id: str, relative: str, root: Path | None = None) -> Path:
    if not is_safe_relative(relative):
        raise ValueError(f"not a path inside the story's images: {relative!r}")
    return story_dir(story_id, root) / relative


def write_record_file(story_id: str, name: str, data: bytes, root: Path | None = None) -> None:
    """images.json or videos.json as a backup brought it, and nothing else."""
    if name not in RECORD_FILES:
        raise ValueError(f"not one of the story's records: {name!r}")
    write_bytes_atomic(story_dir(story_id, root) / name, data, kept_folder(story_id, root))


def write_bytes_atomic(path: Path, data: bytes, inside: Path | None = None) -> None:
    """`data` at `path`, all or nothing, as a JSON file is written
    (`atomic.atomic_write_bytes`): through a temp file of its own. All
    writers of one picture shared `<name>.tmp`, so one could swap in the
    other's half-written bytes, and the other's swap then found nothing."""
    atomic_write_bytes(path, data, inside=inside)


def write_story_file(story_id: str, relative: str, data: bytes, root: Path | None = None) -> None:
    write_bytes_atomic(story_path(story_id, relative, root), data, kept_folder(story_id, root))


def read_story_file(story_id: str, relative: str, root: Path | None = None) -> bytes | None:
    try:
        return story_path(story_id, relative, root).read_bytes()
    except (OSError, ValueError):
        return None


# --- generated images ---------------------------------------------------------


def load_generated_images(story_id: str, root: Path | None = None) -> list[GeneratedImage]:
    data = read_json(story_dir(story_id, root) / IMAGES_FILE, [])
    return [GeneratedImage.model_validate(item) for item in data]


def save_generated_images(
    story_id: str, images: Iterable[GeneratedImage], root: Path | None = None
) -> None:
    atomic_write_json(
        story_dir(story_id, root) / IMAGES_FILE,
        [image.model_dump() for image in images],
        inside=kept_folder(story_id, root),
    )


def add_generated_images(
    story_id: str, records: Iterable[GeneratedImage], root: Path | None = None
) -> list[GeneratedImage]:
    """Append to that story's images.json, whichever story is open."""
    images = [*load_generated_images(story_id, root), *records]
    save_generated_images(story_id, images, root)
    return images


def remove_generated_image(
    story_id: str, image_id: str, root: Path | None = None
) -> list[GeneratedImage]:
    """Drop a record and its file."""
    images = load_generated_images(story_id, root)
    kept = [image for image in images if image.id != image_id]
    for image in images:
        if image.id == image_id:
            try:
                story_path(story_id, image.file, root).unlink(missing_ok=True)
            except ValueError:
                pass
    save_generated_images(story_id, kept, root)
    return kept


# --- videos --------------------------------------------------------------------


def load_videos(story_id: str, root: Path | None = None) -> list[GeneratedVideo]:
    data = read_json(story_dir(story_id, root) / VIDEOS_FILE, [])
    return [GeneratedVideo.model_validate(item) for item in data]


def save_videos(story_id: str, videos: Iterable[GeneratedVideo], root: Path | None = None) -> None:
    atomic_write_json(
        story_dir(story_id, root) / VIDEOS_FILE,
        [video.model_dump() for video in videos],
        inside=kept_folder(story_id, root),
    )


def put_video(story_id: str, record: GeneratedVideo, root: Path | None = None) -> None:
    """Add a video's record to that story's videos.json, or replace it by id."""
    videos = load_videos(story_id, root)
    for index, video in enumerate(videos):
        if video.id == record.id:
            videos[index] = record
            break
    else:
        videos.append(record)
    save_videos(story_id, videos, root)


def remove_video(story_id: str, video_id: str, root: Path | None = None) -> None:
    """Drop a record and its files."""
    videos = load_videos(story_id, root)
    for video in videos:
        if video.id == video_id:
            for relative in (video.file, video.poster, video.last_frame):
                if relative:
                    try:
                        story_path(story_id, relative, root).unlink(missing_ok=True)
                    except ValueError:
                        pass
    save_videos(story_id, [v for v in videos if v.id != video_id], root)


def is_video_file(relative: str) -> bool:
    return relative.startswith(VIDEOS_DIR + "/") or relative == VIDEOS_FILE


# --- reference pictures -------------------------------------------------------


def owners_refs(
    cast: Iterable[Character], supporting: Iterable[Character], lore: Iterable
) -> list[ImageRef]:
    refs: list[ImageRef] = []
    for owner in [*cast, *supporting, *lore]:
        refs.extend(owner.reference_images)
    return refs


def bundle_refs(bundle) -> list[ImageRef]:
    """Every reference picture a bundle's cards and lore hold, and a simple
    chat's own."""
    return [
        *owners_refs(
            [*bundle.cast, *bundle.story.setup.set_aside],
            bundle.supporting.characters,
            bundle.lore,
        ),
        *bundle.story.reference_images,
    ]


def reference_files(bundle, root: Path | None = None) -> dict[str, bytes]:
    """The bytes of every reference picture in the bundle that is on disk,
    and of the background picture: what a scenario carries."""
    found: dict[str, bytes] = {}
    files = [ref.file for ref in bundle_refs(bundle)]
    if bundle.story.background_image:
        files.append(bundle.story.background_image)
    if bundle.story.style_picture:
        files.append(bundle.story.style_picture)
    files += [picture.file for picture in bundle.story.setup.opening_pictures]
    for relative in files:
        data = read_story_file(bundle.story.id, relative, root)
        if data is not None:
            found[relative] = data
    return found


def all_image_files(
    story_id: str, root: Path | None = None, *, videos: bool = True
) -> dict[str, bytes]:
    """Everything under images/, images.json and videos.json, for an archive.
    `videos=False` leaves videos and their records out (a backup can go
    without them: they are megabytes each)."""
    directory = story_dir(story_id, root)
    found: dict[str, bytes] = {}
    images = directory / IMAGES_DIR
    if images.is_dir():
        for path in sorted(images.rglob("*")):
            if path.is_file() and not path.name.endswith(".tmp"):
                found[path.relative_to(directory).as_posix()] = path.read_bytes()
    for name in RECORD_FILES:
        if (directory / name).is_file():
            found[name] = (directory / name).read_bytes()
    return found if videos else without_videos(found)


def without_videos(files: dict[str, bytes]) -> dict[str, bytes]:
    return {relative: data for relative, data in files.items() if not is_video_file(relative)}


def clean_story_images(story_id: str, root: Path | None = None) -> list[str]:
    """Strip every picture in the story's folder, in place; the pictures
    that can't be, by path. Those stay as they are, and are refused if
    anything tries to send them or put them in a scenario."""
    directory = story_dir(story_id, root)
    failed: list[str] = []
    images = directory / IMAGES_DIR
    if not images.is_dir():
        return failed
    for path in sorted(images.rglob("*")):
        if not path.is_file() or path.name.endswith(".tmp"):
            continue
        if is_video_file(path.relative_to(directory).as_posix()):
            continue  # stripped as they arrive (engine.videos)
        data = path.read_bytes()
        try:
            clean = strip_metadata(data)
        except MetadataError:
            failed.append(path.relative_to(directory).as_posix())
            continue
        if clean != data:
            write_bytes_atomic(path, clean)
    return failed


class _CopyStopped(Exception):
    """A picture that couldn't be copied, its reason the cause."""


def _copied(source: str, target: str) -> str:
    try:
        return shutil.copy2(source, target)
    except OSError as exc:
        # copytree keeps an OSError and goes on: every picture tried on a
        # full disk, and a list of them all for a reason.
        raise _CopyStopped from exc


def copy_image_files(source_id: str, target_id: str, root: Path | None = None) -> None:
    """One story's pictures and their records to another's folder. The first
    that can't be copied stops it, with that file's own OSError."""
    source = story_dir(source_id, root)
    target = story_dir(target_id, root)
    if (source / IMAGES_DIR).is_dir():
        try:
            shutil.copytree(
                source / IMAGES_DIR,
                target / IMAGES_DIR,
                dirs_exist_ok=True,
                copy_function=_copied,
            )
        except _CopyStopped as exc:
            raise exc.__cause__ from None
    for name in RECORD_FILES:
        if (source / name).is_file():
            shutil.copy2(source / name, target / name)
