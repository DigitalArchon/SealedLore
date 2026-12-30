"""Where a story's pictures are kept: its folder, or memory.

Every picture read and write goes through a store: the generated pictures
and images.json, reference pictures, the background, and the log entries a
picture's job writes. A story on disk has `DiskPictures`, which is
`storage.images` and the story's API log as they always were. A chat kept in
memory only has `MemoryPictures`, which holds the same things in this process
and nowhere else (the author, Sept 2026: pictures in a memory chat, kept in
memory, with a way to export them).

A picture's job runs on its own thread and writes through the store while the
window reads it, so `MemoryPictures` takes a lock. Records are still added on
the GUI thread only (`add_images`), as images.json has always had one writer.
"""

from __future__ import annotations

import itertools
import json
import threading
from collections.abc import Callable, Hashable, Iterable, Mapping
from contextlib import suppress
from pathlib import Path, PurePosixPath
from typing import Any, Protocol

from sealedlore.ids import new_id, utc_now_iso
from sealedlore.models.image import GeneratedImage
from sealedlore.models.video import GeneratedVideo
from sealedlore.storage.images import (
    IMAGES_FILE,
    VIDEOS_FILE,
    UnreadRecords,
    add_generated_images,
    all_image_files,
    begin_records_again,
    is_safe_relative,
    load_generated_images,
    load_videos,
    put_video,
    read_story_file,
    readable_images,
    remove_generated_image,
    remove_video,
    story_path,
    write_story_file,
)
from sealedlore.storage.paths import story_dir
from sealedlore.storage.repository import append_api_log, set_aside


class PictureStore(Protocol):
    def read(self, relative: str) -> bytes | None: ...
    def stamp(self, relative: str) -> Hashable | None: ...
    def write(self, relative: str, data: bytes) -> None: ...
    def remove(self, relative: str) -> None: ...
    def images(self) -> list[GeneratedImage]: ...
    def add_images(self, records: Iterable[GeneratedImage]) -> None: ...
    def remove_image(self, image_id: str) -> None: ...
    def videos(self) -> list[GeneratedVideo]: ...
    def put_video(self, record: GeneratedVideo) -> None: ...
    def remove_video(self, video_id: str) -> None: ...
    def all_files(self) -> dict[str, bytes]: ...
    def alive(self) -> bool: ...
    def log(self, kind: str, body: dict[str, Any]) -> str: ...

    # What a service has been paid for: `write` and `log`, but with no room on
    # the disk it is held, and goes with the next `add_images`, `put_video` or
    # `write_held` (for a call that brought nothing to add).
    def keep(self, relative: str, data: bytes) -> None: ...
    def log_paid(self, kind: str, body: dict[str, Any]) -> str: ...
    def write_held(self) -> None: ...

    # What the store had to do to record something (a list of records that
    # couldn't be read, set aside and begun again), for the author: each
    # sentence given once.
    def take_notices(self) -> list[str]: ...


def file_name(relative: str) -> str:
    """A picture's name, as a save dialog offers it."""
    return PurePosixPath(relative).name


# What `take_notices` has to give, by the story's folder: a session hands out a
# new `DiskPictures` each time it is asked for its store, so what one had to do
# is said by whichever is asked next. The window's thread only, as the records are.
_NOTICES: dict[str, list[str]] = {}


class DiskPictures:
    """A story's own folder (`storage.images`), and its API log."""

    def __init__(
        self,
        story_id: str,
        root: Path | None = None,
        *,
        in_use: Callable[[], bool] | None = None,
    ) -> None:
        self.story_id = story_id
        self.root = root
        self._in_use = in_use  # whether the story is open here (`alive`)
        # What the disk had no room for (`keep`, `log_paid`), oldest first.
        # A job adds to its end; the window's thread takes from its front.
        self._waiting: list[Callable[[], object]] = []

    def read(self, relative: str) -> bytes | None:
        return read_story_file(self.story_id, relative, self.root)

    def stamp(self, relative: str) -> Hashable | None:
        """What the file is now, to tell a copy read from it before from one
        written since (an edit, a file under a name used before): its path,
        inode, size and modification time. None for no such file."""
        try:
            path = story_path(self.story_id, relative, self.root)
            found = path.stat()
        except (OSError, ValueError):
            return None
        return (str(path), found.st_ino, found.st_size, found.st_mtime_ns)

    def write(self, relative: str, data: bytes) -> None:
        write_story_file(self.story_id, relative, data, self.root)

    def keep(self, relative: str, data: bytes) -> None:
        self._now_or_later(lambda: self.write(relative, data))

    def _now_or_later(self, write: Callable[[], object]) -> None:
        """Never an error of the disk's: the picture this is for is paid for,
        and would be lost with it. The window is told as the job ends, and
        tries again until it is written (gui/window_saves.py). Nothing is held
        for a story deleted meanwhile."""
        if not self._waiting:
            try:
                write()
                return
            except OSError:
                if not self.alive():
                    return
        self._waiting.append(write)

    def write_held(self) -> None:
        while self._waiting:
            try:
                self._waiting[0]()
            except OSError:
                if self.alive():
                    raise
                self._waiting.clear()  # deleted meanwhile
                return
            self._waiting.pop(0)

    def remove(self, relative: str) -> None:
        try:
            path = story_path(self.story_id, relative, self.root)
            path.unlink(missing_ok=True)
        except (OSError, ValueError):
            return
        if len(PurePosixPath(relative).parts) > 3:
            # A folder of one owner's files (a character's card files,
            # storage/collection.py) goes with its last file; the images
            # folder's own folders stay, empty or not.
            try:
                path.parent.rmdir()
            except OSError:
                pass  # not empty yet

    def images(self) -> list[GeneratedImage]:
        # Read each time: a job may have added one since.
        return load_generated_images(self.story_id, self.root)

    def readable_images(self) -> list[GeneratedImage]:
        """Those of a damaged list that can be read (storage/images.py)."""
        return readable_images(self.story_id, self.root)

    def add_images(self, records: Iterable[GeneratedImage]) -> None:
        self.write_held()
        records = list(records)
        try:
            add_generated_images(self.story_id, records, self.root)
        except UnreadRecords as exc:
            self._begin_again(exc)
            add_generated_images(self.story_id, records, self.root)

    def mend_lists(self) -> None:
        """As the story opens: a list of its pictures or videos that can't
        be read is set aside and begun again now (`_begin_again`), and said
        (`take_notices`). Left until a picture was next paid for, the end
        of every job stopped at it (the cost not counted, a turn that waited
        neither sent nor given back), a backup made couldn't be read back,
        and every open said part of the story couldn't be shown. A list the
        disk won't open, or with no room to set it aside, is left for the
        next try."""
        for read in (self.images, self.videos):
            try:
                read()
            except UnreadRecords as exc:
                with suppress(OSError):
                    self._begin_again(exc, made=False)
            except OSError:
                pass

    def _begin_again(self, unread: UnreadRecords, *, made: bool = True) -> None:
        """images.json or videos.json can't be read, and a record has to go in
        it: a picture or a video that is paid for, which used to be lost
        there without a word (adding it read the file first, and that raised
        where nothing caught it). The file is kept beside itself as it is
        (`images.json.broken`, as nodes.json's is: never written over), and
        begun again with whatever of it can be read. An OSError (no room for
        the copy, a file that can't be opened) leaves everything as it was,
        for the caller to try again."""
        path = story_dir(self.story_id, self.root) / unread.name
        aside = set_aside(path, path.read_bytes())
        kept = begin_records_again(self.story_id, unread.name, self.root)
        what = "pictures" if unread.name == IMAGES_FILE else "videos"
        if kept:
            records = "the one record" if kept == 1 else f"the {kept} records"
            begun = f"a new list was begun with {records} of it that could be read"
            rest = f"Any of the {what} it listed that the new list doesn't are"
        else:
            begun = "a new list was begun"
            rest = f"The {what} it listed are"
        why = ", so that what was just made is on record" if made else ""
        _NOTICES.setdefault(str(path.parent), []).append(
            f"{unread.name}, the list of {what} made here, couldn't be read ({unread.why}). "
            f"It is kept as {aside.name}, and {begun}{why}. "
            f"{rest} still in the images folder, but aren't shown any more."
        )

    def take_notices(self) -> list[str]:
        return _NOTICES.pop(str(story_dir(self.story_id, self.root)), [])

    def remove_image(self, image_id: str) -> None:
        remove_generated_image(self.story_id, image_id, self.root)

    def videos(self) -> list[GeneratedVideo]:
        return load_videos(self.story_id, self.root)

    def put_video(self, record: GeneratedVideo) -> None:
        self.write_held()
        try:
            put_video(self.story_id, record, self.root)
        except UnreadRecords as exc:
            self._begin_again(exc)
            put_video(self.story_id, record, self.root)

    def remove_video(self, video_id: str) -> None:
        remove_video(self.story_id, video_id, self.root)

    def all_files(self) -> dict[str, bytes]:
        return all_image_files(self.story_id, self.root)

    def alive(self) -> bool:
        # Deleted while a picture was drawn: nothing is kept for it. (Nor would
        # writing it bring the folder back: `paths.kept_folder`.) SealedLore
        # closes a story before it deletes it: one still open whose folder has
        # gone was taken away from outside, and is saved again from memory, so
        # what is paid for waits for that.
        if self._in_use is not None and self._in_use():
            return True
        return (story_dir(self.story_id, self.root) / "story.json").is_file()

    def log(self, kind: str, body: dict[str, Any]) -> str:
        entry = self._entry(kind, body)
        append_api_log(self.story_id, entry, self.root)
        return entry["id"]

    def log_paid(self, kind: str, body: dict[str, Any]) -> str:
        entry = self._entry(kind, body)
        self._now_or_later(lambda: append_api_log(self.story_id, entry, self.root))
        return entry["id"]

    @staticmethod
    def _entry(kind: str, body: dict[str, Any]) -> dict[str, Any]:
        return {"id": new_id(), "kind": kind, "at": utc_now_iso(), **body}


# Every write to a memory store, numbered across the process: a file's
# number is its stamp (`MemoryPictures.stamp`).
_WRITES = itertools.count(1)


class MemoryPictures:
    """A memory-only chat's pictures, in this process only.

    `log` is the session's own (`StorySession._log`), which keeps a memory
    chat's log in memory. Once closed, with the chat, it holds nothing and
    takes nothing: a picture that finishes afterwards is dropped.
    """

    def __init__(
        self,
        log: Callable[[str, dict[str, Any]], str],
        files: Mapping[str, bytes] | None = None,
    ) -> None:
        self._log = log
        self._lock = threading.Lock()
        self._files: dict[str, bytes] = {}
        self._stamps: dict[str, int] = {}
        self._images: list[GeneratedImage] = []
        self._videos: list[GeneratedVideo] = []
        self._closed = False
        for relative, data in (files or {}).items():
            if relative == IMAGES_FILE:
                self._images = [
                    GeneratedImage.model_validate(item) for item in json.loads(data or b"[]")
                ]
            elif relative == VIDEOS_FILE:
                self._videos = [
                    GeneratedVideo.model_validate(item) for item in json.loads(data or b"[]")
                ]
            elif is_safe_relative(relative):
                self._files[relative] = data
                self._stamps[relative] = next(_WRITES)

    @staticmethod
    def _checked(relative: str) -> str:
        if not is_safe_relative(relative):
            raise ValueError(f"not a path inside the story's images: {relative!r}")
        return relative

    def read(self, relative: str) -> bytes | None:
        with self._lock:
            return self._files.get(relative)

    def stamp(self, relative: str) -> Hashable | None:
        """The number of the write that put the file there (unique in the
        process), None for no such file."""
        with self._lock:
            number = self._stamps.get(relative)
        return ("memory", number) if number is not None else None

    def write(self, relative: str, data: bytes) -> None:
        relative = self._checked(relative)
        with self._lock:
            if not self._closed:
                self._files[relative] = data
                self._stamps[relative] = next(_WRITES)

    keep = write  # memory has no disk to be full

    def write_held(self) -> None:
        """Nothing is ever held."""

    def take_notices(self) -> list[str]:
        """Nor is there a file that couldn't be read."""
        return []

    def remove(self, relative: str) -> None:
        with self._lock:
            self._files.pop(relative, None)
            self._stamps.pop(relative, None)

    def images(self) -> list[GeneratedImage]:
        with self._lock:
            return list(self._images)

    def add_images(self, records: Iterable[GeneratedImage]) -> None:
        with self._lock:
            if not self._closed:
                self._images.extend(records)

    def remove_image(self, image_id: str) -> None:
        with self._lock:
            for image in self._images:
                if image.id == image_id:
                    self._files.pop(image.file, None)
                    self._stamps.pop(image.file, None)
            self._images = [image for image in self._images if image.id != image_id]

    def videos(self) -> list[GeneratedVideo]:
        with self._lock:
            return list(self._videos)

    def put_video(self, record: GeneratedVideo) -> None:
        with self._lock:
            if self._closed:
                return
            ids = [video.id for video in self._videos]
            if record.id in ids:
                self._videos[ids.index(record.id)] = record
            else:
                self._videos.append(record)

    def remove_video(self, video_id: str) -> None:
        with self._lock:
            for video in self._videos:
                if video.id == video_id:
                    for relative in (video.file, video.poster, video.last_frame):
                        self._files.pop(relative, None)
                        self._stamps.pop(relative, None)
            self._videos = [video for video in self._videos if video.id != video_id]

    def all_files(self) -> dict[str, bytes]:
        """As `storage.images.all_image_files` has them, for a backup."""
        with self._lock:
            found = dict(sorted(self._files.items()))
            if self._images:
                found[IMAGES_FILE] = json.dumps(
                    [image.model_dump() for image in self._images], indent=2
                ).encode("utf-8")
            if self._videos:
                found[VIDEOS_FILE] = json.dumps(
                    [video.model_dump() for video in self._videos], indent=2
                ).encode("utf-8")
            return found

    def alive(self) -> bool:
        return not self._closed

    def log(self, kind: str, body: dict[str, Any]) -> str:
        return self._log(kind, body)

    log_paid = log

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._files.clear()
            self._stamps.clear()
            self._images.clear()
            self._videos.clear()
