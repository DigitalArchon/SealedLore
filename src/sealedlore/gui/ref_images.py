"""Reference pictures on a character or lore entry, and bringing picture files in.

A picture added here is copied into the story's `images/refs/` (through its
picture store: the story's folder, or a memory-only chat's memory), so the
original can move or change and the story (and its archive) keeps it. A large
one is scaled so its longest side is 2048 pixels and saved as JPEG (PNG when
it has transparency): an image model gets the look from far less than a
camera's full frame, and the endpoint takes about 4 MB a picture.

Every copy has its hidden data removed (`storage.image_meta`): a picture
kept as it is loses it without being re-encoded; one that can't be stripped
that way is re-encoded, which carries none over.

Qt ignores a photo's EXIF orientation unless asked, so pictures are read
through `load_image` / `load_pixmap` (a file) or `image_of` / `pixmap_of`
(bytes from a story's store), which apply it: a phone's portrait photo shows
upright, and one that is scaled is stored upright.
"""

from __future__ import annotations

import base64
import errno
import os
import threading
from collections.abc import Callable
from pathlib import Path, PurePath

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject, QSize, Qt, Signal
from PySide6.QtGui import QIcon, QImage, QImageReader, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from sealedlore.engine.looks import look_words
from sealedlore.engine.plot_md import ParsedPlotFile, PlotProblem
from sealedlore.gui import file_dialogs, user_files
from sealedlore.gui.image_codec import (
    HEAD_BYTES,
    encoded,
    raster_format,
    read_image,
    read_size,
)
from sealedlore.gui.picture_words import AGAIN_LABEL, EDIT_LABEL
from sealedlore.gui.plain_text import short
from sealedlore.gui.wrap_row import WrapRow
from sealedlore.ids import new_id
from sealedlore.models.image import ImageRef
from sealedlore.storage import disk
from sealedlore.storage.image_meta import (
    PIXELS_MOST,
    MetadataError,
    picture_kind,
    raster_kind,
    strip_metadata,
)
from sealedlore.storage.images import IMAGES_DIR, REFS_DIR
from sealedlore.storage.picture_store import PictureStore
from sealedlore.storage.tavern_cards import TavernCard
from sealedlore.threads import Stopped, let_go_here

MAX_SIDE = 2048
# Files over this are re-encoded even when small enough in pixels.
MAX_BYTES = 3 * 1024 * 1024
# The largest picture file read, on a network share (where it is read whole
# first, `load_image`) or on this computer: none of any use is larger.
PICTURE_FILE_MOST = 256 * 1024 * 1024
# The most pixels a picture from someone else's backup, scenario or card may
# keep (`clean_incoming`) is storage's `PIXELS_MOST`, the command line's too.
# Past this a picture isn't read even to be made smaller (Qt reads none of
# four bytes a pixel that is larger): it is left out.
PIXELS_READ_MOST = 64_000_000
KEPT_AS_IS = {".png", ".jpg", ".jpeg", ".webp"}
THUMB = 88
PICTURE_FILTER = "Pictures (*.png *.jpg *.jpeg *.webp *.bmp *.gif);;All files (*)"

# Where the open story keeps its pictures; None with no story open.
StoryPictures = Callable[[], "PictureStore | None"]


def _encoded(image: QImage, fmt: str, quality: int = -1) -> bytes:
    """The picture as a file of this kind. Never begun once Cancel has let go
    of what it was for: a large PNG takes seconds to write, with every other
    picture waiting for it (`image_codec.CODEC_LOCK`)."""
    if let_go_here():
        raise Stopped()
    return encoded(image, fmt, quality)


def load_image(path: Path) -> QImage:
    """A picture file as it should be seen: its EXIF orientation applied, and
    one pixel a pixel (Qt reads "face@2x.png" as twice as dense, and the crop
    dialog drew it at half size under a full-size frame). Read as the kind
    of picture its first bytes say it is, never by its name
    (gui/image_codec.py): a null image for anything else."""
    if user_files.remote(path):
        # Not opened on this thread: a share that has gone would hold it for
        # good. Read whole off it (gui/user_files.py), then made a picture.
        try:
            image = image_of(user_files.read_bytes(path, limit=PICTURE_FILE_MOST))
        except (OSError, user_files.Cancelled):
            return QImage()
        image.setDevicePixelRatio(1.0)
        return image
    try:
        with open(path, "rb") as file:
            head = file.read(HEAD_BYTES)
    except OSError:
        return QImage()
    image = read_image(lambda: QImageReader(str(path)), raster_format(head))
    image.setDevicePixelRatio(1.0)
    return image


def load_pixmap(path: Path) -> QPixmap:
    image = load_image(path)
    return QPixmap() if image.isNull() else QPixmap.fromImage(image)


def image_of(data: bytes | None) -> QImage:
    """A picture's bytes as they should be seen, as `load_image` reads a file."""
    fmt = raster_format(data)
    if not data or fmt is None:
        return QImage()
    array = QByteArray(data)
    buffer = QBuffer(array)
    buffer.open(QIODevice.ReadOnly)
    image = read_image(lambda: QImageReader(buffer), fmt)
    buffer.close()
    return image


def shape_of(data: bytes | None) -> QSize:
    """The size `image_of` would give these bytes, read from the picture's
    header alone: nothing is decoded (an empty size for none that reads)."""
    fmt = raster_format(data)
    if not data or fmt is None:
        return QSize()
    array = QByteArray(data)
    buffer = QBuffer(array)
    buffer.open(QIODevice.ReadOnly)
    size = read_size(lambda: QImageReader(buffer), fmt)
    buffer.close()
    return size


def pixmap_of(data: bytes | None) -> QPixmap:
    image = image_of(data)
    return QPixmap() if image.isNull() else QPixmap.fromImage(image)


def pixmap_within(data: bytes | None, box: QSize) -> QPixmap:
    """A picture's bytes as `pixmap_of` reads them, no larger than `box` (its
    shape kept, and never enlarged): for a view that shows it no larger.
    Whole, a 2048-pixel picture is 16 MB for as long as it is held.

    Read whole and then scaled, as the view itself would scale it, so what is
    shown is the same to the pixel. Having the decoder scale it
    (`QImageReader.setScaledSize`) read a picture in two thirds of the time
    and lost detail: a JPEG's text and fine lines came out visibly softer.
    """
    return within(pixmap_of(data), box.width(), box.height())


# How a picture read whole is brought to the size it is shown at
# (`picture_cache.PictureCache` keeps it by which).


def within(pixmap: QPixmap, width: int, height: int) -> QPixmap:
    """`pixmap` no larger than `width` by `height`, its shape kept and never
    enlarged (a picture in the transcript)."""
    size = pixmap.size()
    if size.width() <= width and size.height() <= height:
        return pixmap
    return pixmap.scaled(
        size.scaled(QSize(width, height), Qt.KeepAspectRatio),
        Qt.KeepAspectRatio,
        Qt.SmoothTransformation,
    )


def fit(pixmap: QPixmap, width: int, height: int) -> QPixmap:
    """`pixmap` as large as fits `width` by `height`, its shape kept (a
    thumbnail)."""
    if pixmap.isNull():
        return QPixmap()
    return pixmap.scaled(width, height, Qt.KeepAspectRatio, Qt.SmoothTransformation)


# A picture scaled to fill a space is at most this many times the space
# before what doesn't show is cut off.
FILLED_MOST = 8


def filling(pixmap: QPixmap, width: int, height: int, above: int = 2) -> QPixmap:
    """`pixmap` filling `width` by `height`, its shape kept: what doesn't fit
    is cut off, across at both sides alike, down with one part in `above` of
    it from the top (a half: the middle shows).

    Every space a picture fills goes through here. Scaled whole, a picture
    much longer than the space costs as much memory as its shape says: one
    20,000 wide and 20 high, a few hundred bytes as a file, was a million
    across behind the story. Such a picture is cut to the part that shows
    first, and then scaled."""
    if pixmap.isNull() or width < 1 or height < 1:
        return QPixmap()
    size = pixmap.size()
    whole = size.scaled(QSize(width, height), Qt.KeepAspectRatioByExpanding)
    x = max(0, (whole.width() - width) // 2)
    y = max(0, (whole.height() - height) // above)
    if whole.width() * whole.height() <= FILLED_MOST * width * height:
        scaled = pixmap.scaled(
            width, height, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation
        )
        return scaled.copy(x, y, width, height)

    def shown(start: int, length: int, scaled: int, full: int) -> tuple[int, int]:
        """The same stretch in the picture's own pixels: at least one."""
        first = min(start * full // scaled, full - 1)
        return first, max(1, min(-(-length * full // scaled), full - first))

    left, across = shown(x, width, whole.width(), size.width())
    top, down = shown(y, height, whole.height(), size.height())
    part = pixmap.copy(left, top, across, down)
    return part.scaled(width, height, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)


def cover(pixmap: QPixmap, width: int, height: int) -> QPixmap:
    """The picture filling `width` by `height`, cut from the top (a face is
    near the top of a portrait), centred across (the cast board's cells, the
    People page)."""
    return filling(pixmap, width, height, above=6)


def picture_bytes(source: Path) -> tuple[bytes, str]:
    """A picture file's bytes and extension, its hidden data removed, and
    scaled and re-encoded if needed.

    Raises ValueError when the file isn't a picture Qt can read.
    """
    if user_files.remote(source):
        # Read once, off the window's thread (a share may have gone).
        try:
            data = user_files.read_bytes(source, limit=PICTURE_FILE_MOST)
        except user_files.Cancelled as exc:
            raise ValueError(f"{source.name} wasn't read: cancelled") from exc
        except OSError as exc:
            raise ValueError(f"{source.name} couldn't be read: {exc}") from exc
        image = image_of(data)
        if image.isNull():
            raise ValueError(f"{source.name} isn't a picture this app can read")
        return _prepared(image, data, source.suffix)
    try:
        # By its size, before any of it is read: a file on this computer was
        # read whole whatever its size (a small picture with gigabytes after
        # it, as a zip of a plot's folder can unpack to).
        if source.stat().st_size > PICTURE_FILE_MOST:
            raise OSError(f"{source.name} is larger than any file of its kind")
    except OSError as exc:
        raise ValueError(f"{source.name} couldn't be read: {exc}") from exc
    image = load_image(source)
    if image.isNull():
        raise ValueError(f"{source.name} isn't a picture this app can read")
    return _prepared(image, source.read_bytes(), source.suffix)


def picture_bytes_of(data: bytes, suffix: str) -> tuple[bytes, str]:
    """As `picture_bytes`, for a picture already held as bytes (one the
    story made, used as a reference)."""
    image = image_of(data)
    if image.isNull():
        raise ValueError("that isn't a picture this app can read")
    return _prepared(image, data, suffix)


def _prepared(image: QImage, data: bytes, suffix: str) -> tuple[bytes, str]:
    if (
        suffix.lower() in KEPT_AS_IS
        and len(data) <= MAX_BYTES
        and max(image.width(), image.height()) <= MAX_SIDE
    ):
        try:
            data = strip_metadata(data)
            return data, picture_kind(data)
        except MetadataError:
            pass  # re-encoded below instead
    if max(image.width(), image.height()) > MAX_SIDE:
        image = image.scaled(MAX_SIDE, MAX_SIDE, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    # The orientation is in the pixels now. Qt copies a file's text (PNG
    # text, XMP, comments) into what it writes, so this is stripped too.
    if image.hasAlphaChannel():
        return strip_metadata(_encoded(image, "PNG")), ".png"
    encoded = _encoded(image.convertToFormat(QImage.Format_RGB32), "JPEG", 90)
    return strip_metadata(encoded), ".jpg"


def clean_incoming(files: dict[str, bytes], said: list[str] | None = None) -> dict[str, bytes]:
    """A scenario's or a backup's files with nothing hidden left in their
    pictures. Storage strips what it can in place (JPEG, PNG, WebP) and,
    having no Qt, keeps anything else as it came; such a picture (a GIF, a
    BMP, a JPEG it can't follow) is re-encoded here, as one added from disk
    is. Records, videos (storage strips those) and anything that isn't a
    picture are left as they are. A picture neither can clean (an iPhone's
    HEIC, which Qt can't read) is left out: kept, it brought its hidden data
    in with it.

    A picture of more pixels than `PIXELS_MOST`, by its header alone, is made
    smaller to fit that (re-encoded, which carries nothing hidden over), and
    one past `PIXELS_READ_MOST` is left out. `said`: a sentence for each of
    the two, and for pictures left out for their hidden data, is added to it,
    for the import to tell the author."""
    from sealedlore.storage.images import RECORD_FILES
    from sealedlore.storage.video_meta import is_mp4

    cleaned: dict[str, bytes] = {}
    smaller = too_large = unclean = 0
    for relative, data in files.items():
        if let_go_here():
            raise Stopped()  # Cancel: these pictures are no one's any more
        cleaned[relative] = data
        if relative in RECORD_FILES or is_mp4(data):
            continue
        pixels = _pixels(data)
        if pixels > PIXELS_MOST:
            shrunk = _made_smaller(data) if pixels <= PIXELS_READ_MOST else None
            if shrunk is None:
                del cleaned[relative]
                too_large += 1
            else:
                cleaned[relative] = shrunk
                smaller += 1
            continue
        try:
            cleaned[relative] = strip_metadata(data)
            continue
        except MetadataError:
            pass
        image = image_of(data)
        if image.isNull():
            if raster_kind(data) is not None:
                del cleaned[relative]
                unclean += 1
            continue
        if _too_many_pixels(image):
            # By what was read, where the header said less or nothing: a
            # GIF's is its first frame's size, not its screen's (35 bytes
            # read as one pixel and drawn at 8000 by 8000), and a BMP
            # written top-down gives none.
            image = _within_pixels(image)
            smaller += 1
        cleaned[relative] = _encoded_clean(image)
    if said is not None:
        most = PIXELS_MOST // 1_000_000
        if unclean:
            one = unclean == 1
            said.append(
                f"{'A picture' if one else f'{unclean} pictures'} in it couldn't have "
                f"{'its' if one else 'their'} hidden data removed and "
                f"{'was' if one else 'were'} left out."
            )
        if smaller:
            one = smaller == 1
            said.append(
                f"{'A picture' if one else f'{smaller} pictures'} in it had more than {most} "
                f"million pixels and {'was' if one else 'were'} made smaller."
            )
        if too_large:
            one = too_large == 1
            said.append(
                f"{'A picture' if one else f'{too_large} pictures'} in it "
                f"{'was' if one else 'were'} far larger than any SealedLore shows (over "
                f"{PIXELS_READ_MOST // 1_000_000} million pixels) and {'was' if one else 'were'} "
                "left out."
            )
    return cleaned


def _encoded_clean(image: QImage) -> bytes:
    """A picture drawn again with nothing hidden in it: a PNG where it has
    transparency, else a JPEG."""
    if image.hasAlphaChannel():
        return strip_metadata(_encoded(image, "PNG"))
    return strip_metadata(_encoded(image, "JPEG", 92))


def _pixels(data: bytes) -> int:
    """How many pixels a picture says it has, from its header alone; 0 for
    what isn't a picture Qt reads."""
    size = shape_of(data)
    return max(0, size.width()) * max(0, size.height())


def _made_smaller(data: bytes) -> bytes | None:
    """A picture of more than `PIXELS_MOST` pixels at that many, its shape
    kept; None for one that can't be read."""
    image = image_of(data)
    if image.isNull():
        return None
    return _encoded_clean(_within_pixels(image))


def _too_many_pixels(image: QImage) -> bool:
    return image.width() * image.height() > PIXELS_MOST


def _within_pixels(image: QImage) -> QImage:
    """`image`, at `PIXELS_MOST` pixels at most, its shape kept."""
    width, height = image.width(), image.height()
    by = (PIXELS_MOST / max(1, width * height)) ** 0.5
    if by >= 1:
        return image
    return image.scaled(
        max(1, int(width * by)),
        max(1, int(height * by)),
        Qt.IgnoreAspectRatio,
        Qt.SmoothTransformation,
    )


def store_reference(data: bytes, suffix: str, store: PictureStore, caption: str = "") -> ImageRef:
    """A picture already prepared (`picture_bytes`, or cropped) kept as a
    reference in the story."""
    ref_id = new_id()
    relative = f"{REFS_DIR}/{ref_id}{suffix}"
    store.write(relative, data)
    return ImageRef(id=ref_id, file=relative, caption=caption)


def inside(folder: Path, relative: str) -> Path | None:
    """`relative` under `folder`, or None if it leads out of it (by `..`, an
    absolute path, or a link): a plot file may be someone else's. In a
    folder on a network share it is told by its words alone, as the share
    mustn't be looked at on the window's thread: a link there is found by
    what reads the file (storage/disk.py `read_bytes`, `within`)."""
    named = PurePath(relative)
    if user_files.remote(folder):
        within = named.parts and not named.anchor and ".." not in named.parts
        return folder / named if within else None
    if user_files.remote(folder / named):
        return None  # from a folder on this computer, a link leads it out to the share
    try:
        base = folder.resolve()
        target = (base / relative).resolve()
    except (OSError, RuntimeError):
        return None
    return target if target.is_relative_to(base) and target != base else None


_NO_SUCH_PICTURE = "there is no such file beside the plot file"


def clean_expressions(
    expressions: list[tuple[str, bytes]], said: list[str] | None = None
) -> list[tuple[str, bytes]]:
    """Expression pictures as `clean_incoming` makes them, under their names;
    one it leaves out as it was, for whoever keeps them to refuse and count.
    For a thread of its own (gui/user_files.py): a small pack can hold a
    hundred pictures that take a second each to make smaller."""
    cleaned = clean_incoming({str(i): data for i, (_name, data) in enumerate(expressions)}, said)
    return [(name, cleaned.get(str(i), data)) for i, (name, data) in enumerate(expressions)]


def clean_card(card: TavernCard) -> TavernCard:
    """`card`, its pictures as `clean_incoming` makes them, for a thread of
    its own: kept, they are cleaned where they are kept, on the window's
    thread, and find nothing left to do. A picture left out is as it was, for
    that to refuse. What was done is said on `card.cleaned`."""
    said: list[str] = []
    if card.picture is not None:
        card.picture = clean_incoming({"picture": card.picture}, said).get("picture", card.picture)
    card.expressions = clean_expressions(card.expressions, said)
    once: dict[int, bytes] = {}  # a file named twice is the same bytes
    for file in card.files:
        # A picture made of pixels, by its bytes: never a PDF or a drawing.
        if file.data is None or raster_kind(file.data) is None:
            continue
        key = id(file.data)
        if key not in once:
            once[key] = clean_incoming({"file": file.data}, said).get("file", file.data)
        file.data = once[key]
    card.cleaned = list(dict.fromkeys(said))
    return card


class _GivenUp(ValueError):
    """The share a plot file's pictures are on doesn't answer, or Cancel was
    pressed: the rest aren't tried."""


def _picture_on_a_share(
    source: Path, folder: Path, waiting: user_files.Waiting
) -> tuple[bytes, str]:
    """A plot file's picture on a network share, as `picture_bytes` gives
    one, read and made ready off the window's thread. Nothing of the share is
    looked at on it, not even whether the file is there: what reads it says
    so, and whether a link leads it out of the plot file's folder."""

    def read(cancel: threading.Event) -> tuple[bytes, str]:
        data = disk.read_bytes(source, cancel=cancel, limit=PICTURE_FILE_MOST, within=folder)
        image = image_of(data)
        if image.isNull():
            raise ValueError(f"{source.name} isn't a picture this app can read")
        return _prepared(image, data, source.suffix)

    try:
        return waiting.run(read, f"Reading {short(source.name)} from the network share…")
    except user_files.Cancelled as exc:
        raise _GivenUp("it wasn't read, as Cancel was pressed") from exc
    except user_files.ShareGone as exc:
        raise _GivenUp(str(exc)) from exc
    except user_files.Outside as exc:
        raise ValueError("it leads outside the plot file's folder") from exc
    except OSError as exc:
        if str(exc) == os.strerror(errno.ENOENT):
            raise ValueError(_NO_SUCH_PICTURE) from exc
        raise ValueError(f"it couldn't be read ({exc})") from exc


def load_plot_pictures(
    parsed: ParsedPlotFile, folder: Path, *, parent: QWidget | None = None
) -> list[PlotProblem]:
    """Bring a plot file's pictures into the scenario it was read into.

    Each `- picture:` line names a file beside the plot file. It is read as
    any added picture is (hidden data removed, scaled if large), becomes a
    reference picture on its character's card or its place's or lore entry's,
    and its bytes ride in the scenario to be written with the new story. The
    front matter's `background:` is read the same way and becomes the
    picture behind the transcript. One that is missing or unreadable is left
    out and returned as a note: it never stops the import. Each is read, and
    made smaller where it must be, off the window's thread, from a network
    share (`_picture_on_a_share`) or a disk here; once the share doesn't
    answer, or Cancel is pressed, the rest are left out too, never waited for
    one by one. `parent`: the window its dialog, with Cancel, goes over.
    """
    with user_files.Waiting("Reading its pictures…", parent) as waiting:
        return _plot_pictures(parsed, folder, waiting)


def _plot_pictures(
    parsed: ParsedPlotFile, folder: Path, waiting: user_files.Waiting
) -> list[PlotProblem]:
    scenario = parsed.scenario
    owners = {c.id: c for c in [*scenario.cast, *scenario.supporting]}
    owners.update({entry.id: entry for entry in scenario.lore})
    problems: list[PlotProblem] = []
    given_up: ValueError | None = None
    for picture in parsed.pictures:
        owner = owners.get(picture.owner_id)
        source = inside(folder, picture.source)
        background = picture.owner_kind == "background"
        if owner is None and not background:
            continue
        try:
            if source is None:
                raise ValueError("it leads outside the plot file's folder")
            if user_files.remote(source):
                if given_up is not None:
                    raise given_up
                data, suffix = _picture_on_a_share(source, folder, waiting)
            else:
                if not source.is_file():
                    raise ValueError(_NO_SUCH_PICTURE)
                try:
                    data, suffix = waiting.run(
                        lambda _cancel, source=source: picture_bytes(source),
                        f"Reading {short(source.name)}…",
                    )
                except user_files.Cancelled as exc:
                    raise _GivenUp("it wasn't read, as Cancel was pressed") from exc
        except (OSError, ValueError) as exc:
            if isinstance(exc, _GivenUp):
                given_up = exc
            problems.append(
                PlotProblem(
                    picture.line,
                    f"{picture.owner_name}'s picture “{picture.source}” was left out: {exc}.",
                )
            )
            continue
        if background:
            # Where the window keeps a background chosen by hand.
            scenario.background_image = f"{IMAGES_DIR}/background{suffix}"
            scenario.reference_files[scenario.background_image] = base64.b64encode(data).decode(
                "ascii"
            )
            continue
        ref_id = new_id()
        ref = ImageRef(
            id=ref_id,
            file=f"{REFS_DIR}/{ref_id}{suffix}",
            caption=picture.caption,
            look=picture.look,
            expression=picture.expression,
        )
        owner.reference_images.append(ref)
        scenario.reference_files[ref.file] = base64.b64encode(data).decode("ascii")
    return problems


def thumbnail(path: Path, side: int = THUMB) -> QPixmap:
    """A file's thumbnail (the plot editor's pictures, beside the plot file)."""
    return fit(load_pixmap(path), side, side)


WHOLE_TIP = "\nDouble-click to see it full size; right-click for more."


class RefImageStrip(QWidget):
    """Thumbnails of one owner's reference pictures, with add, caption and remove."""

    changed = Signal()
    # (picture id) Draw again… and Edit… on the chosen picture (after_portrait).
    again_requested = Signal(str)
    edit_requested = Signal(str)

    def __init__(
        self,
        pictures: StoryPictures,
        owner_word: str = "them",
        *,
        after_portrait: bool = False,
        crop: str = "free",
    ) -> None:
        """`after_portrait`: the first picture is the owner's portrait, shown
        large elsewhere (gui/portrait_view.py); the strip shows the others,
        and Make portrait puts the chosen one first. `crop` is the shape a
        picture added from disk is first offered at (engine/picture_shapes.py)."""
        super().__init__()
        from sealedlore.gui.cast_board import Thumbs
        from sealedlore.gui.picture_cache import FIT

        self._pictures = pictures
        # The thumbnails, read a few a tick once the strip is built and kept
        # while the story's pictures are shown: choosing a card decoded each
        # of its pictures whole, every time.
        self._thumbs = Thumbs(pictures, lambda: None, self, shape=FIT)
        self._thumbs_for: object = None
        self._refs: list[ImageRef] | None = None
        self._after_portrait = after_portrait
        self._crop = crop
        # Run before the strip changes the pictures (a character's sheet
        # keeps its rows and columns where they are: engine/look_sheet.py).
        self.before_change: Callable[[], object] | None = None

        self.list = QListWidget()
        self.list.setObjectName("refImageList")
        self.list.setViewMode(QListWidget.IconMode)
        self.list.setFlow(QListWidget.LeftToRight)
        self.list.setWrapping(False)
        self.list.setIconSize(QSize(THUMB, THUMB))
        self.list.setMovement(QListWidget.Static)
        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list.setFixedHeight(THUMB + 44)
        # One elided line of caption under each picture; the tooltip has it all.
        self.list.setGridSize(QSize(THUMB + 24, THUMB + 28))
        self.list.setWordWrap(False)
        self.list.setTextElideMode(Qt.ElideRight)
        # Double-click (or Enter) shows a picture whole, as everywhere a
        # picture is listed; a click chooses it for the buttons below.
        self.list.itemActivated.connect(self._show_whole)
        self.list.currentItemChanged.connect(self._sync_buttons)
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._menu)
        remove_key = QShortcut(QKeySequence(QKeySequence.Delete), self.list)
        remove_key.setContext(Qt.WidgetShortcut)
        remove_key.activated.connect(self._remove)

        self.add_button = QPushButton("Add…")
        self.add_button.setToolTip(
            f"Pictures of {owner_word}, sent with an image prompt so every picture "
            "draws them the same way"
        )
        self.add_button.clicked.connect(self._add)
        person = owner_word == "them"
        self._person = person
        # A character's pictures are labelled for looks too (gui/picture_labels.py).
        self.caption_button = QPushButton("Labels…" if person else "Caption…")
        self.caption_button.setToolTip(
            "What the picture shows, and for showing them as the story has them: the look "
            "that lasts and the moment's expression or pose"
            if person
            else "What the picture shows: 'front view', 'in flight gear'"
        )
        self.caption_button.clicked.connect(lambda: self._edit_caption(self.list.currentItem()))
        self.remove_button = QPushButton("Remove")
        self.remove_button.clicked.connect(self._remove)
        self.portrait_button = QPushButton("Make portrait" if person else "Show first")
        self.portrait_button.setToolTip(
            "Show this one large, as their portrait" if person else "Show this one large, first"
        )
        self.portrait_button.clicked.connect(self._make_portrait)
        self.again_button = QPushButton(AGAIN_LABEL)
        self.again_button.setToolTip(
            "Another take from this picture's own prompt (this picture isn't sent); the new "
            "one is added"
        )
        self.again_button.clicked.connect(lambda: self._ask(self.again_requested))
        self.edit_button = QPushButton(EDIT_LABEL)
        self.edit_button.setToolTip(
            "This picture is sent with what you want changed; the changed copy is added"
        )
        self.edit_button.clicked.connect(lambda: self._ask(self.edit_requested))
        if not after_portrait:
            # Hidden, never shown here: shown before it has a parent, a
            # widget is a window of its own (CLAUDE.md, the transcript's
            # rules); with one, it shows with the strip.
            for button in (self.portrait_button, self.again_button, self.edit_button):
                button.hide()
        self.hint = QLabel(
            "No other pictures. Add more to keep their look in generated images."
            if after_portrait
            else "No pictures. Add one to keep their look in generated images."
        )
        self.hint.setObjectName("hintLabel")
        self.hint.setWordWrap(True)

        # Wraps rather than widen the form: the Inspector is only as narrow
        # as its widest row (gui/fields.py, FormScroll).
        buttons = WrapRow(spacing=6, group_spacing=6)
        for button in (
            self.add_button,
            self.caption_button,
            self.remove_button,
            self.portrait_button,
            self.again_button,
            self.edit_button,
        ):
            buttons.add_group([button])

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(self.list)
        layout.addWidget(self.hint)
        layout.addLayout(buttons)
        self.set_refs(None)

    def set_refs(self, refs: list[ImageRef] | None) -> None:
        """Show (and edit in place) an owner's list; None for no owner."""
        self._refs = refs
        # The items waiting for their pictures go now.
        self._thumbs.cancel_fills()
        self.list.clear()
        store = self._pictures()
        if story_key(store) != self._thumbs_for:
            self._thumbs.forget()
            self._thumbs_for = story_key(store)
        shown = (refs or [])[1:] if self._after_portrait else (refs or [])
        for number, ref in enumerate(shown, 2 if self._after_portrait else 1):
            if self._person:
                words = look_words(ref) if (ref.look or ref.expression or ref.caption) else ""
                item = QListWidgetItem(words or "(no labels)")
                tip = "\n".join(
                    part
                    for part in (
                        ref.caption,
                        f"Look: {ref.look}" if ref.look else "",
                        f"Expression or pose: {ref.expression}" if ref.expression else "",
                    )
                    if part
                )
                item.setToolTip((tip or f"Picture {number}") + WHOLE_TIP)
            else:
                item = QListWidgetItem(ref.caption or "(no caption)")
                item.setToolTip((ref.caption or "(no caption)") + WHOLE_TIP)
            item.setData(Qt.UserRole, ref.id)
            if store is not None:
                self._thumbs.fill(
                    ref.file, THUMB, THUMB, lambda pixmap, item=item: item.setIcon(QIcon(pixmap))
                )
            self.list.addItem(item)
        self.list.setVisible(bool(shown))
        self.hint.setVisible(refs is not None and not shown)
        self.add_button.setEnabled(refs is not None and store is not None)
        # With no picture here, only Add…: five greyed buttons for pictures
        # that weren't there said nothing.
        for button in self._for_one():
            button.setVisible(bool(shown))
        self._sync_buttons()

    def _for_one(self) -> tuple[QPushButton, ...]:
        """The buttons that act on a chosen picture of the strip."""
        own = (self.caption_button, self.remove_button)
        if self._after_portrait:
            return own + (self.portrait_button, self.again_button, self.edit_button)
        return own

    def _before(self) -> None:
        if self.before_change is not None:
            self.before_change()

    def _sync_buttons(self, *_args) -> None:
        selected = self.list.currentItem() is not None
        self.caption_button.setEnabled(selected)
        self.remove_button.setEnabled(selected)
        self.portrait_button.setEnabled(selected)
        self.again_button.setEnabled(selected)
        self.edit_button.setEnabled(selected)

    def _ref(self, item: QListWidgetItem | None) -> ImageRef | None:
        if item is None or self._refs is None:
            return None
        ref_id = item.data(Qt.UserRole)
        return next((ref for ref in self._refs if ref.id == ref_id), None)

    def _add(self) -> None:
        store = self._pictures()
        if self._refs is None or store is None:
            return
        from sealedlore.gui.crop_dialog import cropped_picture

        paths, _ = file_dialogs.open_file_names(
            self, "Add reference pictures", str(Path.home()), PICTURE_FILTER
        )
        self._before()
        added, problems = False, []
        for number, path in enumerate(paths, 1):
            counter = f"{number} of {len(paths)}" if len(paths) > 1 else ""
            try:
                picture = cropped_picture(self, Path(path), self._crop, counter=counter)
                if picture is None:
                    continue  # this one left out
                self._refs.append(store_reference(*picture, store))
                added = True
            except (OSError, ValueError) as exc:
                problems.append(str(exc))
        if problems:
            QMessageBox.warning(self, "Couldn't add", "\n".join(problems))
        if added:
            self.set_refs(self._refs)
            self.changed.emit()

    def _edit_caption(self, item: QListWidgetItem | None) -> None:
        if not self.caption_button.isEnabled():
            return  # a double-click while the page is locked (gui/busy_lock.py)
        ref = self._ref(item)
        if ref is None:
            return
        if self._person:
            from sealedlore.gui.picture_labels import edit_labels

            self._before()
            if edit_labels(self, ref, self._refs or []):
                self.set_refs(self._refs)
                self.changed.emit()
            return
        text, ok = QInputDialog.getText(
            self, "Caption", "What this picture shows:", text=ref.caption
        )
        if ok:
            ref.caption = text.strip()
            self.set_refs(self._refs)
            self.changed.emit()

    def _ask(self, signal) -> None:
        ref = self._ref(self.list.currentItem())
        if ref is not None:
            signal.emit(ref.id)

    def remove_ref(self, ref_id: str) -> None:
        """Take this picture off, wherever it now stands (a picture that
        landed meanwhile may have taken its place); its file stays."""
        if self._refs is None:
            return
        for index, ref in enumerate(self._refs):
            if ref.id == ref_id:
                self._before()
                self._refs.pop(index)
                self.set_refs(self._refs)
                self.changed.emit()
                return

    def _make_portrait(self) -> None:
        ref = self._ref(self.list.currentItem())
        if ref is None or self._refs is None:
            return
        self._before()
        self._refs.remove(ref)
        self._refs.insert(0, ref)
        self.set_refs(self._refs)
        self.changed.emit()

    def add_portrait(self) -> bool:
        """Choose a file to be the owner's portrait: it goes first. Whether
        one was added."""
        store = self._pictures()
        if self._refs is None or store is None:
            return False
        from sealedlore.gui.crop_dialog import cropped_picture

        path, _ = file_dialogs.open_file_name(
            self, "Choose a portrait", str(Path.home()), PICTURE_FILTER
        )
        if not path:
            return False
        try:
            picture = cropped_picture(self, Path(path), self._crop)
            if picture is None:
                return False
            self._before()
            self._refs.insert(0, store_reference(*picture, store, "portrait"))
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Couldn't add", str(exc))
            return False
        self.set_refs(self._refs)
        self.changed.emit()
        return True

    def _show_whole(self, item: QListWidgetItem | None) -> None:
        ref, store = self._ref(item), self._pictures()
        if ref is None or store is None:
            return
        from sealedlore.gui.image_dialog import show_whole

        show_whole(self, ref.caption or look_words(ref) or "Picture", store.read(ref.file))

    def _menu(self, point) -> None:
        item = self.list.itemAt(point)
        if self._ref(item) is None:
            return
        self.list.setCurrentItem(item)
        menu = QMenu(self)
        menu.addAction("See it full size").triggered.connect(lambda: self._show_whole(item))
        for button in (
            self.caption_button,
            self.portrait_button,
            self.again_button,
            self.edit_button,
            self.remove_button,
        ):
            if not button.isHidden():
                action = menu.addAction(button.text())
                action.setEnabled(button.isEnabled())
                action.triggered.connect(button.click)
        menu.exec(self.list.viewport().mapToGlobal(point))

    def _remove(self) -> None:
        ref = self._ref(self.list.currentItem())
        if ref is None or self._refs is None or not self.remove_button.isEnabled():
            return
        answer = QMessageBox.question(
            self,
            "Remove this picture?",
            "Take this picture off?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        # The file stays: a generated image's record may name it, and an
        # Undo of the card would want it back. It is small.
        self._before()
        self._refs.remove(ref)
        self.set_refs(self._refs)
        self.changed.emit()


class CardIcons:
    """Cards' first pictures, small, for a list of names (the Cast and Lore
    pages), read a few a tick once the list is built (`cast_board.Thumbs`):
    `icon` gives what is read so far and `ready` is told when there is more,
    so the page sets its icons again. Each is read once while its file stands
    as it is, and kept until another story's pictures are shown. A card with
    none, or one not read yet, gets a blank square, so the names line up."""

    def __init__(
        self, pictures: StoryPictures, side: int, ready: Callable[[], None], owner: QObject
    ) -> None:
        from sealedlore.gui.cast_board import Thumbs
        from sealedlore.gui.picture_cache import FIT

        self._pictures = pictures
        self._side = side
        self._thumbs = Thumbs(pictures, ready, owner, shape=FIT)
        self._store: object = None
        blank = QPixmap(side, side)
        blank.fill(Qt.transparent)
        self._blank = QIcon(blank)

    def icon(self, refs: list[ImageRef]) -> QIcon:
        store = self._pictures()
        key = story_key(store)
        if key != self._store:
            self._thumbs.forget()
            self._store = key
        first = refs[0] if refs else None
        if first is None or store is None:
            return self._blank
        pixmap = self._thumbs.get(first.file, self._side, self._side)
        return self._blank if pixmap is None or pixmap.isNull() else QIcon(pixmap)


def story_key(store: PictureStore | None) -> object:
    """Which story's pictures `store` holds: by the story, not the object,
    which a story on disk makes anew each time it is asked (so a cache by
    the object never read anything once)."""
    if store is None:
        return None
    return (store.story_id, store.root) if hasattr(store, "story_id") else id(store)
