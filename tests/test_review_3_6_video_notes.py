"""What a third reader of the video cleaner found (Dec 30 2026): a motion JPEG
left on its side, a crash on a made clip, and notes that cameras and iTunes
write where nobody had looked. Each test fails on the cleaner as 6e82bca7 left
it but where it says it is a guard; every file is made here."""

from __future__ import annotations

import re
import struct
import zlib

import pytest

from sealedlore.storage.image_meta import (
    PNG_SIGNATURE,
    MetadataError,
    orientation_alone,
    stripped_or_same,
)
from sealedlore.storage.video_meta import TracksKept, is_mp4, strip_video_metadata
from tests.test_review_3_6_checked_video import PLACE, _numbers, _stsc, _stts, _trak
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
    _spent,
    _table,
    _track,
)
from tests.test_review_3_6_video_shapes import HEADERS, MVHD, SHOT_AT, _drawn, _of_frames, _stsz

# --- pictures that are each a file -------------------------------------------------------


def _tiff(order: str, turned: int, *, end: bytes = bytes(4) + PLACE) -> bytes:
    """An EXIF block: which way up, and after it where it was taken."""
    pack = {"II": "<", "MM": ">"}[order]
    head = order.encode() + struct.pack(f"{pack}HI", 42, 8)
    return head + struct.pack(f"{pack}HHHIHH", 1, 0x112, 3, 1, turned, 0) + end


@pytest.mark.parametrize("order", ["II", "MM"])
def test_a_motion_jpeg_shot_upright_stays_upright(order):
    """Phone photographs made a clip of as they are say which way up they go
    in their EXIF, and players go by it: zeroed with the rest, the clip played
    on its side, and was called clean."""

    def frame(tiff: bytes) -> bytes:
        held = b"Exif\0\0" + tiff
        exif = b"\xff\xe1" + struct.pack(">H", len(held) + 2) + held
        return b"\xff\xd8" + exif + HEADERS + FRAME + b"\xff\xd9"

    # One ends right after what it says, with no room for more.
    tiffs = [_tiff(order, 6), _tiff(order, 8, end=b""), _tiff(order, 1)]
    video = _movie(*_of_frames(*map(frame, tiffs), entry=_pictures(b"jpeg")))

    stripped = strip_video_metadata(video)

    said = [
        orientation_alone(stripped[at.end() : at.end() + 22])
        for at in re.finditer(rb"Exif\0\0", stripped)
    ]
    assert PLACE not in stripped and stripped.count(FRAME) == 3
    assert said == [orientation_alone(tiffs[0]), orientation_alone(tiffs[1])]
    assert None not in said and len(stripped) == len(video)
    assert strip_video_metadata(stripped) == stripped


def _chunk(kind: bytes, body: bytes) -> bytes:
    check = struct.pack(">I", zlib.crc32(kind + body))
    return struct.pack(">I", len(body)) + kind + body + check


def _chunks(png: bytes) -> list[tuple[bytes, bytes]]:
    """A PNG's chunks, each held to its check."""
    assert png.startswith(PNG_SIGNATURE)
    at, found = len(PNG_SIGNATURE), []
    while at < len(png):
        length = int.from_bytes(png[at : at + 4], "big")
        kind, body = png[at + 4 : at + 8], png[at + 8 : at + 8 + length]
        assert _chunk(kind, body) == png[at : at + 12 + length]
        found.append((kind, body))
        at += 12 + length
    return found


def test_each_png_of_a_sequence_loses_its_text():
    """An image model writes its prompt into a PNG, and a sequence of them made
    a clip of as they are kept every one."""
    own = [(b"IHDR", bytes(13)), (b"gAMA", b"\0\1\2\3"), (b"IDAT", FRAME), (b"IEND", b"")]
    notes = [
        (b"tEXt", b"parameters\0" + PLACE),
        (b"iTXt", b"XML:com.adobe.xmp\0\0\0\0\0" + PLACE),
        (b"tIME", b"\x07\xea\x0c\x1e\x0f\x14\x0b"),
        (b"caBX", PLACE),
        (b"eXIf", _tiff("MM", 1)),
        (b"eXIf", _tiff("II", 6)),
    ]
    whole = [own[0], *notes, *own[1:]]
    frame = PNG_SIGNATURE + b"".join(_chunk(*chunk) for chunk in whole)
    video = _movie(*_of_frames(frame, frame, entry=_pictures(b"png ")))

    stripped = strip_video_metadata(video)

    assert PLACE not in stripped and strip_video_metadata(stripped) == stripped
    for number in range(2):
        at = AT + number * len(frame)
        left = _chunks(stripped[at : at + len(frame)])
        assert [chunk for chunk in left if chunk[0] in dict(own)] == own
        others = [chunk for chunk in left if chunk[0] not in dict(own)]
        assert [kind for kind, _body in others] == [b"skIp"] * 5 + [b"eXIf"]
        assert not any(any(body) for _kind, body in others[:-1])
        assert orientation_alone(others[-1][1]) == orientation_alone(_tiff("II", 6))
    # A guard: under any other pictures, what only looks like one is theirs.
    plain = strip_video_metadata(_movie(*_of_frames(frame)))
    assert plain[AT : AT + len(frame)] == frame


def test_pngs_made_to_cost_are_gone_through_once():
    """A guard: a chunk that says it runs past the end, thousands of times."""
    frame = (PNG_SIGNATURE + struct.pack(">I4s", 1 << 30, b"tEXt")) * 60_000
    video = _movie(*_of_frames(frame, entry=_pictures(b"png ")))
    assert _spent(lambda: strip_video_metadata(video)) < 2


@pytest.mark.parametrize("kind", [b"dvc ", b"dvcp", b"AVdv", b"dvsd", b"tiff", b"gif "])
def test_a_clip_whose_pictures_hold_notes_that_arent_looked_for_isnt_called_clean(kind):
    """A tape's clip says in every frame when it was recorded: it was called
    clean with the day and the hour in it."""
    video = _movie(*_of_frames(FRAME, FRAME, entry=_pictures(kind, b"A tape deck")))
    with pytest.raises(TracksKept, match="notes of their own") as kept:
        strip_video_metadata(video)
    assert b"tape deck" not in kept.value.cleaned and kept.value.cleaned.count(FRAME) == 2


# --- a camera's note among its pictures ------------------------------------------------------

AVCHD = bytes.fromhex("17ee8c60f84d11d98cd60800200c9a66") + b"MDPM"


def _escaped(data: bytes) -> bytes:
    """As H.264 keeps it: a 3 after any two zeros before a byte of 0 to 3."""
    out = bytearray()
    for byte in data:
        if out[-2:] == b"\0\0" and byte <= 3:
            out.append(3)
        out.append(byte)
    return bytes(out)


def _taken_out(data: bytes) -> bytes:
    """And as a decoder reads it back."""
    return re.sub(b"\0\0\x03", b"\0\0", data)


@pytest.mark.parametrize(
    "entries",
    [
        [b"\x18\x82\x20\x26\x08", b"\x19\x14\x15\x20\x11", b"\xb2\x00\x30\x00\x01"],
        [b"\xb4\x00\x00\x00\x01", b"\xb6\x00\x00\x00\x00", b"\xe0\x01\x08\x00\x31"],
        [b"\x18\x82\x20\x26\x08", b"\xb8\x07\x03\x00\x00"],
    ],
    ids=["a day, an hour, a place", "zeros in a row", "zeros at its end"],
)
@pytest.mark.parametrize("after", [b"\x80", b"\x01\x02"])
def test_where_and_when_an_avchd_camera_was_goes_from_among_its_pictures(entries, after):
    """Written with every group of pictures, and still there in an MP4 its clip
    was copied into: the day, the hour, the place and the camera's make."""
    note = AVCHD + bytes([len(entries)]) + b"".join(entries)
    sei = b"\x06" + _escaped(bytes([5, len(note)]) + note + after)
    frame = struct.pack(">I", len(sei)) + sei + struct.pack(">I", len(FRAME)) + FRAME
    setup = _box(b"avcC", b"\x01\x64\x00\x28\xff\xe1\x00")
    video = _movie(*_of_frames(frame, frame, entry=_drawn(b"avc1", setup)))

    stripped = strip_video_metadata(video)

    held = stripped[AT : AT + 2 * len(frame)]
    assert held.count(FRAME) == 2 and len(stripped) == len(video)
    for number in range(2):
        left = held[number * len(frame) :][4 : 4 + len(sei)]
        read = _taken_out(left)
        # As long as it says, what follows it where it was, and nothing in it.
        assert len(read) == len(_taken_out(sei)) and read.endswith(after)
        at = read.index(AVCHD) + len(AVCHD) + 1
        assert set(read[at : at + 5 * len(entries)]) <= {0, 1, 0xFF}
        assert b"\0\0\0" not in left and b"\0\0\1" not in left  # no start of another
    assert strip_video_metadata(stripped) == stripped


def test_a_cameras_note_cut_short_costs_nothing_after_it():
    """A guard: one that says more entries than its box has room for, in no
    message a decoder would find: left, and said."""
    for note in (AVCHD, AVCHD + b"\xff", AVCHD + b"\xff" + PLACE):
        body = FRAME + note
        track = _track(1, b"vide", _pictures(), _table([(AT, len(body))]))
        kept = kept_but_for_its_tracks(_movie(body, track))
        assert body in kept and kept[-8:] == track[-8:]


def test_who_bought_a_song_from_itunes_goes():
    """Their full name and their account stand in the sound's own description,
    and a song is cleaned as a clip is."""
    bought = _box(b"pinf", _box(b"schi", _box(b"name", b"Jane Example Buyer") + _box(b"user")))
    setup = _box(b"esds", b"\x05" * 9)
    entry = _box(b"mp4a", _sound()[8:] + setup + bought)
    song = _movie(TONE, _track(1, b"soun", entry, _table([(AT, len(TONE))])))
    stripped = strip_video_metadata(song)
    assert b"Buyer" not in stripped and setup in stripped and TONE in stripped


def _locked(*held: bytes, kind: bytes = b"drms", sound: bool = True) -> bytes:
    """A song, or a film, locked with what is `held` in its lock."""
    lock = _box(
        b"sinf",
        _box(b"frma", b"mp4a") + _full(b"schm", b"itun" + bytes(4)) + _box(b"schi", b"".join(held)),
    )
    entry = _box(kind, _sound()[8:] + _box(b"esds", b"\x05" * 9) + lock) if sound else None
    track = (
        _track(1, b"soun", entry, _table([(AT, len(TONE))]))
        if entry
        else _track(1, b"vide", _drawn(kind, lock), _table([(AT, len(TONE))]))
    )
    return _movie(TONE, track + SHOT_AT)


@pytest.mark.parametrize("sound", [True, False], ids=["a song", "a film"])
def test_a_copy_protected_song_keeps_its_buyers_name_and_says_so(sound):
    """iTunes' lock is opened with a key worked out from the name in it: it
    was called clean, and nothing said that the name had stayed."""
    kind = b"drms" if sound else b"drmi"
    name, account = _box(b"name", b"Jane Example Buyer"), _box(b"user", b"\x01\x02\x03\x04")
    for held in ([name, account], [name], [account]):
        song = _locked(_box(b"key ", bytes(4)), *held, kind=kind, sound=sound)
        with pytest.raises(TracksKept, match="copy-protected.*who bought it") as refused:
            strip_video_metadata(song)
        assert (refused.value.why, refused.value.bought) == (None, True)
        kept = refused.value.cleaned
        assert all(box in kept for box in held) and TONE in kept and len(kept) == len(song)
        assert SHOT_AT not in kept  # everything else is gone all the same
        with pytest.raises(TracksKept) as again:
            strip_video_metadata(kept)
        assert again.value.cleaned == kept
    # One that names nobody, or a lock of the common kind, is clean.
    for held in ([_box(b"name", bytes(32)), _box(b"user", bytes(4))], [_full(b"tenc", bytes(20))]):
        assert TONE in strip_video_metadata(_locked(*held, kind=kind, sound=sound))


# --- tables, once more -------------------------------------------------------------------------


@pytest.mark.parametrize("beside", ["what no track names", "a camera's own track"])
def test_an_old_movies_aac_is_as_large_as_its_table_says(beside):
    """QuickTime wrote in the description how large a frame of it would be with
    no compression, which no player goes by: chunks taken to be that large
    reached over what stood beside them, which stayed, in a clip called clean,
    or kept an ordinary one from being called so."""
    aac = _sound(b"mp4a", version=1)[:-16] + _numbers(1024, 1536, 3072, 2)
    body, where = _laid(("S", TONE), ("G", GPS), ("V", FRAME))
    tracks = [
        _track(1, b"vide", _pictures(), _table(where["V"])),
        _track(2, b"soun", aac, _table(where["S"])),
    ]
    if beside != "what no track names":
        tracks.append(_track(3, b"meta", _other(), _table(where["G"])))
    stripped = strip_video_metadata(_movie(body, *tracks))
    assert GPS not in stripped and TONE in stripped and FRAME in stripped


def test_runs_past_the_end_of_any_file_are_refused_in_words():
    """Two runs of as many samples as can be said, as large as can be said,
    came to more than a 64-bit number: OverflowError out of 712 bytes, which
    no reader of a card or a backup expects."""
    most = 0xFFFFFFFF
    usual = _box(b"mvex", _full(b"trex", _numbers(1, 1, 0, most, 0)))
    movie = _box(b"moov", MVHD + _track(1, b"vide", _pictures(), b"") + usual)
    run = _full(b"trun", _numbers(most))
    moof = _box(
        b"moof",
        _full(b"mfhd", _numbers(1)) + _box(b"traf", _full(b"tfhd", _numbers(1)) + run * 3),
    )
    video = FTYP + movie + moof + _box(b"mdat", FRAME)
    with pytest.raises(MetadataError, match="past the end of any file"):
        strip_video_metadata(video)
    assert stripped_or_same(video) == video


def test_a_track_copied_by_a_program_that_couldnt_name_it_is_blanked():
    """ffmpeg copies a GoPro's or an iPhone's own data so: a description that
    counts one kind of sample and holds none. The clip kept all of it."""
    body, where = _laid(("V", FRAME), ("G", GPS), ("V", FRAME))
    pictures = _track(1, b"vide", _pictures(), _table(where["V"]))
    data = _track(2, b"meta", b"", _table(where["G"]))
    assert _full(b"stsd", _numbers(1)) in data
    stripped = strip_video_metadata(_movie(body, pictures, data))
    assert GPS not in stripped and stripped.count(FRAME) == 2 and stripped.count(b"trak") == 1
    # A guard: a player that reads on finds pictures described in what follows.
    data = _trak(2, b"meta", b"", _pictures(), _stts((1, 9)), _table(where["G"]))
    assert GPS in kept_but_for_its_tracks(_movie(body, pictures, data))


def test_samples_that_stand_nowhere_cost_no_pictures():
    """A table of places that counts none and holds some: a player that goes
    on regardless (GStreamer) played what was then zeroed. (With nothing else
    in the clip that plays, nothing was.)"""
    body, where = _laid(("V", FRAME), ("S", TONE), ("V", FRAME))
    places = _full(b"stco", _numbers(0, *(at for at, _size in where["V"])))
    sizes = _stsz(len(FRAME), len(FRAME))
    track = _trak(1, b"vide", _pictures(), _stts((2, 9)), _stsc((1, 1, 1)), sizes, places)
    heard = _track(2, b"soun", _sound(), _table(where["S"]))
    assert kept_but_for_its_tracks(_movie(body, track, heard)).count(FRAME) == 2


@pytest.mark.parametrize("kind", [b"uuid", b"udta", b"junk", b"pict", b"PICT", b"prfl"])
def test_a_quicktime_movie_may_begin_with_other_boxes_too(kind):
    first = _box(kind, bytes(9) + PLACE)
    body, track = _of_frames(FRAME, FRAME, at=len(first) + 8)
    video = first + _box(b"mdat", body) + _box(b"moov", MVHD + track + SHOT_AT)
    assert is_mp4(video)
    stripped = strip_video_metadata(video)
    assert PLACE not in stripped and stripped.count(FRAME) == 2
