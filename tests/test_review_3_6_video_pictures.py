"""What a fifth and a sixth reader of the video cleaner found (Dec 30 2026).
Notes inside pictures were searched for as one run of bytes, so a count that
lied, or a picture cut short, cost the pictures after it, and what stood under
other names stayed; and then a damaged picture was read as this program would
have it, not as a decoder does, and lost. Each test fails on the cleaner as
710eb593 left it, or as 6538350f did ("a sixth reader's"), but where it says it
is a guard; every file is made here."""

from __future__ import annotations

import contextlib
import re
import struct
import zlib

import pytest

from sealedlore.storage import video_pictures
from sealedlore.storage.image_meta import PNG_SIGNATURE, MetadataError, orientation_alone
from sealedlore.storage.video_meta import TracksKept, strip_video_metadata
from tests.test_review_3_6_checked_video import PLACE, _numbers, _stco, _stsc, _stts, _trak
from tests.test_review_3_6_kinds_fixfiles import kept_but_for_its_tracks
from tests.test_review_3_6_kinds_fixvideo import (
    AT,
    FRAME,
    GPS,
    TONE,
    _box,
    _full,
    _laid,
    _movie,
    _pictures,
    _sound,
    _spent,
    _table,
    _track,
)
from tests.test_review_3_6_video_notes import AVCHD, _escaped, _taken_out, _tiff
from tests.test_review_3_6_video_shapes import _drawn, _of_frames, _stsz


def _kept(video: bytes) -> bytes:
    """A clip that isn't called clean, with what could be cleaned of it."""
    with pytest.raises(TracksKept, match="can't be told from them") as refused:
        strip_video_metadata(video)
    return refused.value.cleaned


# --- a camera's notes among its H.264 pictures ---------------------------------------------

SHOT = _drawn(b"avc1", _box(b"avcC", b"\x01\x64\x00\x28\xff\xe1\x00"))
ENTRIES = b"\x18\x82\x20\x26\x08\x19\x14\x15\x20\x11\xb2\x00\x30\x00\x01"


def _unit(contents: bytes) -> bytes:
    return struct.pack(">I", len(contents)) + contents


def _message(count: int, entries: bytes = ENTRIES, after: bytes = b"\x80") -> bytes:
    """A unit of one message, the camera's note, that says it has `count`
    entries, and `after` it."""
    note = AVCHD + bytes([count]) + entries
    return b"\x06" + _escaped(bytes([5, len(note)]) + note + after)


@pytest.mark.parametrize("count", [1, 3])
def test_a_note_that_lies_about_its_length_costs_no_picture(count):
    """One that said 255 entries and held three was blanked to where 255 would
    end: over the pictures after it, in a clip given back as clean."""
    unit = _message(count)
    frame = _unit(unit) + _unit(b"\x65" + FRAME)
    stripped = strip_video_metadata(_movie(*_of_frames(frame, frame, entry=SHOT)))

    assert stripped.count(_unit(b"\x65" + FRAME)) == 2
    left = stripped[AT + 4 : AT + 4 + len(unit)]
    read = _taken_out(left)
    assert len(read) == len(_taken_out(unit)) and read[-1:] == b"\x80"
    # What it says, all of it, whatever it says there is.
    said = read[read.index(AVCHD) + len(AVCHD) + 1 : -1]
    assert set(said) <= {0, 1, 0xFF} and not re.search(rb"\0\0[\0-\2]", left)
    assert strip_video_metadata(stripped) == stripped


@pytest.mark.parametrize("count", [0, 5, 255])
def test_a_note_that_says_more_than_its_message_holds_is_left(count):
    """A sixth reader's: of the two, the message's length may be the one that
    is wrong, and what follows it was then left in a clip called clean."""
    frame = _unit(_message(count)) + _unit(b"\x65" + FRAME)
    kept = kept_but_for_its_tracks(_movie(*_of_frames(frame, entry=SHOT)))
    assert frame in kept


def test_a_note_within_a_note_goes_with_it():
    """A sixth reader's: the clip wasn't called clean, with nothing left in it,
    until it was cleaned a second time."""
    unit = _message(3, ENTRIES + AVCHD + b"\x01" + ENTRIES[:5])
    stripped = strip_video_metadata(
        _movie(*_of_frames(_unit(unit) + _unit(b"\x65" + FRAME), entry=SHOT))
    )
    assert ENTRIES[:3] not in stripped and FRAME in stripped


@pytest.mark.parametrize("after", [b"\x00\x01\x80", b"\x00\x00\x02\x80", b"\x06\x01\x00\x80"])
def test_a_note_that_ends_in_a_zero_comes_out_as_long_as_it_was(after):
    """With the zero after it, its own last one had the stream put a 3 in
    behind them, which was then read as part of what follows."""
    unit = _message(2, b"\x18\x82\x20\x26\x08\xe0\x01\x08\x31\x00", after)
    frame = _unit(unit) + _unit(b"\x65" + FRAME)
    stripped = strip_video_metadata(_movie(*_of_frames(frame, entry=SHOT)))
    read = _taken_out(stripped[AT + 4 : AT + 4 + len(unit)])
    assert len(read) == len(_taken_out(unit)) and read.endswith(after)
    assert b"\x82\x20\x26" not in read


@pytest.mark.parametrize(
    ("frame", "entry"),
    [
        (AVCHD + b"\x01" + PLACE + FRAME, SHOT),
        (_unit(b"\x65" + AVCHD + b"\x01" + PLACE) + _unit(b"\x65" + FRAME), SHOT),
        (_unit(b"\x06" + AVCHD + b"\x01" + PLACE) + _unit(b"\x65" + FRAME), SHOT),
        (_unit(_message(3)) + _unit(b"\x65" + FRAME), _pictures()),
        (_unit(_message(3)) + _unit(b"\x65" + FRAME), _drawn(b"hvc1")),
    ],
    ids=["in no unit", "in a picture", "in no message", "lengths not said", "H.265"],
)
def test_a_cameras_note_that_cant_be_followed_is_left_and_said(frame, entry):
    """Blanked wherever it stood, by its own count, it might have been a
    picture's; and the clip was called clean."""
    kept = kept_but_for_its_tracks(_movie(*_of_frames(frame, entry=entry)))
    assert frame in kept


# --- a motion JPEG's pictures ------------------------------------------------------------

JPEG = _pictures(b"jpeg")


def _block(marker: int, body: bytes) -> bytes:
    return bytes([0xFF, marker]) + struct.pack(">H", len(body) + 2) + body


# One colour's data, and all of it.
SCAN = _block(0xDA, b"\x01\x01\x00\x00\x3f\x00")


def _size(height: int, width: int = 64) -> bytes:
    return _block(0xC0, struct.pack(">BHHB", 8, height, width, 1) + b"\x01\x11\x00")


def _jpeg(*blocks: bytes, lines: int = 48, drawn: bytes = FRAME, end: bytes = b"\xff\xd9") -> bytes:
    return b"\xff\xd8" + b"".join(blocks) + _size(lines) + SCAN + drawn + end


@pytest.mark.parametrize(
    "note",
    [
        _block(0xFE, b"Taken by Jane at " + PLACE),
        _block(0xEB, b"JP\0\x01\0\0\0\x01" + bytes(4) + b"jumbc2pa" + PLACE),
        _block(0xE5, PLACE),
        _block(0xE0, b"JFXX\0" + PLACE),
        _block(0xE2, b"MPF\0" + PLACE),
    ],
    ids=["comment", "C2PA", "a maker's own", "a preview", "MPF"],
)
def test_no_note_of_any_kind_stays_in_a_motion_jpeg(note):
    """Only EXIF, XMP and IPTC were looked for."""
    video = _movie(*_of_frames(_jpeg(note), _jpeg(note), entry=JPEG))
    stripped = strip_video_metadata(video)
    assert PLACE not in stripped and stripped.count(FRAME) == 2 and len(stripped) == len(video)
    assert strip_video_metadata(stripped) == stripped


def test_what_a_decoder_goes_by_stays_in_a_motion_jpeg():
    """A guard, but for what follows each: the blocks and the comments ffmpeg
    reads, as far as it reads them."""
    whole = [
        _block(0xE0, b"AVI1\x01" + bytes(9)),
        _block(0xE1, bytes(4) + b"mjpg" + bytes(range(1, 33))),
        _block(0xE2, b"ICC_PROFILE\0\x01\x01" + b"a profile"),
        _block(0xEE, b"Adobe" + bytes([0, 100, 0, 0, 0, 0, 1])),
        _block(0xFE, b"CS=ITU601"),
        _block(0xFE, b"MULTISCOPE II"),
    ]
    longer = [
        (0xE0, b"JFIF\0\x01\x02\x00\x00\x01\x00\x01"),
        (0xFE, b"AVID" + bytes(range(1, 13))),
        (0xFE, b"Intel(R) JPEG Library, version 1"),
        (0xFE, b"Metasoft MJPEG Codec"),
    ]
    blocks = [*whole, *(_block(code, read + PLACE) for code, read in longer)]
    stripped = strip_video_metadata(_movie(*_of_frames(_jpeg(*blocks), entry=JPEG)))
    left = [*whole, *(_block(code, read + bytes(len(PLACE))) for code, read in longer)]
    assert _jpeg(*left) in stripped and PLACE not in stripped


def test_what_follows_a_picture_goes_with_the_note_a_samsung_writes_there():
    """After every photograph it writes when it was taken and in which country,
    past the picture's end; and others, a smaller copy with an EXIF of its own."""
    preview = _jpeg(_block(0xE1, b"Exif\0\0" + _tiff("MM", 1)), lines=12, drawn=b"SMALL")
    for after in (b"Image_UTC_Data" + PLACE + b"SEFT", b"\0\xff" + preview, preview + PLACE):
        frame = _jpeg() + after
        stripped = strip_video_metadata(_movie(*_of_frames(frame, frame, entry=JPEG)))
        assert PLACE not in stripped and b"SMALL" not in stripped and b"SEFT" not in stripped
        assert stripped.count(_jpeg() + bytes(len(after))) == 2


@pytest.mark.parametrize(
    ("end", "between"),
    [
        (b"\xff\xd9", b""),
        (b"\xff\xd9", bytes(5)),
        (b"\xff\xd9", b"\xff\xff\xff"),
        (b"", b""),
        (b"", bytes(5)),
    ],
    ids=["", "zeros between", "ones between", "no end", "zeros and no end"],
)
def test_both_fields_of_an_interlaced_picture_stay(end, between):
    """A guard, but for the notes: a sample of a motion JPEG from an old
    camera or capture card is two pictures, each every other line."""
    note = _block(0xFE, PLACE)
    one, two = _jpeg(note, drawn=b"ODD.", end=end), _jpeg(note, lines=47, drawn=b"EVEN")
    twice = bytearray(JPEG)
    twice[8 + 26 : 8 + 28] = struct.pack(">H", 95)
    frame = one + between + two + bytes(3)
    stripped = strip_video_metadata(_movie(*_of_frames(frame, frame, entry=bytes(twice))))
    clean = _block(0xFE, bytes(len(PLACE)))
    fields = [_jpeg(clean, drawn=b"ODD.", end=end), _jpeg(clean, lines=47, drawn=b"EVEN")]
    assert [stripped.count(field) for field in fields] == [2, 2] and PLACE not in stripped


# What a decoder makes something of that isn't as a JPEG is: each was a picture
# lost, a small copy shown in its place, or a place left, and called clean.
TABLES = _block(0xDB, b"\0" + bytes(range(1, 65)))
CODES = _block(0xC4, b"\0\x01" + bytes(15) + b"\x07")
SMALL = _jpeg(lines=12, drawn=b"SMALL")
ASTRAY = {
    "a small copy before it, with no end": b"\xff\xd8" + SMALL[:-2] + _jpeg(),
    "a small copy before it": b"\xff\xd8" + SMALL + _jpeg(),
    "a comment longer than it": b"\xff\xd8\xff\xfe\xff\0" + PLACE + _jpeg()[2:],
    "a maker's block longer than it": b"\xff\xd8\xff\xe5\xff\0" + PLACE + _jpeg()[2:],
    "a comment that has no length": b"\xff\xd8\xff\xfe\0\0" + _jpeg()[2:],
    "its end before it": b"\xff\xd8\xff\xd9" + PLACE + _jpeg()[2:],
    "its end after its size": _jpeg().replace(SCAN, b"\xff\xd9" + SCAN),
    "its tables a byte short": _jpeg(TABLES.replace(b"\0\x43", b"\0\x42")),
    "its tables a byte long": _jpeg(TABLES.replace(b"\0\x43", b"\0\x44") + b"\x07"),
    "its codes longer than their block": _jpeg(CODES.replace(b"\0\x01", b"\0\x02", 1)),
    "its codes shorter than their block": _jpeg(_block(0xC4, b"\0\x01" + bytes(15) + PLACE)),
    "a block of no known kind": _jpeg(_block(0xC8, PLACE)),
    "a lossless one's settings that are none": _jpeg(_block(0xF8, PLACE)),
    "text between its blocks": _jpeg(PLACE),
    "a comment after its data": _jpeg(end=_block(0xFE, PLACE) + b"\xff\xd9"),
    "an end within its data": _jpeg(drawn=b"\x55\xff\xd9\x12" + CODES + SCAN + FRAME),
    "an end within its last data": _jpeg(drawn=b"\x55\xff\xd9" + FRAME),
    "two sizes": _jpeg(_size(12)),
    "data before its size": b"\xff\xd8" + SCAN + FRAME + _jpeg()[2:],
    "a size of no length": _jpeg(_block(0xC0, b"")),
}


@pytest.mark.parametrize("frame", ASTRAY.values(), ids=ASTRAY)
def test_a_jpeg_that_isnt_as_a_jpeg_is_stays_as_it_was(frame):
    """A sixth reader's. The pictures beside it are cleaned all the same."""
    assert TABLES in _jpeg(TABLES) and CODES in _jpeg(CODES)
    noted = _jpeg(TABLES, CODES, _block(0xFE, PLACE))
    clean = _jpeg(TABLES, CODES, _block(0xFE, bytes(len(PLACE))))
    kept = _kept(_movie(*_of_frames(noted, frame, noted, entry=JPEG)))
    assert clean + frame + clean in kept


@pytest.mark.parametrize(
    "between", [PLACE, SMALL, _jpeg()[:-2] + PLACE], ids=["text", "a small copy", "a third"]
)
def test_two_fields_with_something_between_them_stay_as_they_were(between):
    """A sixth reader's: where the first ends by mistake, what follows it may be
    the rest of it."""
    twice = bytearray(JPEG)
    twice[8 + 26 : 8 + 28] = struct.pack(">H", 95)
    frame = _jpeg(drawn=b"ODD.") + between + _jpeg(lines=47, drawn=b"EVEN")
    assert frame in _kept(_movie(*_of_frames(frame, entry=bytes(twice))))


@pytest.mark.parametrize("third", [SMALL, _jpeg(lines=47, drawn=b"EVEN")], ids=["small", "field"])
def test_a_third_picture_stays_where_the_first_field_has_no_end(third):
    """A seventh reader's: a decoder draws the second over the first then, and
    takes the third for the other field; it went as a preview does."""
    twice = bytearray(JPEG)
    twice[8 + 26 : 8 + 28] = struct.pack(">H", 95)
    fields = _jpeg(drawn=b"ODD.", end=b""), _jpeg(lines=47, drawn=b"EVEN")
    frame = b"".join(fields) + third
    assert frame in _kept(_movie(*_of_frames(frame, entry=bytes(twice))))
    # A guard: with nothing but text or padding after them, it goes as before.
    for after in (PLACE, bytes(5)):
        video = _movie(*_of_frames(b"".join(fields) + after, entry=bytes(twice)))
        assert b"".join(fields) + bytes(len(after)) in strip_video_metadata(video)


def test_a_picture_in_several_scans_stays_whole():
    """A guard: a progressive one's tables stand between its scans, and its
    data has restarts in it and zeros after an 0xFF."""
    scans = CODES + SCAN + b"\x12\xff\0\xff\xd0\x34\xff\xd7" + TABLES + SCAN + FRAME
    whole = _jpeg(_block(0xDD, b"\0\x04"), drawn=b"\x55" + scans)
    assert whole in strip_video_metadata(_movie(*_of_frames(whole + PLACE, entry=JPEG)))


def test_a_picture_cut_within_its_exif_costs_nothing_after_it():
    """The EXIF was blanked by the length it says: into the next picture, which
    a decoder then didn't find."""
    exif = _block(0xE1, b"Exif\0\0" + _tiff("MM", 6, end=bytes(4) + PLACE + bytes(400)))
    cut = _jpeg(exif)[:60]
    stripped = strip_video_metadata(_movie(*_of_frames(_jpeg(), cut, _jpeg(), entry=JPEG)))
    assert stripped.count(_jpeg()) == 2 and PLACE[:8] not in stripped
    at = stripped.index(b"Exif\0\0") + 6
    assert orientation_alone(stripped[at : at + 22]) == orientation_alone(_tiff("MM", 6))


@pytest.mark.parametrize(
    "name", [b"AVI1", b"LJPG", b"IJPG", b"MJLS", b"ZJPG", b"dmb1", b"AVRn", b"mjpa"]
)
def test_a_jpeg_goes_by_many_names(name):
    video = _movie(*_of_frames(_jpeg(_block(0xE1, b"Exif\0\0" + PLACE)), entry=_pictures(name)))
    assert PLACE not in strip_video_metadata(video)


def _numbered(number: int, flags: bytes = b"\0", long: bool = False) -> bytes:
    """An MP4's description of pictures by a number (`mp4v`, `esds`)."""

    def told(tag: int, body: bytes) -> bytes:
        return bytes([tag]) + (b"\x80\x80\x80" if long else b"") + bytes([len(body)]) + body

    codec = told(4, bytes([number, 0x11]) + bytes(11))
    return _drawn(b"mp4v", _full(b"esds", told(3, b"\0\x01" + flags + codec)))


@pytest.mark.parametrize("shape", [{}, {"long": True}, {"flags": b"\x80\0\x02"}])
def test_an_mp4_has_one_name_for_a_jpeg_a_png_and_mpeg_4(shape):
    """ffmpeg writes a motion JPEG into an .mp4 so: none of its notes were
    looked for."""
    noted = _jpeg(_block(0xE1, b"Exif\0\0" + PLACE), _block(0xFE, PLACE))
    stripped = strip_video_metadata(_movie(*_of_frames(noted, entry=_numbered(0x6C, **shape))))
    assert PLACE not in stripped and FRAME in stripped
    png = PNG_SIGNATURE + _chunk(b"tEXt", PLACE) + _chunk(b"IDAT", FRAME) + _chunk(b"IEND", b"")
    stripped = strip_video_metadata(_movie(*_of_frames(png, entry=_numbered(0x6D, **shape))))
    assert PLACE not in stripped and FRAME in stripped
    with pytest.raises(TracksKept, match="notes of their own"):
        strip_video_metadata(_movie(*_of_frames(FRAME, entry=_numbered(0x6E, **shape))))
    # A guard: MPEG-4's own pictures are nobody's JPEG, whatever they hold.
    assert noted in strip_video_metadata(_movie(*_of_frames(noted, entry=_numbered(0x20, **shape))))


def _entry(kind: bytes, setup: bytes) -> bytes:
    return _drawn(kind, _full(b"esds", setup))


@pytest.mark.parametrize(
    "entry",
    [
        _entry(b"mp4v", b"\x03\x19\0\x01\x40\x02ab\x04\x0d\x6c\x11" + bytes(11)),
        _entry(b"mp4v", b"\x03\x14\0\x01\x20\0\x02\x04\x0d\x6c\x11" + bytes(11)),
        _entry(b"mp4v", b"\x03\x80\x80\x80\x80\0\x01\0\x04\x0d\x6c\x11" + bytes(11)),
        _entry(b"mp4v", b"\x02\x12\0\x01\x04\x0d\x6c\x11" + bytes(11)),
        _entry(b"avc1", b"\x03\x12\0\x01\0\x04\x0d\x6c\x11" + bytes(11)),
        _entry(b"encv", b"\x03\x12\0\x01\0\x04\x0d\x6c\x11" + bytes(11)),
    ],
    ids=["an address", "a clock", "a length of four", "another's", "H.264's", "encrypted"],
)
def test_a_number_that_says_jpeg_is_found_as_a_decoder_finds_it(entry):
    """A sixth reader's: ffmpeg goes by it whatever name stands before it, and
    played each as a JPEG, its notes in a clip called clean."""
    noted = _jpeg(_block(0xFE, PLACE))
    stripped = strip_video_metadata(_movie(*_of_frames(noted, entry=entry)))
    assert PLACE not in stripped and FRAME in stripped


@pytest.mark.parametrize("kind", [b"mjp2", b"LJ2K", b"CFHD", b"MNG "])
def test_other_pictures_that_hold_notes_arent_called_clean(kind):
    """JPEG 2000's hold XMP and GPS as a JPEG's do, and a GoPro's CineForm
    says which camera it was."""
    with pytest.raises(TracksKept, match="notes of their own") as kept:
        strip_video_metadata(_movie(*_of_frames(FRAME, FRAME, entry=_pictures(kind))))
    assert kept.value.cleaned.count(FRAME) == 2


def test_dv_and_dolby_vision_go_by_one_name():
    """A seventh reader's: `dvh1` is a DV tape's pictures too, which hold when
    they were taken; only its other owner's have an H.265's setup."""
    with pytest.raises(TracksKept, match="notes of their own"):
        strip_video_metadata(_movie(*_of_frames(FRAME, entry=_pictures(b"dvh1"))))
    seen = _drawn(b"dvh1", _box(b"hvcC", bytes(23)))
    assert FRAME in strip_video_metadata(_movie(*_of_frames(FRAME, entry=seen)))


def test_a_jpegs_clip_that_holds_something_else_isnt_called_clean():
    noted = _jpeg(_block(0xFE, PLACE))
    for frame in (b"no picture: " + PLACE, b"\xff\xd8" + _block(0xF3, PLACE) + FRAME):
        with pytest.raises(TracksKept, match="can't be told from them") as kept:
            strip_video_metadata(_movie(*_of_frames(noted, frame, noted, entry=JPEG)))
        # The other pictures are cleaned all the same, and it is as it was.
        assert kept.value.cleaned.count(PLACE) == 1 and frame in kept.value.cleaned


def test_a_clip_with_no_pictures_in_it_has_nothing_to_look_through():
    """Two real clips whose pictures had been cut away: their tables name some
    that aren't there, and no note can be."""
    for kind in (b"jpeg", b"dvc ", b"avc1"):
        video = _movie(bytes(60), _track(1, b"vide", _pictures(kind), _table([(AT, 9000)])))
        assert strip_video_metadata(video)


# --- a PNG sequence's ----------------------------------------------------------------------


def _chunk(kind: bytes, body: bytes) -> bytes:
    check = struct.pack(">I", zlib.crc32(kind + body))
    return struct.pack(">I", len(body)) + kind + body + check


def test_a_png_cut_short_costs_nothing_after_it_and_keeps_nothing_it_says():
    """Gone through from one's first bytes to its last, a chunk that said it
    ran on had the next picture read as its own: that one's text stayed, or
    its check was written over its pixels."""
    text = _chunk(b"tEXt", b"parameters\0" + PLACE + b" and so on" * 40)
    whole = PNG_SIGNATURE + _chunk(b"IHDR", bytes(13)) + text + _chunk(b"IDAT", FRAME)
    whole += _chunk(b"IEND", b"")
    plain = whole.replace(text, b"")
    within_text, within_drawn = whole[:140], whole[:-24]
    for cut in (within_text, within_drawn):
        for frames in ((cut, plain, whole), (whole, plain, cut)):
            video = _movie(*_of_frames(*frames, entry=_pictures(b"png ")))
            stripped = strip_video_metadata(video)
            assert plain in stripped and PLACE not in stripped and b"so on" not in stripped


def test_a_png_with_a_chunk_of_no_name_stays_as_it_was():
    """A sixth reader's: one byte of a length damaged, and the pixels after it
    were read as chunks of no kind known, and zeroed."""
    text = _chunk(b"tEXt", b"parameters\0" + PLACE)
    head = PNG_SIGNATURE + _chunk(b"IHDR", bytes(13))
    drawn = _chunk(b"IDAT", FRAME * 9)
    noted = head + text + drawn + _chunk(b"IEND", b"")
    astray = head + text + drawn[:3] + bytes([drawn[3] - 40]) + drawn[4:] + _chunk(b"IEND", b"")
    kept = _kept(_movie(*_of_frames(noted, astray, noted, entry=_pictures(b"png "))))
    assert astray in kept and kept.count(PLACE) == 1


def test_what_follows_a_png_goes():
    whole = (
        PNG_SIGNATURE + _chunk(b"IHDR", bytes(13)) + _chunk(b"IDAT", FRAME) + _chunk(b"IEND", b"")
    )
    stripped = strip_video_metadata(
        _movie(*_of_frames(whole + PLACE, whole + PLACE, entry=_pictures(b"png ")))
    )
    assert PLACE not in stripped and stripped.count(whole) == 2


# --- made to cost ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("frame", "entry"),
    [
        (b"\xff\xd8" + b"\xff\xfe\0\x02" * 400_000, JPEG),
        (b"\xff\xd8\xff\xd9" * 400_000, JPEG),
        (b"\xff\xd8" + b"\xff" * 1_600_000, JPEG),
        (PNG_SIGNATURE + _chunk(b"tEXt", b"") * 130_000, _pictures(b"png ")),
        (_unit(b"\x06" + (b"\x05\x19" + AVCHD + b"\x01WHERE") * 60_000), SHOT),
        (_unit(b"") * 300_000 + _unit(_message(3)), SHOT),
        (_unit(b"\x06" + b"\xff" * 1_600_000 + _message(3)[1:]), SHOT),
        (b"\xff\xd8" + _size(48) + (SCAN + b"\xff\xdc\0\x04\0\x30") * 110_000, JPEG),
    ],
    ids=["comments", "pictures", "padding", "chunks", "notes", "units", "a long length", "scans"],
)
def test_pictures_made_to_cost_are_gone_through_once(frame, entry):
    """A guard."""
    video = _movie(*_of_frames(frame, entry=entry))

    def cleaned() -> None:
        with contextlib.suppress(TracksKept):
            strip_video_metadata(video)

    assert _spent(cleaned) < 3


def test_pictures_of_a_byte_each_are_counted():
    """A sixth reader's: a picture of nothing cost a step and wasn't counted, a
    hundred million of them to a file."""
    parts = video_pictures._Parts(0)
    parts.left = 1_000
    body, track = _of_frames(*[b"\0"] * 2_000, b"\x01", entry=JPEG)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(video_pictures, "_Parts", lambda _size: parts)
        with pytest.raises(TracksKept, match="more parts than any video's"):
            strip_video_metadata(_movie(body, track))


def test_tables_that_name_the_same_picture_over_and_over_arent_followed():
    """A guard: 40 KB of table names 1 MB of pictures ten thousand times."""
    frame = _jpeg(_block(0xFE, PLACE), drawn=b"\x55" * 1_000_000)
    count = 10_000
    track = _trak(
        1,
        b"vide",
        JPEG,
        _stts((count, 9)),
        _stsc((1, 1, 1)),
        _full(b"stsz", _numbers(len(frame), count)),
        _stco(*[AT] * count),
    )

    def cleaned() -> None:
        with pytest.raises(MetadataError):
            strip_video_metadata(_movie(frame, track))

    assert _spent(cleaned) < 3


@pytest.mark.parametrize("over", ["the sound", "the next picture"])
def test_a_picture_said_to_be_larger_than_it_is_costs_nothing_after_it(over):
    """What a fuzz of the tables found of blanking what follows a picture's
    end, before that was committed: here it was the sound."""
    noted = _jpeg(_block(0xFE, PLACE))
    beside = ("S", TONE) if over == "the sound" else ("V", noted)
    body, where = _laid(("V", noted), beside, ("V", noted))
    places = [at for at, _size in where["V"]]
    sizes = [len(noted) + len(beside[1]), *[len(noted)] * (len(places) - 1)]
    count = len(places)
    tables = (_stts((count, 9)), _stsc((1, 1, 1)), _stsz(*sizes), _stco(*places))
    tracks = [_trak(1, b"vide", JPEG, *tables)]
    if over == "the sound":
        tracks.append(_track(2, b"soun", _sound(), _table(where["S"])))
    kept = kept_but_for_its_tracks(_movie(body, *tracks))
    assert body in kept


# --- sound that is sized two ways -------------------------------------------------------------


@pytest.mark.parametrize("kind", [b"mp4a", b".mp3", b"alac"])
def test_what_stands_beside_sound_sized_two_ways_isnt_called_clean(kind):
    """Counted a tick a frame, compressed sound is as large by its description
    as it would be with no compression: chunks taken to be so reached over
    what stood beside them, which stayed, in a clip called clean."""
    entry = _sound(kind, version=1)[:-16] + _numbers(1024, 1536, 3072, 2)
    body, where = _laid(("S", TONE), ("G", GPS), ("V", FRAME))
    ((at, size),) = where["S"]
    heard = _trak(2, b"soun", entry, _stts((1, 1)), _stsc((1, 1, 1)), _stsz(size), _stco(at))
    drawn = _track(1, b"vide", _pictures(), _table(where["V"]))
    kept = kept_but_for_its_tracks(_movie(body, drawn, heard))
    assert GPS in kept and TONE in kept and FRAME in kept
    # A guard: with nothing beside it, either size will do.
    body, where = _laid(("S", TONE), ("V", FRAME))
    drawn = _track(1, b"vide", _pictures(), _table(where["V"]))
    assert TONE in strip_video_metadata(_movie(body, drawn, heard))


@pytest.mark.parametrize("kind", [b"ipcm", b"fpcm"])
def test_an_mp4s_own_uncompressed_sound_is_as_large_as_its_table_says(kind):
    """A guard: its description says 16 bits whatever it has, and ffmpeg's of 24
    or 32 was taken for sound with something beside it."""
    heard = bytes(range(1, 241))  # forty frames of two channels, three bytes each
    body, where = _laid(("S", heard), ("G", GPS), ("V", FRAME))
    ((at, _all),) = where["S"]
    sizes = _full(b"stsz", _numbers(6, 40))
    sound = _trak(2, b"soun", _sound(kind), _stts((40, 1)), _stsc((1, 40, 1)), sizes, _stco(at))
    drawn = _track(1, b"vide", _pictures(), _table(where["V"]))
    stripped = strip_video_metadata(_movie(body, drawn, sound))
    assert heard in stripped and GPS not in stripped
