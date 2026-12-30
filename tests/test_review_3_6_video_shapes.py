"""What a second reader of the video cleaner found (Dec 30 2026), with a hundred
real clips and as many of ffmpeg's to check against: each test fails on the
cleaner as 9a03fd35 left it but where it says it is a guard. Every file is made
here; the real clips (a phone's, a camera's, QuickTime's own) are nobody's to
publish, and what each of them showed is said where it is built again."""

from __future__ import annotations

import struct

import pytest

from sealedlore.storage.image_meta import MetadataError, raster_kind, stripped_or_same
from sealedlore.storage.video_meta import TracksKept, is_mp4, strip_video_metadata, video_kind
from tests.test_review_3_6_checked_video import (
    PLACE,
    STEREO,
    UNFINISHED,
    _numbers,
    _stco,
    _stsc,
    _stts,
    _trak,
)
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

MVHD = _full(b"mvhd", bytes(96))
SHOT_AT = _box(b"udta", _box(b"\xa9xyz", struct.pack(">HH", len(PLACE), 0) + PLACE))


def _stsz(*sizes: int) -> bytes:
    return _full(b"stsz", _numbers(0, len(sizes), *sizes))


def _drawn(kind: bytes = b"avc1", *own: bytes) -> bytes:
    """A video's sample entry whole, with boxes of its own after its fields."""
    return _box(kind, _pictures(kind)[8:] + bytes(4) + b"".join(own))


def _of_frames(*frames: bytes, entry: bytes | None = None, at: int = AT) -> tuple[bytes, bytes]:
    """An mdat's contents and a track of pictures that plays all of it."""
    body, where = _laid(*(("V", frame) for frame in frames), at=at)
    return body, _track(1, b"vide", entry or _pictures(), _table(where["V"]))


# --- what is a video ---------------------------------------------------------------------


@pytest.mark.parametrize("first", [_box(b"wide"), b"", _box(b"skip", b"a preview"), None])
def test_a_quicktime_movie_with_no_ftyp_is_a_video_and_is_cleaned(first):
    """An iPhone's Live Photo comes as a movie that begins `wide`, `mdat`,
    with no `ftyp` box, as every QuickTime movie before 2001 does: it was
    taken for no video, kept as it came with the place it was shot and the
    phone's name, and nothing was said."""
    at = 8 if first is None else len(first) + 8
    body, track = _of_frames(FRAME, FRAME, at=at)
    header = _box(b"moov", MVHD + track + SHOT_AT)
    if first is None:  # the header first
        body, track = _of_frames(FRAME, FRAME, at=len(header) + 8)
        video = _box(b"moov", MVHD + track + SHOT_AT) + _box(b"mdat", body)
    else:
        video = first + _box(b"mdat", body) + header
    assert PLACE in video and is_mp4(video) and video_kind(video) == ".mp4"

    stripped = strip_video_metadata(video)

    assert PLACE not in stripped and stripped.count(FRAME) == 2
    assert stripped_or_same(video) == stripped and strip_video_metadata(stripped) == stripped


def test_what_only_begins_like_a_movie_is_none():
    """A guard: a picture behind padding, a text, a file of nothing but
    padding. One cut short in its pictures is a video that can't be cleaned,
    and is said to be."""
    heic = _box(b"free") + _box(b"ftyp", b"heic\0\0\0\0mif1heic") + _box(b"mdat", GPS)
    for other in (heic, b"The free text of a story", _box(b"free", b"x" * 9), b"", b"wide"):
        assert not is_mp4(other) and video_kind(other) is None
    cut = _box(b"wide") + _box(b"mdat", FRAME * 4)[:40]
    assert is_mp4(cut) and raster_kind(cut) is None
    with pytest.raises(MetadataError, match="doesn't fit"):
        strip_video_metadata(cut)


@pytest.mark.parametrize("left", [b"\0\0\0", PLACE[:7], PLACE * 3, b"\xff" * 40 + PLACE])
def test_what_follows_the_last_box_goes(left):
    """An action camera writes its whole log after the movie, in no box: the
    file was refused as one whose boxes don't fit, and kept it. So was a clip
    with a few stray bytes at its end, which players go over."""
    video = _movie(*_of_frames(FRAME)) + left

    stripped = strip_video_metadata(video)

    assert len(stripped) == len(video) and stripped[: AT + len(FRAME)] == video[: AT + len(FRAME)]
    assert not any(stripped[len(video) - len(left) :][8:]) and PLACE[:7] not in stripped
    assert strip_video_metadata(stripped) == stripped
    # A guard: a movie's own box cut short is no such log.
    with pytest.raises(MetadataError, match="doesn't fit"):
        strip_video_metadata(video[: len(video) - len(left)] + _box(b"mdat", FRAME)[:-1])


# --- what an encoder says of itself -------------------------------------------------------

X265 = (
    b"x265 (build 199) - 3.5+1-f0c1022b6:[Linux][GCC 13.2.0][64 bit] 8bit - H.265/HEVC codec - "
    b"options: cpuid=1111039 frame-threads=3 numa-pools=8"
)


def test_x265s_settings_go_from_the_pictures_and_from_their_setup():
    """ffmpeg puts x265's settings in the stream's setup (`hvcC`), which was
    never looked in, and among the pictures they end in 0x80, not in a zero:
    2 KB of build, machine and options stayed in every such clip."""
    setup = _drawn(b"hvc1", _box(b"hvcC", b"\x01\x01\x27\x01\x05" + X265 + b"\x80"))
    sample = b"\0\0\x02\x4e\x01\x05" + X265 + b"\x80\0\0\x01\x26" + FRAME

    stripped = strip_video_metadata(_movie(*_of_frames(sample, FRAME, entry=setup)))

    for said in (b"x265", b"cpuid", b"numa", b"GCC", b"Linux"):
        assert said not in stripped
    # What stands round it is as it was: spaces, never an end or a beginning.
    assert b"\x27\x01\x05" + b" " * len(X265) + b"\x80" in stripped
    assert b"\x4e\x01\x05" + b" " * len(X265) + b"\x80\0\0\x01\x26" + FRAME in stripped


@pytest.mark.parametrize("name", [b"XVID", b"xvid", b"XVIX", b"RMP4", b"ZMP4", b"SIPP", b"DIVX"])
def test_pictures_named_as_an_old_xvids_keep_the_encoders_name(name):
    """ffmpeg takes a stream under these names that doesn't say libavcodec
    made it for an old Xvid's, and mends faults it hasn't: every picture of a
    clip ffmpeg made and named so came out different."""
    sample = b"\0\0\x01\xb2Lavc60.31.102" + FRAME
    assert sample in strip_video_metadata(_movie(*_of_frames(sample, entry=_pictures(name))))
    # A guard: under MPEG-4's own name it isn't asked for, and goes.
    plain = strip_video_metadata(_movie(*_of_frames(sample, entry=_pictures(b"mp4v"))))
    assert b"Lavc" not in plain and FRAME in plain


@pytest.mark.parametrize("name", [b"Sorenson H263", b"Planar Y'CbCr 8-bit 4:2:0"])
def test_the_two_compressors_ffmpeg_goes_by_stay_and_no_more_of_the_name(name):
    """Flash's own pictures under H.263's name, and raw pictures whose colours
    stand in the other order: without the compressor's name every picture of
    the first was lost, and the second's colours were swapped."""
    entry = _pictures(b"H263", name + b" by")
    stripped = strip_video_metadata(_movie(*_of_frames(FRAME, entry=entry)))
    assert bytes([len(name)]) + name + bytes(31 - len(name)) in stripped
    other = _movie(*_of_frames(FRAME, entry=_pictures(b"H263", b"Someone's " + name[:9])))
    assert name[:9] not in strip_video_metadata(other)


def test_ffmpegs_name_goes_from_a_sounds_setup_too():
    """A Vorbis stream's comments stand in its sample entry, with the names
    of both of ffmpeg's libraries: only a video's entry was looked in."""
    comments = b"\x04\0\0\0Lavf60.16.100\x01\0\0\0Lavc60.31.102 libvorbis"
    entry = _box(b"mp4a", _sound()[8:] + _box(b"esds", bytes(4) + comments))
    body, where = _laid(("S", TONE))
    stripped = strip_video_metadata(_movie(body, _track(1, b"soun", entry, _table(where["S"]))))
    assert b"Lav" not in stripped and TONE in stripped and b" libvorbis" in stripped


# What a JPEG has between its notes and its coded data: its size, and which of
# its colours the data is of.
HEADERS = b"\xff\xc0\0\x0b\x08\0\x30\0\x40\x01\x01\x11\0\xff\xda\0\x08\x01\x01\0\0\x3f\0"


def test_each_picture_of_a_motion_jpeg_loses_its_exif():
    """A camera's motion JPEG is a photograph a frame, and each can say where
    it was taken, as a photograph does: all of them did."""

    def noted(marker: bytes, held: bytes) -> bytes:
        return b"\xff" + marker + struct.pack(">H", len(held) + 2) + held

    exif = noted(b"\xe1", b"Exif\0\0" + PLACE)
    xmp = noted(b"\xe1", b"http://ns.adobe.com/xap/1.0/\0" + PLACE)
    iptc = noted(b"\xed", b"Photoshop 3.0\0" + PLACE)
    kept = noted(b"\xe0", b"AVI1\0\0\0\0")  # which field it is: a decoder asks
    drawn = HEADERS + FRAME + b"\xff\xd9"
    frame = b"\xff\xd8" + kept + exif + xmp + iptc + drawn

    stripped = strip_video_metadata(_movie(*_of_frames(frame, frame, entry=_pictures(b"jpeg"))))

    assert PLACE not in stripped and b"Exif" not in stripped and stripped.count(drawn) == 2
    # Each note's length stands, which is how a decoder goes over it.
    assert stripped.count(b"\xff\xd8" + kept + exif[:4] + bytes(len(exif) - 4) + xmp[:4]) == 2


# --- tables ffmpeg reads another way ------------------------------------------------------


FOUR = [b"\x11PICTURE-ONE.", b"\x22PICTURE-TWO.", b"\x33PICTURE-3...", b"\x44PICTURE-4..."]


@pytest.mark.parametrize(
    "tables",
    [
        (_stts((4, 9)), _stsc((1, 1, 1), (0x80000001, 4, 1))),
        (_stts((4, 9)), _stsc((1, 1, 1), (0xFFFFFFFF, 4, 1))),
        (_stts((4, 9)), _stsc((1, 1, 1), (9, 1, 1))),
        (_stts((4, 9)), _stsc((1, 1, 1), (2, 1, 0x80000001))),
        (_stts((4, 9)), _stsc((1, 2, 1))),
        (_stts((3, 9)), _stsc((1, 1, 1))),
        (_stts((4, 9), (4, 9)), _stsc((1, 1, 1))),
    ],
    ids=[
        "a run far past the end",
        "a run before the first",
        "a run past the last chunk",
        "a description below none",
        "more samples than sizes",
        "fewer times than samples",
        "more times than samples",
    ],
)
def test_tables_that_dont_add_up_cost_no_pictures(tables):
    """With no track to blank either, what no table names is zeroed; and a
    table that doesn't add up ffmpeg mends in its own way and plays more by.
    Those pictures were lost in a clip given back as clean. No clip of any
    camera, phone or program looked at has tables like these."""
    # The chunks say where the first of each pair stands; the rest is what a
    # player that mends the table finds.
    body, where = _laid(*(("V", frame) for frame in FOUR))
    places = [at for at, _size in where["V"]]
    whole = _trak(1, b"vide", _pictures(), *tables, _stsz(*map(len, FOUR)), _stco(*places))
    short = _trak(
        1, b"vide", _pictures(), *tables, _stsz(*map(len, FOUR)), _stco(places[0], places[2])
    )
    kept = kept_but_for_its_tracks(_movie(body, whole))
    for clip in (kept, stripped_or_same(_movie(body, short))):
        assert all(frame in clip for frame in FOUR)


# Speech said to take 35 bytes for 320 frames.
SPEECH = _sound(b"Qclp", 1, 16, version=1)[:-16] + _numbers(320, 35, 35, 2)


@pytest.mark.parametrize(
    ("entry", "count", "ticks", "sizes", "clean"),
    [
        (_sound(b"sowt"), 40, 0xFFFFFFFF, [0, 40, *[2] * 40], False),
        (_sound(b"sowt"), 40, 9, [0, 40, *[2] * 40], False),
        (_sound(b"sowt", 2, 4), 40, 1, [1, 40], True),
        (_sound(b"twos", 2, 1), 40, 1, [2, 40], False),
        (SPEECH, 640, 1, [0, 640, *[0] * 640], False),
    ],
    ids=["a tick by its size", "a size for each", "4 bits", "1 bit", "speech"],
)
def test_sound_is_as_large_as_any_player_takes_it_to_be(entry, count, ticks, sizes, clean):
    """ffmpeg takes a time too large for a number with a sign for one tick,
    sound of any bits it doesn't know for 16, and this kind of speech for 160
    frames a packet; Android's player goes by the description whenever
    uncompressed sound has a size for each sample. The rest of the sound was
    zeroed, in a clip given back as clean. (It isn't called clean where the
    two differ: what is past the smaller might be something else.)"""
    whole = STEREO if entry is not SPEECH else STEREO[:140]
    body, where = _laid(("S", whole), ("V", FRAME))
    (at, _size) = where["S"][0]
    stsz = _full(b"stsz", _numbers(*sizes))
    tables = (_stts((count, ticks)), _stsc((1, count, 1)), stsz, _stco(at))
    pictures = _track(1, b"vide", _pictures(), _table(where["V"]))

    video = _movie(body, pictures, _trak(2, b"soun", entry, *tables))

    assert whole in (strip_video_metadata(video) if clean else kept_but_for_its_tracks(video))


@pytest.mark.parametrize(
    "astray",
    [
        _stsc((1, 1, 1)),
        _stsz(len(FRAME)),
        _stts((1, 100)),
        _full(b"stsd", _numbers(1) + _pictures()),
        _full(b"stco", _numbers(900, AT)),  # counts more than it holds: ffmpeg takes what there is
    ],
    ids=["stsc", "stsz", "stts", "stsd", "stco"],
)
def test_no_table_ffmpeg_would_read_is_blanked_unsaid(astray):
    """Only the tables of places were looked for where the format has none:
    a clip whose sizes stood in a `udta` lost its pictures with them."""
    whole = [_stts((1, 100)), _stsc((1, 1, 1)), _stsz(len(FRAME)), _stco(AT)]
    left = [table for table in whole if table[4:8] != astray[4:8]]
    video = _movie(FRAME, _trak(1, b"vide", _pictures(), *left, more=_box(b"udta", astray)))
    with pytest.raises(MetadataError, match="has to be blanked"):
        strip_video_metadata(video)
    assert stripped_or_same(video) == video


@pytest.mark.parametrize("handler", [b"vide", b"soun"])
def test_a_table_inside_a_samples_description_is_not_read_past(handler):
    """ffmpeg reads the boxes of a sample entry as it reads any, a table of
    places among them, and goes by the first: the pictures it plays were
    zeroed as what no table names."""
    body, where = _laid(("V", FRAME), ("V", FRAME))
    (first, _s), (second, _s) = where["V"]
    if handler == b"vide":
        entry = _drawn(b"avc1", _stco(second))
    else:
        entry = _box(b"mp4a", _sound()[8:] + _box(b"wave", _stco(second)))
    video = _movie(body, _trak(1, handler, entry, _table([(first, len(FRAME))])))
    with pytest.raises(MetadataError, match="where the format has none"):
        strip_video_metadata(video)


def _fragment(base: int, *, ahead: int | None, sizes: tuple[int, ...]) -> bytes:
    """A fragment whose track names `base` as its place in the file."""
    tfhd = _full(b"tfhd", _numbers(1) + struct.pack(">Q", base), flags=1)
    said = () if ahead is None else (ahead,)
    trun = _full(b"trun", _numbers(len(sizes), *said, *sizes), flags=0x200 | (ahead is not None))
    return _box(b"moof", _full(b"mfhd", _numbers(1)) + _box(b"traf", tfhd + trun))


FRAGMENTED = FTYP + _box(
    b"moov",
    MVHD
    + _track(1, b"vide", _pictures(), b"")
    + _box(b"mvex", _full(b"trex", _numbers(1, 1, 0, 0, 0))),
)


def _in_fragments(
    *held: tuple[bytes, bytes], sizes: tuple[int, ...], ahead: int | None = None
) -> bytes:
    """A movie of one fragment whose samples begin in the first box after it."""
    at = len(FRAGMENTED) + len(_fragment(0, ahead=ahead, sizes=sizes)) + 8
    moof = _fragment(at - (ahead or 0), ahead=ahead, sizes=sizes)
    return FRAGMENTED + moof + b"".join(_box(kind, body) for kind, body in held)


def test_a_fragments_run_is_followed_from_where_it_begins_to_its_end():
    """A run that says no place of its own begins where its track says: that
    one wasn't looked at, and pictures it kept in a `free` box were zeroed.
    Nor how far a run reaches: one from the pictures' box on into padding
    lost its end."""
    size = len(FRAME)
    for video in (
        _in_fragments((b"free", FRAME * 2), sizes=(size, size)),
        _in_fragments((b"mdat", FRAME), (b"free", FRAME), sizes=(size, size + 8), ahead=4),
    ):
        with pytest.raises(MetadataError, match="has to be blanked"):
            strip_video_metadata(video)
    # A guard: an ordinary one is clean, and the padding after it goes.
    video = _in_fragments((b"mdat", FRAME * 2), (b"free", GPS), sizes=(size, size))
    stripped = strip_video_metadata(video)
    assert stripped.count(FRAME) == 2 and GPS not in stripped


# --- hidden data left in a clip called clean ------------------------------------------------


def test_what_no_fragment_plays_is_never_called_clean():
    """What stands among the pictures of a movie in fragments isn't blanked,
    and only a copy of the movie header there was said: where it was shot,
    in any other shape, was in a clip given back as clean."""
    size = len(FRAME)
    video = _in_fragments((b"mdat", FRAME + GPS + FRAME), sizes=(size,))
    with pytest.raises(TracksKept, match="fragments") as refused:
        strip_video_metadata(video)
    assert GPS in refused.value.cleaned


def test_a_copy_of_the_header_that_sound_seems_to_cover_is_said():
    """Sound is as large as the largest reading of it, so what stands behind
    it may seem to be played: a phone's copy of the movie header was, and
    the clip called clean."""
    tone = STEREO[:40]
    body, where = _laid(("V", FRAME), ("S", tone), ("X", UNFINISHED), ("V", FRAME))
    far = _sound(b"sowt", version=1)[:-16] + _numbers(1, 2, 60, 2)  # 60 bytes a frame, it says
    tables = (_stts((10, 1)), _stsc((1, 10, 1)), _full(b"stsz", _numbers(4, 10)))
    sound = _trak(2, b"soun", far, *tables, _stco(where["S"][0][0]))
    video = _movie(body, _track(1, b"vide", _pictures(), _table(where["V"])), sound)
    with pytest.raises(TracksKept, match="copy of its movie header"):
        strip_video_metadata(video)


def test_a_large_header_box_among_what_plays_is_a_header_all_the_same():
    """The copy was known by the size a header has; one with its size after
    it (a "large" box) was passed over."""
    large = struct.pack(">I4sQ", 1, b"mvhd", 112) + bytes(96) + PLACE
    video = _movie(*_of_frames(FRAME + large, FRAME))
    with pytest.raises(TracksKept, match="copy of its movie header"):
        strip_video_metadata(video)


def test_a_track_that_names_no_handler_goes_by_what_it_describes():
    """A track with no handler was left as it was, whatever it held. A player
    takes it for what its samples are said to be, and so does this."""

    def unnamed(track: bytes) -> bytes:
        at = track.find(b"hdlr") - 4
        size = int.from_bytes(track[at : at + 4], "big")
        return track[: at + 4] + b"free" + bytes(size - 8) + track[at + size :]

    body, where = _laid(("V", FRAME), ("G", GPS), ("V", FRAME))
    data = unnamed(_track(2, b"meta", _other(), _table(where["G"])))
    pictures = unnamed(_track(1, b"vide", _pictures(), _table(where["V"])))

    stripped = strip_video_metadata(_movie(body, pictures, data))

    assert GPS not in stripped and stripped.count(FRAME) == 2 and stripped.count(b"trak") == 1


def test_a_name_goes_from_an_entry_with_zeros_after_it():
    """QuickTime ends a list of entries with four zeros. They read as a box
    that doesn't fit, and then nothing in the list was blanked."""
    entry = _pictures(b"SVQ3", b"A camera's own name")
    video = _movie(*_of_frames(FRAME, entry=entry + bytes(4)))
    stripped = strip_video_metadata(video)
    assert b"camera" not in stripped and b"appl" not in stripped and FRAME in stripped


SONYS = _box(b"uuid", b"USMT!\xd2O\xce\xbb\x88i\\\xfa\xc9\xc7@" + _box(b"MTDT", PLACE))
IPODS = _box(b"uuid", bytes.fromhex("6b6840f25f244fc5ba39a51bcf0323f3") + _numbers(1))


def test_notes_among_a_samples_own_boxes_go_and_its_setup_stays():
    """A Sony camera writes notes of its own into the pictures' sample entry
    (`uuid`, for a PlayStation), and QuickTime a `udta` there: entries were
    kept whole. What sets up the codec stays, and the note an iPod needs."""
    setup = _box(b"avcC", b"\x01\x02\x03\x04")
    entry = _drawn(b"avc1", setup, SONYS, SHOT_AT, IPODS, _box(b"pasp", _numbers(1, 1)))
    body, where = _laid(("V", FRAME), ("S", TONE))
    heard = _box(b"mp4a", _sound()[8:] + _box(b"esds", b"\x05" * 9) + SHOT_AT)
    video = _movie(
        body,
        _track(1, b"vide", entry, _table(where["V"])),
        _track(2, b"soun", heard, _table(where["S"])),
    )

    stripped = strip_video_metadata(video)

    assert PLACE not in stripped and b"USMT" not in stripped
    for stays in (setup, IPODS, _box(b"pasp", _numbers(1, 1)), _box(b"esds", b"\x05" * 9)):
        assert stays in stripped


def _long(*, header: bytes = b"", mvhd: bytes = b"", more: bytes = b"", **after: bytes) -> bytes:
    """A clip of one frame with something after the contents of one of its
    boxes (`after`, a table's by its name; `mvhd`), or in one of its own:
    `more` at its track's end, `header` at its movie header's."""
    tables = (
        _full(b"stts", _numbers(1, 1, 9) + after.get("stts", b"")),
        _stsc((1, 1, 1)),
        _full(b"stsz", _numbers(0, 1, len(FRAME)) + after.get("stsz", b"")),
        _full(b"stco", _numbers(1, AT) + after.get("stco", b"")),
    )
    track = _trak(1, b"vide", _pictures(), *tables, more=more)
    moov = _full(b"mvhd", bytes(96) + mvhd) + track + header
    return FTYP + _box(b"mdat", FRAME) + _box(b"moov", moov)


@pytest.mark.parametrize(
    "video",
    [
        _long(stco=PLACE),
        _long(stts=PLACE),
        _long(stsz=PLACE),
        _long(mvhd=PLACE),
        _long(more=_box(b"tapt", SHOT_AT)),
        _long(more=_box(b"load", bytes(16) + PLACE)),
        _long(more=_box(b"tref", _box(b"cdsc", _numbers(9) + PLACE[:20]))),
        _long(header=_box(b"iods", bytes(9) + PLACE)),
    ],
    ids=["stco", "stts", "stsz", "mvhd", "tapt", "load", "tref", "iods"],
)
def test_nothing_is_kept_after_what_a_box_holds(video):
    """Boxes a player needs were kept whole, with whatever followed what it
    reads of them, or stood where it reads nothing."""
    assert PLACE[:20] in video
    stripped = strip_video_metadata(video)
    assert PLACE[:20] not in stripped and FRAME in stripped
    assert strip_video_metadata(stripped) == stripped


# --- the work it takes, whatever a file says ------------------------------------------------


def test_a_track_described_in_thousands_of_ways_is_no_slower_to_read():
    """Each chunk was measured by every description of the sound: 110 KB of
    them took a second and a half, and twice as much four times as long."""
    ways, places = 3_000, 12_000
    tables = _stsc((1, 1, 1)) + _full(b"stsz", _numbers(1, places)) + _stco(*range(AT, AT + places))
    for described in (
        b"".join(_sound(b"sowt", channels) for channels in range(1, ways + 1)),
        _sound(b"sowt") * ways,
    ):
        video = _movie(b"\x55" * places, _track(1, b"soun", described, tables, how_many=ways))
        assert _spent(lambda video=video: stripped_or_same(video)) < 1


def test_thousands_of_fragments_beside_thousands_of_chunks_are_no_slower():
    """Each chunk was held against every fragment after it that had
    something blanked: 130 KB, 660 bytes zipped, took five seconds."""
    many = 6_000
    padding = _box(b"free", b"\x01")
    sizes = _full(b"stsz", _numbers(1 << 24, many))
    places = _stco(*[AT + len(padding)] * many)
    track = _trak(1, b"vide", _pictures(), _stts((many, 9)), _stsc((1, 1, 1)), sizes, places)
    movie = _movie(FRAME, track)
    video = FTYP + padding + movie[len(FTYP) :] + _box(b"moof", padding) * many
    assert _spent(lambda: stripped_or_same(video)) < 1


def test_a_place_past_the_end_of_any_file_is_refused_in_words():
    """A 64-bit place and the size of what stands there came to more than a
    64-bit number: OverflowError, which no reader of a card or a backup
    expects."""
    for places in ((2**64 - 1,), (2**64 - 1, 3)):
        co64 = _full(b"co64", _numbers(len(places)) + struct.pack(f">{len(places)}Q", *places))
        sizes = _stsz(*[12] * len(places))
        tables = (_stts((len(places), 9)), _stsc((1, 1, 1)), sizes, co64)
        kept_but_for_its_tracks(_movie(FRAME, _trak(1, b"vide", _pictures(), *tables)))


def test_more_tracks_than_any_video_has_are_refused_before_they_are_kept():
    """A track is eight bytes at the least, and was kept as seventeen times
    that: 16 MB of them took 270 MB."""
    video = _movie(*_of_frames(FRAME)) + _box(b"moov", _box(b"trak") * 1_000)
    with pytest.raises(MetadataError, match="more tracks than any video"):
        strip_video_metadata(video)
