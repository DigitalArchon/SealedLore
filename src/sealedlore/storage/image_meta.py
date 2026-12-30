"""Removing everything a picture file carries besides the picture.

Every picture that comes in (added from disk, drawn by an image model, in an
imported scenario or backup) and every one that goes out (to an image model,
in a scenario file) passes through `strip_metadata`. EXIF goes (GPS, camera
and its serial number, dates, and the thumbnail, which can show a photo as it
was before it was cropped), and so do XMP, IPTC, comments, C2PA manifests and
anything appended after the image (a phone's motion-photo video). The pixels,
the colour profile and the orientation stay: orientation as a minimal EXIF
block of one tag.

Nothing is re-encoded. The file's own blocks are copied or left out, so the
picture is bit for bit the same and the quality is too. What is kept is an
allowlist per format; anything else goes. A file that isn't a JPEG, PNG or
WebP, or whose structure can't be followed to the end of its image, raises
`MetadataError`: nobody can say what it carries, so it is never sent.
"""

from __future__ import annotations

import zlib

from sealedlore.threads import Stopped, let_go_here

JPEG_SIGNATURE = b"\xff\xd8"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

_EXIF_PREFIX = b"Exif\x00\x00"
_ORIENTATION_TAG = 0x0112
_TIFF_SHORT = 3


class MetadataError(ValueError):
    """A picture whose hidden data can't be removed, said in plain words."""


# The most pixels a picture from someone else's backup, scenario or card may
# keep: pictures an image model draws at 4K are about 16 million. Every
# picture is decoded whole, on the window's thread, each time its message is
# built, and a file says nothing of what that costs: 8000 by 8000 pixels of
# one colour are 249 KB as a PNG and most of a second and 256 MB to decode, so
# six under one passage held a story's opening for five seconds, and a
# hundred would for a minute and a half, every time. The window's imports
# make such a picture smaller (gui/ref_images.py `clean_incoming`); the
# command line's, with nothing to draw one again with, leave it out
# (storage/scenario.py `leave_out_uncleaned`).
PIXELS_MOST = 32_000_000

_JPEG_FRAMES = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}  # the SOF markers


def pixels_claimed(data: bytes) -> int:
    """How many pixels a JPEG, PNG or WebP says it has, by its header alone
    (nothing is decoded); 0 for anything else, or a header that can't be
    followed."""
    if data.startswith(PNG_SIGNATURE) and data[12:16] == b"IHDR" and len(data) >= 24:
        return int.from_bytes(data[16:20], "big") * int.from_bytes(data[20:24], "big")
    if data.startswith(JPEG_SIGNATURE):
        pos, end = 2, len(data)
        while pos + 4 <= end and data[pos] == 0xFF:
            code = data[pos + 1]
            if code == 0xFF:
                pos += 1  # fill
                continue
            if code in (0xD8, 0x01) or 0xD0 <= code <= 0xD7:
                pos += 2  # markers with nothing after them
                continue
            if code in _JPEG_FRAMES:
                if pos + 9 > end:
                    return 0
                height = int.from_bytes(data[pos + 5 : pos + 7], "big")
                width = int.from_bytes(data[pos + 7 : pos + 9], "big")
                return width * height
            if code in (0xDA, 0xD9):
                return 0  # the scan, or the end, with no frame before it
            pos += 2 + int.from_bytes(data[pos + 2 : pos + 4], "big")
        return 0
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP" and len(data) >= 25:
        # Each kind by the bytes its own header takes: a lossless picture of
        # one colour is whole at 28 bytes, whatever its size.
        kind = data[12:16]
        if kind == b"VP8X" and len(data) >= 30:
            width = 1 + int.from_bytes(data[24:27], "little")
            return width * (1 + int.from_bytes(data[27:30], "little"))
        if kind == b"VP8 " and len(data) >= 30 and data[23:26] == b"\x9d\x01\x2a":
            width = int.from_bytes(data[26:28], "little") & 0x3FFF
            return width * (int.from_bytes(data[28:30], "little") & 0x3FFF)
        if kind == b"VP8L" and data[20] == 0x2F:
            bits = int.from_bytes(data[21:25], "little")
            return ((bits & 0x3FFF) + 1) * (((bits >> 14) & 0x3FFF) + 1)
    return 0


def picture_kind(data: bytes) -> str | None:
    """The file's extension by its content: ".jpg", ".png", ".webp", or None."""
    if data.startswith(JPEG_SIGNATURE):
        return ".jpg"
    if data.startswith(PNG_SIGNATURE):
        return ".png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return None


# The brands of an ISO BMFF file that make it a picture (HEIF and HEIC, an
# iPhone's photos, and AVIF; image sequences too), not a video: both begin
# with the same `ftyp` box, and only its brands, major or compatible, tell
# them apart.
PICTURE_BRANDS = frozenset(
    {
        b"heic",
        b"heix",
        b"hevc",
        b"heim",
        b"heis",
        b"hevm",
        b"hevs",
        b"mif1",
        b"msf1",
        b"miaf",
        b"avif",
        b"avis",
    }
)
# A BMP's header sizes, one per version of the format.
_BMP_HEADERS = {12, 16, 40, 52, 56, 64, 108, 124}


def bmff_brands(data: bytes) -> list[bytes]:
    """The brands an ISO BMFF file (an MP4, a HEIF or AVIF picture) says it
    is in its `ftyp` box, the major brand first; none for any other file.
    Only the box's first four kilobytes are read: a real one names a handful
    of brands, and its size may claim gigabytes."""
    if len(data) < 12 or data[4:8] != b"ftyp":
        return []
    end = min(int.from_bytes(data[:4], "big"), len(data), 4096)
    return [data[8:12]] + [data[at : at + 4] for at in range(16, end - 3, 4)]


def raster_kind(data: bytes) -> str | None:
    """The file's extension by its content, for any picture made of pixels
    this app knows: those `picture_kind` knows (and `strip_metadata`
    strips), and GIF, BMP, TIFF, HEIF and AVIF, whose hidden data only a
    re-encode removes (the window's, with Qt) or nothing here can. None for
    anything else, a drawing or a document (SVG, PDF) among them."""
    kind = picture_kind(data)
    if kind is not None:
        return kind
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if data[:4] in (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+"):
        return ".tiff"
    if data[:2] == b"BM" and int.from_bytes(data[14:18], "little") in _BMP_HEADERS:
        return ".bmp"
    brands = bmff_brands(data)
    if PICTURE_BRANDS.intersection(brands):
        return ".avif" if brands[0] in (b"avif", b"avis") else ".heic"
    return None


def strip_metadata(data: bytes) -> bytes:
    """The same picture with nothing but its pixels, colour profile and
    orientation. Stripping a stripped file changes nothing."""
    kind = picture_kind(data)
    if kind == ".jpg":
        return _strip_jpeg(data)
    if kind == ".png":
        return _strip_png(data)
    if kind == ".webp":
        return _strip_webp(data)
    raise MetadataError("it isn't a JPEG, PNG or WebP picture")


def stripped_or_same(data: bytes) -> bytes:
    """Stripped when it can be, else as it was: for files coming in, which
    are kept either way. Anything that can't be stripped is refused on its
    way out. A video is stripped too (`storage.video_meta`). On a thread that
    was let go of (Cancel, on a file being read in) it ends that thread's
    work there (`threads.Stopped`): what it reads is no one's any more."""
    from sealedlore.storage.video_meta import TracksKept, is_mp4, strip_video_metadata

    if let_go_here():
        raise Stopped()
    try:
        return strip_video_metadata(data) if is_mp4(data) else strip_metadata(data)
    except TracksKept as exc:
        # A clip whose other tracks couldn't be followed: the rest of its
        # hidden data blanked, which is more than as it came.
        return exc.cleaned
    except MetadataError:
        return data


# --- orientation -----------------------------------------------------------------


def _orientation(tiff: bytes) -> int | None:
    """The Orientation tag of an EXIF block's first image, if it has one
    other than "as stored". A block that can't be read has none."""
    if len(tiff) < 8:
        return None
    order = {b"II": "little", b"MM": "big"}.get(tiff[:2])
    if order is None or int.from_bytes(tiff[2:4], order) != 42:
        return None
    ifd = int.from_bytes(tiff[4:8], order)
    if ifd + 2 > len(tiff):
        return None
    for index in range(int.from_bytes(tiff[ifd : ifd + 2], order)):
        entry = ifd + 2 + 12 * index
        if entry + 12 > len(tiff):
            return None
        if int.from_bytes(tiff[entry : entry + 2], order) != _ORIENTATION_TAG:
            continue
        kind = int.from_bytes(tiff[entry + 2 : entry + 4], order)
        count = int.from_bytes(tiff[entry + 4 : entry + 8], order)
        value = int.from_bytes(tiff[entry + 8 : entry + 10], order)
        return value if kind == _TIFF_SHORT and count == 1 and 2 <= value <= 8 else None
    return None


def _orientation_tiff(orientation: int) -> bytes:
    """A TIFF block holding the Orientation tag and nothing else."""
    return (
        b"MM\x00\x2a\x00\x00\x00\x08"  # big-endian, first directory at 8
        + b"\x00\x01"  # one entry
        + _ORIENTATION_TAG.to_bytes(2, "big")
        + _TIFF_SHORT.to_bytes(2, "big")
        + (1).to_bytes(4, "big")
        + orientation.to_bytes(2, "big")
        + b"\x00\x00"
        + b"\x00\x00\x00\x00"  # no next directory: no thumbnail
    )


def orientation_alone(tiff: bytes) -> bytes | None:
    """An EXIF block that says which way up a picture is, as `tiff` does, and
    nothing else; None when it doesn't say, or says "as stored"."""
    orientation = _orientation(tiff)
    return None if orientation is None else _orientation_tiff(orientation)


# --- JPEG ------------------------------------------------------------------------

# Frames, Huffman and arithmetic tables, quantisation, restart interval,
# scans, line count, hierarchical: the image itself.
_JPEG_STRUCTURE = {*range(0xC0, 0xD0), 0xDA, 0xDB, 0xDC, 0xDD, 0xDE, 0xDF}
_JPEG_EOI = 0xD9


def _jpeg_segment(code: int, body: bytes) -> bytes:
    return bytes((0xFF, code)) + (len(body) + 2).to_bytes(2, "big") + body


def _kept_jpeg_segment(code: int, body: bytes) -> bytes | None:
    if code in _JPEG_STRUCTURE:
        return _jpeg_segment(code, body)
    if code == 0xE0 and body.startswith(b"JFIF\x00") and len(body) >= 12:
        # Version, units and density; the thumbnail it may carry goes.
        return _jpeg_segment(code, body[:12] + b"\x00\x00")
    if code == 0xE1 and body.startswith(_EXIF_PREFIX):
        orientation = _orientation(body[len(_EXIF_PREFIX) :])
        if orientation is None:
            return None
        return _jpeg_segment(code, _EXIF_PREFIX + _orientation_tiff(orientation))
    if code == 0xE2 and body.startswith(b"ICC_PROFILE\x00"):
        return _jpeg_segment(code, body)
    if code == 0xEE and body.startswith(b"Adobe") and len(body) >= 12:
        # The colour transform, without which a CMYK JPEG decodes wrongly.
        return _jpeg_segment(code, body[:12])
    if 0xE0 <= code <= 0xEF or code == 0xFE:
        return None  # every other application block, and comments
    raise MetadataError(f"it has a JPEG block this app doesn't know (0xFF{code:02X})")


def _scan_end(data: bytes, pos: int) -> int:
    """Where a scan's coded data ends: at the next marker that isn't a
    stuffed zero or a restart. The file's end if it stops mid-scan."""
    while True:
        at = data.find(b"\xff", pos)
        if at < 0 or at + 1 >= len(data):
            return len(data)
        following = data[at + 1]
        if following == 0x00 or 0xD0 <= following <= 0xD7 or following == 0xFF:
            pos = at + 1
            continue
        return at


def _strip_jpeg(data: bytes) -> bytes:
    out = bytearray(JPEG_SIGNATURE)
    pos, end, scanned = 2, len(data), False
    while pos < end:
        if data[pos] != 0xFF:
            raise MetadataError(f"its JPEG structure breaks off at byte {pos}")
        while pos < end and data[pos] == 0xFF:
            pos += 1
        if pos >= end:
            break
        code = data[pos]
        pos += 1
        if code == _JPEG_EOI:
            if not scanned:
                break
            # Anything after the end of the image (a motion photo's video,
            # a second picture) goes with it.
            return bytes(out + bytes((0xFF, _JPEG_EOI)))
        if 0xD0 <= code <= 0xD7 or code == 0x01:
            out += bytes((0xFF, code))
            continue
        if pos + 2 > end:
            raise MetadataError("its JPEG structure is cut off")
        length = int.from_bytes(data[pos : pos + 2], "big")
        if length < 2 or pos + length > end:
            raise MetadataError("a JPEG block runs past the end of the file")
        kept = _kept_jpeg_segment(code, data[pos + 2 : pos + length])
        pos += length
        if kept is not None:
            out += kept
        if code == 0xDA:
            scanned = True
            stop = _scan_end(data, pos)
            out += data[pos:stop]
            pos = stop
    if not scanned:
        raise MetadataError("it holds no JPEG image")
    # Cut off mid-scan: everything there was copied as image data.
    return bytes(out)


# --- PNG -------------------------------------------------------------------------

# The image, its transparency, animation and colour (the profile included),
# and its pixel aspect. Text (where XMP and generators' prompts go), times,
# C2PA and anything unknown go.
_PNG_KEPT = {
    b"IHDR",
    b"PLTE",
    b"IDAT",
    b"IEND",
    b"tRNS",
    b"gAMA",
    b"cHRM",
    b"sRGB",
    b"iCCP",
    b"sBIT",
    b"cICP",
    b"mDCV",
    b"mDCv",
    b"cLLI",
    b"cLLi",
    b"pHYs",
}
# An animation's: its control chunk, kept where it makes the picture one
# (before the picture's own data, as a decoder requires), and its frames,
# kept only then. With no `acTL` no decoder reads `fcTL` or `fdAT`, and they
# held whatever was put in them.
_PNG_ANIMATION = b"acTL"
_PNG_FRAMES = {b"fcTL", b"fdAT"}


def _png_chunk(kind: bytes, body: bytes) -> bytes:
    crc = zlib.crc32(kind + body) & 0xFFFFFFFF
    return len(body).to_bytes(4, "big") + kind + body + crc.to_bytes(4, "big")


def png_keeps(kind: bytes) -> bool:
    """Whether a PNG's chunk of this kind is the picture's own (one of a
    video's: a moving PNG's others are read by nothing there)."""
    return kind in _PNG_KEPT


def _strip_png(data: bytes) -> bytes:
    out = bytearray(PNG_SIGNATURE)
    pos, end = len(PNG_SIGNATURE), len(data)
    first = True
    animated = drawn = False
    while pos + 8 <= end:
        length = int.from_bytes(data[pos : pos + 4], "big")
        kind = data[pos + 4 : pos + 8]
        stop = pos + 12 + length
        if stop > end:
            raise MetadataError("a PNG chunk runs past the end of the file")
        if first and kind != b"IHDR":
            raise MetadataError("its PNG header is missing")
        first = False
        drawn = drawn or kind == b"IDAT"
        if kind == _PNG_ANIMATION and not drawn:
            animated = True
        if kind in _PNG_KEPT or (animated and (kind == _PNG_ANIMATION or kind in _PNG_FRAMES)):
            out += data[pos:stop]
        elif kind == b"eXIf":
            orientation = _orientation(data[pos + 8 : pos + 8 + length])
            if orientation is not None:
                out += _png_chunk(b"eXIf", _orientation_tiff(orientation))
        pos = stop
        if kind == b"IEND":
            # Anything after the end of the image goes with it.
            return bytes(out)
    raise MetadataError("the PNG has no end: it may be cut off")


# --- WebP ------------------------------------------------------------------------

_WEBP_KEPT = {b"VP8X", b"ICCP", b"ANIM", b"ALPH", b"VP8 ", b"VP8L"}
_WEBP_FRAME_KEPT = {b"ALPH", b"VP8 ", b"VP8L"}
_WEBP_IMAGE = {b"VP8 ", b"VP8L", b"ANMF"}
_VP8X_EXIF = 0x08
_VP8X_XMP = 0x04


def _riff_chunks(data: bytes, pos: int, end: int) -> list[tuple[bytes, bytes]]:
    chunks: list[tuple[bytes, bytes]] = []
    while pos < end:
        if pos + 8 > end:
            raise MetadataError("a WebP chunk is cut off")
        kind = data[pos : pos + 4]
        size = int.from_bytes(data[pos + 4 : pos + 8], "little")
        if pos + 8 + size > end:
            raise MetadataError("a WebP chunk runs past the end of the file")
        chunks.append((kind, data[pos + 8 : pos + 8 + size]))
        pos += 8 + size + (size & 1)
    return chunks


def _riff_chunk(kind: bytes, body: bytes) -> bytes:
    return kind + len(body).to_bytes(4, "little") + body + (b"\x00" if len(body) & 1 else b"")


def _strip_webp(data: bytes) -> bytes:
    end = 8 + int.from_bytes(data[4:8], "little")
    if end > len(data):
        raise MetadataError("the WebP file is cut off")
    chunks = _riff_chunks(data, 12, end)
    if not any(kind in _WEBP_IMAGE for kind, _ in chunks):
        raise MetadataError("it holds no WebP image")
    extended = bool(chunks) and chunks[0][0] == b"VP8X"
    kept: list[tuple[bytes, bytes]] = []
    exif = False
    for kind, body in chunks:
        if kind in _WEBP_KEPT:
            kept.append((kind, body))
        elif kind == b"ANMF":
            if len(body) < 16:
                raise MetadataError("a WebP frame is cut off")
            frame = b"".join(
                _riff_chunk(sub, sub_body)
                for sub, sub_body in _riff_chunks(body, 16, len(body))
                if sub in _WEBP_FRAME_KEPT
            )
            kept.append((kind, body[:16] + frame))
        elif kind == b"EXIF" and extended:
            tiff = body[len(_EXIF_PREFIX) :] if body.startswith(_EXIF_PREFIX) else body
            orientation = _orientation(tiff)
            if orientation is not None:
                kept.append((kind, _orientation_tiff(orientation)))
                exif = True
    if extended:
        header = kept[0][1]
        if len(header) < 1:
            raise MetadataError("its WebP header is cut off")
        flags = header[0] & ~(_VP8X_EXIF | _VP8X_XMP) | (_VP8X_EXIF if exif else 0)
        kept[0] = (b"VP8X", bytes((flags,)) + header[1:])
    body = b"WEBP" + b"".join(_riff_chunk(kind, chunk) for kind, chunk in kept)
    return b"RIFF" + len(body).to_bytes(4, "little") + body
