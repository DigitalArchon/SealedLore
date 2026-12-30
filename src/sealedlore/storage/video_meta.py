"""Hidden data out of MP4 videos, without re-encoding or moving a byte.

What a video can carry besides its pictures and sound: metadata boxes (the
encoder's name in `udta/meta/ilst`, XMP and C2PA in `uuid` boxes, a
top-level `meta`), creation and modification times in the movie, track and
media headers, and the encoder's settings as text inside the video stream
(x264 writes them into an SEI message of the first frame). Seedance's
videos from NanoGPT carried the first and the last (Sept 2026). And
whatever a writer leaves in padding (`free`, `skip`), a handler's name, a
video track's compressor name (ffmpeg's "Lavc60.31.102 libx264"), the name
ffmpeg's own AAC encoder writes into the first frame of sound (the same
"Lavc60.31.102", as fill data a decoder skips) and any top-level box a
player has no use for.

Nothing is removed from the file, only blanked where it stands: a metadata
box, padding, or any box that isn't one a player needs where it stands (at
the top of the file, or inside the movie header, a track, its sample table,
a fragment) becomes a `free` box of the same size with its contents zeroed,
the times, names and vendor become zero, and the encoder's text becomes
spaces. So every offset
in the file (the sample tables point into `mdat`) stays right, and a player
reads it as before. Blanking a blanked file changes nothing.

A track that is neither pictures nor sound goes the same way, with what it
plays (`_blank_other_tracks`): a camera's or a phone's own clip has tracks
of where and when it was shot (GPS as subtitles or as "metadata" samples, a
timecode track naming its reel), and they were kept whole. Its samples are
zeroed where they stand in `mdat` and its `trak` becomes a `free` box; the
video and the sound are never touched, which is checked, not assumed. What
a track is goes by its handler, and under a handler that is neither a
video's nor a sound's by what it says its samples are, as a player's does.
A video made by a video service has no such track, and is blanked exactly
as before.

A file that isn't an MP4 this can walk is `MetadataError`, and so is one
whose movie header is compressed (QuickTime's `cmov`), one whose pictures or
sound are in another file it names (a data reference: the path can't be
blanked without losing them), and one with such a track whose samples can't
be found for certain, whose own kind can't be, or whose tables name more
than a clip of its size holds. Never is a video given back as clean that
still has one of those. The last kind is `TracksKept`: everything but those
tracks could be blanked, and the error carries the clip so, for a caller
that keeps it either way to keep that and say so.

What "never touched" rests on: the file's own tables, read as written. A
file made so that a lenient player reads it otherwise than its tables say
(two tables of one kind, of which a player takes the first; sound whose
sizes are written smaller than its description's frame; samples kept in a
box that isn't `mdat`) can have its own sound or pictures zeroed. That
harms nobody but whoever made the file, who could have zeroed them
themselves; an honest clip has no track pointing into its own sound. And a
track under another handler whose entries are a picture's stays whole,
with whatever each picture holds (a camera's JPEG previews under `meta`
would keep their EXIF; none is known to write them so).
"""

from __future__ import annotations

import re
import struct
import sys
from array import array
from bisect import bisect_left, bisect_right
from collections.abc import Iterator

from sealedlore.storage.image_meta import PICTURE_BRANDS, MetadataError, bmff_brands

# The boxes whose children are boxes, walked into, and for each the children
# a player has a use for (ISO/IEC 14496-12's, and QuickTime's `gmhd`, `tapt`,
# `load` and `stps`). Any other child is blanked where it stands, as an
# unknown box at the top of the file is: listing only what to blank kept
# whatever a box nobody had listed held, wherever it sat below the top (a
# marker in the movie header, a track, a sample table). Metadata (`udta`,
# `meta`, `uuid`, XMP, ID3) and padding (`free`, `skip`, `wide`) are in no
# list, so they go with the rest.
_CHILDREN: dict[bytes, frozenset[bytes]] = {
    b"moov": frozenset({b"mvhd", b"trak", b"mvex", b"iods"}),
    b"trak": frozenset({b"tkhd", b"mdia", b"edts", b"tref", b"tapt", b"load"}),
    b"edts": frozenset({b"elst"}),
    b"mdia": frozenset({b"mdhd", b"hdlr", b"minf", b"elng"}),
    b"minf": frozenset(
        {b"vmhd", b"smhd", b"hmhd", b"nmhd", b"sthd", b"gmhd", b"dinf", b"stbl", b"hdlr"}
    ),
    b"dinf": frozenset({b"dref"}),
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
# A handler's (`hdlr`) name begins after its type and reserved fields;
# its type, which a player reads, stays.
_HANDLER_NAME = 24
# In a video track's sample entry (`stsd`): the vendor a QuickTime one
# names (zero in an MP4's), and the compressor's name, where ffmpeg writes
# its encoder's ("Lavc60.31.102 libx264").
_VENDOR = (12, 16)
_COMPRESSOR = (42, 74)
# Video sample entries by their own type, for a track that names no
# handler (a player then can't tell either; a sound's entry, laid out
# otherwise, is never touched).
_VIDEO_ENTRIES = {
    b"avc1", b"avc2", b"avc3", b"avc4", b"hvc1", b"hev1", b"vvc1", b"vvi1", b"mp4v", b"vp08",
    b"vp09", b"av01", b"encv", b"dvh1", b"dvhe", b"dvav", b"dva1", b"dav1", b"s263", b"mjp2",
}  # fmt: skip
# Encoder settings written as text into the video stream. Long markers only:
# a short one could turn up by chance in compressed data.
_ENCODER_TEXT = (b"x264 - core ", b"x265 (build ")
# The name libavcodec writes into a stream it encodes: "Lavc" and the whole
# dotted version, all of it text and with no end mark (ffmpeg's AAC encoder
# puts it, byte-aligned, in a fill element of the first frame of sound).
# Four letters, then numbers with two dots between them: compressed data
# doesn't spell that by chance.
_LIBAVCODEC = re.compile(rb"Lavc\d+\.\d+\.\d+")


def _named(names: str) -> frozenset[bytes]:
    """Sample entry types from their names: four bytes each, a name of
    three ending in a space (`raw ` is written "raw")."""
    return frozenset(name.ljust(4).encode("ascii") for name in names.split())


# A track's handler types for pictures and for sound (`auxv`: a video's
# alpha or depth, pictures too). A track of any other kind is blanked with
# its samples (`_blank_other_tracks`), unless its sample entries are for
# pictures or sound all the same; one that names no handler is left to the
# walk, as it always was.
_SEEN_OR_HEARD = {b"vide", b"auxv", b"soun"}
# Sample entries for sound and for pictures by their own type: the ones
# ffmpeg's QuickTime reader takes for either (the tables in its isom_tags.c,
# as of ffmpeg 6.1), and ISO's own beside them. Where a track's handler says
# neither (an old QuickTime movie's `MPEG` track, a picture sequence's
# `pict`) a player goes by the entry, so the track is what its entries say:
# blanked as "neither pictures nor sound", it lost its pictures in a file
# given back as clean. `raw ` is in both of ffmpeg's tables; under such a
# handler ffmpeg takes it for sound.
_SOUND_ENTRIES = _named(
    "mp4a ac-3 ec-3 ac-4 sac3 Opus alac fLaC samr sawb twos sowt lpcm ipcm fpcm in24 in32 fl32 "
    "fl64 ulaw alaw raw NONE ima4 .mp1 .mp2 .mp3 mp3 dtsc dtsh dtsl dtse DTS mlpa mhm1 mha1 "
    "agsm ilbc MAC3 MAC6 QDM2 QDMC Qclp Qclq sqcp sevc ssmv spex SPXN nmos NELL vdva dvca enca"
)
_PICTURE_ENTRIES = (
    _VIDEO_ENTRIES
    | _named(
        "yuv2 2vuy yuvs L555 L565 B565 24BG BGRA RGBA ABGR b16g b48r b64a bxbg bxrg bxyv NO16 "
        "DVOO R420 R411 R10k R10g r210 AVUI AVrp SUDS v210 bxy2 v308 v408 v410 Y41P yuv4 Y216 "
        "jpeg mjpa AVDJ AVRn dmb1 mjpb SVQ1 svq1 svqi SVQ3 DIVX XVID 3IV2 h263 H263 dvcp dvc "
        "dvlp dvl dvpp dv5p dv5n AVdv AVd1 dvhq dvhp dvh2 dvh3 dvh4 dvh5 dvh6 VP31 rpza cvid "
        "8BPS smc rle rle1 WRLE qdrw QkBk WRAW ai5p ai5q ai52 ai53 ai55 ai56 ai1p ai1q ai12 ai13 "
        "ai15 ai16 AVin aivx rv64 xalg avlg evc1 m1v m1v1 mpeg mp1v m2v1 mp2v AVmp hdv1 hdv2 "
        "hdv3 hdv4 hdv5 hdv6 hdv7 hdv8 hdv9 hdva mx5n mx5p mx4n mx4p mx3n mx3p xd51 xd54 xd55 "
        "xd59 xd5a xd5b xd5c xd5d xd5e xd5f xdv1 xdv2 xdv3 xdv4 xdv5 xdv6 xdv7 xdv8 xdv9 xdva "
        "xdvb xdvc xdvd xdve xdvf xdhd xdh2 tga tiff gif png MNG vc-1 avs2 drac AVdn AVdh 3IVD "
        "AV1x AVup sgi dpx exr apch apcn apcs apco ap4h ap4x flic icod Hap1 Hap5 HapY HapA HapM "
        "DXD3 DXDI M0R0 M0RA M0RG M0Y0 M0Y2 M0Y4 M8RG M8RA M8G0 M8Y0 M8Y2 M8Y4 M8YA M2RA M2RG "
        "M4RA M4RG Shr0 Shr1 Shr2 Shr3 Shr4 Shr5 Shr6 Shr7 pxlt nclc BGGR 601N 601P dtnt dtNT "
        "dtpa dtPA CFHD"
    )
) - _SOUND_ENTRIES
# The most chunks a file's tracks may name between them for one of them to be
# blanked: four hours and a half of pictures at thirty a second with their
# sound, every sample in a chunk of its own (a camera's clip has a chunk a
# second or so). Each chunk named is looked at, so this, with the file's own
# size (`_blank_other_tracks`), is what bounds the work, whatever the tables
# say. A file with no track to blank is never counted.
_CHUNKS_MOST = 1_000_000
_CANT_TELL = (
    "it has a track that is neither pictures nor sound, whose samples can't be told from "
    "the video's"
)


def is_mp4(data: bytes) -> bool:
    """An MP4 (or another ISO BMFF video): an `ftyp` box first, and no brand
    in it that makes it a picture. An iPhone's HEIC and an AVIF begin the
    same way; taken for videos, they kept their EXIF (GPS and all)."""
    brands = bmff_brands(data)
    return bool(brands) and not PICTURE_BRANDS.intersection(brands)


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


def _box_at(data: bytes | bytearray, offset: int, end: int) -> tuple[bytes, int, int]:
    """(type, payload start, box end) of the box at `offset`, in a parent
    that ends at `end`."""
    if end - offset < 8:
        raise MetadataError("a box runs past the end of its parent")
    size, kind = struct.unpack(">I4s", data[offset : offset + 8])
    header = 8
    if size == 1:
        if end - offset < 16:
            raise MetadataError("a large box runs past the end of its parent")
        size = struct.unpack(">Q", data[offset + 8 : offset + 16])[0]
        header = 16
    elif size == 0:
        size = end - offset
    if size < header or offset + size > end:
        raise MetadataError("a box's size doesn't fit the file")
    return kind, offset + header, offset + size


def _boxes(data: bytes | bytearray, start: int, end: int) -> Iterator[tuple[bytes, int, int, int]]:
    """(type, box start, payload start, box end) for each box in [start, end),
    one at a time. Never made a list of: a box can be eight bytes, and its
    place in a list thirty times that (a 144 KB card file of them took
    1.1 GB to strip)."""
    offset = start
    while offset < end:
        kind, payload, stop = _box_at(data, offset, end)
        yield kind, offset, payload, stop
        offset = stop


def _blank_box(out: bytearray, start: int, payload: int, stop: int) -> None:
    out[start + 4 : start + 8] = b"free"
    out[payload:stop] = bytes(stop - payload)


def _zero_times(out: bytearray, payload: int, stop: int) -> None:
    if stop - payload < 12:
        return
    version = out[payload]
    width = 8 if version == 1 else 4
    first = payload + 4
    end = first + 2 * width
    if end <= stop:
        out[first:end] = bytes(2 * width)


def _blank_names(out: bytearray, payload: int, stop: int, handler: bytes) -> None:
    """A video track's sample entries with their vendor and compressor's
    name blanked; an entry too short to have them, or entries that don't
    read as boxes, left as they are (as they were before these were
    blanked: never a reason to refuse the file). A track under another
    handler that stays for its entries (`_PICTURE_ENTRIES`) is a video's by
    the same entries."""
    if handler in (b"soun", b"auxv"):
        return
    try:
        for _entry in _boxes(out, payload + 8, stop):  # after version, flags and count
            pass
    except MetadataError:
        return
    known = _PICTURE_ENTRIES if handler else _VIDEO_ENTRIES
    for kind, _box, entry, entry_stop in _boxes(out, payload + 8, stop):
        video = handler == b"vide" or kind in known
        if video and entry_stop - entry >= _COMPRESSOR[1]:
            for first, last in (_VENDOR, _COMPRESSOR):
                out[entry + first : entry + last] = bytes(last - first)
        if video:
            # ffmpeg's MPEG-4 Part 2 encoder writes its name again into the
            # stream's setup (user data in the `esds` inside an `mp4v` entry).
            _blank_libavcodec(out, entry, entry_stop)


def _handler(out: bytearray, start: int, end: int, handler: bytes) -> bytes:
    """The handler type an `mdia` box in [start, end) names in its `hdlr`
    (its last, when it has several); `handler`, the one outside it, when it
    names none."""
    for kind, _box, payload, stop in _boxes(out, start, end):
        if kind == b"hdlr" and stop - payload >= 12:
            handler = bytes(out[payload + 8 : payload + 12])
    return handler


def _walk(out: bytearray, start: int, end: int, parent: bytes = b"") -> None:
    """Every box inside [start, end) (a `parent` box's), containers walked
    into, in the order they stand in the file. Neither by recursing (a 24 KB
    file of 3,000 nested `trak` boxes recursed too far: RecursionError,
    which no reader of a backup or a scenario expects) nor by listing a
    box's children first (see `_boxes`): only the boxes this one is inside
    are kept, each with where it ends. Each box has its track's handler
    type, read from `mdia`'s `hdlr`, for its sample entries: a video's are
    laid out as a picture's, a sound's otherwise. A box its parent has no
    use for (`_CHILDREN`) is blanked whole, whatever is inside it."""
    handler = _handler(out, start, end, b"") if parent == b"mdia" else b""
    known = _CHILDREN[parent]
    # The boxes this one is inside, innermost last: where each ends, and the
    # handler and the children known outside it.
    inside: list[tuple[int, bytes, frozenset[bytes]]] = []
    offset = start
    while True:
        while offset == end:
            if not inside:
                return
            end, handler, known = inside.pop()
        kind, payload, stop = _box_at(out, offset, end)
        if kind == _COMPRESSED:
            raise MetadataError("its movie header is compressed, so nothing in it can be blanked")
        if kind not in known:
            _blank_box(out, offset, payload, stop)
        elif kind in _TIMED:
            _zero_times(out, payload, stop)
        elif kind == b"hdlr":
            name = min(payload + _HANDLER_NAME, stop)
            out[name:stop] = bytes(stop - name)
        elif kind == b"stsd":
            _blank_names(out, payload, stop, handler)
        elif kind == b"dref":
            _blank_references(out, payload, stop)
        elif kind in _CHILDREN:
            inside.append((end, handler, known))
            if kind == b"mdia":
                handler = _handler(out, payload, stop, handler)
            offset, end, known = payload, stop, _CHILDREN[kind]
            continue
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
    for _kind, _box, entry, entry_stop in _boxes(out, payload + 8, stop):
        if entry_stop - entry < 4:
            continue
        rest = entry + 4  # after its version and flags
        if out[entry + 3] & 1:
            out[rest:entry_stop] = bytes(entry_stop - rest)
        elif any(out[rest:entry_stop]):
            raise MetadataError(
                "its pictures or sound are kept in another file, which it names: that can't "
                "be blanked"
            )


def _child(out: bytearray, start: int, end: int, wanted: bytes) -> tuple[int, int] | None:
    """(payload start, box end) of the first `wanted` box in [start, end)."""
    for kind, _box, payload, stop in _boxes(out, start, end):
        if kind == wanted:
            return payload, stop
    return None


def _table(out: bytearray, start: int, count: int, stop: int, code: str = "I") -> array:
    """`count` big-endian numbers from `start` (`code`: an array's, "I" for
    32 bits), which must fit before `stop`: so a table is never larger than
    the box it was read from."""
    numbers = array(code)
    if count < 0 or start + count * numbers.itemsize > stop:
        raise MetadataError("a track's sample table doesn't fit its box")
    numbers.frombytes(out[start : start + count * numbers.itemsize])
    if sys.byteorder == "little":
        numbers.byteswap()
    return numbers


def _number(out: bytearray, at: int, stop: int) -> int:
    if at + 4 > stop:
        raise MetadataError("a track's sample table is cut short")
    return struct.unpack(">I", out[at : at + 4])[0]


# A track's sample table as read (`_sample_table`): where each chunk begins,
# `stsc`'s runs (three numbers each), the one size every sample has (0: each
# has its own), how many samples there are, and their sizes.
_SampleTable = tuple[array, array, int, int, array | None]


def _sample_table(out: bytearray, start: int, end: int, room: list[int]) -> _SampleTable | None:
    """A track's sample table (the `stbl` box in [start, end)) as numbers;
    None for a track that plays nothing in this file. MetadataError for one
    that is missing a part, or that names more chunks than `room` has left:
    the chunks every track of the file may still name between them, which
    each table read here is taken from. The other tables are as large as
    their boxes at most, and are never gone through one number at a time."""
    offsets: array | None = None
    runs: array | None = None
    constant = total = 0
    sizes: array | None = None
    for kind, _box, payload, stop in _boxes(out, start, end):
        if kind in (b"stco", b"co64"):
            count = _number(out, payload + 4, stop)
            room[0] -= count
            if room[0] < 0:
                raise MetadataError(
                    "it has a track that is neither pictures nor sound, and its tracks name "
                    "more chunks than a clip of its size has"
                )
            offsets = _table(out, payload + 8, count, stop, "I" if kind == b"stco" else "Q")
        elif kind == b"stsc":
            runs = _table(out, payload + 8, 3 * _number(out, payload + 4, stop), stop)
        elif kind == b"stsz":
            constant, total = _number(out, payload + 4, stop), _number(out, payload + 8, stop)
            sizes = None if constant else _table(out, payload + 12, total, stop)
        elif kind == b"stz2":
            total = _number(out, payload + 8, stop)
            width = out[payload + 7]
            if width not in (8, 16):
                raise MetadataError("a track's samples are sized in a way this can't follow")
            sizes = _table(out, payload + 12, total, stop, "B" if width == 8 else "H")
    if not offsets:
        return None
    if runs is None or (not constant and sizes is None):
        raise MetadataError("a track's sample table is missing a part")
    return offsets, runs, constant, total, sizes


def _chunks(table: _SampleTable) -> Iterator[tuple[int, int]]:
    """Where a track's samples stand in the file, by its sample table: each
    chunk's (first byte, one past its last), one at a time and in the
    table's order, a chunk of nothing among them. Never made a list of: a
    chunk is four bytes of its table, and its place in a list forty times
    that (a track of a million chunks took 145 MB). MetadataError for a
    table that doesn't say so for certain."""
    offsets, runs, constant, total, sizes = table
    run, sample, last = -3, 0, len(runs) - 3
    for chunk, offset in enumerate(offsets, 1):
        while run < last and runs[run + 3] <= chunk:
            run += 3
        if run < 0:
            raise MetadataError("a track's sample table doesn't say what its chunks hold")
        samples = runs[run + 1]
        if sample + samples > total:
            raise MetadataError("a track's sample table names more samples than it has")
        size = samples * constant if sizes is None else sum(sizes[sample : sample + samples])
        sample += samples
        yield offset, offset + size


def _sample_entries(
    out: bytearray, table: tuple[int, int] | None
) -> Iterator[tuple[bytes, int, int]]:
    """(type, payload start, end) of each sample entry a track's sample
    table (its `stbl`, at `table`) describes its samples with, in `stsd`:
    as many as it counts. MetadataError when they can't be read."""
    described = _child(out, *table, b"stsd") if table else None
    if described is None:
        raise MetadataError("a track doesn't say what its samples are")
    payload, stop = described
    at = payload + 8  # after its version, flags and count
    for _entry in range(_number(out, payload + 4, stop)):
        kind, entry, at = _box_at(out, at, stop)
        yield kind, entry, at


def _seen_or_heard(out: bytearray, table: tuple[int, int] | None) -> bool:
    """Whether a track whose handler is neither a video's nor a sound's is
    pictures or sound all the same, by its sample entries (as ffmpeg tells:
    see `_SOUND_ENTRIES`). A track that can't be told, its entries unread or
    of both kinds, is neither blanked nor passed as clean: MetadataError."""
    played = other = False
    try:
        for kind, _entry, _stop in _sample_entries(out, table):
            if kind in _SOUND_ENTRIES or kind in _PICTURE_ENTRIES:
                played = True
            else:
                other = True
    except MetadataError:
        played = other = True
    if played and other:
        raise MetadataError(
            "it has a track that can't be told from pictures or sound: what it says its "
            "samples are can't be read, or is of more than one kind"
        )
    return played


# Sound kept as it was taken, a number for each channel of each frame, and
# the telephone's two kinds, which keep a byte for each.
_UNCOMPRESSED = _named("raw NONE twos sowt")
_COMPANDED = _named("ulaw alaw")


def _bytes_a_frame(out: bytearray, handler: bytes, table: tuple[int, int]) -> int:
    """How many bytes each sample of a track that stays takes, when its
    table gives every sample one: 1 where that is so, more where the track
    is sound counted by the frame, 0 where it can't be told.

    QuickTime counts uncompressed sound by the frame, "1 a frame" in the
    table, and the frame's real size is in the sound's own description: a
    table then says a quarter of what 16-bit stereo takes (ffmpeg reads such
    a clip by the description, and plays all of it). The description has
    had three layouts, which players don't read alike, so only the first
    and plainest (version 0) of sound kept uncompressed is gone by: its
    channels, times a byte or two for each. Anything else under a sound's
    handler, or of a sound's kind under no video's, can't be told."""
    if handler in (b"vide", b"auxv"):
        return 1
    frame = None
    try:
        for kind, entry, stop in _sample_entries(out, table):
            if handler != b"soun" and kind not in _SOUND_ENTRIES:
                continue
            if stop - entry < 20:
                return 0
            version, channels, bits = struct.unpack(">H6xHH", out[entry + 8 : entry + 20])
            if kind in _UNCOMPRESSED and bits in (8, 16):
                each = bits // 8
            elif kind in _COMPANDED:
                each = 1
            else:
                return 0
            if version or not channels or frame not in (None, channels * each):
                return 0
            frame = channels * each
    except MetadataError:
        return 0
    if frame is None:
        return 0 if handler == b"soun" else 1
    return frame


def _mark(begins: array, nearest: array, loose: bytearray, place: int, unsized: bool) -> None:
    """`place` (where a chunk that stays begins, `unsized` or not, or where
    an `mdat` ends) noted for the stretch to blank that begins next at or
    after it, if no later place has been: see where `_blank_other_tracks`
    makes `nearest`."""
    at = bisect_left(begins, place)
    if at < len(begins) and place >= nearest[at]:
        loose[at] = unsized or (place == nearest[at] and loose[at])
        nearest[at] = place


def _track_id(out: bytearray, start: int, end: int) -> int | None:
    header = _child(out, start, end, b"tkhd")
    if header is None:
        return None
    payload, stop = header
    at = payload + (20 if out[payload : payload + 1] == b"\x01" else 12)
    return _number(out, at, stop) if at + 4 <= stop else None


def _blank_other_tracks(out: bytearray) -> None:
    """Every track that is neither pictures nor sound, blanked with what it
    plays: its samples zeroed where they stand, its `trak` made a `free` box,
    and what other tracks say of it (`tref`) with it. Nothing moves.

    The samples are found from the track's own tables, which a file made to
    do harm could point at the video itself. So nothing is zeroed that isn't
    inside an `mdat` box and clear of every chunk of the tracks that stay;
    a file where that can't be shown (tables that don't add up, a movie in
    fragments, a chunk shared with the video) is refused, never half done.
    A file with no such track is not looked at any further.

    The work is bounded by the file's size, whatever its tables say: they
    are a stranger's too (a card's clip of 4 KB, zipped, named one stretch
    of 4 MB six thousand times and was twenty seconds being zeroed). The
    chunks all tracks name are counted against what a clip of this size can
    hold; the stretches to blank are put in order and joined before
    anything is zeroed, so no byte is zeroed twice; and the chunks of the
    tracks that stay are held against them one at a time, kept nowhere."""
    kept: list[tuple[tuple[int, int], bytes]] = []  # the `stbl` of each track that stays
    going: list[tuple[int, int, int, tuple[int, int] | None]] = []  # box, payload, end, stbl
    gone: set[int] = set()
    referring: list[tuple[int, int]] = []  # the `tref` boxes of tracks that stay
    data: list[tuple[int, int]] = []  # each `mdat`'s payload, in the file's order
    fragments = False
    for top, _box, moov, moov_stop in _boxes(out, 0, len(out)):
        if top == b"mdat" and moov < moov_stop:
            data.append((moov, moov_stop))
        fragments = fragments or top == b"moof"
        if top != b"moov":
            continue
        for kind, box, payload, stop in _boxes(out, moov, moov_stop):
            if kind != b"trak":
                continue
            media = _child(out, payload, stop, b"mdia")
            handler = _handler(out, *media, b"") if media else b""
            info = _child(out, *media, b"minf") if media else None
            table = _child(out, *info, b"stbl") if info else None
            if not handler or handler in _SEEN_OR_HEARD or _seen_or_heard(out, table):
                if table:
                    kept.append((table, handler))
                if (refers := _child(out, payload, stop, b"tref")) is not None:
                    referring.append(refers)
                continue
            going.append((box, payload, stop, table))
            if (number := _track_id(out, payload, stop)) is not None:
                gone.add(number)
    if not going:
        return
    if fragments:
        raise MetadataError(
            "it has a track that is neither pictures nor sound, in fragments this can't follow"
        )
    # A chunk that holds anything takes at least a byte of an `mdat`, and a
    # real file's chunks stand there one after another, no two sharing a
    # byte: so its tracks never name more chunks between them than its
    # `mdat` boxes have bytes (a still and silent clip from ffmpeg, as small
    # as samples get, has eighteen bytes a chunk). Nor more than
    # `_CHUNKS_MOST`.
    room = [min(_CHUNKS_MOST, sum(high - low for low, high in data))]
    # The stretches to blank, as the tables give them: inside the file (a
    # table's numbers go far past it), and not empty.
    firsts, lasts = array("Q"), array("Q")
    for _box, _payload, _stop, table in going:
        read = _sample_table(out, *table, room) if table else None
        for first, last in _chunks(read) if read else ():
            if last > first:
                if last > len(out):
                    raise MetadataError(_CANT_TELL)
                firsts.append(first)
                lasts.append(last)
    # In order, and joined where they touch or overlap: `begins` and `ends`
    # rise together, and every stretch ends before the next begins.
    begins, ends = array("Q"), array("Q")
    for index in sorted(range(len(firsts)), key=firsts.__getitem__):
        first, last = firsts[index], lasts[index]
        if begins and first <= ends[-1]:
            if last > ends[-1]:
                ends[-1] = last
        else:
            begins.append(first)
            ends.append(last)
    # Each inside one `mdat` (they stand in the file's order, a header
    # between any two: stretches that join are in the same one).
    lows = [low for low, _high in data]
    for first, last in zip(begins, ends, strict=True):
        at = bisect_right(lows, first) - 1
        if at < 0 or last > data[at][1]:
            raise MetadataError(_CANT_TELL)
    # The tracks that stay, their tables read. One whose table gives every
    # sample a byte may be sound counted by the frame (`_bytes_a_frame`): its
    # chunks are as large as its frames make them, or where that can't be
    # told, of no known size (`unsized`).
    staying: list[tuple[_SampleTable, bool]] = []
    for table, handler in kept:
        read = _sample_table(out, *table, room)
        if read is None:
            continue
        offsets, runs, constant, total, sizes = read
        unsized = False
        if constant == 1 and sizes is None:
            frame = _bytes_a_frame(out, handler, table)
            unsized = not frame
            read = (offsets, runs, frame or 1, total, sizes)
        staying.append((read, unsized))
    # A chunk of no known size is taken to reach as far as the next chunk of
    # any track that stays, or the end of its `mdat`: too far if anything,
    # which can only refuse. (The tracks to blank mark no such end: theirs
    # are the tables in doubt.) So for each stretch to blank, the nearest
    # place at or before its start where a chunk that stays begins, or an
    # `mdat` ends, must not be where such a chunk begins. `nearest[i]` is
    # the last such place past the stretch before `i` and no later than `i`
    # itself begins (-1: none); `loose[i]`, whether such a chunk begins there.
    doubtful = any(unsized for _read, unsized in staying)
    nearest = array("q", [-1]) * (len(begins) if doubtful else 0)
    loose = bytearray(len(nearest))
    for read, unsized in staying:
        for first, last in _chunks(read):
            if last > first:
                # The stretch that begins last before this chunk ends: it
                # must end before this chunk begins.
                at = bisect_right(begins, last - 1) - 1
                if at >= 0 and ends[at] > first:
                    raise MetadataError(_CANT_TELL)
            if doubtful:
                _mark(begins, nearest, loose, first, unsized and last > first)
    if doubtful:
        for _low, high in data:
            _mark(begins, nearest, loose, high, False)
        doubted = 0
        for index in range(len(begins)):
            if nearest[index] >= 0:
                doubted = loose[index]
            if doubted:
                raise MetadataError(_CANT_TELL)
    for first, last in zip(begins, ends, strict=True):
        out[first:last] = bytes(last - first)
    for box, payload, stop, _stbl in going:
        _blank_box(out, box, payload, stop)
    for start, end in referring:
        for _kind, box, payload, stop in _boxes(out, start, end):
            if not gone.isdisjoint(_table(out, payload, (stop - payload) // 4, stop)):
                _blank_box(out, box, payload, stop)


def _blank_encoder_text(out: bytearray, payload: int, stop: int) -> None:
    """The encoder's settings, where it wrote them into the stream as text:
    each run from a known marker to its terminating NUL becomes spaces
    (never zeros, which could read as a start code). A run that isn't all
    printable text is left alone: it isn't the encoder's. And libavcodec's
    name with its version, wherever it stands whole (a decoder skips the
    fill it is written in), as spaces too; the bytes around it untouched."""
    for marker in _ENCODER_TEXT:
        at = out.find(marker, payload, stop)
        while at != -1:
            nul = out.find(b"\x00", at, min(stop, at + 4096))
            if nul == -1:
                break
            if all(32 <= byte < 127 for byte in out[at:nul]):
                out[at:nul] = b" " * (nul - at)
            at = out.find(marker, nul, stop)
    _blank_libavcodec(out, payload, stop)


def _blank_libavcodec(out: bytearray, payload: int, stop: int) -> None:
    """libavcodec's name with its version, wherever it stands whole in
    [payload, stop), as spaces (never zeros: they could read as a start
    code); the bytes around it untouched."""
    at = out.find(b"Lavc", payload, stop)
    while at != -1:
        name = _LIBAVCODEC.match(out, at, stop)
        end = name.end() if name else at + 4
        if name:
            out[at:end] = b" " * (end - at)
        at = out.find(b"Lavc", end, stop)


class TracksKept(MetadataError):
    """A clip whose tracks that are neither pictures nor sound couldn't be
    blanked for certain (why, in its words). Everything else of its hidden
    data could: `cleaned` is the clip so, those tracks as they came. For a
    caller that keeps the clip either way, which keeps that and says so."""

    def __init__(self, why: str, cleaned: bytes) -> None:
        super().__init__(why)
        self.cleaned = cleaned


# More boxes at the top of a file than any video has (one in fragments has
# two a fragment: ten hours of half-second ones are 144,000). A file of
# nothing but one-byte `mdat` boxes was walked a box at a time, and listed:
# 32 MB of them took six seconds and half a gigabyte.
_TOP_BOXES_MOST = 200_000


def strip_video_metadata(data: bytes) -> bytes:
    """The same MP4 with its metadata blanked (see the module docstring).
    `TracksKept` when all of it was but its tracks that are neither pictures
    nor sound, which couldn't be followed for certain."""
    if not is_mp4(data):
        raise MetadataError("it isn't an MP4 video")
    out = bytearray(data)
    boxes, movie = 0, False
    for kind, *_ in _boxes(out, 0, len(out)):
        boxes += 1
        if boxes > _TOP_BOXES_MOST:
            raise MetadataError("it is made of more boxes than any video is")
        movie = movie or kind == b"moov"
    if not movie:
        raise MetadataError("the video has no movie header")
    kept: str | None = None
    try:
        _blank_other_tracks(out)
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
    for kind, box, payload, stop in _boxes(out, 0, len(out)):
        if kind == b"mdat":
            _blank_encoder_text(out, payload, stop)
        elif kind in _STRUCTURAL and kind in _CHILDREN:
            _walk(out, payload, stop, kind)
        elif kind not in _STRUCTURAL:
            # Metadata, padding, and anything else no player needs.
            _blank_box(out, box, payload, stop)
    if kept is not None:
        raise TracksKept(kept, bytes(out))
    return bytes(out)
