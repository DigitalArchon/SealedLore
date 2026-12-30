"""Hidden data out of MP4 videos and QuickTime movies, without re-encoding or
moving a byte.

What a video can carry besides its pictures and sound: metadata boxes (the
encoder's name in `udta/meta/ilst`, XMP and C2PA in `uuid` boxes, a
top-level `meta`), creation and modification times in the movie, track and
media headers, and the encoder's settings as text inside the video stream
(x264 writes them into an SEI message of the first frame, x265 into the
stream's setup as well). Seedance's videos from NanoGPT carried the first and
the last (Sept 2026). And whatever a writer leaves in padding (`free`,
`skip`), a handler's name, a video track's compressor name (ffmpeg's
"Lavc60.31.102 libx264"), notes among the boxes of a sample's description (a
Sony camera's, the buyer's name in a song from iTunes), the name ffmpeg's own
AAC encoder writes into the first frame of sound (the same "Lavc60.31.102", as
fill data a decoder skips), where and when an AVCHD camera was, among its
pictures, the EXIF of each picture of a motion JPEG and the text of each PNG of
a sequence, any top-level box a player has no use for, and what follows the
last box (an Insta360's whole log of where it was).

Nothing is removed from the file, only blanked where it stands: a metadata
box, padding, or any box that isn't one a player needs where it stands (at
the top of the file, or inside the movie header, a track, its sample table,
a fragment) becomes a `free` box of the same size with its contents zeroed,
the times, names and vendor become zero, and the encoder's text becomes
spaces, but for a version that decoders go by (`_blank_encoder_text`). So every
offset in the file (the sample tables point into `mdat`) stays right, and a
player reads it as before. Blanking a blanked file changes nothing.

Where the pictures and the sound stand (`mdat`), only what they play stays
(`_blank_unplayed`). A camera's or a phone's own clip has tracks of where
and when it was shot (GPS as subtitles or as "metadata" samples, a timecode
track naming its reel): their samples are zeroed where they stand and their
`trak` becomes a `free` box. An iPhone's has copies of the unfinished movie
header among the pictures as well, which no track names, with the place, the
time and the phone in them: zeroed with whatever else nothing plays. The
video and the sound are never touched, which is checked, not assumed: by the
file's own tables, and only where those can be read one way
(`storage.video_tables`). What a track is goes by its handler, and under a
handler that is neither a video's nor a sound's, or none, by what it says its
samples are, as a player's does.

A file that isn't an MP4 this can walk is `MetadataError`, and so is one
whose movie header is compressed (QuickTime's `cmov`), one whose pictures or
sound are in another file it names (a data reference: the path can't be
blanked without losing them), one that plays from a box that has to be
blanked, or that has a sample table where the format has none
(`_blanked_what_plays`, `_hides_a_table`). One in which what stands among the
pictures and the sound can't be told from them for certain (tables that can
be read two ways, a movie in fragments with something among them that no
track plays), or whose pictures hold notes that aren't looked for (a DV
tape's say when they were taken: `_NOTES_WITHIN`), is `TracksKept`:
everything else could be blanked, and the error carries the clip so, for a
caller that keeps it either way to keep that and say so. Never is a video
given back as clean that still has one of those.

What stays, in a clip called clean: a codec's own setup and a sample group's
description, whatever they hold, and what a copy-protected song needs to play,
the buyer's name in it; the names other encoders than ffmpeg's, x264 and x265
write into a stream (libfaac's); the brands in `ftyp`; and JPEG previews in a
track that says it is neither pictures nor sound but describes its samples as
pictures (none is known to write them so). And two things go that some
players use: a 360° video's old kind of description (a `uuid` of XML that
names the software and the time too), without which it shows flat, and
iTunes' note of how much silence begins the sound, where no edit list says so
as well.
"""

from __future__ import annotations

import re
import struct
import zlib
from array import array
from bisect import bisect_left, bisect_right

from sealedlore.storage.image_meta import (
    PICTURE_BRANDS,
    PNG_SIGNATURE,
    MetadataError,
    bmff_brands,
    orientation_alone,
    png_keeps,
)
from sealedlore.storage.video_kinds import is_pictures, is_sound
from sealedlore.storage.video_tables import (
    Entry,
    Track,
    between,
    box_at,
    boxes,
    check_reads_one_way,
    child,
    chunks,
    entries,
    entry_children,
    fragment_runs,
    handler_in,
    number,
    numbers,
    played,
    plays,
    read_table,
    track_id,
    tracks,
)

# The boxes whose children are boxes, walked into, and for each the children
# a player has a use for (ISO/IEC 14496-12's, and QuickTime's `gmhd`, `tapt`,
# `load` and `stps`). Any other child is blanked where it stands, as an
# unknown box at the top of the file is: listing only what to blank kept
# whatever a box nobody had listed held, wherever it sat below the top (a
# marker in the movie header, a track, a sample table). Metadata (`udta`,
# `meta`, `uuid`, XMP, ID3) and padding (`free`, `skip`, `wide`) are in no
# list, so they go with the rest; and so does `iods`, a description of the
# movie that no player asks for and half the writers leave out.
_CHILDREN: dict[bytes, frozenset[bytes]] = {
    b"moov": frozenset({b"mvhd", b"trak", b"mvex"}),
    b"trak": frozenset({b"tkhd", b"mdia", b"edts", b"tref", b"tapt", b"load"}),
    b"edts": frozenset({b"elst"}),
    b"mdia": frozenset({b"mdhd", b"hdlr", b"minf", b"elng"}),
    b"minf": frozenset(
        {b"vmhd", b"smhd", b"hmhd", b"nmhd", b"sthd", b"gmhd", b"dinf", b"stbl", b"hdlr"}
    ),
    b"dinf": frozenset({b"dref"}),
    b"gmhd": frozenset({b"gmin"}),
    b"tapt": frozenset({b"clef", b"prof", b"enof"}),
    b"stbl": frozenset(
        {
            b"stsd",
            b"stts",
            b"ctts",
            b"cslg",
            b"stsc",
            b"stsz",
            b"stz2",
            b"stco",
            b"co64",
            b"stss",
            b"stsh",
            b"stps",
            b"padb",
            b"stdp",
            b"sdtp",
            b"sbgp",
            b"sgpd",
            b"subs",
            b"saiz",
            b"saio",
        }  # fmt: skip
    ),
    b"mvex": frozenset({b"mehd", b"trex", b"leva", b"trep"}),
    b"moof": frozenset({b"mfhd", b"traf"}),
    b"traf": frozenset(
        {
            b"tfhd",
            b"tfdt",
            b"trun",
            b"sbgp",
            b"sgpd",
            b"subs",
            b"saiz",
            b"saio",
            b"senc",
        }  # fmt: skip
    ),
    b"mfra": frozenset({b"tfra", b"mfro"}),
}
# The top-level boxes a player needs, a fragmented MP4's among them. Any
# other at the top is blanked as metadata is: listing only what to blank
# let a marker through in every box nobody had listed.
_STRUCTURAL = {b"ftyp", b"moov", b"mdat", b"moof", b"mfra", b"sidx", b"ssix", b"styp"}
# QuickTime's compressed movie header: the header itself, zlib-compressed,
# in place of its boxes. Nothing in it can be blanked where it stands.
_COMPRESSED = b"cmov"
# Headers with a creation and a modification time.
_TIMED = {b"mvhd", b"tkhd", b"mdhd"}
# How long the contents of a box of a set length are, in its version 0 and 1:
# whatever follows is no player's.
_LENGTHS = {
    b"mvhd": (100, 112), b"tkhd": (84, 96), b"mdhd": (24, 36), b"vmhd": (12, 12),
    b"smhd": (8, 8), b"hmhd": (20, 20), b"gmin": (16, 16), b"clef": (12, 12),
    b"prof": (12, 12), b"enof": (12, 12), b"load": (16, 16), b"trex": (24, 24),
    b"nmhd": (4, 4), b"sthd": (4, 4), b"mehd": (8, 12), b"mfhd": (8, 8), b"tfdt": (8, 12),
    b"cslg": (24, 44),
}  # fmt: skip
# And of each entry of a table that counts them (after its version, its flags
# and the count). An edit list (`elst`) isn't here: ffmpeg takes as many edits
# as it has room for, whatever it counts.
_EACH = {
    b"stts": 8, b"ctts": 8, b"stsc": 12, b"stco": 4, b"co64": 8, b"stss": 4, b"stsh": 8,
    b"stps": 4,
}  # fmt: skip
# A handler's (`hdlr`) name begins after its type and reserved fields;
# its type, which a player reads, stays.
_HANDLER_NAME = 24
# In a video track's sample entry (`stsd`): the vendor a QuickTime one
# names (zero in an MP4's), and the compressor's name, where ffmpeg writes
# its encoder's ("Lavc60.31.102 libx264").
_VENDOR = (12, 16)
_COMPRESSOR = (42, 74)
# The two of those names that ffmpeg goes by (its mov.c): how Flash's own
# pictures are told from H.263, and which of two orders the colours of a raw
# picture are in. Blanked, the first clip lost every picture and the second
# had its colours swapped.
_COMPRESSORS_READ = (b"Sorenson H263", b"Planar Y'CbCr 8-bit 4:2:0")
# Boxes for notes and padding among a sample entry's own (`pinf`: who bought
# a song from iTunes, by name and account). The rest there set up a codec, and
# one nobody has listed may too: so these go, and no others.
_NOTES = {b"udta", b"uuid", b"meta", b"ilst", b"XMP_", b"pinf", b"free", b"skip", b"wide"}
# But for the `uuid` that iTunes wrote, and ffmpeg writes, for an iPod to play
# the clip at all.
_FOR_AN_IPOD = bytes.fromhex("6b6840f25f244fc5ba39a51bcf0323f3")
# Encoder settings written as text into the video stream. Long markers only:
# a short one could turn up by chance in compressed data.
_ENCODER_TEXT = (b"x264 - core ", b"x265 (build ")
_PRINTABLE = re.compile(rb"[\x20-\x7e]*")
# x264's name and version, which begin its settings. A decoder goes by an old
# one: x264 before version 151 (2017) wrote pictures of full colour (4:4:4)
# wrongly, and ffmpeg reads those as they were meant only where it can see
# the version (`x264_build` in its h264_cabac.c; the oldest had faults more).
# Blanked, such a clip lost its colours: so those stay, and no other.
_X264_VERSION = re.compile(rb"x264 - core (\d+)")
_X264_SOUND = 151
# The name libavcodec writes into a stream it encodes, and libavformat into
# what goes with it (a Vorbis stream's comments): "Lavc" and the whole dotted
# version, all of it text and with no end mark (ffmpeg's AAC encoder puts it,
# byte-aligned, in a fill element of the first frame of sound). Four letters,
# then numbers with two dots between them: compressed data doesn't spell that
# by chance.
_LIBAV = re.compile(rb"Lav[cf](\d+)\.(\d+)\.(\d+)")
# The versions of it (2014 to 2017) whose MPEG-4 Part 2 pictures ffmpeg reads
# in a way of their own when they are interlaced, by the name in the stream
# (its mpeg4videodec.c, FF_BUG_IEDGE): in a clip of such pictures (`mp4v`)
# the name of one of these stays.
_MPEG4_BY_VERSION = ((55, 66, 100), (57, 66, 104))
# And the names an AVI gives such pictures, by which ffmpeg takes a stream that
# doesn't name its own encoder for an old Xvid's or DivX's, faults and all: a
# clip ffmpeg made and named so came out different in every picture. In those
# the name stays, whatever its version.
_MPEG4_BY_NAME = {b"XVID", b"XVIX", b"RMP4", b"ZMP4", b"SIPP", b"DIVX"}
# Pictures that are each a JPEG (motion JPEG), as sample entries name them.
_JPEGS = {b"JPEG", b"MJPA", b"MJPG", b"AVDJ", b"AVRN", b"DMB1"}
# A JPEG's EXIF, XMP and IPTC, by the marker, the length and the name each
# begins with. No picture's own data holds the marker: 0xFF is followed there
# by a zero or by a restart's number.
_JPEG_NOTE = re.compile(
    rb"\xff(?:\xe1(..)(?:Exif\0|http://ns\.adobe\.com/)|\xed(..)Photoshop 3\.0\0)", re.DOTALL
)

# Pictures that are each a PNG, and what a chunk of one that isn't the
# picture's becomes: a name of nobody's, which a decoder goes over.
_PNGS = {b"PNG ", b"PNG1", b"MPNG"}
_PNG_NOTHING = b"skIp"
# Pictures that hold notes of their own which aren't looked for: a DV tape's
# say in every frame when they were taken, and each of the rest is a whole
# file of its own kind, tags and all. A clip of those isn't called clean.
_NOTES_WITHIN = {
    b"DVC ", b"DVCP", b"DVPP", b"DV5N", b"DV5P", b"DVL ", b"DVLP", b"AVDV", b"AVD1",
    b"DVHQ", b"DVHP", b"DVH2", b"DVH3", b"DVH4", b"DVH5", b"DVH6", b"DVSD", b"DVSL", b"DVHD",
    b"DVCS", b"DVIS", b"DV25", b"DV50", b"CDVC", b"CDV5", b"CDVH", b"PDVC", b"SLDV", b"SL25",
    b"TIFF", b"GIF ", b"DPX ", b"EXR ", b"TGA ", b"SGI ",
}  # fmt: skip
# What an AVCHD camera writes with its H.264 pictures (a note a decoder skips:
# whose it is, then "MDPM"): how many entries, and each one's name and four
# bytes, among them the date, the time, the place and the camera's make.
_CAMERA_NOTE = bytes.fromhex("17ee8c60f84d11d98cd60800200c9a66") + b"MDPM"

# The most chunks a file's tracks may name between them for what stands
# between them to be blanked: four hours and a half of pictures at thirty a
# second with their sound, every sample in a chunk of its own (a camera's clip
# has a chunk a second or so). Each chunk named is looked at, so this, with
# the file's own size (`_blank_unplayed`), is what bounds the work, whatever
# the tables say.
_CHUNKS_MOST = 1_000_000


# --- what a video is ------------------------------------------------------------------

# The boxes a QuickTime movie may begin with where it has no `ftyp` box: those
# are older than it, and an iPhone's Live Photo still comes so.
_OPENS_A_MOVIE = {
    b"moov", b"mdat", b"wide", b"free", b"skip", b"pnot", b"junk", b"pict", b"PICT", b"prfl",
    b"udta", b"uuid",
}  # fmt: skip


def is_mp4(data: bytes) -> bool:
    """An MP4 (or another ISO BMFF video) or a QuickTime movie: an `ftyp` box
    first, and no brand in it that makes it a picture (an iPhone's HEIC and
    an AVIF begin the same way; taken for videos, they kept their EXIF, GPS
    and all); or, with no such box, one that opens as a QuickTime movie does
    and comes to its pictures or its header. Taken for no video at all, a
    Live Photo's clip was kept as it came with the place it was shot, and
    nothing said."""
    if brands := bmff_brands(data):
        return not PICTURE_BRANDS.intersection(brands)
    if data[4:8] not in _OPENS_A_MOVIE:
        return False
    offset = 0
    for _box in range(64):  # padding before it, and a preview
        kind = data[offset + 4 : offset + 8]
        if kind in (b"moov", b"mdat"):
            return True  # cut short or not: that is for the cleaner to say
        if kind == b"ftyp":
            return not PICTURE_BRANDS.intersection(bmff_brands(data[offset : offset + 4096]))
        try:
            _kind, _payload, offset = box_at(data, offset, len(data))
        except MetadataError:
            return False
    return True


# The extensions a video of each kind goes by; the first is the one given
# to a file that has none of them.
VIDEO_SUFFIXES: dict[str, tuple[str, ...]] = {
    ".mp4": (".mp4", ".m4v", ".mov"),
    ".webm": (".webm", ".mkv"),
}
_MATROSKA = b"\x1a\x45\xdf\xa3"  # EBML: a WebM's first bytes, and a Matroska's


def video_kind(data: bytes) -> str | None:
    """The file's extension by its content, for a video: ".mp4" for an MP4 or
    a QuickTime movie, ".webm" for a WebM or Matroska; None for anything
    else. What a video is saved out as (`VIDEO_SUFFIXES`), whatever the
    record that names it calls it."""
    if is_mp4(data):
        return ".mp4"
    return ".webm" if data[:4] == _MATROSKA else None


# --- blanking boxes ---------------------------------------------------------------------


_ZEROS = bytes(1 << 20)


def _zero(out: bytearray, start: int, stop: int) -> None:
    """[start, stop) of `out` zeroed, a stretch at a time: a clip's worth of
    zeros was made beside it, twice."""
    with memoryview(out) as view:
        while start < stop:
            last = min(stop, start + len(_ZEROS))
            view[start:last] = _ZEROS[: last - start]
            start = last


def _blank_box(out: bytearray, start: int, payload: int, stop: int) -> None:
    out[start + 4 : start + 8] = b"free"
    _zero(out, payload, stop)


# The boxes that say what a track's samples are and where they stand, and the
# boxes a player skips whole.
_SAMPLE_TABLES = (b"stsd", b"stts", b"stsc", b"stsz", b"stz2", b"stco", b"co64", b"trun")
_SKIPPED = {b"free", b"skip", b"wide", b"uuid"}
_TABLE_ASTRAY = (
    "a table of its pictures or sound stands where the format has none, in a part of the file "
    "that has to be blanked"
)


def _hides_a_table(out: bytearray, kind: bytes, payload: int, stop: int) -> bool:
    """Whether a box about to be blanked is, or holds, a table of what a
    track's samples are or where they stand: the format has none there, but
    ffmpeg reads one wherever it finds it, so what is about to go may be the
    only way to the video."""
    if kind in _SKIPPED:
        return False
    return (kind in _SAMPLE_TABLES and stop - payload >= 8) or _holds_a_table(out, payload, stop)


def _holds_a_table(out: bytearray, payload: int, stop: int) -> bool:
    """By the table's name, with a size before it that fits: a cover picture
    holds those four letters by chance now and then, hardly ever with a size."""
    if stop - payload < 16:  # no room for one
        return False
    for name in _SAMPLE_TABLES:
        at = out.find(name, payload + 4, stop)
        while at != -1:
            if 16 <= int.from_bytes(out[at - 4 : at], "big") <= stop - (at - 4):
                return True
            at = out.find(name, at + 1, stop)
    return False


def _zero_times(out: bytearray, payload: int, stop: int) -> None:
    if stop - payload < 12:
        return
    first = payload + 4
    end = first + (16 if out[payload] == 1 else 8)
    if end <= stop:
        _zero(out, first, end)


def _contents_end(out: bytearray, kind: bytes, payload: int, stop: int) -> int:
    """Where the contents of a box end that has a set length, or counts its
    entries: before `stop` when something follows them, which nothing reads."""
    if stop - payload < 4 or out[payload] > 1:
        return stop
    version = out[payload]
    if kind in _LENGTHS:
        return payload + _LENGTHS[kind][version]
    if kind in _EACH and stop - payload >= 8:
        return payload + 8 + number(out, payload + 4, stop) * _EACH[kind]
    if kind == b"stsz" and stop - payload >= 12:
        count = 0 if any(out[payload + 4 : payload + 8]) else number(out, payload + 8, stop)
        return payload + 12 + 4 * count
    if kind == b"stz2" and stop - payload >= 12:
        return payload + 12 + (number(out, payload + 8, stop) * out[payload + 7] + 7) // 8
    if kind == b"sidx" and stop - payload >= 32:
        at = payload + (22 if version == 0 else 30)
        return at + 2 + 12 * int.from_bytes(out[at : at + 2], "big")
    return stop


def _blank_entries(out: bytearray, payload: int, stop: int, handler: bytes, named: bool) -> None:
    """A track's sample entries (`stsd`'s contents) with what isn't a
    player's blanked: a video's vendor and its compressor's name, but for the
    two that ffmpeg goes by; notes among their own boxes; the encoder's name
    and settings in what sets up its codec (x265's, and ffmpeg's MPEG-4 Part
    2 encoder's in an `esds`, unless a decoder goes by it: `named`); and
    whatever follows the last entry counted. Entries that don't read as boxes
    are left from there on: such a track's tables can't be read either, and
    the clip isn't called clean."""
    try:
        at = payload + 8  # after version, flags and count
        for _entry in range(number(out, payload + 4, stop)):
            kind, first, at = box_at(out, at, stop)
            entry = Entry(kind, first, at, out[payload])
            sound = handler == b"soun" or (handler not in (b"vide", b"auxv") and is_sound(kind))
            pictures = not sound and (handler in (b"vide", b"auxv") or is_pictures(kind))
            if not sound and not pictures:
                continue
            if pictures and at - first >= _COMPRESSOR[1]:
                _zero(out, first + _VENDOR[0], first + _VENDOR[1])
                _blank_compressor(out, first + _COMPRESSOR[0], first + _COMPRESSOR[1])
            _blank_notes(out, entry_children(out, entry, pictures), at)
            _blank_encoder_text(out, first, at, kind == b"mp4v", named)
    except MetadataError:
        return
    _zero(out, at, stop)


def _blank_compressor(out: bytearray, first: int, last: int) -> None:
    """A compressor's name (its length in a byte, then its letters), but for
    the beginning a decoder goes by."""
    for name in _COMPRESSORS_READ:
        if out[first + 1 : first + 1 + len(name)] == name:
            out[first] = len(name)
            first += 1 + len(name)
            break
    _zero(out, first, last)


def _blank_notes(out: bytearray, start: int, stop: int) -> None:
    """The boxes for notes and padding in [start, stop), a sample entry's own
    boxes. One that isn't a box ends them: some old codecs' entries have
    something else there."""
    try:
        for kind, box, payload, end in boxes(out, start, stop):
            if kind in _NOTES and out[payload : payload + 16] != _FOR_AN_IPOD:
                _blank_box(out, box, payload, end)
    except MetadataError:
        return


def _walk(out: bytearray, start: int, end: int, parent: bytes, named: bool) -> None:
    """Every box inside [start, end) (a `parent` box's), containers walked
    into, in the order they stand in the file. Neither by recursing (a 24 KB
    file of 3,000 nested `trak` boxes recursed too far: RecursionError,
    which no reader of a backup or a scenario expects) nor by listing a
    box's children first (see `boxes`): only the boxes this one is inside
    are kept, each with where it ends. Each box has its track's handler
    type, read from `mdia`'s `hdlr`, for its sample entries: a video's are
    laid out as a picture's, a sound's otherwise. A box its parent has no
    use for (`_CHILDREN`) is blanked whole, whatever is inside it, and so is
    what follows a box's own contents."""
    handler = b""
    known = _CHILDREN[parent]
    # The boxes this one is inside, innermost last: where each ends, and the
    # handler and the children known outside it.
    inside: list[tuple[int, bytes, frozenset[bytes]]] = []
    offset = start
    while True:
        while end - offset < 8:  # no room for a box
            _zero(out, offset, end)
            if not inside:
                return
            offset = end
            end, handler, known = inside.pop()
        kind, payload, stop = box_at(out, offset, end)
        if kind == _COMPRESSED:
            raise MetadataError("its movie header is compressed, so nothing in it can be blanked")
        if kind not in known:
            if _hides_a_table(out, kind, payload, stop):
                raise MetadataError(_TABLE_ASTRAY)
            _blank_box(out, offset, payload, stop)
        elif kind in _CHILDREN:
            inside.append((end, handler, known))
            if kind == b"mdia":
                handler = handler_in(out, payload, stop)
            offset, end, known = payload, stop, _CHILDREN[kind]
            continue
        elif kind == b"hdlr":
            _zero(out, payload + _HANDLER_NAME, stop)
        elif kind == b"stsd":
            if _holds_a_table(out, payload, stop):
                raise MetadataError(_TABLE_ASTRAY)
            _blank_entries(out, payload, stop, handler, named)
        elif kind == b"dref":
            _blank_references(out, payload, stop)
        else:
            if kind in _TIMED:
                _zero_times(out, payload, stop)
            _zero(out, _contents_end(out, kind, payload, stop), stop)
        offset = stop


def _blank_references(out: bytearray, payload: int, stop: int) -> None:
    """A track's data references (`dref`): where its samples are. In this
    file, for any video that plays by itself (the entry's flag says so), and
    then whatever else the entry holds is no use to a player and is zeroed:
    QuickTime writes an alias there, the path of the file the clip was made
    from, with the user's name in it. An entry that names another file for
    the samples is the only way to them: the video can't be cleaned."""
    if stop - payload < 8:
        return
    at = payload + 8
    for _kind, _box, entry, at in boxes(out, payload + 8, stop):
        if at - entry < 4:
            continue
        rest = entry + 4  # after its version and flags
        if out[entry + 3] & 1:
            _zero(out, rest, at)
        elif any(out[rest:at]):
            raise MetadataError(
                "its pictures or sound are kept in another file, which it names: that can't "
                "be blanked"
            )
    _zero(out, at, stop)


# --- what nothing plays, among what does --------------------------------------------------

# A movie header's first box, with the size it has in either version, or with
# one of its own after it (a "large" box).
_MOVIE_HEADER = re.compile(rb"\0\0\0[\x6c\x78\x01]mvhd")
_SOMETHING = re.compile(rb"[^\0]")


def _blank_unplayed(out: bytearray, end: int, found: list[Track]) -> None:
    """Everything in the file's `mdat` boxes that no picture or sound track
    plays zeroed where it stands, and every track that is neither pictures
    nor sound blanked, its `trak` made a `free` box, with what other tracks
    say of it (`tref`). Nothing moves.

    What stands in an `mdat` is only told apart by the tables. Its other
    tracks' samples are there (where and when a clip was shot, a timecode's
    reel), and so is what no track names at all: an iPhone puts a copy of the
    unfinished movie header there every so often as it records, with the
    place, the time and the phone in it, and those were kept in a clip given
    back as clean.

    The tables could point a track to blank at the video itself, in a file
    made to do harm, and players read some tables differently. So only what
    can't be a picture's or a sound's by any reading is zeroed (`played`),
    and where that can't be shown (tables that don't add up or can be read
    two ways, a chunk shared with the video) it is MetadataError, never half
    done. A movie in fragments, or one whose samples' keys are kept beside
    them, is never zeroed: it passes when every byte among its pictures is
    played by something, and is an error when one isn't.

    The work is bounded by the file's size, whatever its tables say: they
    are a stranger's too (a card's clip of 4 KB, zipped, named one stretch
    of 4 MB six thousand times and was twenty seconds being zeroed). The
    chunks all tracks name are counted against what a clip of this size can
    hold; those that play are joined as they are read, in the file's order,
    and what is between them is zeroed once."""
    data: list[tuple[int, int]] = []  # each `mdat`'s contents, in the file's order
    fragments = False
    for top, _box, payload, stop in boxes(out, 0, end):
        if top == b"mdat" and payload < stop:
            data.append((payload, stop))
        fragments = fragments or top == b"moof"
    kept: list[Track] = []
    going: list[Track] = []
    for track in found:
        (kept if plays(out, track) else going).append(track)
    if not any(_SOMETHING.search(out, low, high) for low, high in data):
        for track in going:  # nothing among the pictures: nothing to tell apart
            _blank_box(out, track.box, track.payload, track.stop)
        return
    for track in found:
        check_reads_one_way(out, track)
    # A chunk that holds anything takes at least a byte of an `mdat`, and a
    # real file's chunks stand there one after another, no two sharing a byte:
    # so its tracks never name more chunks between them than its `mdat` boxes
    # have bytes (a still and silent clip from ffmpeg, as small as samples get,
    # has near eight bytes a chunk). Nor more than `_CHUNKS_MOST`.
    room = [min(_CHUNKS_MOST, sum(high - low for low, high in data))]
    begins, ends = played(out, end, kept, room, fragments)
    if (why := _cant_blank(out, kept, going, fragments, bool(begins))) is not None:
        left = between(begins, ends, data)
        if going or any(_SOMETHING.search(out, low, high) for low, high in left):
            raise MetadataError(why)
    else:
        _check_apart(out, going, data, begins, ends, room)
        for low, high in between(begins, ends, data):
            _zero(out, low, high)
        for track in going:
            _blank_box(out, track.box, track.payload, track.stop)
        _blank_mentions(out, kept)
    if any(_MOVIE_HEADER.search(out, low, high) for low, high in data):
        raise MetadataError(
            "a copy of its movie header stands among its pictures, which can't be told apart"
        )


def _cant_blank(
    out: bytearray, kept: list[Track], going: list[Track], fragments: bool, found: bool
) -> str | None:
    """Why what nothing plays can't be told for certain in this clip, though
    its tables can be read; None when it can."""
    if fragments:
        return "it is a movie in fragments"
    if any(track.table and child(out, *track.table, b"saio") for track in kept):
        return "its samples' keys are kept among them"
    if not found and (kept or not going):
        return "no picture or sound track in it says where its samples are"
    return None


def _check_apart(
    out: bytearray,
    going: list[Track],
    data: list[tuple[int, int]],
    begins: array,
    ends: array,
    room: list[int],
) -> None:
    """MetadataError unless every sample of the tracks to blank stands inside
    one `mdat` box, clear of all that plays."""
    lows = [low for low, _high in data]
    for track in going:
        read = read_table(out, track, room)
        for first, last in chunks(read) if read else ():
            if last == first:
                continue
            at = bisect_right(lows, first) - 1
            clear = at >= 0 and last <= data[at][1]
            at = bisect_right(begins, last - 1) - 1
            if not clear or (at >= 0 and ends[at] > first):
                raise MetadataError(
                    "it has a track that is neither pictures nor sound, whose samples can't be "
                    "told from the video's"
                )


def _blank_mentions(out: bytearray, kept: list[Track]) -> None:
    """What the tracks that stay say of others (`tref`) blanked where it names
    any track that didn't."""
    staying = {track_id(out, track) for track in kept}
    for track in kept:
        if (refers := child(out, track.payload, track.stop, b"tref")) is None:
            continue
        for _kind, box, payload, stop in boxes(out, *refers):
            if not staying.issuperset(numbers(out, payload, (stop - payload) // 4, stop)):
                _blank_box(out, box, payload, stop)


def _blanked_what_plays(data: bytes, out: bytearray, end: int) -> bool:
    """Whether a track of `out` (as blanked, of `data`) plays from a part of
    the file that was blanked: samples kept in a box that isn't `mdat` play
    all the same (a table's numbers are places in the file, whatever stands
    there), and any top-level box but the few a player needs is blanked, as
    is what follows the last one.

    By where each chunk stands, or begins where its table can't be read; and
    in a movie in fragments by where each run of samples does."""
    # Every top-level box, but for `mdat`, that isn't as it was; and where
    # those begin that are no part of a movie's structure: zero now.
    begins, ends, zeroed = array("Q"), array("Q"), array("Q")
    was, now = memoryview(data), memoryview(out)
    for kind, _box, payload, stop in boxes(data, 0, end):
        if kind != b"mdat" and now[payload:stop] != was[payload:stop]:
            begins.append(payload)
            ends.append(stop)
            if kind not in _STRUCTURAL:
                zeroed.append(payload)
    if now[end:] != was[end:]:
        begins.append(end)
        ends.append(len(data))
        zeroed.append(end)
    if not begins:
        return False

    def spoiled(first: int, last: int) -> bool:
        """[first, last) begins in a box that changed, or reaches into one
        that is zero now (one that runs on into the next header is a table
        that adds up badly, and nobody's pictures)."""
        at = bisect_right(begins, first) - 1
        if at >= 0 and first < ends[at]:
            return True
        at = bisect_left(zeroed, first)
        return at < len(zeroed) and zeroed[at] < last

    if any(spoiled(first, max(last, first + 1)) for first, last in fragment_runs(out, end)):
        return True
    for track in tracks(out, end):
        try:
            if track.table is None or not plays(out, track):
                continue
        except MetadataError:
            pass  # it can't be told: it may
        try:
            read = read_table(out, track, [_CHUNKS_MOST])
            if read is None or ends[-1] <= min(read.offsets):
                continue  # nothing that changed is past where it begins: most clips
            if any(spoiled(first, last) for first, last in chunks(read) if last > first):
                return True
        except MetadataError:
            # A table that can't be followed: by each place it names.
            for kind, _box, places, stop in boxes(out, *track.table):
                if kind in (b"stco", b"co64"):
                    count = number(out, places + 4, stop)
                    named = numbers(out, places + 8, count, stop, "I" if kind == b"stco" else "Q")
                    if any(spoiled(first, first + 1) for first in named):
                        return True
    return False


# --- what an encoder says of itself in the stream ----------------------------------------


def _blank_encoder_text(out: bytearray, payload: int, stop: int, mpeg4: bool, named: bool) -> None:
    """The encoder's settings, where it wrote them into the stream as text:
    each from its known beginning to the end of the text becomes spaces
    (never zeros, which could read as a start code), but for the name and
    version of an old x264 (`_X264_VERSION`). And ffmpeg's libraries' names
    with their versions, wherever one stands whole (a decoder skips the fill
    it is written in), as spaces too, unless the clip's pictures are decoded
    by it: any version's (`named`), or some for MPEG-4 Part 2 (`mpeg4`). The
    bytes around them untouched."""
    for marker in _ENCODER_TEXT:
        at = out.find(marker, payload, stop)
        while at != -1:
            last = _PRINTABLE.match(out, at, stop).end()
            version = _X264_VERSION.match(out, at, last)
            old = version is not None and int(version[1][:6]) < _X264_SOUND
            begin = version.end() if version and old else at
            out[begin:last] = b" " * (last - begin)
            at = out.find(marker, last, stop)
    at = -1 if named else out.find(b"Lav", payload, stop)
    while at != -1:
        name = _LIBAV.match(out, at, stop)
        if name is not None:
            version = tuple(int(part[:6]) for part in name.groups())
            if not (mpeg4 and _MPEG4_BY_VERSION[0] < version < _MPEG4_BY_VERSION[1]):
                out[at : name.end()] = b" " * (name.end() - at)
        at = out.find(b"Lav", name.end() if name else at + 3, stop)


def _blank_camera_notes(out: bytearray, payload: int, stop: int) -> None:
    """An AVCHD camera's notes among its H.264 pictures (`_CAMERA_NOTE`), each
    entry's name and what it says written over. The stream has a 3 after any
    two zeros, for its own use, which a decoder takes out: as many of those
    stay as there were, or the note would come out longer than it says."""
    at = out.find(_CAMERA_NOTE, payload, stop)
    while at != -1:
        first = at + len(_CAMERA_NOTE) + 1
        last, zeros, taken_out = first, 0, 0
        left = 5 * out[first - 1] if first <= stop else 0
        while last < stop:
            byte = out[last]
            if zeros == 2 and byte == 3:
                zeros, taken_out = 0, taken_out + 1
            elif left:
                zeros = 0 if byte else min(2, zeros + 1)
                left -= 1
            else:
                break
            last += 1
        blank = bytearray(b"\xff") * max(0, last - first)
        blank[: 3 * taken_out] = b"\0\0\3" * taken_out
        if taken_out and len(blank) > 3 * taken_out:
            blank[3 * taken_out] = 1  # by the format, no larger than the 3 before it
        out[first:last] = blank
        at = out.find(_CAMERA_NOTE, first, stop)


def _blank_jpeg_notes(out: bytearray, payload: int, stop: int) -> None:
    """The EXIF, XMP and IPTC of each picture of a motion JPEG, zeroed where
    they stand: a decoder goes over them by their length. All but which way
    up the picture is, which players go by."""
    for note in _JPEG_NOTE.finditer(out, payload, stop):
        length = int.from_bytes(note[1] or note[2], "big")
        first, last = note.start() + 4, min(note.start() + 2 + length, stop)
        exif = out[first : first + 6] == b"Exif\0\0"
        if not exif or not _leave_orientation(out, first + 6, last):
            _zero(out, first, last)


def _leave_orientation(out: bytearray, first: int, last: int) -> bool:
    """An EXIF block with everything zeroed but which way up the picture is.
    Whether it said."""
    upright = orientation_alone(bytes(out[first:last]))
    _zero(out, first, last)
    if upright is None:
        return False
    # (The zeros it ends with may not all fit, and stand there already.)
    kept = upright[: last - first]
    out[first : first + len(kept)] = kept
    return True


def _blank_png_notes(out: bytearray, payload: int, stop: int) -> None:
    """Every chunk of each PNG of a sequence that isn't the picture's (its
    text, its EXIF, its time) zeroed where it stands, but for which way up the
    picture is. A picture is gone through by its chunks, from its first bytes
    to its last."""
    at = out.find(PNG_SIGNATURE, payload, stop)
    while at != -1:
        at += len(PNG_SIGNATURE)
        while stop - at >= 12:
            length, kind = struct.unpack(">I4s", out[at : at + 8])
            body, end = at + 8, at + 12 + length
            if end > stop:
                break
            if not png_keeps(kind):
                if kind != b"eXIf" or not _leave_orientation(out, body, end - 4):
                    out[at + 4 : body] = _PNG_NOTHING
                    _zero(out, body, end - 4)
                with memoryview(out) as view:
                    check = zlib.crc32(view[at + 4 : end - 4])
                out[end - 4 : end] = struct.pack(">I", check)
            at = end
            if kind == b"IEND":
                break
        at = out.find(PNG_SIGNATURE, at, stop)


def _read_by_name(out: bytearray, found: list[Track]) -> set[bytes]:
    """The names, in capitals, that the clip's tracks have for their samples,
    of those that decide what of its pictures' notes and its encoder's is
    looked for."""
    telling = _MPEG4_BY_NAME | _JPEGS | _PNGS | _NOTES_WITHIN | {b"MP4V"}
    names: set[bytes] = set()
    for track in found:
        try:
            for entry in entries(out, track.table):
                if entry.kind.upper() in telling:
                    names.add(entry.kind.upper())
        except MetadataError:
            continue
    return names


# --- the whole of it ----------------------------------------------------------------------


class TracksKept(MetadataError):
    """A clip in which what is neither pictures nor sound couldn't be told
    from them for certain (why, in its words): its other tracks, a copy of its
    movie header, or something no track names; or whose pictures hold notes
    that aren't looked for (`_NOTES_WITHIN`). Everything else of its hidden
    data was blanked: `cleaned` is the clip so, those as they came. For a
    caller that keeps the clip either way, which keeps that and says so."""

    def __init__(self, why: str, cleaned: bytes) -> None:
        super().__init__(why)
        self.cleaned = cleaned


# More boxes at the top of a file than any video has (one in fragments has
# two a fragment: ten hours of half-second ones are 144,000). A file of
# nothing but one-byte `mdat` boxes was walked a box at a time, and listed:
# 32 MB of them took six seconds and half a gigabyte.
_TOP_BOXES_MOST = 200_000


def _boxes_end(data: bytes) -> int:
    """Where the boxes at the top of a file end: at its own end, or, after a
    whole movie, where something begins that is no box (a camera's log, a few
    stray bytes): no player reads that. A box of the movie's own cut short is
    MetadataError, as is a file with no movie header."""
    offset, seen = 0, set()
    for _box in range(_TOP_BOXES_MOST + 1):
        if len(data) - offset < 8:
            break
        kind = data[offset + 4 : offset + 8]
        try:
            _kind, _payload, stop = box_at(data, offset, len(data))
        except MetadataError:
            if len(seen) == 2 and kind not in _STRUCTURAL:
                break
            raise
        if kind in (b"moov", b"mdat"):
            seen.add(kind)
        offset = stop
    else:
        raise MetadataError("it is made of more boxes than any video is")
    if b"moov" not in seen:
        raise MetadataError("the video has no movie header")
    return offset


def strip_video_metadata(data: bytes) -> bytes:
    """The same video with its metadata blanked (see the module docstring).
    `TracksKept` when all of it was but what stands among its pictures and
    sound, which couldn't be told from them for certain."""
    if not is_mp4(data):
        raise MetadataError("it isn't an MP4 video")
    end = _boxes_end(data)
    out = bytearray(data)
    found = tracks(out, end)
    names = _read_by_name(out, found)
    named, mpeg4 = bool(names & _MPEG4_BY_NAME), b"MP4V" in names
    kept: str | None = None
    try:
        _blank_unplayed(out, end, found)
    except MetadataError as exc:
        kept = str(exc)  # its words alone: the error holds the copy worked on
    if kept is not None:
        # The rest of its hidden data is blanked all the same (where it was
        # shot and when, the encoder's name), as it was before tracks were
        # looked at: refused whole, a camera's clip came in with all of it
        # because of one track that couldn't be followed. From the file as
        # it came (nothing of what a refusal may have begun), the first
        # copy let go of before the second is made.
        del out
        out = bytearray(data)
    for kind, box, payload, stop in boxes(out, 0, end):
        if kind == b"mdat":
            _blank_encoder_text(out, payload, stop, mpeg4, named)
            _blank_camera_notes(out, payload, stop)
            if names & _JPEGS:
                _blank_jpeg_notes(out, payload, stop)
            if names & _PNGS:
                _blank_png_notes(out, payload, stop)
        elif kind in _STRUCTURAL and kind in _CHILDREN:
            _walk(out, payload, stop, kind, named)
        elif kind not in _STRUCTURAL:
            # Metadata, padding, and anything else no player needs.
            if _hides_a_table(out, kind, payload, stop):
                raise MetadataError(_TABLE_ASTRAY)
            _blank_box(out, box, payload, stop)
        else:
            _zero(out, _contents_end(out, kind, payload, stop), stop)
    _zero(out, end, len(out))
    if 8 <= len(out) - end < 1 << 32:  # what follows the last box, made one
        out[end : end + 8] = struct.pack(">I4s", len(out) - end, b"free")
    if _blanked_what_plays(data, out, end):
        raise MetadataError(
            "its pictures or sound are kept in a part of the file that has to be blanked"
        )
    if kept is None and names & _NOTES_WITHIN:
        kept = "its pictures hold notes of their own (when each was taken, or a file's tags)"
    if kept is not None:
        raise TracksKept(kept, bytes(out))
    return bytes(out)
