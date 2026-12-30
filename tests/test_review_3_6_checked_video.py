"""What checking the video stripper against real cameras' clips, and against files
made to be read two ways, found (Dec 30 2026): each test fails on the stripper as
e8527f73 left it but where it says it is a guard. Every file is made here; the
real clips (a phone's, a camera's, QuickTime's own) are nobody's to publish."""

from __future__ import annotations

import struct

import pytest

from sealedlore.storage.image_meta import MetadataError, stripped_or_same
from sealedlore.storage.video_meta import TracksKept, strip_video_metadata
from tests.test_review_3_6_kinds_fixfiles import kept_but_for_its_tracks
from tests.test_review_3_6_kinds_fixvideo import (
    AT,
    FRAME,
    FTYP,
    GPS,
    TONE,
    _box,
    _full,
    _laid,
    _movie,
    _other,
    _pictures,
    _sound,
    _table,
    _times,
    _track,
)

STEREO = bytes(range(1, 161))  # 40 frames of 16-bit stereo


def _numbers(*values: int) -> bytes:
    return struct.pack(f">{len(values)}I", *values)


def _stsc(*runs: tuple[int, int, int]) -> bytes:
    return _full(b"stsc", _numbers(len(runs), *(n for run in runs for n in run)))


def _stts(*runs: tuple[int, int]) -> bytes:
    return _full(b"stts", _numbers(len(runs), *(n for run in runs for n in run)))


def _stco(*places: int) -> bytes:
    return _full(b"stco", _numbers(len(places), *places))


def _trak(
    number: int,
    handler: bytes,
    entry: bytes,
    *tables: bytes,
    second: bytes = b"",
    more: bytes = b"",
) -> bytes:
    """A track whose sample table holds `tables` as they are given; `second`,
    a handler in its `minf` too; `more`, boxes at its end."""
    tkhd = _full(b"tkhd", bytes(8) + _numbers(number) + bytes(68))
    hdlr = _full(b"hdlr", bytes(4) + handler + bytes(12) + b"Handler\0")
    also = _full(b"hdlr", b"dhlr" + second + bytes(12)) if second else b""
    held = b"".join(tables)
    times = b"" if b"stts" in held else _times(held)
    stbl = _box(b"stbl", _full(b"stsd", _numbers(1) + entry) + times + held)
    dref = _full(b"dref", _numbers(1) + _full(b"url ", flags=1))
    minf = _box(b"minf", also + _box(b"dinf", dref) + stbl)
    return _box(b"trak", tkhd + _box(b"mdia", _full(b"mdhd", bytes(20)) + hdlr + minf) + more)


# --- what stands among the pictures and no track names ----------------------------------

PLACE = b"+00.0000-160.0000+000.000/"
# As an iPhone leaves it there: the movie header as it was a moment before.
UNFINISHED = _box(
    b"moov",
    _full(b"mvhd", bytes(96))
    + _box(
        b"meta", _full(b"keys", b"mdtacom.apple.quicktime.location.ISO6709") + PLACE + b"iPhone"
    ),
)


@pytest.mark.parametrize("others", [True, False], ids=["with a data track", "without"])
def test_a_phones_unfinished_movie_header_among_the_pictures_goes(others):
    """An iPhone writes a copy of the movie header among the pictures every
    so often as it records, with the place, the time and the phone's name in
    it. No track names it, and it stayed in a clip given back as clean."""
    parts = [("V", FRAME), ("X", UNFINISHED), ("S", TONE), ("G", GPS), ("V", FRAME)]
    body, where = _laid(*(part for part in parts if others or part[0] != "G"))
    tracks = [
        _track(1, b"vide", _pictures(), _table(where["V"])),
        _track(2, b"soun", _sound(), _table(where["S"])),
    ]
    if others:
        tracks.append(_track(3, b"meta", _other(b"mebx"), _table(where["G"])))
    video = _movie(body, *tracks)

    stripped = strip_video_metadata(video)

    for hidden in (PLACE, b"iPhone", b"com.apple", GPS):
        assert hidden not in stripped
    for first, length in where["V"] + where["S"]:
        assert stripped[first : first + length] == video[first : first + length]
    assert len(stripped) == len(video) and strip_video_metadata(stripped) == stripped


def test_a_header_among_pictures_that_cant_be_told_apart_is_never_called_clean():
    """Where the tables don't say for certain what plays (here samples with
    places of their own beside the table's), nothing among the pictures can
    be zeroed: the clip isn't clean, unless all of it plays."""
    body, where = _laid(("V", FRAME), ("X", UNFINISHED), ("V", FRAME))
    beside = _table(where["V"]) + _full(b"saio", _numbers(1, AT))

    with pytest.raises(TracksKept, match="keys are kept among them") as refused:
        strip_video_metadata(_movie(body, _trak(1, b"vide", _pictures(), beside)))
    assert body in refused.value.cleaned

    plain = _movie(FRAME, _trak(1, b"vide", _pictures(), _table([(AT, len(FRAME))]) + beside[-20:]))
    assert FRAME in strip_video_metadata(plain)


def test_a_clip_of_nothing_but_subtitles_still_loses_them():
    """A guard: with no picture and no sound in it, nothing in it plays."""
    body, where = _laid(("G", GPS))
    video = _movie(body, _track(1, b"text", _other(b"text"), _table(where["G"])))
    assert GPS not in strip_video_metadata(video)


# --- tables players read two ways -------------------------------------------------------


def _pointed(where, at: int) -> bytes:
    """A data track that says its one sample stands at `at`."""
    return _track(9, b"meta", _other(), _table([(at, 8)]))


def _pictures_read_two_ways(how: str) -> tuple[bytes, int]:
    """A clip whose pictures a player finds and the table's plainest reading
    doesn't, and where the second of them stands."""
    body, where = _laid(("V", FRAME), ("V", FRAME), ("G", GPS))
    (one, size), (two, _size) = where["V"]
    sizes = _full(b"stsz", _numbers(0, 2, size, size))
    away = where["G"][0][0]
    tables = {
        "two places": (_stsc((1, 1, 1)), sizes, _stco(one, two), _stco(away, away)),
        "two sizes": (
            _stsc((1, 1, 1)),
            sizes,
            _full(b"stsz", _numbers(0, 2, 0, 0)),
            _stco(one, two),
        ),
        "nothing in a chunk": (_stsc((1, 0, 1)), sizes, _stco(one, two)),
        "runs that fall": (_stsc((1, 1, 1), (2, 1, 1), (1, 0, 1)), sizes, _stco(one, two)),
        "no description": (_stsc((1, 0, 0)), sizes, _stco(one, two)),
    }[how]
    track = _trak(1, b"vide", _pictures(), _stts((2, 100)), *tables)
    return _movie(body, track, _pointed(where, two)), two


@pytest.mark.parametrize(
    "how", ["two places", "two sizes", "nothing in a chunk", "runs that fall", "no description"]
)
def test_a_table_that_reads_two_ways_costs_no_pictures(how):
    """ffmpeg goes by the first of two tables of a kind and mends one whose
    chunks hold nothing or don't rise; the stripper went by the last, and
    took the others at their word. A track to blank pointed at the pictures
    then zeroed them, in a clip given back as clean."""
    video, at = _pictures_read_two_ways(how)

    with pytest.raises(TracksKept):
        strip_video_metadata(video)

    assert kept_but_for_its_tracks(video)[at : at + len(FRAME)] == FRAME


def test_a_track_with_a_second_handler_that_says_it_is_sound_is_not_read_past():
    """ffmpeg goes by the last handler it meets, the one under `minf` too:
    sound whose first handler said pictures was sized as pictures are."""
    body, where = _laid(("S", STEREO), ("V", FRAME))
    (at, _size) = where["S"][0]
    counted = (_stts((40, 1)), _stsc((1, 40, 1)), _full(b"stsz", _numbers(1, 40)), _stco(at))
    video = _movie(
        body,
        _track(1, b"vide", _pictures(), _table(where["V"])),
        _trak(2, b"vide", _sound(b"sowt"), *counted, second=b"soun"),
        _pointed(where, at + 60),
    )

    with pytest.raises(TracksKept, match="more than one way"):
        strip_video_metadata(video)

    # QuickTime's own second handler says how the file is reached, no more.
    honest = _trak(1, b"vide", _pictures(), _stts((1, 100)), _table(where["V"]), second=b"alis")
    data = _track(9, b"meta", _other(), _table([(at, len(STEREO))]))
    assert STEREO not in strip_video_metadata(_movie(body, honest, data))


@pytest.mark.parametrize(
    ("handler", "entry", "sizes"),
    [
        (b"soun", _sound(b"sowt"), _numbers(2, 40)),
        (b"soun", _sound(b"sowt"), _numbers(3, 40)),
        (b"soun", _sound(b"sowt"), _numbers(0, 40, *[1] * 40)),
        (b"auxv", _sound(b"sowt"), _numbers(1, 40)),
        (b"soun", _sound(b"in24", 2, 16), _numbers(4, 40)),
        (b"soun", _sound(b"mp4a"), _numbers(2, 40)),
    ],
    ids=["said 2", "said 3", "each said 1", "another handler", "24 bits", "no size said"],
)
def test_sound_a_player_counts_by_the_frame_is_never_smaller_than_its_frames(handler, entry, sizes):
    """ffmpeg sizes sound by its description whenever each sample lasts one
    tick, whatever the table says a sample takes; only "1 byte" was seen
    through. The rest of the chunk was zeroed for a track pointed at it. (24
    bits is a guard: that was of no known size, and refused.)"""
    body, where = _laid(("V", FRAME), ("S", STEREO), ("V", FRAME))
    (at, _size) = where["S"][0]
    video = _movie(
        body,
        _track(1, b"vide", _pictures(), _table(where["V"])),
        _trak(
            2, handler, entry, _stts((40, 1)), _stsc((1, 40, 1)), _full(b"stsz", sizes), _stco(at)
        ),
        _pointed(where, at + 140),
    )

    with pytest.raises(TracksKept):
        strip_video_metadata(video)
    kept_but_for_its_tracks(video)


def test_sound_packed_as_its_description_says_reaches_that_far():
    """A guard: sound described the second way says how many bytes so many
    frames take, and ffmpeg goes by that, more than its channels and bits
    come to. It was refused as of no known size; now its size is read."""
    far = struct.pack(">IIII", 2, 4, 16, 2)  # 16 bytes to a packet of 2 frames
    entry = _sound(b"sowt", version=1)
    entry = entry[:-16] + far
    body, where = _laid(("S", STEREO), ("X", STEREO), ("G", GPS), ("V", FRAME))
    (at, _size) = where["S"][0]
    video = _movie(
        body,
        _track(1, b"vide", _pictures(), _table(where["V"])),
        _trak(
            2,
            b"soun",
            entry,
            _stts((40, 1)),
            _stsc((1, 40, 1)),
            _full(b"stsz", _numbers(1, 40)),
            _stco(at),
        ),
        _track(3, b"meta", _other(), _table([(at + 250, 8)])),
    )

    with pytest.raises(TracksKept):
        strip_video_metadata(video)


def test_a_decoy_track_marks_no_end_to_the_sound():
    """Sound of no known size was taken to end where any track that stays
    has its next chunk: a track of one empty picture, put just before the
    place, made room for a track to blank inside the sound."""
    body, where = _laid(("V", FRAME), ("S", STEREO), ("V", FRAME))
    (at, _size) = where["S"][0]
    odd = _sound(b"twos", 2, 16, version=1)
    video = _movie(
        body,
        _track(1, b"vide", _pictures(), _table(where["V"])),
        _trak(
            2,
            b"soun",
            odd,
            _stts((40, 1)),
            _stsc((1, 40, 1)),
            _full(b"stsz", _numbers(1, 40)),
            _stco(at),
        ),
        _track(3, b"vide", _pictures(), _table([(at + 99, 0)])),
        _pointed(where, at + 100),
    )

    with pytest.raises(TracksKept):
        strip_video_metadata(video)


def test_pictures_named_as_in_an_avi_are_pictures():
    """ffmpeg knows an AVI's names for pictures in a QuickTime movie too,
    in small letters or capitals: such a track under another handler was
    zeroed as data."""
    for name in (b"H264", b"xvid", b"MJPG", b"AVC1"):
        body, where = _laid(("O", FRAME), ("G", GPS), ("S", TONE))
        video = _movie(
            body,
            _track(1, b"MPEG", _pictures(name), _table(where["O"])),
            _track(2, b"soun", _sound(), _table(where["S"])),
            _track(3, b"meta", _other(), _table(where["G"])),
        )
        stripped = strip_video_metadata(video)
        assert FRAME in stripped and GPS not in stripped and stripped.count(b"trak") == 2


# --- pictures and sound kept where none should be ---------------------------------------


def test_samples_kept_in_a_box_that_is_blanked_are_not_lost():
    """A table's numbers are places in the file, whatever box stands there:
    ffmpeg plays pictures kept in a `skip` box, and they were blanked with
    the box in a clip given back as clean. Such a clip can't be cleaned."""
    at = len(FTYP) + 8
    track = _track(1, b"vide", _pictures(), _table([(at, len(FRAME))]))
    header = _box(b"moov", _full(b"mvhd", bytes(96)) + track)
    for box in (b"skip", b"free", b"junk", b"uuid"):
        video = FTYP + _box(box, FRAME) + _box(b"mdat", TONE) + header
        with pytest.raises(MetadataError, match="part of the file that has to be blanked") as why:
            strip_video_metadata(video)
        assert not isinstance(why.value, TracksKept) and stripped_or_same(video) == video

    # A guard: padding nothing plays from is blanked as ever.
    padded = FTYP + _box(b"mdat", FRAME) + _box(b"skip", GPS) + header
    assert GPS not in strip_video_metadata(padded) and FRAME in strip_video_metadata(padded)


def test_a_fragments_samples_kept_in_a_box_that_is_blanked_are_not_lost():
    """The same of a movie in fragments, whose runs say where they begin
    from the fragment's own place, or from one its track names."""
    trex = _box(b"mvex", _full(b"trex", _numbers(1, 1, 0, 0, 0)))
    head = FTYP + _box(
        b"moov", _full(b"mvhd", bytes(96)) + _track(1, b"vide", _pictures(), b"") + trex
    )

    def fragment(ahead: int, base: int | None = None) -> bytes:
        named = b"" if base is None else struct.pack(">Q", base)
        tfhd = _full(b"tfhd", _numbers(1) + named, flags=0 if base is None else 1)
        trun = _full(b"trun", _numbers(1, ahead, len(FRAME)), flags=0x201)
        return _box(b"moof", _full(b"mfhd", _numbers(1)) + _box(b"traf", tfhd + trun))

    size = len(fragment(0))
    for box, base in ((b"skip", None), (b"skip", len(head)), (b"mdat", None)):
        moof = fragment(0, base)
        moof = fragment(len(moof) + 8, base)
        video = head + moof + _box(box, FRAME) + _box(b"free", GPS)
        if box == b"skip":
            with pytest.raises(MetadataError, match="part of the file that has to be blanked"):
                strip_video_metadata(video)
        else:  # a guard: an ordinary one is cleaned
            stripped = strip_video_metadata(video)
            assert FRAME in stripped and GPS not in stripped
    assert size


@pytest.mark.parametrize("holder", [b"udta", b"abcd"])
def test_a_table_where_the_format_has_none_is_not_blanked_unsaid(holder):
    """ffmpeg reads a table of where samples stand wherever it finds one, in
    a box that is no part of a track too: blanked with the box, the pictures
    were lost."""
    sizes = _full(b"stsz", _numbers(0, 1, len(FRAME)))
    hidden = _box(holder, _box(b"stbl", _stsc((1, 1, 1)) + sizes + _stco(AT)))
    video = _movie(FRAME, _trak(1, b"vide", _pictures(), _stts((1, 100)), more=hidden))

    with pytest.raises(MetadataError, match="has to be blanked"):
        strip_video_metadata(video)

    # A guard: the letters alone, in a cover picture, are no table.
    cover = _box(b"udta", _box(b"covr", b"\xff\xd8\x91\x02\x77\x10stco\x55\x99" * 20))
    plain = _movie(FRAME, _trak(1, b"vide", _pictures(), _table([(AT, len(FRAME))]), more=cover))
    assert b"covr" not in strip_video_metadata(plain)


# --- an encoder's version a decoder goes by ---------------------------------------------


def _said(text: bytes, entry: bytes = _pictures()) -> bytes:
    sample = b"\0\0\0\x40\x06\x05" + text + b"\0" + FRAME
    return _movie(sample, _track(1, b"vide", entry, _table([(AT, len(sample))])))


def test_an_old_x264s_version_stays_and_its_settings_go():
    """x264 before version 151 wrote full-colour pictures wrongly, and a
    decoder reads them as they were meant by the version in its settings:
    blanked whole, a clip's colours came out garbled (one of ffmpeg's own
    samples, 12 dB from what they were)."""
    settings = b" r2694 c2d7d65 - H.264/MPEG-4 AVC codec - options: cabac=1 threads=12"
    old = strip_video_metadata(_said(b"x264 - core 148" + settings))
    assert b"x264 - core 148 " in old and b"r2694" not in old and b"threads" not in old
    assert strip_video_metadata(old) == old
    # A guard: no decoder asks for a later one's, and it goes with the rest.
    later = strip_video_metadata(_said(b"x264 - core 164" + settings))
    assert b"x264" not in later and b"core" not in later


def test_the_libavcodec_version_an_mpeg4_clip_is_read_by_stays():
    """The same of ffmpeg's MPEG-4 Part 2 pictures of 2014 to 2017, which its
    decoder reads in a way of their own when they are interlaced. In any
    other clip, and any other version, the name goes as before."""
    mpeg4 = _pictures(b"mp4v")
    assert b"Lavc57.24.102" in strip_video_metadata(_said(b"Lavc57.24.102", mpeg4))
    for text, entry in ((b"Lavc57.24.102", _pictures()), (b"Lavc60.31.102", mpeg4)):
        assert b"Lavc" not in strip_video_metadata(_said(text, entry))
