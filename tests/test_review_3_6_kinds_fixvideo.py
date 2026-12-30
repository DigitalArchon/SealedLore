"""What a second reader found in the video stripper's blanking of the tracks that
are neither pictures nor sound (Dec 30 2026, the stripper as 9ae295e5 left it):
each test fails on that but where it says it is a guard. Every file is made
here; time is the stripper's own (CPU), never the clock's."""

from __future__ import annotations

import random
import struct
import time
import tracemalloc

import pytest

from sealedlore.storage import video_meta
from sealedlore.storage.image_meta import MetadataError
from sealedlore.storage.video_meta import strip_video_metadata
from tests.test_review_3_6_kinds_fixfiles import kept_but_for_its_tracks


def _box(kind: bytes, body: bytes = b"") -> bytes:
    return struct.pack(">I", len(body) + 8) + kind + body


def _full(kind: bytes, body: bytes = b"", *, flags: int = 0) -> bytes:
    """A box that begins with a version (0) and flags."""
    return _box(kind, flags.to_bytes(4, "big") + body)


FTYP = _box(b"ftyp", b"isom\x00\x00\x02\x00isomiso2mp41")
AT = len(FTYP) + 8  # where the first mdat's samples begin
ENCODER = b"Lavc61.3.100 libx265"


def _pictures(kind: bytes = b"avc1", compressor: bytes = b"") -> bytes:
    """A video's sample entry: its vendor at 12, its compressor's name at 42."""
    name = (bytes([len(compressor)]) + compressor).ljust(32, b"\0")
    size = struct.pack(">HH", 16, 16)
    return _box(kind, bytes(6) + b"\0\1" + bytes(4) + b"appl" + bytes(8) + size + bytes(14) + name)


def _sound(kind: bytes = b"mp4a", channels: int = 2, bits: int = 16, version: int = 0) -> bytes:
    """A sound's sample entry, described the first way unless `version` says
    the second, which adds how a frame is packed."""
    described = struct.pack(">H6xHH", version, channels, bits)
    each = bits // 8
    packed = struct.pack(">IIII", 1, each, each * channels, each) if version else b""
    rate = bytes(4) + struct.pack(">I", 44100 << 16)
    return _box(kind, bytes(6) + b"\0\1" + described + rate + packed)


def _other(kind: bytes = b"gpmd") -> bytes:
    return _box(kind, bytes(6) + b"\0\1")


def _table(chunks: list[tuple[int, int]], *, a_frame: int = 0) -> bytes:
    """stsc, stsz and stco for chunks of (offset, size), a sample each. With
    `a_frame`, every sample is said to be that many bytes and a chunk's
    size is how many samples it holds (all chunks alike)."""
    count = struct.pack(">I", len(chunks))
    samples = chunks[0][1] if a_frame and chunks else 1
    stsc = _full(b"stsc", struct.pack(">IIII", 1, 1, samples, 1))
    if a_frame:
        stsz = _full(b"stsz", struct.pack(">II", a_frame, samples * len(chunks)))
    else:
        sizes = struct.pack(f">{len(chunks)}I", *[size for _at, size in chunks])
        stsz = _full(b"stsz", bytes(4) + count + sizes)
    offsets = struct.pack(f">{len(chunks)}I", *[at for at, _size in chunks])
    return stsc + stsz + _full(b"stco", count + offsets)


def _times(tables: bytes) -> bytes:
    """An stts for as many samples as the stsz among `tables` counts."""
    if (at := tables.find(b"stsz")) == -1:
        return _full(b"stts", bytes(4))
    return _full(b"stts", struct.pack(">I", 1) + tables[at + 12 : at + 16] + struct.pack(">I", 100))


def _track(
    number: int, handler: bytes, entries: bytes | None, tables: bytes, how_many: int = 1
) -> bytes:
    """A track by its handler, its sample entries (`how_many` of them
    counted; None for a table that doesn't describe its samples) and the
    tables that say where its samples stand."""
    tkhd = _full(b"tkhd", bytes(8) + struct.pack(">I", number) + bytes(68))
    hdlr = _full(b"hdlr", bytes(4) + handler + bytes(12) + b"Handler\0")
    stsd = b"" if entries is None else _full(b"stsd", struct.pack(">I", how_many) + entries)
    stbl = _box(b"stbl", stsd + _times(tables) + tables)
    dref = _full(b"dref", struct.pack(">I", 1) + _full(b"url ", flags=1))
    minf = _box(b"minf", _box(b"dinf", dref) + stbl)
    return _box(b"trak", tkhd + _box(b"mdia", _full(b"mdhd", bytes(20)) + hdlr + minf))


Chunks = list[tuple[int, int]]  # each (offset in the file, size)


def _laid(*parts: tuple[str, bytes], at: int = AT) -> tuple[bytes, dict[str, Chunks]]:
    """The samples one after another, as an mdat holds them, and where each
    track's stand: its chunks as (offset, size), by the track's name."""
    where: dict[str, Chunks] = {}
    for name, sample in parts:
        where.setdefault(name, []).append((at, len(sample)))
        at += len(sample)
    return b"".join(sample for _name, sample in parts), where


def _movie(body: bytes, *tracks: bytes) -> bytes:
    return FTYP + _box(b"mdat", body) + _box(b"moov", _full(b"mvhd", bytes(96)) + b"".join(tracks))


def _spent(call) -> float:
    start = time.process_time()
    call()
    return time.process_time() - start


FRAME = b"\x00\x00\x00\x0c\x65THE-PICTURE."
TONE = b"\x21\x10THE-SOUND!!"
GPS = b"GPS5 52.5200N 13.4050E HOME "


# --- the time and the memory blanking takes, whatever a file's tables say ----------------


def test_a_track_that_names_one_stretch_thousands_of_times_is_blanked_once():
    """A card's clip of 4 KB, zipped, held the window twenty seconds as the
    card was read, and a larger one for hours: its subtitle track named the
    same 4 MB six thousand times, and every chunk was zeroed over again."""
    stretch, times = 2 << 20, 16_000
    body, where = _laid(("V", FRAME), ("G", GPS * (stretch // len(GPS))), ("V", FRAME))
    (at, size) = where["G"][0]
    named = _full(b"stsc", struct.pack(">IIII", 1, 1, 1, 1))
    named += _full(b"stsz", struct.pack(">II", size, times))
    named += _full(b"stco", struct.pack(">I", times) + struct.pack(">I", at) * times)
    video = _movie(
        body,
        _track(1, b"vide", _pictures(), _table(where["V"])),
        _track(2, b"sbtl", _other(b"tx3g"), named),
    )
    stripped: list[bytes] = []

    spent = _spent(lambda: stripped.append(strip_video_metadata(video)))

    assert spent < 2, f"{spent:.1f} s of work for a file of {len(video) >> 20} MB"
    assert len(stripped[0]) == len(video) and b"GPS5" not in stripped[0]
    assert stripped[0][at : at + size] == bytes(size)
    for first, length in where["V"]:
        assert stripped[0][first : first + length] == FRAME


def test_a_file_of_thousands_of_mdat_boxes_is_no_slower_to_blank():
    """Each chunk of a track to blank was looked for in every mdat box of
    the file: 10,000 small ones and 40,000 chunks, a quarter of a megabyte,
    took fifteen seconds."""
    boxes, chunks = 8_000, 40_000
    many = _box(b"mdat", b"\x55" * 8) * boxes
    body, where = _laid(("V", FRAME), ("G", b"\x47" * chunks), ("V", FRAME), at=AT + len(many))
    (at, _size) = where["G"][0]
    video = (
        FTYP
        + many
        + _box(b"mdat", body)
        + _box(
            b"moov",
            _full(b"mvhd", bytes(96))
            + _track(1, b"vide", _pictures(), _table(where["V"]))
            + _track(2, b"meta", _other(), _table([(at + n, 1) for n in range(chunks)])),
        )
    )
    stripped: list[bytes] = []

    spent = _spent(lambda: stripped.append(strip_video_metadata(video)))

    assert spent < 2, f"{spent:.1f} s of work for a file of {len(video) >> 10} KB"
    assert stripped[0][at : at + chunks] == bytes(chunks)
    assert b"\x55" * 8 not in stripped[0], "nothing plays from the other mdat boxes"
    for first, length in where["V"]:
        assert stripped[0][first : first + length] == FRAME


def test_more_chunks_than_the_clip_has_bytes_is_refused_before_any_is_read():
    """A video track naming a million chunks in a clip of 4 KB of samples
    cost 145 MB and a second, six of them nearly a gigabyte: every chunk a
    table named was kept in a list, whatever the file could hold. A chunk
    takes a byte at least, so such tables are no real clip's."""
    chunks = 300_000
    body, where = _laid(("V", FRAME), ("G", GPS))
    named = _full(b"stsc", struct.pack(">IIII", 1, 1, 1, 1))
    named += _full(b"stsz", struct.pack(">II", 1, chunks))
    named += _full(b"stco", struct.pack(">I", chunks) + struct.pack(">I", AT) * chunks)
    video = _movie(
        body,
        _track(1, b"vide", _pictures(), named),
        _track(2, b"meta", _other(), _table(where["G"])),
    )

    def refused() -> None:
        with pytest.raises(MetadataError, match="more chunks than a clip of its size"):
            strip_video_metadata(video)

    tracemalloc.start()
    try:
        spent = _spent(refused)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert spent < 2
    # The copy worked on and the one handed back (all but its tracks
    # cleaned), and little besides: never the tables' twenty times.
    assert peak < 2.3 * len(video)
    kept_but_for_its_tracks(video)


def test_the_chunks_of_all_tracks_are_counted_together(monkeypatch):
    """The most a table could have was counted for each table by itself, so
    a file of many tracks had that many times the most."""
    monkeypatch.setattr(video_meta, "_CHUNKS_MOST", 1_000)
    parts = [("V", b"\x11\x22"), ("S", b"\x33\x44")] * 600 + [("G", GPS)]
    body, where = _laid(*parts)
    tracks = [
        _track(1, b"vide", _pictures(), _table(where["V"])),
        _track(2, b"soun", _sound(), _table(where["S"])),
        _track(3, b"meta", _other(), _table(where["G"])),
    ]

    with pytest.raises(MetadataError, match="more chunks"):
        strip_video_metadata(_movie(body, *tracks))

    # Either track with the one to blank is under it, and is blanked as ever.
    for kept in tracks[:2]:
        stripped = strip_video_metadata(_movie(body, kept, tracks[2]))
        assert GPS not in stripped and stripped.count(b"trak") == 1


def test_a_long_videos_chunks_are_never_all_held_at_once():
    """Every chunk of the tracks that stay was kept as a pair in a list, at
    forty times the four bytes it takes in the file, to be sorted: 145 MB
    for a million of them. They are gone through as they are read."""
    chunks = 60_000
    body, where = _laid(("V", b"\x11\x22" * chunks), ("G", GPS))
    video = _movie(
        body,
        _track(1, b"vide", _pictures(), _table([(AT + 2 * n, 2) for n in range(chunks)])),
        _track(2, b"meta", _other(), _table(where["G"])),
    )
    stripped: list[bytes] = []

    tracemalloc.start()
    try:
        stripped.append(strip_video_metadata(video))
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()

    assert GPS not in stripped[0] and stripped[0][AT : AT + 2 * chunks] == b"\x11\x22" * chunks
    # The copy worked on, the copy given back and the tables as numbers.
    assert peak < 5 * len(video), f"{peak >> 20} MB for a file of {len(video) >> 20} MB"


# --- which tracks are neither pictures nor sound ----------------------------------------


@pytest.mark.parametrize(
    ("handler", "entry", "sample"),
    [
        (b"pict", _pictures(b"hvc1", ENCODER), FRAME),
        (b"MPEG", _pictures(b"mp1v", ENCODER), FRAME),
        (b"m1a ", _sound(b".mp3"), TONE),
    ],
    ids=["a picture sequence", "QuickTime's MPEG pictures", "QuickTime's MPEG sound"],
)
def test_a_track_of_pictures_or_sound_under_another_handler_is_kept(handler, entry, sample):
    """A track was taken for "neither pictures nor sound" by its handler
    alone: one of pictures or sound under another handler (an old QuickTime
    movie's, a picture sequence's) had its samples zeroed in a clip given
    back as clean. A player goes by what the track says its samples are."""
    body, where = _laid(("O", sample), ("G", GPS), ("S", TONE), ("O", sample))
    video = _movie(
        body,
        _track(1, handler, entry, _table(where["O"])),
        _track(2, b"soun", _sound(), _table(where["S"])),
        _track(3, b"meta", _other(), _table(where["G"])),
    )

    stripped = strip_video_metadata(video)

    for first, length in where["O"] + where["S"]:
        assert stripped[first : first + length] == video[first : first + length]
    assert GPS not in stripped and b"gpmd" not in stripped
    assert stripped.count(b"trak") == 2 and entry[4:8] in stripped
    # Kept as a video's, it is cleaned as one: its encoder's name goes.
    assert ENCODER not in stripped and b"appl" not in stripped
    assert strip_video_metadata(stripped) == stripped


@pytest.mark.parametrize(
    ("entries", "how_many"),
    [(None, 0), (_other(), 2), (_other()[:10], 1), (_other() + _sound(), 2)],
    ids=["no description", "fewer than it counts", "cut short", "data and sound"],
)
def test_a_track_that_cant_be_told_from_pictures_or_sound_is_never_blanked(entries, how_many):
    """Under a handler that is neither's, a track whose description of its
    samples can't be read, or is sound in part, may be pictures or sound to
    a player: the clip is one that can't be cleaned, not one to zero."""
    body, where = _laid(("V", FRAME), ("X", TONE), ("V", FRAME))
    video = _movie(
        body,
        _track(1, b"vide", _pictures(), _table(where["V"])),
        _track(2, b"data", entries, _table(where["X"]), how_many),
    )

    with pytest.raises(MetadataError, match="can't be told from pictures or sound"):
        strip_video_metadata(video)
    kept_but_for_its_tracks(video)


# --- sound counted by the frame ---------------------------------------------------------

FRAMES = 40  # of 16-bit stereo: 160 bytes, which its table calls 40
STEREO = bytes(range(1, 4 * FRAMES + 1))
PLAIN = _sound(b"sowt")  # described the first way: two channels of 16 bits
LATER = _sound(b"sowt", version=1)  # the second way, with the sizes given over again


def _counted(where: list[tuple[int, int]], entry: bytes) -> bytes:
    """A sound track whose table counts frames, "1 a frame", QuickTime's way."""
    return _track(2, b"soun", entry, _table([(at, FRAMES) for at, _size in where], a_frame=1))


@pytest.mark.parametrize("described", [PLAIN, LATER], ids=["plainly", "the second way"])
def test_a_track_to_blank_that_points_into_sound_counted_by_the_frame_blanks_nothing(described):
    """QuickTime's table for uncompressed sound counts frames, not bytes,
    and a frame of 16-bit stereo is four: a file made for it had a track
    "to blank" pointing past a quarter of the sound's chunk, where the table
    seemed to end, and the rest of the sound was zeroed."""
    body, where = _laid(("V", FRAME), ("S", STEREO), ("V", FRAME))
    (sound, _size) = where["S"][0]
    video = _movie(
        body,
        _track(1, b"vide", _pictures(), _table(where["V"])),
        _counted(where["S"], described),
        _track(3, b"meta", _other(), _table([(sound + FRAMES + 5, len(GPS))])),
    )

    with pytest.raises(MetadataError, match="can't be told from the video's"):
        strip_video_metadata(video)
    kept_but_for_its_tracks(video)


@pytest.mark.parametrize("described", [PLAIN, LATER], ids=["plainly", "the second way"])
@pytest.mark.parametrize("order", ["G V S V", "V G S V", "V S V G", "S V G V", "V S G V"])
def test_a_clip_with_sound_counted_by_the_frame_is_still_cleaned(order, described):
    """A guard: a real clip whose sound is so counted loses its track of
    where it was shot, wherever that stands. The sound is as large as its
    description says, either way it is written. (Described the second way it
    was taken to reach the next chunk of the pictures, and the clip with a
    track to blank right behind a chunk of it was refused.)"""
    samples = {"V": FRAME, "S": STEREO, "G": GPS}
    body, where = _laid(*[(name, samples[name]) for name in order.split()])
    video = _movie(
        body,
        _track(1, b"vide", _pictures(), _table(where["V"])),
        _counted(where["S"], described),
        _track(3, b"meta", _other(), _table(where["G"])),
    )

    stripped = strip_video_metadata(video)

    assert GPS not in stripped and stripped.count(STEREO) == 1 and stripped.count(FRAME) == 2


def test_sound_counted_by_the_frame_reaches_no_further_than_its_own_mdat():
    """A guard: the sound's last chunk ends where its description says,
    never in the next mdat, where the track to blank has its samples."""
    body, where = _laid(("V", FRAME), ("S", STEREO))
    gps = (AT + len(body) + 8, len(GPS))  # in the second mdat, past its header
    video = (
        FTYP
        + _box(b"mdat", body)
        + _box(b"mdat", GPS)
        + _box(
            b"moov",
            _full(b"mvhd", bytes(96))
            + _track(1, b"vide", _pictures(), _table(where["V"]))
            + _counted(where["S"], LATER)
            + _track(3, b"meta", _other(), _table([gps])),
        )
    )

    stripped = strip_video_metadata(video)

    assert GPS not in stripped and STEREO in stripped and FRAME in stripped


@pytest.mark.parametrize(
    ("entry", "cleaned"),
    [
        (_sound(b"ulaw", 1, 16), True),
        (_sound(b"raw ", 1, 8), True),
        (_sound(b"sowt", 1, 8), True),
        (_sound(b"sowt", 1, 16), False),
        (_sound(b"raw ", 2, 8), False),
        (_sound(b"ulaw", 1, 16, version=1), False),
        (_sound(b"mp4a", 1, 8), False),
    ],
    ids=["u-law", "8 bits", "8 bits signed", "16 bits", "two channels", "the second way", "AAC"],
)
def test_only_sound_that_is_plainly_a_byte_a_frame_is_taken_at_its_tables_word(entry, cleaned):
    """Sound of one byte a frame is what its table says, and its clip is
    cleaned as before (a guard, those three: ffmpeg writes 8-bit and u-law
    sound so, a subtitle right behind a chunk of it). Any other, with a
    track to blank where the table has the chunk end, reaches into that
    track's samples or may: refused."""
    body, where = _laid(("V", FRAME), ("S", bytes(range(1, FRAMES + 1))), ("G", GPS), ("V", FRAME))
    video = _movie(
        body,
        _track(1, b"vide", _pictures(), _table(where["V"])),
        _counted(where["S"], entry),
        _track(3, b"sbtl", _other(b"tx3g"), _table(where["G"])),
    )

    if cleaned:
        stripped = strip_video_metadata(video)
        assert GPS not in stripped and bytes(range(1, FRAMES + 1)) in stripped
    else:
        with pytest.raises(MetadataError, match="can't be told from the video's|no frame's size"):
            strip_video_metadata(video)


# --- the whole of it, against the plainest way to work it out ---------------------------


def _by_hand(video: bytes, mdats, staying, going) -> bytes | None:
    """What should be left of `video`, worked out a byte at a time: what the
    chunks of `staying` hold, and nothing else in its mdat boxes. None where
    the clip must be refused: a chunk of `going` out of an mdat, or on what
    plays."""
    plays = {byte for at, size in staying for byte in range(at, at + size)}
    for at, size in going:
        if size and not any(low <= at and at + size <= high for low, high in mdats):
            return None
        if any(byte in plays for byte in range(at, at + size)):
            return None
    held = {byte for low, high in mdats for byte in range(low, high)}
    return bytes(0 if at in held - plays else byte for at, byte in enumerate(video))


def test_what_is_blanked_is_what_working_it_out_a_byte_at_a_time_gives():
    """The whole of it: a thousand small clips of two mdat boxes whose
    tables point anywhere (over each other, out of the mdat, past the
    file), the sound sized each way a table and a description can, each
    clip blanked or refused as the plainest reckoning says."""
    rng = random.Random(20261230)
    first = bytes(rng.randrange(1, 256) for _ in range(90))
    second = bytes(rng.randrange(1, 256) for _ in range(40))
    mdats = [(AT, AT + len(first)), (AT + len(first) + 8, AT + len(first) + 8 + len(second))]
    end = mdats[1][1]
    # The sound's description, the bytes its table gives a sample, and the
    # most and the least bytes a sample may take by either (None: nothing says).
    ways = [
        (_sound(b"raw ", 1, 8), 1, 1, 1),
        (_sound(b"sowt"), 1, 4, 4),
        (_sound(b"ulaw", 3, 8), 1, 3, 3),
        (_sound(b"sowt", version=1), 1, 4, 4),
        (_sound(b"mp4a"), 1, None, None),
        (_sound(b"sowt"), 3, 4, 3),
        (_sound(b"sowt", version=1), 5, 5, 4),
    ]

    def chunks(most: int, sizes: tuple[int, ...]) -> list[tuple[int, int]]:
        """Up to `most` chunks: anywhere from the first mdat's start to the
        second's end, and now and then outside both."""
        found = []
        for _chunk in range(rng.randrange(most + 1)):
            astray = rng.random() < 0.03
            at = rng.choice([AT - 3, end + 2, end + 500]) if astray else rng.randrange(AT, end)
            found.append((at, rng.choice(sizes)))
        return found

    refused = 0
    for _case in range(1000):
        pictures = chunks(4, (0, 1, 3, 9, 20))
        frames = rng.choice((0, 1, 2, 6))
        heard = [(at, frames) for at, _size in chunks(3, (1,))]
        described, said, takes, surely = rng.choice(ways)
        gps, text = chunks(3, (0, 1, 2, 7, 15)), chunks(2, (1, 4, 30))
        video = (
            FTYP
            + _box(b"mdat", first)
            + _box(b"mdat", second)
            + _box(
                b"moov",
                _full(b"mvhd", bytes(96))
                + _track(1, b"vide", _pictures(), _table(pictures))
                + _track(2, b"soun", described, _table(heard, a_frame=said))
                + _track(3, b"meta", _other(), _table(gps))
                + _track(4, b"text", _other(b"text"), _table(text)),
            )
        )
        sound = [(at, size * (takes or 0)) for at, size in heard]
        expected = _by_hand(video, mdats, pictures + sound, gps + text)
        if expected is not None and heard and surely:
            # What only the larger size plays may be something else, and there
            # is something in every byte.
            smaller = [(at, size * surely) for at, size in heard]
            if _by_hand(video, mdats, pictures + smaller, []) != expected:
                expected = None
        if heard and (takes is None or not frames):
            expected = None  # its size isn't said, or that its chunks hold any
        if not any(size for _at, size in pictures + sound):
            expected = None  # nothing says what plays
        if any(size and at == end + 500 for at, size in pictures + sound):
            expected = None  # played from the movie header, whose names go
        try:
            stripped = strip_video_metadata(video)
        except MetadataError:
            stripped = None
        case = (pictures, heard, described[4:8], said, gps, text)
        if expected is None:
            refused += 1
            assert stripped is None, case
        else:
            assert stripped is not None, case
            assert stripped[:end] == expected[:end], case
    assert 200 < refused < 800, "both ways are tried"
