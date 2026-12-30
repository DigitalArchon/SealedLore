"""Reference pictures in the plot file editor.

A plot file is text, so its pictures are files in a `pictures/` folder beside
it, named on the item's own lines (`- picture: pictures/john.png | front
view`). The folder travels with the file: a story is shared as the two
together. Adding a picture copies it there as any added picture is copied
(hidden data removed, scaled if large); the original is never touched.

The strip edits an item's list in place, as the story's own strip does
(`ref_images.RefImageStrip`), and says when it has changed. A character's
pictures carry labels too (`| look: armour | expression: angry`, for looks:
engine/looks.py), edited with the caption in the story's own dialog.

On a story, the editor's folder is a copy of the story's pictures
(`mirror_story_pictures`), each where the story's folder has it: a picture
added goes there, never into the story's own folder, and reaches a story only
when the editor saves one (engine/story_plot.py `apply_document`).
"""

from __future__ import annotations

import atexit
import inspect
import os
import re
import shutil
import tempfile
import weakref
from collections.abc import Callable, Iterable
from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from sealedlore.engine.looks import look_words
from sealedlore.gui import file_dialogs, user_files
from sealedlore.gui.crop_dialog import cropped_picture
from sealedlore.gui.picture_labels import LABELS_LABEL, LABELS_TIP, edit_labels
from sealedlore.gui.ref_images import PICTURE_FILTER, THUMB, inside, picture_bytes, thumbnail
from sealedlore.ids import new_id
from sealedlore.models.image import ImageRef
from sealedlore.models.plot_file import PictureDoc
from sealedlore.storage import disk
from sealedlore.storage.images import bundle_refs, is_safe_relative
from sealedlore.storage.repository import StoryBundle

PICTURES_DIR = "pictures"
# The folder the plot file is in; None until the file has been saved.
Folder = Callable[[], "Path | None"]
# Save the file (asking where), and say whether it was saved.
SaveFirst = Callable[[], bool]


def _file_name(owner: str, suffix: str) -> str:
    """`john-carver-3f2a9c.png`: readable in the folder, and never the name
    of a picture already there."""
    slug = re.sub(r"[^a-z0-9]+", "-", owner.lower()).strip("-")[:40] or "picture"
    return f"{slug}-{new_id()[:6]}{suffix}"


def add_picture(source: Path, folder: Path, owner: str, caption: str = "") -> PictureDoc:
    """Copy a picture into the plot file's pictures folder. Raises ValueError
    (not a picture the app reads) or OSError."""
    data, suffix = picture_bytes(source)
    return keep_picture(data, suffix, folder, owner, caption)


def keep_picture(
    data: bytes, suffix: str, folder: Path, owner: str, caption: str = ""
) -> PictureDoc:
    """A picture already prepared (`picture_bytes`, or cropped) written into
    the plot file's pictures folder; one on a network share written there
    off the window's thread (gui/user_files.py: on the window's thread a
    share that had gone froze it). Raises OSError, or ValueError on Cancel."""
    target_dir = folder / PICTURES_DIR
    name = _file_name(owner, suffix)
    if disk.remote(target_dir):
        try:
            user_files.write_bytes(target_dir / name, data)
        except user_files.Cancelled as exc:
            raise ValueError(f"{name} wasn't written: Cancel was pressed") from exc
        return PictureDoc(file=f"{PICTURES_DIR}/{name}", caption=caption)
    target_dir.mkdir(parents=True, exist_ok=True)
    tmp = target_dir / (name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, target_dir / name)
    return PictureDoc(file=f"{PICTURES_DIR}/{name}", caption=caption)


def copy_pictures(pictures: Iterable[PictureDoc], old: Path, new: Path) -> list[str]:
    """After Save as… into another folder: take the pictures along, each at
    the same place under the new folder. A picture already there is left as
    it is. Returns the ones that couldn't be copied. Either folder on a
    network share, the copying is done off the window's thread, a share
    that doesn't answer giving up the rest (gui/user_files.py)."""
    if disk.remote(old) or disk.remote(new):
        try:
            return user_files.off_the_window(
                "Copying the pictures beside the plot file…",
                lambda cancel: _copy_pictures(list(pictures), old, new, cancel),
                lasting=True,
            )
        except (OSError, user_files.Cancelled):
            return [picture.file for picture in pictures]
    return _copy_pictures(pictures, old, new)


def _copy_pictures(pictures: Iterable[PictureDoc], old: Path, new: Path, cancel=None) -> list[str]:  # noqa: ANN001 - threading.Event | None
    failed: list[str] = []
    for picture in pictures:
        source, target = inside(old, picture.file), inside(new, picture.file)
        if source is None or target is None:
            failed.append(picture.file)
            continue
        if cancel is not None:
            # Each look and copy by a Python of storage/disk.py's own.
            try:
                if not disk.is_file(target, disk.SHARE_SECONDS):
                    data = disk.read_bytes(source, cancel=cancel, within=old)
                    disk.write_bytes(target, data, cancel=cancel)
            except OSError:
                failed.append(picture.file)
            continue
        if not source.is_file():
            failed.append(picture.file)
            continue
        if target.exists():
            continue
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        except OSError:
            failed.append(picture.file)
    return failed


def mirror_story_pictures(bundle: StoryBundle, story_folder: Path | None) -> Path:
    """A folder of the story's own pictures, for the editor to show and add
    to, each at the place the story's folder has it: hard-linked where the
    file system allows (nothing is copied), else copied. Removed when the
    editor leaves the story (`forget_folder`), or at the latest when the app
    quits."""
    target = Path(tempfile.mkdtemp(prefix="sealedlore-plot-"))
    atexit.register(shutil.rmtree, target, True)
    story = bundle.story
    files = {ref.file for ref in bundle_refs(bundle)}
    if story.background_image:
        files.add(story.background_image)
    for relative in sorted(files):
        if not is_safe_relative(relative):
            continue
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        if relative in bundle.pending_files:
            destination.write_bytes(bundle.pending_files[relative])
            continue
        source = inside(story_folder, relative) if story_folder is not None else None
        if source is None or not source.is_file():
            continue  # shown as missing, as a plot file's would be
        try:
            os.link(source, destination)
        except OSError:
            shutil.copyfile(source, destination)
    return target


def forget_folder(folder: Path | None) -> None:
    if folder is not None:
        shutil.rmtree(folder, ignore_errors=True)


def saved_folder(parent: QWidget, folder: Folder | None, save_first: SaveFirst | None):
    """The folder pictures are kept in, saving the plot file first (asked)
    if it has none yet: None if there is still none."""
    found = folder() if folder is not None else None
    if found is not None or save_first is None:
        return found
    answer = QMessageBox.question(
        parent,
        "Save the plot file first",
        "Pictures are kept in a folder beside the plot file, so the file needs a place "
        "of its own first. Save it now?",
        QMessageBox.Save | QMessageBox.Cancel,
        QMessageBox.Save,
    )
    if answer != QMessageBox.Save or not save_first():
        return None
    return folder() if folder is not None else None


def choose_picture(
    parent: QWidget, folder: Folder | None, save_first: SaveFirst | None, *, crop: str, owner: str
) -> PictureDoc | None:
    """One picture from disk, offered for cropping first, kept in the folder."""
    target = saved_folder(parent, folder, save_first)
    if target is None:
        return None
    path, _ = file_dialogs.open_file_name(
        parent, "Choose a picture", str(Path.home()), PICTURE_FILTER
    )
    if not path:
        return None
    try:
        picture = cropped_picture(parent, Path(path), crop)
        return keep_picture(*picture, target, owner) if picture is not None else None
    except (OSError, ValueError) as exc:
        QMessageBox.warning(parent, "Couldn't add", str(exc))
        return None


def _as_ref(picture: PictureDoc) -> ImageRef:
    """A picture of the file as the story's labels dialog reads one."""
    return ImageRef(
        id=picture.file,
        file=picture.file,
        caption=picture.caption,
        look=picture.look,
        expression=picture.expression,
    )


def weakly(method):
    """A callable that returns the method, or None once its owner has gone."""
    if method is None:
        return lambda: None
    return weakref.WeakMethod(method) if inspect.ismethod(method) else lambda: method


class PlotPictureStrip(QWidget):
    """Thumbnails of one item's pictures, with add, caption (or labels) and
    remove."""

    changed = Signal()

    def __init__(
        self,
        folder: Folder | None = None,
        save_first: SaveFirst | None = None,
        crop: str = "free",
        *,
        labels: bool = False,
    ) -> None:
        """`crop`: the shape a picture added from disk is first offered at
        (engine/picture_shapes.py). `labels`: a character's, whose pictures
        carry a look and an expression beside the caption."""
        super().__init__()
        self._crop = crop
        self._labels = labels
        # Weakly: both are usually methods of the window this strip sits in,
        # and a widget holding its own window makes a cycle whose collection
        # has crashed PySide before (gui/attest_check.py).
        self._folder_ref = weakly(folder)
        self._save_ref = weakly(save_first)
        self._pictures: list[PictureDoc] | None = None
        self._owner = ""

        self.list = QListWidget()
        self.list.setObjectName("refImageList")
        self.list.setViewMode(QListWidget.IconMode)
        self.list.setFlow(QListWidget.LeftToRight)
        self.list.setWrapping(False)
        self.list.setIconSize(QSize(THUMB, THUMB))
        self.list.setMovement(QListWidget.Static)
        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list.setFixedHeight(THUMB + 44)
        self.list.setGridSize(QSize(THUMB + 24, THUMB + 28))
        self.list.setWordWrap(False)
        self.list.setTextElideMode(Qt.ElideRight)
        self.list.itemDoubleClicked.connect(self._edit_caption)
        self.list.currentItemChanged.connect(self._sync_buttons)

        self.add_button = QPushButton("Add…")
        self.add_button.setToolTip(
            "Pictures that come with the story: copied into a “pictures” folder beside the "
            "plot file, and put on this card when the file is imported"
        )
        self.add_button.clicked.connect(self._add)
        self.caption_button = QPushButton(LABELS_LABEL if labels else "Caption…")
        self.caption_button.setToolTip(
            LABELS_TIP if labels else "What the picture shows: 'front view', 'the north gate'"
        )
        self.caption_button.clicked.connect(lambda: self._edit_caption(self.list.currentItem()))
        self.remove_button = QPushButton("Remove")
        self.remove_button.setToolTip("Take it off this item. Its file stays in the folder.")
        self.remove_button.clicked.connect(self._remove)
        self.hint = QLabel("No pictures. Share the “pictures” folder along with the file.")
        self.hint.setObjectName("hintLabel")
        self.hint.setWordWrap(True)

        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.addWidget(self.add_button)
        buttons.addWidget(self.caption_button)
        buttons.addWidget(self.remove_button)
        buttons.addStretch(1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(self.list)
        layout.addWidget(self.hint)
        layout.addLayout(buttons)
        self.set_pictures(None, "")

    def set_pictures(self, pictures: list[PictureDoc] | None, owner: str) -> None:
        """Show (and edit in place) an item's list; None for no item."""
        self._pictures, self._owner = pictures, owner
        self.list.clear()
        folder = self._folder()
        for index, picture in enumerate(pictures or []):
            path = inside(folder, picture.file) if folder is not None else None
            # A plot file on a network share: its pictures aren't looked at or
            # read here, on the window's thread, each time an item is chosen (a
            # share that had gone froze the editor); they are named, and read
            # off it when a story is made of the file.
            away = path is not None and disk.remote(path)
            missing = path is None or (not away and not path.is_file())
            label = picture.caption or Path(picture.file).name
            if self._labels and (picture.look.strip() or picture.expression.strip()):
                label = look_words(_as_ref(picture))
            item = QListWidgetItem(f"{label} (missing)" if missing else label)
            item.setData(Qt.UserRole, index)
            if missing:
                tip = f"{picture.file}: no such file beside the plot file"
            elif away:
                tip = f"{picture.file}: on a network share, not shown here"
            else:
                tip = picture.file
            if picture.caption and label != picture.caption:
                tip += f"\n{picture.caption}"
            item.setToolTip(tip)
            if not missing and not away:
                item.setIcon(QIcon(thumbnail(path)))
            self.list.addItem(item)
        self.list.setVisible(bool(pictures))
        self.hint.setVisible(pictures is not None and not pictures)
        self.add_button.setEnabled(pictures is not None)
        self._sync_buttons()

    def _sync_buttons(self, *_args) -> None:
        selected = self.list.currentItem() is not None
        self.caption_button.setEnabled(selected)
        self.remove_button.setEnabled(selected)

    def _picture(self, item: QListWidgetItem | None) -> PictureDoc | None:
        if item is None or self._pictures is None:
            return None
        index = item.data(Qt.UserRole)
        return self._pictures[index] if 0 <= index < len(self._pictures) else None

    def _folder(self) -> Path | None:
        get = self._folder_ref()
        return get() if get is not None else None

    def _saved_folder(self) -> Path | None:
        """The plot file's folder, saving the file first if it has none."""
        return saved_folder(self, self._folder_ref(), self._save_ref())

    def set_story(self, story: bool) -> None:
        """On a story rather than a file: where an added picture goes, said
        as it is."""
        self.add_button.setToolTip(
            "Pictures for this card: kept with the story when the editor saves it"
            if story
            else "Pictures that come with the story: copied into a “pictures” folder beside "
            "the plot file, and put on this card when the file is imported"
        )
        self.remove_button.setToolTip(
            "Take it off this card when the editor saves the story"
            if story
            else "Take it off this item. Its file stays in the folder."
        )
        self.hint.setText(
            "No pictures."
            if story
            else "No pictures. Share the “pictures” folder along with the file."
        )

    def _add(self) -> None:
        if self._pictures is None:
            return
        folder = self._saved_folder()
        if folder is None:
            return
        paths, _ = file_dialogs.open_file_names(
            self, "Add pictures", str(Path.home()), PICTURE_FILTER
        )
        added, problems = False, []
        for number, path in enumerate(paths, 1):
            counter = f"{number} of {len(paths)}" if len(paths) > 1 else ""
            try:
                picture = cropped_picture(self, Path(path), self._crop, counter=counter)
                if picture is None:
                    continue  # this one left out
                self._pictures.append(keep_picture(*picture, folder, self._owner))
                added = True
            except (OSError, ValueError) as exc:
                problems.append(str(exc))
        if problems:
            QMessageBox.warning(self, "Couldn't add", "\n".join(problems))
        if added:
            self.set_pictures(self._pictures, self._owner)
            self.changed.emit()

    def _edit_caption(self, item: QListWidgetItem | None) -> None:
        picture = self._picture(item)
        if picture is None:
            return
        if self._labels:
            self._edit_labels(picture)
            return
        text, ok = QInputDialog.getText(
            self, "Caption", "What this picture shows:", text=picture.caption
        )
        if ok:
            picture.caption = text.strip()
            self.set_pictures(self._pictures, self._owner)
            self.changed.emit()

    def _edit_labels(self, picture: PictureDoc) -> None:
        """The caption, look and expression, in the story's own dialog, with
        the labels the item's other pictures use offered first."""
        others = [_as_ref(p) for p in self._pictures or [] if p is not picture]
        ref = _as_ref(picture)
        if not edit_labels(self, ref, others):
            return
        picture.caption, picture.look, picture.expression = ref.caption, ref.look, ref.expression
        self.set_pictures(self._pictures, self._owner)
        self.changed.emit()

    def _remove(self) -> None:
        picture = self._picture(self.list.currentItem())
        if picture is None or self._pictures is None:
            return
        # The file stays: another item, or a copy of the plot file, may name it.
        self._pictures.remove(picture)
        self.set_pictures(self._pictures, self._owner)
        self.changed.emit()
