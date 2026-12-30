"""Where an MP4's or a QuickTime movie's pictures and sound stand in the file.

Read from the file's own tables, which are a stranger's: every number is
checked, no table is larger than the box it came in, and the work is bounded
by the file's size. `storage.video_meta` zeroes what is outside the places
given here, so what counts is never to give too little: players read a table
that doesn't add up each in their own way, and a stretch one of them plays
that isn't given here is lost. So:

- a table is read only if it can be read one way (`_sample_table`): one of
  each kind, the chunks rising from the first and holding something, and as
  many samples by the chunks as by their sizes and by their times. Every
  clip looked at (a hundred from phones, cameras and QuickTime itself, and
  as many from ffmpeg) is so. Anything else is `MetadataError`, never a guess;
- sound is as large as the largest that its table or its description gives
  (`_sound_by_its_description`), since players differ on which they go by;
- a fragment's samples are given where either reading puts them
  (`fragment_runs`).
"""

from __future__ import annotations

import struct
import sys
from array import array
from bisect import bisect_right
from collections.abc import Iterable, Iterator
from heapq import merge
from itertools import chain, islice
from operator import le
from typing import NamedTuple

from sealedlore.storage.image_meta import MetadataError
from sealedlore.storage.video_kinds import SEEN_OR_HEARD, is_pictures, is_sound

_Bytes = bytes | bytearray

# --- boxes ----------------------------------------------------------------------------


def box_at(data: _Bytes, offset: int, end: int) -> tuple[bytes, int, int]:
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


def boxes(data: _Bytes, start: int, end: int) -> Iterator[tuple[bytes, int, int, int]]:
    """(type, box start, payload start, box end) for each box in [start, end),
    one at a time. Never made a list of: a box can be eight bytes, and its
    place in a list thirty times that (a 144 KB card file of them took
    1.1 GB to strip). Fewer than eight bytes at the end are no box (QuickTime
    ends some lists with four zeros), and no player reads them."""
    offset = start
    while end - offset >= 8:
        kind, payload, stop = box_at(data, offset, end)
        yield kind, offset, payload, stop
        offset = stop


def media_data(data: _Bytes, end: int) -> list[tuple[int, int]]:
    """Where the pictures and the sound of a file stand (whose boxes end at
    `end`): each `mdat` box's contents, in the file's order."""
    return [
        (payload, stop)
        for kind, _box, payload, stop in boxes(data, 0, end)
        if kind == b"mdat" and payload < stop
    ]


_ZEROS = bytes(1 << 20)


def zero(out: bytearray, start: int, stop: int) -> None:
    """[start, stop) of `out` zeroed, a stretch at a time: a clip's worth of
    zeros was made beside it, twice."""
    if start >= stop:
        return
    with memoryview(out) as view:
        while start < stop:
            last = min(stop, start + len(_ZEROS))
            view[start:last] = _ZEROS[: last - start]
            start = last


def child(data: _Bytes, start: int, end: int, wanted: bytes) -> tuple[int, int] | None:
    """(payload start, box end) of the first `wanted` box in [start, end)."""
    for kind, _box, payload, stop in boxes(data, start, end):
        if kind == wanted:
            return payload, stop
    return None


def numbers(data: _Bytes, start: int, count: int, stop: int, code: str = "I") -> array:
    """`count` big-endian numbers from `start` (`code`: an array's, "I" for
    32 bits), which must fit before `stop`: so a table is never larger than
    the box it was read from."""
    read = array(code)
    if count < 0 or start + count * read.itemsize > stop:
        raise MetadataError("a table in it doesn't fit its box")
    with memoryview(data) as view:  # never a copy of a table beside the table
        read.frombytes(view[start : start + count * read.itemsize])
    if sys.byteorder == "little":
        read.byteswap()
    return read


def number(data: _Bytes, at: int, stop: int) -> int:
    if at + 4 > stop:
        raise MetadataError("a table in it is cut short")
    return struct.unpack(">I", data[at : at + 4])[0]


# --- tracks ---------------------------------------------------------------------------

# More tracks than any clip has. Each is kept as it is found, seventeen times
# the size of the smallest: 16 MB of empty ones took 272 MB.
_TRACKS_MOST = 1000


class Track(NamedTuple):
    """A `trak` box: where it stands, what its handler says it is, and where
    its sample table's (`stbl`) contents are."""

    box: int
    payload: int
    stop: int
    handler: bytes
    table: tuple[int, int] | None


def tracks(data: _Bytes, end: int) -> list[Track]:
    """Every track in the file (whose boxes end at `end`)."""
    found: list[Track] = []
    for top, _box, moov, moov_stop in boxes(data, 0, end):
        if top != b"moov":
            continue
        for kind, box, payload, stop in boxes(data, moov, moov_stop):
            if kind != b"trak":
                continue
            if len(found) == _TRACKS_MOST:
                raise MetadataError("it has more tracks than any video has")
            handler, table = b"", None
            if (media := child(data, payload, stop, b"mdia")) is not None:
                handler = handler_in(data, *media)
                if (info := child(data, *media, b"minf")) is not None:
                    table = child(data, *info, b"stbl")
            found.append(Track(box, payload, stop, handler, table))
    return found


def handler_in(data: _Bytes, start: int, end: int) -> bytes:
    """The handler type an `mdia` box in [start, end) names in its `hdlr`
    (its last, when it has several); nothing when it names none."""
    handler = b""
    for kind, _box, payload, stop in boxes(data, start, end):
        if kind == b"hdlr" and stop - payload >= 12:
            handler = bytes(data[payload + 8 : payload + 12])
    return handler


def track_id(data: _Bytes, track: Track) -> int | None:
    header = child(data, track.payload, track.stop, b"tkhd")
    if header is None:
        return None
    payload, stop = header
    at = payload + (20 if data[payload : payload + 1] == b"\x01" else 12)
    return number(data, at, stop) if at + 4 <= stop else None


class Entry(NamedTuple):
    """A sample entry: its type, where its contents are, and which layout
    the `stsd` box around it is of."""

    kind: bytes
    payload: int
    stop: int
    layout: int


# A sample table's own boxes, but for its first (`stsd`).
_TABLES = {b"stts", b"stsc", b"stsz", b"stz2", b"stco", b"co64"}


def entries(data: _Bytes, table: tuple[int, int] | None) -> Iterator[Entry]:
    """The sample entries a track's sample table describes its samples with
    (`stsd`): as many as it counts. MetadataError when they can't be read.
    None where the box ends at its count and the next table begins: so ffmpeg
    writes a track it can't name (a GoPro's, an iPhone's own data, copied with
    `-copy_unknown`), and a player that reads on finds a table's name there,
    which is no kind of picture or sound."""
    described = child(data, *table, b"stsd") if table else None
    if described is None:
        raise MetadataError("a track doesn't say what its samples are")
    payload, stop = described
    count = number(data, payload + 4, stop)
    at, layout = payload + 8, data[payload]  # after its version, flags and count
    if at == stop < table[1] and bytes(data[at + 4 : at + 8]) in _TABLES:
        return
    for _entry in range(count):
        kind, entry, at = box_at(data, at, stop)
        yield Entry(kind, entry, at, layout)


def plays(data: _Bytes, track: Track) -> bool:
    """Whether a track is pictures or sound: by its handler, and under any
    other, or none, by its sample entries, as ffmpeg tells (`video_kinds`). A
    track that can't be told, its entries unread or of both kinds, is neither
    blanked nor passed as clean: MetadataError."""
    if track.handler in SEEN_OR_HEARD:
        return True
    if not track.handler and track.table is None:
        return True  # nothing to play, and nothing it names to blank
    played = other = False
    try:
        for entry in entries(data, track.table):
            if is_sound(entry.kind) or is_pictures(entry.kind):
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


# --- a track's sample table -----------------------------------------------------------

_TWO_WAYS = "its tracks' tables can be read more than one way"
# What the second handler of a QuickTime track may be, the one in `minf`: how
# the file is reached, never what the track is.
_DATA_HANDLERS = {b"alis", b"url ", b"rsrc", b"cios", bytes(4)}
# The handlers ffmpeg changes a track's kind by, wherever in it they stand.
_CHANGES_ITS_KIND = {b"vide", b"soun", b"m1a "}
# ffmpeg holds a table's numbers as signed, and mends the ones past this.
_SIGNED_MOST = (1 << 31) - 1
# A place in a file, at the most: past it, a stranger's (it overflowed).
_FARTHEST = 1 << 62
_PAST_ANY_FILE = "a track's samples are said to stand past the end of any file"
# More kinds of sound in one track than any has: each chunk is measured by
# each (55 KB of them took 0.4 s, and twice that four times as long).
_DESCRIPTIONS_MOST = 8


class SampleTable(NamedTuple):
    """A track's sample table as numbers (`_sample_table`)."""

    offsets: array  # where each chunk begins
    runs: array  # `stsc`'s, three numbers each
    constant: int  # the one size every sample has; 0: each has its own
    total: int  # how many samples there are
    sizes: array | None  # each one's, where they have their own
    by_frame: bool  # a player of sound may count it by the frame
    sized: bool  # its sizes are real ones, not "1 a frame"
    frames: tuple[tuple[int, int, bool], ...] = ()  # and then a chunk's size by those


def _one_each(
    data: _Bytes, start: int, end: int, *names: bytes | tuple[bytes, ...]
) -> list[tuple[bytes, int, int] | None]:
    """(type, payload start, end) of the box of each name in [start, end),
    None for one that isn't there; a tuple of names is one of any of them.
    MetadataError where one is there twice: ffmpeg goes by the first of two
    tables and another player by the last."""
    found: list[tuple[bytes, int, int] | None] = [None] * len(names)
    which = {
        name: at
        for at, any_of in enumerate(names)
        for name in (any_of if isinstance(any_of, tuple) else (any_of,))
    }
    for kind, _box, payload, stop in boxes(data, start, end):
        at = which.get(kind)
        if at is None:
            continue
        if found[at] is not None:
            raise MetadataError(_TWO_WAYS)
        found[at] = kind, payload, stop
    return found


def check_reads_one_way(data: _Bytes, track: Track) -> None:
    """MetadataError for a track with two of a box that says what it is or
    where its samples are, on its way down to its sample table, or with
    another handler anywhere that says it is pictures or sound: ffmpeg goes
    by the last handler it meets, wherever it stands."""
    (media,) = _one_each(data, track.payload, track.stop, b"mdia")
    if media is None:
        return
    first, info = _one_each(data, *media[1:], b"hdlr", b"minf")
    if info is None:
        return
    second, _table = _one_each(data, *info[1:], b"hdlr", b"stbl")
    if second is not None and bytes(data[second[1] + 8 : second[1] + 12]) not in _DATA_HANDLERS:
        raise MetadataError(_TWO_WAYS)
    at = data.find(b"hdlr", track.payload, track.stop)
    while at != -1:
        its_own = first is not None and at + 4 == first[1]
        if not its_own and bytes(data[at + 12 : min(at + 16, track.stop)]) in _CHANGES_ITS_KIND:
            raise MetadataError(_TWO_WAYS)
        at = data.find(b"hdlr", at + 4, track.stop)


def _sample_table(data: _Bytes, table: tuple[int, int], room: list[int]) -> SampleTable | None:
    """A track's sample table (its `stbl`, at `table`) as numbers; None for a
    track that plays nothing in this file. MetadataError for one that is
    missing a part, that has two of one, or that doesn't add up (ffmpeg mends
    such a table as it sees fit, and others in their own ways): chunks that
    don't rise from the first or hold nothing, a number too large for a
    signed one, more samples by one of its tables than by another. And for
    one that names more chunks than `room` has left: the chunks every track
    of the file may still name between them, which each table read here is
    taken from. The other tables are as large as their boxes at most, and
    only the runs of chunks are gone through one at a time."""
    _described, times, held, sized, placed = _one_each(
        data, *table, b"stsd", b"stts", b"stsc", (b"stsz", b"stz2"), (b"stco", b"co64")
    )
    if placed is None:
        return None
    kind, payload, stop = placed
    count = number(data, payload + 4, stop)
    room[0] -= count
    if room[0] < 0:
        raise MetadataError("its tracks name more chunks than a clip of its size has")
    if not count:
        if sized is not None and number(data, sized[1] + 8, sized[2]):
            # Samples, and nowhere they stand: a player that doesn't go by
            # the count (GStreamer) finds them all the same.
            raise MetadataError(_TWO_WAYS)
        return None
    offsets = numbers(data, payload + 8, count, stop, "I" if kind == b"stco" else "Q")
    for _entry in entries(data, table):
        pass  # as many as it counts, each a box
    if held is None or sized is None or times is None:
        raise MetadataError("a track's sample table is missing a part")
    _kind, payload, stop = held
    runs = numbers(data, payload + 8, 3 * number(data, payload + 4, stop), stop)
    begins = runs[0::3]
    if (
        not begins
        or begins[0] != 1
        or begins[-1] > count
        or 0 in runs[1::3]
        or 0 in runs[2::3]
        or max(runs) > _SIGNED_MOST
        or any(later <= run for run, later in zip(begins, islice(begins, 1, None), strict=False))
    ):
        raise MetadataError(_TWO_WAYS)
    kind, payload, stop = sized
    total = number(data, payload + 8, stop)
    constant, sizes = 0, None
    if kind == b"stsz":
        constant = number(data, payload + 4, stop)
        sizes = None if constant else numbers(data, payload + 12, total, stop)
    else:
        width = data[payload + 7]
        if width not in (8, 16):
            raise MetadataError("a track's samples are sized in a way this can't follow")
        sizes = numbers(data, payload + 12, total, stop, "B" if width == 8 else "H")
    _kind, payload, stop = times
    lasting = numbers(data, payload + 8, 2 * number(data, payload + 4, stop), stop)
    ends = chain(islice(begins, 1, None), (count + 1,))
    in_chunks = sum(
        (end - begin) * samples
        for begin, end, samples in zip(begins, ends, runs[1::3], strict=True)
    )
    if in_chunks != total or sum(lasting[0::2]) != total:
        raise MetadataError(_TWO_WAYS)
    # Each sample one tick long, or so long that ffmpeg takes it for one.
    lasts = lasting[1::2]
    said = constant > 1 or (sizes is not None and max(sizes, default=0) > 1)
    by_frame = not said or all(ticks == 1 or ticks > _SIGNED_MOST for ticks in lasts)
    return SampleTable(offsets, runs, constant, total, sizes, by_frame, said)


# Sound kept as it was taken, a number for each channel of each frame: how
# many bytes a number takes, 0 where the description's own bits say. Those in
# `_TWO_AT_LEAST` ffmpeg reads as two bytes whatever bits it doesn't know. (ISO's
# own uncompressed sound says it again in a box beside, `pcmC`; ffmpeg writes
# 32 there for sound of 24, which nothing could play by it, so it isn't asked.)
_BYTES_A_NUMBER = {
    b"raw ": 0, b"NONE": 0, b"twos": 0, b"sowt": 0, b"lpcm": 0, b"ipcm": 0, b"fpcm": 0,
    b"ulaw": 1, b"alaw": 1, b"in24": 3, b"in32": 4, b"fl32": 4, b"fl64": 8,
}  # fmt: skip
_TWO_AT_LEAST = {b"twos", b"sowt", b"lpcm", b"ipcm", b"fpcm"}
# And those whose description always says 16 bits, whatever they have: ISO's own.
_BITS_BESIDE = {b"ipcm", b"fpcm"}
# Sound packed so many frames to so many bytes for each channel, whatever
# its description says (QuickTime's own kinds).
_PACKED = {b"MAC3": (6, 2), b"MAC6": (6, 1), b"ima4": (64, 34), b"agsm": (160, 33)}
# Speech ffmpeg takes for packets of 160 frames whatever its description says
# of them, and of this many bytes where that says nothing.
_SPEECH = {b"Qclp", b"Qclq", b"sqcp"}
_SPEECH_PACKET = (160, 35)


def entry_children(data: _Bytes, entry: Entry, pictures: bool) -> int:
    """Where a sample entry's own boxes begin, after its fixed fields: a
    video's, or a sound's, which has had three layouts."""
    if pictures:
        return entry.payload + 78
    version = int.from_bytes(data[entry.payload + 8 : entry.payload + 10], "big")
    if entry.layout == 1 and version < 2:
        return entry.payload + 28  # ISO's second kind of `stsd`: no more fields
    return entry.payload + {1: 44, 2: 64}.get(version, 28)


def _sound_by_its_description(
    data: _Bytes, track: Track, by_frame: bool
) -> tuple[tuple[tuple[int, int, bool], ...], bool]:
    """How large a track's sound may be by its description rather than its
    table: every (frames, the bytes they take together, whether that is ever
    their real size) that a player may go by, and whether each description
    gives one. None for pictures.

    QuickTime counts uncompressed sound by the frame, "1 a frame" in the
    table, and the frame's real size is in the sound's own description;
    ffmpeg goes by the description whenever each sample is said to last one
    tick (`by_frame`), whatever size the table gives it, and Android's player
    whenever uncompressed sound has a size for each sample. No player does
    for any other sound: an old QuickTime movie says there how large a frame
    of its AAC would be with no compression, and chunks taken to be so reached
    over what stood beside them. The description has had
    three layouts, which players don't read alike. So each reading there is
    counts (`chunks`): where the file is honest they agree."""
    if track.handler == b"vide" or track.table is None:
        return (), True
    found: dict[tuple[int, int, bool], None] = {}  # in order, each once
    known, any_sound = True, track.handler == b"soun"
    for entry in entries(data, track.table):
        kind, at, stop = entry.kind, entry.payload, entry.stop
        if track.handler != b"soun" and not is_sound(kind):
            continue
        any_sound = True
        if not by_frame and kind not in _BYTES_A_NUMBER:
            continue
        if stop - at < 28:
            raise MetadataError("a track's sound isn't described in a way this can follow")
        ways: list[tuple[int, int]] = []
        version, channels, bits = struct.unpack(">H6xHH", data[at + 8 : at + 20])
        own = 0
        if entry.layout == 1 and version < 2:
            pass  # what follows are its boxes
        elif version == 1 and stop - at >= 44:
            held, own = struct.unpack(">I4xI", data[at + 28 : at + 40])
            ways.append((max(1, held), own))
        elif version == 2 and stop - at >= 64:
            # Everything is in later fields, and the first ones hold set numbers.
            channels, bits, own, held = struct.unpack(">I4xI4xII", data[at + 40 : at + 64])
            ways.append((max(1, held), own))
        elif version:
            raise MetadataError("a track's sound isn't described in a way this can follow")
        if kind in _PACKED:
            held, taken = _PACKED[kind]
            ways.append((held, taken * channels))
        elif kind in _SPEECH:
            ways.append((_SPEECH_PACKET[0], own or _SPEECH_PACKET[1]))
        elif kind in _BYTES_A_NUMBER:
            wide = _BYTES_A_NUMBER[kind] or -(-bits // 8)
            if kind in _TWO_AT_LEAST and bits != 8:
                wide = max(2, wide)
            ways.append((1, channels * wide))
        ways = [(held, taken) for held, taken in ways if taken]
        known = known and bool(ways)
        found.update(dict.fromkeys((*way, kind not in _BITS_BESIDE) for way in ways))
        if len(found) > _DESCRIPTIONS_MOST:
            raise MetadataError("a track's sound is described in more ways than any is")
    return tuple(found), known and (bool(found) or not any_sound)


def read_table(data: _Bytes, track: Track, room: list[int]) -> SampleTable | None:
    """A track's sample table (`_sample_table`), with the sizes its sound may
    have by its description. MetadataError where a player may go by that and
    it gives none."""
    read = _sample_table(data, track.table, room) if track.table else None
    if read is None:
        return None
    frames, known = _sound_by_its_description(data, track, read.by_frame)
    if read.by_frame and not known:
        raise MetadataError("a track's sound is counted by the frame, and no frame's size is said")
    return read._replace(frames=frames)


def chunks(read: SampleTable, least: bool = False) -> Iterator[tuple[int, int]]:
    """Where a track's samples stand in the file, by its sample table: each
    chunk's (first byte, one past its last), one at a time and in the
    table's order, a chunk of nothing among them; as large as the largest
    reading of the track makes it, or with `least` as the smallest does.
    Never made a list of: a chunk is four bytes of its table, and its place in
    a list forty times that (a track of a million chunks took 145 MB)."""
    runs, constant, sizes, frames = read.runs, read.constant, read.sizes, read.frames
    run, sample, last = 0, 0, len(runs) - 3
    for chunk, offset in enumerate(read.offsets, 1):
        while run < last and runs[run + 3] <= chunk:
            run += 3
        samples = runs[run + 1]
        size = samples * constant if sizes is None else sum(sizes[sample : sample + samples])
        if frames:
            ways = [
                -(-samples // held) * taken
                for held, taken, real in frames
                if real or not (least and read.sized)
            ]
            if read.sized or not least:
                ways.append(size)
            size = min(ways) if least else max(ways)
        sample += samples
        if offset + size > _FARTHEST:
            raise MetadataError(_PAST_ANY_FILE)
        yield offset, offset + size


def samples(read: SampleTable, data: list[tuple[int, int]]) -> Iterator[tuple[int, int]]:
    """Where each of a track's samples stands (first byte, one past its last),
    one at a time and in the table's order, but for those of nothing.
    MetadataError for one that isn't inside one of `data` (`media_data`), or
    where they come to more bytes than those hold: two would be the same
    ones, over and over."""
    runs, constant, sizes = read.runs, read.constant, read.sizes
    taken = read.total * constant if sizes is None else sum(sizes)
    if taken > sum(high - low for low, high in data):
        raise MetadataError("its tables say it has more pictures than it holds")
    lows = [low for low, _high in data]
    low = high = run = sample = 0
    for chunk, first in enumerate(read.offsets, 1):
        while run < len(runs) - 3 and runs[run + 3] <= chunk:
            run += 3
        for index in range(sample, sample + runs[run + 1]):
            last = first + (constant if sizes is None else sizes[index])
            if last == first:
                continue
            if not low <= first < last <= high:
                at = bisect_right(lows, first) - 1
                low, high = data[at] if at >= 0 else (0, 0)
                if not low <= first < last <= high:
                    raise MetadataError("a picture of it stands where no picture is")
            yield first, last
            first = last
        sample += runs[run + 1]


def _in_order(read: SampleTable, least: bool) -> Iterator[tuple[int, int]]:
    """A track's chunks by where they begin. Nearly every table is in that
    order already, and is read as it is gone through; one that isn't has to
    be put in it."""
    if all(map(le, read.offsets, islice(read.offsets, 1, None))):
        return chunks(read, least)
    return _sorted(chunks(read, least))


def _sorted(stretches: Iterable[tuple[int, int]]) -> Iterator[tuple[int, int]]:
    firsts, lasts = array("Q"), array("Q")
    for first, last in stretches:
        firsts.append(first)
        lasts.append(last)
    return ((firsts[at], lasts[at]) for at in sorted(range(len(firsts)), key=firsts.__getitem__))


# --- what plays, and from where ---------------------------------------------------------


def played(
    data: _Bytes, end: int, kept: list[SampleTable], fragments: bool, least: bool = False
) -> tuple[array, array]:
    """Where the tracks that stay play from, by their tables: stretches of the
    file as two arrays, where each begins and where it ends, in order and
    joined where they touch, each chunk as large as any reading of its track
    makes it (with `least`, only as every one does), and the samples of a
    movie's fragments with them."""
    found = [_in_order(read, least) for read in kept]
    if fragments:
        found.append(_sorted(fragment_runs(data, end)))
    begins, ends = array("Q"), array("Q")
    for first, last in merge(*found):
        if last == first:
            continue
        if begins and first <= ends[-1]:
            if last > ends[-1]:
                ends[-1] = last
        else:
            begins.append(first)
            ends.append(last)
    return begins, ends


def between(begins: array, ends: array, spans: list[tuple[int, int]]) -> Iterator[tuple[int, int]]:
    """What is left of `spans` (in order, none reaching into the next) where
    nothing plays: `played`'s stretches taken out of them."""
    at = 0
    for low, high in spans:
        while low < high:
            while at < len(begins) and ends[at] <= low:
                at += 1
            until = min(high, begins[at]) if at < len(begins) else high
            if until > low:
                yield low, until
            low = ends[at] if at < len(begins) else high


def fragment_runs(data: _Bytes, end: int) -> Iterator[tuple[int, int]]:
    """Where the samples of a movie's fragments stand: each run's (first
    byte, one past its last). A run says where it begins from the place its
    track names, or, where it names none, from the fragment's own beginning
    or from the end of the track before it: players differ on which, so both
    are given. MetadataError for one whose table can't be read."""
    usual: dict[int, int] = {}  # each track's samples' size, where a fragment doesn't say
    for top, _box, moov, moov_stop in boxes(data, 0, end):
        if top != b"moov" or (extends := child(data, moov, moov_stop, b"mvex")) is None:
            continue
        for kind, _box, at, stop in boxes(data, *extends):
            if kind == b"trex" and stop - at >= 24 and len(usual) < _TRACKS_MOST:
                usual[number(data, at + 4, stop)] = number(data, at + 16, stop)
    for top, moof, payload, moof_stop in boxes(data, 0, end):
        if top != b"moof":
            continue
        before = moof
        for kind, _box, traf, traf_stop in boxes(data, payload, moof_stop):
            if kind != b"traf":
                continue
            bases = where = {moof, before}
            size = 0
            for kind, _box, at, stop in boxes(data, traf, traf_stop):
                flags = int.from_bytes(data[at + 1 : at + 4], "big")
                if kind == b"tfhd":
                    size, named = _fragments_track(data, at, stop, flags, usual)
                    if named is not None:
                        bases = {named}
                    elif flags & 0x20000:  # its own beginning, it says
                        bases = {moof}
                    where = bases
                elif kind == b"trun":
                    ahead, length = _run(data, at, stop, flags, size)
                    if ahead is not None:
                        where = {max(0, base + ahead) for base in bases}
                    if max(where) + length > _FARTHEST:
                        raise MetadataError(_PAST_ANY_FILE)
                    for first in where:
                        yield first, first + length
                    where = {first + length for first in where}
            before = max(where)


def _fragments_track(
    data: _Bytes, at: int, stop: int, flags: int, usual: dict[int, int]
) -> tuple[int, int | None]:
    """A fragment's track header (`tfhd`): the size its samples have where a
    run doesn't say, and the place in the file it names, if it does."""
    size = usual.get(number(data, at + 4, stop), 0)
    named = None
    at += 8
    if flags & 0x1:
        named = numbers(data, at, 1, stop, "Q")[0]
        if named > _FARTHEST:
            raise MetadataError(_PAST_ANY_FILE)
        at += 8
    at += 4 * ((flags & 0x2 != 0) + (flags & 0x8 != 0))
    return (number(data, at, stop) if flags & 0x10 else size), named


def _run(data: _Bytes, at: int, stop: int, flags: int, size: int) -> tuple[int | None, int]:
    """A run of a fragment's samples (`trun`): how far ahead of its track's
    place it says it begins, if it does, and how many bytes it takes."""
    count = number(data, at + 4, stop)
    at += 8
    ahead = None
    if flags & 0x1:
        ahead = struct.unpack(">i", number(data, at, stop).to_bytes(4, "big"))[0]
        at += 4
    at += 4 * (flags & 0x4 != 0)
    if not flags & 0x200:
        return ahead, count * size
    each = (flags & 0xF00).bit_count()
    said = numbers(data, at, count * each, stop)
    return ahead, sum(said[(flags & 0x100 != 0) :: each])
