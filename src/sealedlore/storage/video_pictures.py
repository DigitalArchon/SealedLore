"""Notes that stand inside a video's own pictures, blanked where they stand.

A motion JPEG's frames are whole photographs and a PNG sequence's whole PNGs,
each with whatever its camera or its program wrote into it (where it was
taken, a comment, the words it was made from), and an AVCHD camera writes the
time, the place and its make beside its H.264 pictures. `storage.video_meta`
has these blanked here (`blank_notes`).

Every picture is gone through within its own bounds, as its track's tables
give them (`video_tables.samples`), and by its own parts: nothing is searched
for in the video as one run of bytes, where a picture cut short, or a count
that lies, had the next picture blanked with it. In a picture only what a
decoder goes by stays, listed below: what to keep, not what to blank. What
can't be followed so is left alone and said (`blank_notes` gives why), and
such a clip isn't called clean.
"""

from __future__ import annotations

import re
import struct
import zlib
from array import array
from bisect import bisect_left
from collections.abc import Iterator

from sealedlore.storage.image_meta import (
    PNG_SIGNATURE,
    MetadataError,
    orientation_alone,
    png_keeps,
)
from sealedlore.storage.video_tables import (
    Entry,
    Track,
    boxes,
    child,
    chunks,
    entries,
    entry_children,
    media_data,
    played,
    plays,
    read_table,
    samples,
    zero,
)

# Pictures that are each a JPEG, as sample entries name them (ffmpeg's names
# for motion JPEG, but for Apple's second format, `mjpb`, which has no parts
# to hold a note).
_JPEGS = {
    b"JPEG", b"MJPA", b"MJPG", b"AVDJ", b"DMB1", b"ACDV", b"AVI1", b"AVI2", b"CJPG", b"IJLV",
    b"IJPG", b"JPGL", b"JR24", b"LJPG", b"MJLS", b"MMJP", b"MSC2", b"MTSJ", b"MVJP", b"QIVG",
    b"SLMJ", b"ZJPG",
}  # fmt: skip
# And that are each a PNG.
_PNGS = {b"PNG ", b"PNG1", b"MPNG"}
# Avid's 1:1, whose pictures are JPEGs or aren't compressed at all: told by how
# each begins.
_EITHER = {b"AVRN"}
_STILLS = _JPEGS | _PNGS | _EITHER
# An MP4 has one name for all the pictures it numbers (`mp4v`), and the number
# is in the box beside it that sets up the codec (`esds`): JPEG, PNG and JPEG
# 2000 among them. So ffmpeg writes them into an .mp4.
_NUMBERED = {0x6C: b"JPEG", 0x6D: b"PNG ", 0x6E: b"MJP2"}
# Pictures that hold notes of their own which aren't looked for: a DV tape's
# say in every frame when they were taken, a GoPro's CineForm which camera it
# was, and each of the rest is a whole file of its own kind, tags and all. A
# clip of those isn't called clean.
_NOTES_WITHIN = {
    b"DVC ", b"DVCP", b"DVPP", b"DV5N", b"DV5P", b"DVL ", b"DVLP", b"AVDV", b"AVD1",
    b"DVHQ", b"DVHP", b"DVH2", b"DVH3", b"DVH4", b"DVH5", b"DVH6", b"DVSD", b"DVSL", b"DVHD",
    b"DVCS", b"DVIS", b"DV25", b"DV50", b"CDVC", b"CDV5", b"CDVH", b"PDVC", b"SLDV", b"SL25",
    b"TIFF", b"GIF ", b"DPX ", b"EXR ", b"TGA ", b"SGI ", b"MNG ",
    b"MJP2", b"AVJ2", b"IPJ2", b"LJ2C", b"LJ2K", b"MJ2C", b"CFHD",
}  # fmt: skip
_HOLD_NOTES = "its pictures hold notes of their own (when each was taken, or a file's tags)"
_NOT_FOLLOWED = "what is written inside its pictures can't be told from them"
_H264 = {b"AVC1", b"AVC2", b"AVC3", b"AVC4"}

# The most parts gone through in a clip's pictures (a JPEG's blocks, a PNG's
# chunks, an H.264 picture's units): each takes a step, however small it is, and
# a file of nothing but the smallest is a stranger's. Two hours of a motion
# JPEG's, and more by the clip's size: a part for so many bytes of it.
_PARTS_MOST = 2_000_000
_BYTES_A_PART = 64


class _Parts:
    """How many parts may still be gone through."""

    def __init__(self, size: int) -> None:
        self.left = _PARTS_MOST + size // _BYTES_A_PART

    def take(self) -> None:
        self.left -= 1
        if self.left < 0:
            raise MetadataError("its pictures are in more parts than any video's")


def blank_notes(out: bytearray, end: int, found: list[Track]) -> str | None:
    """The notes inside the pictures of a clip's tracks (`found`, the boxes of
    the file ending at `end`) blanked where they stand; why not all could be,
    or None. What is said then is of the whole clip: every other picture's
    were blanked all the same."""
    data = media_data(out, end)
    if not any(_SOMETHING.search(out, low, high) for low, high in data):
        return None
    noted = sum(out.count(_CAMERA_NOTE, low, high) for low, high in data)
    fragments = any(kind == b"moof" for kind, *_place in boxes(out, 0, end))
    why: str | None = None
    drawn: list[tuple[Track, set[bytes]]] = []
    playing: list[Track] = []
    for track in found:
        if out[track.box + 4 : track.box + 8] != b"trak":
            continue  # blanked by now: neither pictures nor sound
        try:
            if not plays(out, track):
                continue
            names = {_name(out, entry) for entry in entries(out, track.table)}
        except MetadataError:
            names = set()  # it can't be told what it is: said already, if it plays anything
        playing.append(track)
        if track.handler == b"soun":
            continue
        if names & _NOTES_WITHIN:
            why = _HOLD_NOTES
        elif names & _STILLS or (noted and names & _H264):
            drawn.append((track, names))
    if drawn:
        try:
            if fragments:  # where each picture is isn't read there, only where all are
                raise MetadataError(_NOT_FOLLOWED)
            _check_none_twice(out, end, playing, data)
        except MetadataError as exc:
            return why or str(exc)
    parts = _Parts(sum(high - low for low, high in data))
    for track, names in drawn:
        try:
            if names & _STILLS:
                _blank_stills(out, track, data, parts)
            else:
                noted -= _blank_beside(out, track, data, parts)
        except MetadataError as exc:
            why = why or str(exc)
    if why is None and noted:
        why = "a camera's notes stand among its pictures where they can't be told from them"
    return why


def _check_none_twice(
    out: bytearray, end: int, playing: list[Track], data: list[tuple[int, int]]
) -> None:
    """MetadataError where two of what the tracks play share a byte: a picture
    said to be larger than it is reaches over the sound after it, which would
    go with what follows the picture's own end."""
    room = [sum(high - low for low, high in data)]
    tables = [read for track in playing if (read := read_table(out, track, room)) is not None]
    begins, ends = played(out, end, tables, False, least=True)
    apart = sum(ends) - sum(begins)
    if apart != sum(last - first for read in tables for first, last in chunks(read, least=True)):
        raise MetadataError("its tables say that two of its pictures or sounds share a place")


def _each(out: bytearray, track: Track, data: list[tuple[int, int]]) -> Iterator[tuple[int, int]]:
    """Where each picture of a track stands (`video_tables.samples`)."""
    read = read_table(out, track, [sum(high - low for low, high in data)])
    return iter(()) if read is None else samples(read, data)


def _blank_stills(out: bytearray, track: Track, data: list[tuple[int, int]], parts: _Parts) -> None:
    """The notes in a track whose pictures are files of their own."""
    described = list(entries(out, track.table))
    lines = (out[entry.payload + 26 : entry.payload + 28] for entry in described)
    tall = max(int.from_bytes(said, "big") for said in lines)
    either = all(entry.kind.upper() in _EITHER for entry in described)
    for first, last in _each(out, track, data):
        if out[first : first + len(PNG_SIGNATURE)] == PNG_SIGNATURE:
            _blank_png(out, first, last, parts)
        elif _A_JPEG.match(out, first, last) and (not either or out[first + 2] == 0xFF):
            _blank_jpeg(out, first, last, tall, parts)
        elif not either and _SOMETHING.search(out, first, last):
            raise MetadataError(_NOT_FOLLOWED)


def _blank_beside(out: bytearray, track: Track, data: list[tuple[int, int]], parts: _Parts) -> int:
    """The camera's notes beside a track's H.264 pictures: how many."""
    width, count = _length_width(out, track), 0
    for first, last in _each(out, track, data):
        if out.find(_CAMERA_NOTE, first, last) != -1:
            count += _blank_camera_notes(out, first, last, width, parts)
    return count


def _name(out: bytearray, entry: Entry) -> bytes:
    """The name, in capitals, a sample entry has for its pictures; for the one
    an MP4 has for several kinds, the kind's that its number says."""
    name = entry.kind.upper()
    if name != b"MP4V":
        return name
    setup = child(out, entry_children(out, entry, True), entry.stop, b"esds")
    says = _OBJECT_TYPE.match(out, *setup) if setup else None
    return _NUMBERED.get(says[1][0], name) if says else name


# An `esds` box's contents up to that number: its version and flags, the
# stream's descriptor (whose flags say which of three fields it has), and the
# codec's inside it. A descriptor's length is one to four bytes.
_LONG = rb"[\x80-\xff]{0,3}[\0-\x7f]"
_OBJECT_TYPE = re.compile(
    rb".{4}\x03" + _LONG + rb"..(?:[\0-\x1f]|[\x20-\x3f]..|[\x80-\x9f]..|[\xa0-\xbf].{4})"
    rb"\x04" + _LONG + rb"(.)",
    re.DOTALL,
)


_SOMETHING = re.compile(rb"[^\0]")


# --- JPEG -----------------------------------------------------------------------------

# Where one begins, padding before it aside (between the two fields of an
# interlaced picture).
_A_JPEG = re.compile(rb"[\0\xff]*\xff\xd8")
_ANOTHER = re.compile(rb"\xff\xd8(?=\xff)")
# A marker, as ffmpeg finds the next one: 0xFF and a number, whatever stands
# before it. In a picture's coded data 0xFF is followed by a zero or by a
# restart's number (0xD0 to 0xD7), which are none.
_MARKER = re.compile(rb"\xff[\xc0-\xcf\xd8-\xfe]")
_SOI, _EOI, _SOS, _COMMENT = 0xD8, 0xD9, 0xDA, 0xFE
# The picture itself: frames, tables, scans, and JPEG-LS's own two.
_STRUCTURE = {*range(0xC0, 0xD0), *range(0xDA, 0xE0), 0xF7, 0xF8}
_FRAMES = {*range(0xC0, 0xD0)} - {0xC4, 0xC8, 0xCC} | {0xF7}
# The application's blocks and the comments a decoder goes by, by how each
# begins, and how much of one it reads: ffmpeg's list (its mjpegdec.c). Any
# other is a note.
_BLOCKS_READ = {
    b"JFIF": 12,  # the pixels' shape; not the preview after it
    b"AVI1": 16,  # which field comes first
    b"Adobe": 12,  # how the colours are kept
    b"LJIF": 16, b"colr": 5, b"xfrm": 5,  # and in a lossless one
}  # fmt: skip
_APPLES_FIELDS = 40  # "mjpg", after four bytes: where a picture's second field is
_COMMENTS_READ = {
    b"AVID": 16,
    b"Intel(R) JPEG Library, version 1": 32,  # upside down
    b"Metasoft MJPEG Codec": 20,
}
_WHOLE_COMMENTS_READ = (b"CS=ITU601", b"MULTISCOPE II")


def _blank_jpeg(out: bytearray, first: int, last: int, tall: int, parts: _Parts) -> None:
    """A JPEG of [first, last) with every note in it zeroed, the block's
    marker and length left, so a decoder goes over it: comments, EXIF but for
    which way up the picture is, XMP, a signature of where it came from, and
    whatever follows its end (a Samsung's note of when, a smaller preview). But
    for a second picture as large: the other field of an interlaced one, right
    after it, or wherever it stands where the clip has twice the lines (`tall`),
    as ffmpeg tells."""
    at, begun, scanned = first, first, False
    size: tuple[int, int, int] | None = None  # the first's, and where it begins
    while True:
        parts.take()
        marker = _MARKER.search(out, at, last)
        if not scanned:  # nothing stands here but between a picture's parts
            zero(out, at, marker.start() if marker else last)
        if marker is None:
            return
        code, at, scanned = out[marker.end() - 1], marker.end(), False
        if code == _SOI:
            begun = marker.start()
            continue
        if code == _EOI:
            following = _A_JPEG.match(out, at, last)
            if following is None and size is not None and 4 * size[0] < 3 * tall:
                following = _ANOTHER.search(out, at, last)
            begins = following.end() - 2 if following else last
            zero(out, at, begins)
            if following is None:
                return
            at = begins
            continue
        body = at + 2
        stop = at + int.from_bytes(out[at:body], "big")
        if stop < body or body > last:
            at = min(body, last)
            continue
        ends = min(stop, last)
        if code in _STRUCTURE:
            if code in _FRAMES and ends - body >= 5:
                height, width = struct.unpack(">HH", out[body + 1 : body + 5])
                size = size or (height, width, begun)
                lines = abs(height - size[0])
                if begun != size[2] and (width != size[1] or 8 * lines > size[0]):
                    zero(out, begun, last)  # no field of the first: a preview
                    return
            scanned = code == _SOS
        elif 0xE0 <= code <= 0xEF or code == _COMMENT:
            _blank_block(out, code, body, ends)
        else:
            raise MetadataError(_NOT_FOLLOWED)
        at = ends


def _blank_block(out: bytearray, code: int, first: int, last: int) -> None:
    says = bytes(out[first : min(last, first + 40)])
    if code == _COMMENT:
        for whole in _WHOLE_COMMENTS_READ:
            after = says[len(whole) : len(whole) + 1]
            if says.startswith(whole) and (after in (b"", b"\0") or says[len(whole) :] == b"\n"):
                first += len(whole)
        reads = _COMMENTS_READ
    else:
        reads = _BLOCKS_READ
        if code == 0xE1 and says.startswith(b"Exif") and last - first >= 6:
            _leave_orientation(out, first + 6, last, first)
            return
        if code == 0xE1 and says[4:8] == b"mjpg":
            first += _APPLES_FIELDS
        if code == 0xE2 and says.startswith(b"ICC_PROFILE\0"):
            return
    for begins, length in reads.items():
        if says.startswith(begins):
            first += length
    zero(out, first, last)


def _leave_orientation(out: bytearray, first: int, last: int, whole: int) -> None:
    """An EXIF block (its contents in [first, last)) with everything zeroed
    but which way up the picture is, which players go by; all of it, from
    `whole`, where it doesn't say."""
    upright = orientation_alone(bytes(out[first:last]))
    zero(out, first if upright else whole, last)
    if upright:
        # (The zeros it ends with may not all fit, and stand there already.)
        kept = upright[: last - first]
        out[first : first + len(kept)] = kept


# --- PNG ------------------------------------------------------------------------------

# What a chunk that isn't the picture's becomes: a name of nobody's, which a
# decoder goes over.
_PNG_NOTHING = b"skIp"


def _blank_png(out: bytearray, first: int, last: int, parts: _Parts) -> None:
    """A PNG of [first, last) with every chunk that isn't the picture's (its
    text, its EXIF, its time) zeroed, but for which way up the picture is, and
    whatever follows its last."""
    at = first + len(PNG_SIGNATURE)
    while last - at >= 8:
        parts.take()
        length, kind = struct.unpack(">I4s", out[at : at + 8])
        body, end = at + 8, at + 12 + length
        if end > last:  # cut short
            if not png_keeps(kind):
                zero(out, body, last)
            return
        if not png_keeps(kind):
            upright = orientation_alone(bytes(out[body : end - 4])) if kind == b"eXIf" else None
            zero(out, body, end - 4)
            if upright and len(upright) <= length:
                out[body : body + len(upright)] = upright
            else:
                out[at + 4 : body] = _PNG_NOTHING
            with memoryview(out) as view:
                check = zlib.crc32(view[at + 4 : end - 4])
            out[end - 4 : end] = struct.pack(">I", check)
        at = end
        if kind == b"IEND":
            break
    zero(out, at, last)


# --- an AVCHD camera's notes -----------------------------------------------------------

# What an AVCHD camera writes with its H.264 pictures, in a message to nobody
# (user data, which a decoder skips): whose it is, then "MDPM"; how many
# entries, and each one's name and four bytes, among them the date, the time,
# the place and the camera's make.
_CAMERA_NOTE = bytes.fromhex("17ee8c60f84d11d98cd60800200c9a66") + b"MDPM"
_MESSAGES = 6  # the kind of unit such messages stand in
_USER_DATA = 5  # and the kind of message this is
# The stream has a 3 after any two zeros, for its own use, which a decoder
# takes out before it reads.
_ESCAPED = re.compile(rb"\0\0\x03")


def _length_width(out: bytearray, track: Track) -> int:
    """How many bytes say how long each unit of a track's H.264 pictures is."""
    widths = set()
    for entry in entries(out, track.table):
        setup = child(out, entry_children(out, entry, True), entry.stop, b"avcC")
        widths.add((out[setup[0] + 4] & 3) + 1 if setup and setup[1] - setup[0] > 4 else 0)
    if len(widths) != 1 or 0 in widths:
        raise MetadataError(_NOT_FOLLOWED)
    return widths.pop()


def _blank_camera_notes(out: bytearray, first: int, last: int, width: int, parts: _Parts) -> int:
    """The camera's notes in one H.264 picture blanked: how many. The picture
    is units one after another, each after its length; the notes stand in
    those that hold messages, and nothing outside such a unit is touched,
    whatever a note says of its own length."""
    count = 0
    note = out.find(_CAMERA_NOTE, first, last)
    while note != -1:
        parts.take()
        unit = first + width
        first = unit + int.from_bytes(out[first:unit], "big")
        if first > last or unit > note:
            raise MetadataError(_NOT_FOLLOWED)
        if first <= note:
            continue
        if out[unit] & 0x1F != _MESSAGES:
            raise MetadataError(_NOT_FOLLOWED)
        count += _blank_messages(out, unit, first)
        note = out.find(_CAMERA_NOTE, first, last)
    return count


def _blank_messages(out: bytearray, unit: int, stop: int) -> int:
    """The camera's notes in one unit of messages ([unit, stop)) written over:
    how many. Each to the end of its message, which says before it how long
    it is (that, less the bytes only the stream has)."""
    escapes = array("Q", (found.end() - 1 for found in _ESCAPED.finditer(out, unit, stop)))
    count = 0
    note = out.find(_CAMERA_NOTE, unit, stop)
    while note != -1:
        size, before = out[note - 1], note - 2
        while before > unit and out[before] == 0xFF:
            size, before = size + 255, before - 1
        if before <= unit or out[before] != _USER_DATA or out[note - 1] == 0xFF:
            raise MetadataError(_NOT_FOLLOWED)
        last = note + size
        escape = bisect_left(escapes, note)
        while escape < len(escapes) and escapes[escape] < last:
            last, escape = last + 1, escape + 1
        first, last = note + len(_CAMERA_NOTE), min(last, stop)
        if first < last and out[first]:
            first += 1  # how many entries it has
        # The zeros it ends with stay: with what follows, they may be two.
        while last > first and not out[last - 1]:
            last -= 1
        if first < last:
            # As many of the stream's own bytes stay as there were, or the
            # note would come out longer than it says; and what follows one
            # is, by the format, no larger than it.
            inside = bisect_left(escapes, last) - bisect_left(escapes, first)
            blank = b"\0\0\x03" * inside + b"\1" * (inside > 0)
            out[first:last] = blank[: last - first].ljust(last - first, b"\xff")
        count += 1
        note = out.find(_CAMERA_NOTE, max(last, note + len(_CAMERA_NOTE)), stop)
    return count
