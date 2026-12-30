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
video and the sound are never touched, which is checked, not assumed. What a
track is goes by its handler, and under a handler that is neither a video's
nor a sound's by what it says its samples are, as a player's does.

A file that isn't an MP4 this can walk is `MetadataError`, and so is one
whose movie header is compressed (QuickTime's `cmov`), one whose pictures or
sound are in another file it names (a data reference: the path can't be
blanked without losing them), and one with such a track, or such a copy,
that can't be told from the pictures and the sound for certain. Never is a
video given back as clean that still has one of those. The last kind is
`TracksKept`: everything else could be blanked, and the error carries the
clip so, for a caller that keeps it either way to keep that and say so.

What "never touched" rests on: the file's own tables, which are a
stranger's, and which players read differently where they don't add up. So
nothing is blanked on a reading that another player may not share:

- a clip with a track to blank must have tables that read only one way
  (`_reads_one_way`, `_sample_table`): one of each, one handler, chunks
  that rise from the first and hold something. Anything else is
  `TracksKept`;
- sound is as large as the largest that its table or its description gives
  (`_frames`), since players differ on which they go by;
- no clip loses a box that a track plays from, whatever the box is called,
  nor one that holds a sample table where the format has none
  (`_blanked_what_plays`, `_hides_a_table`): that clip is refused.

And a track under another handler whose entries are a picture's stays
whole, with whatever each picture holds (a camera's JPEG previews under
`meta` would keep their EXIF; none is known to write them so).
"""

from __future__ import annotations

import re
import struct
import sys
from array import array
from bisect import bisect_right
from collections.abc import Iterator
from heapq import merge
from itertools import islice
from operator import le
from typing import NamedTuple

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
# x264's name and version, which begin its settings. A decoder goes by an old
# one: x264 before version 151 (2017) wrote pictures of full colour (4:4:4)
# wrongly, and ffmpeg reads those as they were meant only where it can see
# the version (`x264_build` in its h264_cabac.c; the oldest had faults more).
# Blanked, such a clip lost its colours: so those stay, and no other.
_X264_VERSION = re.compile(rb"x264 - core (\d+)")
_X264_SOUND = 151
# The name libavcodec writes into a stream it encodes: "Lavc" and the whole
# dotted version, all of it text and with no end mark (ffmpeg's AAC encoder
# puts it, byte-aligned, in a fill element of the first frame of sound).
# Four letters, then numbers with two dots between them: compressed data
# doesn't spell that by chance.
_LIBAVCODEC = re.compile(rb"Lavc(\d+)\.(\d+)\.(\d+)")
# The versions of it (2014 to 2017) whose MPEG-4 Part 2 pictures ffmpeg reads
# in a way of their own when they are interlaced, by the name in the stream
# (its mpeg4videodec.c, FF_BUG_IEDGE): in a clip of such pictures (`mp4v`)
# the name of one of these stays.
_MPEG4_BY_VERSION = ((55, 66, 100), (57, 66, 104))


def _named(names: str) -> frozenset[bytes]:
    """Sample entry types from their names: four bytes each, a name of
    three ending in a space (`raw ` is written "raw")."""
    return frozenset(name.ljust(4).encode("ascii") for name in names.split())


# A track's handler types for pictures and for sound (`auxv`: a video's
# alpha or depth, pictures too). A track of any other kind is blanked with
# its samples (`_blank_unplayed`), unless its sample entries are for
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
# And the names pictures have in an AVI, which ffmpeg knows in a QuickTime movie
# too (`ff_codec_bmp_tags` in its riff.c, as of 6.1, but for the subtitles' own
# `mp4s`): only a file made for it has such a track under another handler.
_AVI_PICTURES = _named(
    "012V 2VU1 4XMV A12V AAS4 AASC ACDV AFLC AGM0 AGM1 AGM2 AGM3 AGM4 AGM5 AGM6 AGM7 AMVF "
    "AP41 ARBC ASV1 ASV2 AUR2 AURA AUV2 AV32 AVI1 AVI2 AVJ2 AYUV AZPR BLZ0 BT20 BW10 C210 "
    "CAVS CDV5 CDVC CDVH CHQX CJPG CLJR CLLC COL0 COL1 CRAM CSCD CUVC CYUV DAVC DCOD DIGI "
    "DIV1 DIV2 DIV3 DIV4 DIV5 DIV6 DM4V DMK2 DREX DUCK DV25 DV50 DVCS DVHD DVIS DVSD DVSL "
    "DVX3 DX50 DXGM DYM4 E130 EM2V EM4A EPHV FFDS FFV1 FFVH FICV FLV1 FLV4 FMP4 FMVC FPS1 "
    "FRWU FSV1 FVFW G264 G2M2 G2M3 G2M4 G2M5 GAVC GEOV GEOX GLV4 GMP4 GREY GTM4 GXVE H261 "
    "H264 HDX4 HDYC HFYU HYMT I09B I09L I0AB I0AL I0CB I0CL I0FB I0FL I263 I29B I29L I2AB "
    "I2AL I2CB I2CL I40A I410 I411 I420 I422 I42A I440 I444 I49B I49L I4AB I4AL I4CB I4CL "
    "I4FB I4FL IJLV IJPG IMM4 IMM5 INMC IPJ2 ISCC IV31 IV32 IV41 IV50 IYUV J420 J422 J440 "
    "J444 JPGL JR24 KGV1 KMVC L263 LAGS LJ2C LJ2K LJPG LM20 LMP2 LOCO LSCR LSVM M0G0 M101 "
    "M102 M263 M4CC M4S2 M4T3 M701 M702 M703 M704 M705 MAGY MJ2C MJLS MJPG MMES MMJP MNM4 "
    "MP41 MP42 MP43 MPG1 MPG2 MPG3 MPG4 MPGV MPNG MRLE MSA1 MSC2 MSCC MSS1 MSS2 MSVC MSZH "
    "MTS2 MTSJ MV30 MVDV MVHA MVJP MVXM MWSC NLC1 NV12 NV21 P422 PDVC PIM1 PIM2 PLV1 PM4V "
    "PNG1 PVEZ Q1.0 Q1.1 Q264 QIVG QMP4 QPEG RASC RGB2 RMP4 RSCC RT21 RTV1 RV15 RV16 RV24 "
    "RV32 RV40 SCPR SEDG SHQ0 SHQ1 SHQ2 SHQ3 SHQ4 SHQ5 SHQ7 SHQ9 SIPP SL25 SLDV SLIF SLMJ "
    "SM4V SMP4 SMV2 SN40 SNOW SP54 SPV1 SRGC T263 TDSC THEO TM20 TR20 TSC2 TSCC TSHD U263 "
    "UCOD ULDX ULH0 ULH2 ULH4 ULRA ULRG ULTI ULY0 ULY2 ULY4 UMH2 UMH4 UMP4 UMRA UMRG UMSV "
    "UMY2 UMY4 UQRA UQRG UQY0 UQY2 UYNV UYNY UYV1 UYVY V264 V422 VBLE VCR1 VCR2 VDTZ VIDM "
    "VIXL VMNC VMX1 VP30 VP40 VP50 VP60 VP61 VP62 VP6A VP6F VP70 VP71 VP80 VP90 VQC1 VQC2 "
    "VSM4 VSPX VSSH VX1K VYUY WAWV WCMV WHAM WMV1 WMV2 WMV3 WMVA WMVP WNV1 WV1F WVC1 WVP2 "
    "X263 X264 XMPG XTOR XVIX XXAN Y411 Y41B Y422 Y42B Y800 YLC0 YUNV YUV8 YUV9 YUVA YUY2 "
    "YUYV YV12 YV16 YV24 YVU9 YVYU ZECO ZJPG ZLIB ZMBV ZMP4 ZYGO DVR Y8 "
)
_SOUNDS = frozenset(name.upper() for name in _SOUND_ENTRIES)
_PICTURES = frozenset(name.upper() for name in _PICTURE_ENTRIES | _AVI_PICTURES) - _SOUNDS


def _is_sound(kind: bytes) -> bool:
    """A sample entry of sound, by its type, as ffmpeg tells: small letters
    or capitals alike, and a WAV's kind of sound as two letters and a number."""
    return kind.upper() in _SOUNDS or kind[:2] in (b"ms", b"TS")


def _is_pictures(kind: bytes) -> bool:
    return not _is_sound(kind) and kind.upper() in _PICTURES


# The most chunks a file's tracks may name between them for one of them to be
# blanked: four hours and a half of pictures at thirty a second with their
# sound, every sample in a chunk of its own (a camera's clip has a chunk a
# second or so). Each chunk named is looked at, so this, with the file's own
# size (`_blank_unplayed`), is what bounds the work, whatever the tables
# say. A clip of more with no such track keeps what stands between its samples.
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


# The boxes that say where samples stand, with how much each entry takes, and
# the boxes a player skips whole.
_WHERE = {b"stco": 4, b"co64": 8, b"trun": 0}
_SKIPPED = {b"free", b"skip", b"wide", b"uuid"}


def _hides_a_table(out: bytearray, kind: bytes, payload: int, stop: int) -> bool:
    """Whether a box about to be blanked is, or holds, a table of where
    samples stand: the format has none there, but ffmpeg reads one wherever
    it finds it, so what is about to go may be the only way to the video. By
    the table's name, a size before it and a count after it that fit: a
    cover picture holds those four letters by chance now and then, never
    with both."""
    if kind in _SKIPPED:
        return False
    if kind in _WHERE and _counts(out, kind, payload, stop):
        return True
    if stop - payload < 16:  # no room for one
        return False
    for name in _WHERE:
        at = out.find(name, payload + 4, stop)
        while at != -1:
            end = at - 4 + struct.unpack(">I", out[at - 4 : at])[0]
            if end <= stop and _counts(out, name, at + 4, end):
                return True
            at = out.find(name, at + 1, stop)
    return False


def _counts(out: bytearray, name: bytes, payload: int, stop: int) -> bool:
    """Whether a box of this name holds as many entries as it says, and any."""
    if stop - payload < 8:
        return False
    count = struct.unpack(">I", out[payload + 4 : payload + 8])[0]
    return 0 < count and payload + 8 + count * _WHERE[name] <= stop


_TABLE_ASTRAY = (
    "it says where its pictures or sound are in a part of the file that has to be blanked"
)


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
    handler that stays for its entries (`_is_pictures`) is a video's by
    the same entries."""
    if handler in (b"soun", b"auxv"):
        return
    try:
        for _entry in _boxes(out, payload + 8, stop):  # after version, flags and count
            pass
    except MetadataError:
        return
    for kind, _box, entry, entry_stop in _boxes(out, payload + 8, stop):
        video = handler == b"vide" or (_is_pictures(kind) if handler else kind in _VIDEO_ENTRIES)
        if video and entry_stop - entry >= _COMPRESSOR[1]:
            for first, last in (_VENDOR, _COMPRESSOR):
                out[entry + first : entry + last] = bytes(last - first)
        if video:
            # ffmpeg's MPEG-4 Part 2 encoder writes its name again into the
            # stream's setup (user data in the `esds` inside an `mp4v` entry).
            _blank_libavcodec(out, entry, entry_stop, kind == b"mp4v")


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
            if _hides_a_table(out, kind, payload, stop):
                raise MetadataError(_TABLE_ASTRAY)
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
    with memoryview(out) as view:  # never a copy of a table beside the table
        numbers.frombytes(view[start : start + count * numbers.itemsize])
    if sys.byteorder == "little":
        numbers.byteswap()
    return numbers


def _number(out: bytearray, at: int, stop: int) -> int:
    if at + 4 > stop:
        raise MetadataError("a track's sample table is cut short")
    return struct.unpack(">I", out[at : at + 4])[0]


class _SampleTable(NamedTuple):
    """A track's sample table as numbers (`_sample_table`)."""

    offsets: array  # where each chunk begins
    runs: array  # `stsc`'s, three numbers each
    constant: int  # the one size every sample has; 0: each has its own
    total: int  # how many samples there are
    sizes: array | None  # each one's, where they have their own
    by_frame: bool  # a player of sound may count it by the frame (`_frames`)
    frames: tuple[tuple[int, int], ...] = ()  # and then a chunk's size by those


_TWO_WAYS = (
    "it has a track that is neither pictures nor sound, and its tracks' tables can be read "
    "more than one way"
)


def _one_each(
    out: bytearray, start: int, end: int, *names: bytes | tuple[bytes, ...]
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
    for kind, _box, payload, stop in _boxes(out, start, end):
        at = which.get(kind)
        if at is None:
            continue
        if found[at] is not None:
            raise MetadataError(_TWO_WAYS)
        found[at] = kind, payload, stop
    return found


# What the second handler of a QuickTime track may be, the one in `minf`: how
# the file is reached, never what the track is.
_DATA_HANDLERS = {b"alis", b"url ", b"rsrc", b"cios", bytes(4)}


def _reads_one_way(out: bytearray, payload: int, stop: int) -> None:
    """MetadataError for a track (its `trak`'s payload) with two of a box
    that says what it is or where its samples are, on its way down to its
    sample table, or with a handler under `minf` that says it is something:
    ffmpeg goes by the last handler it meets, wherever it stands."""
    (media,) = _one_each(out, payload, stop, b"mdia")
    if media is None:
        return
    _handler_box, info = _one_each(out, *media[1:], b"hdlr", b"minf")
    if info is None:
        return
    second, _table = _one_each(out, *info[1:], b"hdlr", b"stbl")
    if second is not None and bytes(out[second[1] + 8 : second[1] + 12]) not in _DATA_HANDLERS:
        raise MetadataError(_TWO_WAYS)


def _sample_table(out: bytearray, start: int, end: int, room: list[int]) -> _SampleTable | None:
    """A track's sample table (the `stbl` box in [start, end)) as numbers;
    None for a track that plays nothing in this file. MetadataError for one
    that is missing a part, that has two of one, whose chunks aren't said to
    rise from the first with something in each (ffmpeg mends such a table as
    it sees fit), or that names more chunks than `room` has left: the chunks
    every track of the file may still name between them, which each table
    read here is taken from. The other tables are as large as their boxes at
    most, and only the runs of chunks are gone through one at a time."""
    _described, times, held, sized, placed = _one_each(
        out, start, end, b"stsd", b"stts", b"stsc", (b"stsz", b"stz2"), (b"stco", b"co64")
    )
    if placed is None:
        return None
    kind, payload, stop = placed
    count = _number(out, payload + 4, stop)
    room[0] -= count
    if room[0] < 0:
        raise MetadataError(
            "it has a track that is neither pictures nor sound, and its tracks name "
            "more chunks than a clip of its size has"
        )
    if not count:
        return None
    offsets = _table(out, payload + 8, count, stop, "I" if kind == b"stco" else "Q")
    if held is None or sized is None:
        raise MetadataError("a track's sample table is missing a part")
    _kind, payload, stop = held
    runs = _table(out, payload + 8, 3 * _number(out, payload + 4, stop), stop)
    begins = runs[0::3]
    if (
        not begins
        or begins[0] != 1
        or 0 in runs[1::3]
        or 0 in runs[2::3]
        or any(later <= run for run, later in zip(begins, begins[1:], strict=False))
    ):
        raise MetadataError("a track's sample table doesn't say what its chunks hold")
    kind, payload, stop = sized
    total = _number(out, payload + 8, stop)
    constant, sizes = 0, None
    if kind == b"stsz":
        constant = _number(out, payload + 4, stop)
        sizes = None if constant else _table(out, payload + 12, total, stop)
    else:
        width = out[payload + 7]
        if width not in (8, 16):
            raise MetadataError("a track's samples are sized in a way this can't follow")
        sizes = _table(out, payload + 12, total, stop, "B" if width == 8 else "H")
    lasting = array("I")
    if times is not None:
        _kind, payload, stop = times
        lasting = _table(out, payload + 8, 2 * _number(out, payload + 4, stop), stop)[1::2]
    by_frame = (
        constant == 1
        or (sizes is not None and max(sizes, default=0) <= 1)
        or (len(lasting) > 0 and lasting.count(1) == len(lasting))
    )
    return _SampleTable(offsets, runs, constant, total, sizes, by_frame)


def _chunks(table: _SampleTable) -> Iterator[tuple[int, int]]:
    """Where a track's samples stand in the file, by its sample table: each
    chunk's (first byte, one past its last), one at a time and in the
    table's order, a chunk of nothing among them. Never made a list of: a
    chunk is four bytes of its table, and its place in a list forty times
    that (a track of a million chunks took 145 MB). MetadataError for a
    table that names more samples than it has."""
    runs, constant, sizes, frames = table.runs, table.constant, table.sizes, table.frames
    run, sample, last = 0, 0, len(runs) - 3
    for chunk, offset in enumerate(table.offsets, 1):
        while run < last and runs[run + 3] <= chunk:
            run += 3
        samples = runs[run + 1]
        if sample + samples > table.total:
            raise MetadataError("a track's sample table names more samples than it has")
        size = samples * constant if sizes is None else sum(sizes[sample : sample + samples])
        for held, taken in frames:
            size = max(size, -(-samples // held) * taken)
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
            if _is_sound(kind) or _is_pictures(kind):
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


# Sound kept as it was taken, a number for each channel of each frame: how
# many bytes a number takes, 0 where the description's own bits say.
_BYTES_A_NUMBER = {
    b"raw ": 0, b"NONE": 0, b"twos": 0, b"sowt": 0, b"lpcm": 0, b"ipcm": 0, b"fpcm": 0,
    b"ulaw": 1, b"alaw": 1, b"in24": 3, b"in32": 4, b"fl32": 4, b"fl64": 8,
}  # fmt: skip
# Sound packed so many frames to so many bytes for each channel, whatever
# its description says (QuickTime's own kinds).
_PACKED = {b"MAC3": (6, 2), b"MAC6": (6, 1), b"ima4": (64, 34), b"agsm": (160, 33)}


def _frames(out: bytearray, handler: bytes, table: tuple[int, int]) -> tuple[tuple[int, int], ...]:
    """How large a track's sound may be by its description rather than its
    table: every (frames, the bytes they take together) that a player may go
    by. None for a track that no player takes for sound.

    QuickTime counts uncompressed sound by the frame, "1 a frame" in the
    table, and the frame's real size is in the sound's own description; and
    ffmpeg goes by the description whenever each sample is said to last one
    tick, whatever size the table gives it. The description has had three
    layouts, which players don't read alike. So each reading there is counts,
    and a chunk is as large as the largest makes it (`_chunks`): where the
    file is honest they agree. MetadataError where the description gives no
    size: asked for only of sound a player may count by the frame."""
    if handler == b"vide":
        return ()
    found: list[tuple[int, int]] = []
    sound = handler == b"soun"
    for kind, entry, stop in _sample_entries(out, table):
        if not sound and not _is_sound(kind):
            continue
        if stop - entry < 28:
            raise MetadataError(_CANT_TELL)
        ways: list[tuple[int, int]] = []
        version, channels, bits = struct.unpack(">H6xHH", out[entry + 8 : entry + 20])
        if version == 1 and stop - entry >= 44:
            held, taken = struct.unpack(">I4xI", out[entry + 28 : entry + 40])
            ways.append((max(1, held), taken))
        elif version == 2 and stop - entry >= 64:
            # Everything is in later fields, and the first ones hold set numbers.
            channels, bits, taken, held = struct.unpack(">I4xI4xII", out[entry + 40 : entry + 64])
            ways.append((max(1, held), taken))
        elif version:
            raise MetadataError(_CANT_TELL)
        if kind in _PACKED:
            held, taken = _PACKED[kind]
            ways.append((held, taken * channels))
        elif kind in _BYTES_A_NUMBER:
            ways.append((1, channels * (_BYTES_A_NUMBER[kind] or -(-bits // 8))))
        ways = [(held, taken) for held, taken in ways if taken]
        if not ways:
            raise MetadataError(_CANT_TELL)
        found += ways
    if sound and not found:
        raise MetadataError(_CANT_TELL)
    return tuple(found)


def _track_id(out: bytearray, start: int, end: int) -> int | None:
    header = _child(out, start, end, b"tkhd")
    if header is None:
        return None
    payload, stop = header
    at = payload + (20 if out[payload : payload + 1] == b"\x01" else 12)
    return _number(out, at, stop) if at + 4 <= stop else None


def _blank_unplayed(out: bytearray) -> None:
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
    can't be a picture's or a sound's by any reading is zeroed (`_played`),
    and a clip with a track to blank where that can't be shown (tables that
    don't add up or can be read two ways, a movie in fragments, a chunk
    shared with the video) is refused, never half done. One with no such
    track and tables like that is left as it is, but refused where a copy of
    the movie header stands in it.

    The work is bounded by the file's size, whatever its tables say: they
    are a stranger's too (a card's clip of 4 KB, zipped, named one stretch
    of 4 MB six thousand times and was twenty seconds being zeroed). The
    chunks all tracks name are counted against what a clip of this size can
    hold; those that play are joined as they are read, in the file's order,
    and what is between them is zeroed once."""
    kept: list[tuple[tuple[int, int], bytes]] = []  # the `stbl` of each track that stays
    going: list[tuple[int, int, int, tuple[int, int] | None]] = []  # box, payload, end, stbl
    tracks: list[tuple[int, int]] = []  # every track's payload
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
            tracks.append((payload, stop))
            handler, table = _handler_and_table(out, payload, stop)
            if not handler or handler in _SEEN_OR_HEARD or _seen_or_heard(out, table):
                if table:
                    kept.append((table, handler))
                if (refers := _child(out, payload, stop, b"tref")) is not None:
                    referring.append(refers)
                continue
            going.append((box, payload, stop, table))
            if (number := _track_id(out, payload, stop)) is not None:
                gone.add(number)
    try:
        if fragments:
            raise MetadataError(
                "it has a track that is neither pictures nor sound, in fragments this can't follow"
            )
        if not tracks:
            raise MetadataError("it has no track, so nothing says what its samples are")
        for payload, stop in tracks:
            _reads_one_way(out, payload, stop)
        # A chunk that holds anything takes at least a byte of an `mdat`, and
        # a real file's chunks stand there one after another, no two sharing
        # a byte: so its tracks never name more chunks between them than its
        # `mdat` boxes have bytes (a still and silent clip from ffmpeg, as
        # small as samples get, has near eight bytes a chunk). Nor more than
        # `_CHUNKS_MOST`.
        room = [min(_CHUNKS_MOST, sum(high - low for low, high in data))]
        begins, ends = _played(out, kept, room)
        lows = [low for low, _high in data]
        for _box, _payload, _stop, table in going:
            read = _sample_table(out, *table, room) if table else None
            for first, last in _chunks(read) if read else ():
                if last == first:
                    continue
                # Inside one `mdat`, and clear of all that plays.
                at = bisect_right(lows, first) - 1
                if at < 0 or last > data[at][1]:
                    raise MetadataError(_CANT_TELL)
                at = bisect_right(begins, last - 1) - 1
                if at >= 0 and ends[at] > first:
                    raise MetadataError(_CANT_TELL)
    except MetadataError:
        if going:
            raise
        if any(_MOVIE_HEADER.search(out, low, high) for low, high in data):
            raise MetadataError(
                "a copy of its movie header stands among its pictures, which can't be told apart"
            ) from None
        return
    for low, high in data:
        at = max(0, bisect_right(begins, low) - 1)
        while low < high:
            while at < len(begins) and ends[at] <= low:
                at += 1
            until = min(high, begins[at]) if at < len(begins) else high
            if until > low:
                out[low:until] = bytes(until - low)
            low = ends[at] if at < len(begins) else high
    for box, payload, stop, _stbl in going:
        _blank_box(out, box, payload, stop)
    for start, end in referring:
        for _kind, box, payload, stop in _boxes(out, start, end):
            if not gone.isdisjoint(_table(out, payload, (stop - payload) // 4, stop)):
                _blank_box(out, box, payload, stop)


# A movie header's first box, with the size it has in either version.
_MOVIE_HEADER = re.compile(rb"\0\0\0[\x6c\x78]mvhd")


def _played(
    out: bytearray, kept: list[tuple[tuple[int, int], bytes]], room: list[int]
) -> tuple[array, array]:
    """Where the tracks that stay (`stbl`, handler) play from: stretches of
    the file as two arrays, where each begins and where it ends, in order and
    joined where they touch, each chunk as large as any reading of its track
    makes it. MetadataError where that can't be told: samples whose keys are
    kept beside them (`saio`), found by places of their own, among them."""
    tables: list[Iterator[tuple[int, int]]] = []
    for table, handler in kept:
        if _child(out, *table, b"saio") is not None:
            raise MetadataError(_CANT_TELL)
        read = _sample_table(out, *table, room)
        if read is not None:
            tables.append(_in_order(_by_its_description(out, read, table, handler)))
    begins, ends = array("Q"), array("Q")
    for first, last in merge(*tables):
        if last == first:
            continue
        if begins and first <= ends[-1]:
            if last > ends[-1]:
                ends[-1] = last
        else:
            begins.append(first)
            ends.append(last)
    if kept and not begins:
        raise MetadataError("no picture or sound track in it says where its samples are")
    return begins, ends


def _in_order(read: _SampleTable) -> Iterator[tuple[int, int]]:
    """A track's chunks (`_chunks`) by where they begin. Nearly every table
    is in that order already, and is read as it is gone through; one that
    isn't has to be put in it."""
    offsets = read.offsets
    if all(map(le, offsets, islice(offsets, 1, None))):
        return _chunks(read)
    firsts, lasts = array("Q"), array("Q")
    for first, last in _chunks(read):
        firsts.append(first)
        lasts.append(last)
    return ((firsts[at], lasts[at]) for at in sorted(range(len(firsts)), key=firsts.__getitem__))


def _handler_and_table(
    out: bytearray, payload: int, stop: int
) -> tuple[bytes, tuple[int, int] | None]:
    """What a track (its `trak`'s payload) says it is, and where its sample
    table (`stbl`) stands."""
    media = _child(out, payload, stop, b"mdia")
    if media is None:
        return b"", None
    info = _child(out, *media, b"minf")
    return _handler(out, *media, b""), _child(out, *info, b"stbl") if info else None


def _by_its_description(
    out: bytearray, read: _SampleTable, table: tuple[int, int], handler: bytes
) -> _SampleTable:
    """`read`, a track that stays, with the sizes its sound may have by its
    description (`_frames`). MetadataError where a player may go by it and it
    gives none."""
    if read.by_frame:
        return read._replace(frames=_frames(out, handler, table))
    if read.constant:
        try:
            return read._replace(frames=_frames(out, handler, table))
        except MetadataError:
            pass  # each sample has a size and a length of its own: no player asks it
    return read


def _blanked_what_plays(data: bytes, out: bytearray) -> bool:
    """Whether a track of `out` (as blanked, of `data`) plays from a part of
    the file that was blanked: samples kept in a box that isn't `mdat` play
    all the same (a table's numbers are places in the file, whatever stands
    there), and any top-level box but the few a player needs is blanked.

    By where each chunk begins, and how far it reaches where its table can be
    read; and in a movie in fragments by where each run of samples does."""
    # Every top-level box, but for `mdat`, that isn't as it was; and those of
    # them that are no part of a movie's structure, which are zero now.
    begins, ends, structural = array("Q"), array("Q"), bytearray()
    was, now = memoryview(data), memoryview(out)
    for kind, _box, payload, stop in _boxes(data, 0, len(data)):
        if kind != b"mdat" and now[payload:stop] != was[payload:stop]:
            begins.append(payload)
            ends.append(stop)
            structural.append(kind in _STRUCTURAL)
    if not begins:
        return False

    def spoiled(first: int, last: int) -> bool:
        """[first, last) begins in a box that changed, or reaches into one
        that is zero now (one that runs on into the next header is a table
        that adds up badly, and nobody's pictures)."""
        at = bisect_right(begins, first) - 1
        if at >= 0 and first < ends[at]:
            return True
        at += 1
        while at < len(begins) and begins[at] < last:
            if not structural[at]:
                return True
            at += 1
        return False

    for top, box, payload, stop in _boxes(out, 0, len(out)):
        if top == b"moof":
            if any(spoiled(at, at + 1) for at in _runs_begin(out, box, payload, stop)):
                return True
        if top != b"moov":
            continue
        for kind, _box, trak, trak_stop in _boxes(out, payload, stop):
            if kind != b"trak":
                continue
            handler, table = _handler_and_table(out, trak, trak_stop)
            if table is None or not _may_play(out, handler, table):
                continue
            try:
                read = _sample_table(out, *table, [len(out)])
                if read is None:
                    continue
                read = _by_its_description(out, read, table, handler)
                low = min(read.offsets)
                if ends[-1] <= low or (begins[0] > max(read.offsets) and structural.count(0) == 0):
                    continue  # nothing that changed is near it: most clips
                if any(spoiled(first, last) for first, last in _chunks(read) if last > first):
                    return True
            except MetadataError:
                # A table that can't be followed: by each place it names.
                for kind, _box, places, places_stop in _boxes(out, *table):
                    if kind in (b"stco", b"co64"):
                        count = _number(out, places + 4, places_stop)
                        code = "I" if kind == b"stco" else "Q"
                        named = _table(out, places + 8, count, places_stop, code)
                        if any(spoiled(first, first + 1) for first in named):
                            return True
    return False


def _may_play(out: bytearray, handler: bytes, table: tuple[int, int]) -> bool:
    """Whether a track is pictures or sound, or can't be told from them."""
    try:
        return not handler or handler in _SEEN_OR_HEARD or _seen_or_heard(out, table)
    except MetadataError:
        return True


def _runs_begin(out: bytearray, box: int, payload: int, stop: int) -> Iterator[int]:
    """Where in the file the runs of samples of a fragment (a `moof` box at
    `box`) begin, those that say: from the place its track names (`tfhd`), or
    from the fragment's own beginning."""
    for kind, _box, traf, traf_stop in _boxes(out, payload, stop):
        if kind != b"traf":
            continue
        base = box
        for kind, _box, at, end in _boxes(out, traf, traf_stop):
            flags = int.from_bytes(out[at + 1 : at + 4], "big")
            if kind == b"tfhd" and flags & 1 and end - at >= 16:
                base = struct.unpack(">Q", out[at + 8 : at + 16])[0]
            elif kind == b"trun" and flags & 1 and end - at >= 12:
                yield max(0, base + struct.unpack(">i", out[at + 8 : at + 12])[0])


def _blank_encoder_text(out: bytearray, payload: int, stop: int, mpeg4: bool) -> None:
    """The encoder's settings, where it wrote them into the stream as text:
    each run from a known marker to its terminating NUL becomes spaces
    (never zeros, which could read as a start code), but for the name and
    version of an old x264 (`_X264_VERSION`). A run that isn't all printable text is
    left alone: it isn't the encoder's. And libavcodec's name with its
    version, wherever it stands whole (a decoder skips the fill it is written
    in), as spaces too; the bytes around it untouched."""
    for marker in _ENCODER_TEXT:
        at = out.find(marker, payload, stop)
        while at != -1:
            nul = out.find(b"\x00", at, min(stop, at + 4096))
            if nul == -1:
                break
            if all(32 <= byte < 127 for byte in out[at:nul]):
                version = _X264_VERSION.match(out, at, nul)
                old = version is not None and int(version[1][:6]) < _X264_SOUND
                begin = version.end() if version and old else at
                out[begin:nul] = b" " * (nul - begin)
            at = out.find(marker, nul, stop)
    _blank_libavcodec(out, payload, stop, mpeg4)


def _blank_libavcodec(out: bytearray, payload: int, stop: int, mpeg4: bool) -> None:
    """libavcodec's name with its version, wherever it stands whole in
    [payload, stop), as spaces (never zeros: they could read as a start
    code); the bytes around it untouched. `mpeg4`: the clip's pictures are
    MPEG-4 Part 2, whose decoder goes by some versions (`_MPEG4_BY_VERSION`)."""
    at = out.find(b"Lavc", payload, stop)
    while at != -1:
        name = _LIBAVCODEC.match(out, at, stop)
        end = name.end() if name else at + 4
        if name:
            version = tuple(int(number[:6]) for number in name.groups())
            first, last = _MPEG4_BY_VERSION
            if not (mpeg4 and first < version < last):
                out[at:end] = b" " * (end - at)
        at = out.find(b"Lavc", end, stop)


class TracksKept(MetadataError):
    """A clip in which what is neither pictures nor sound couldn't be told
    from them for certain (why, in its words): its other tracks, or a copy of
    its movie header. Everything else of its hidden data was blanked:
    `cleaned` is the clip so, those as they came. For a caller that keeps the
    clip either way, which keeps that and says so."""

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
    `TracksKept` when all of it was but what stands among its pictures and
    sound, which couldn't be told from them for certain."""
    if not is_mp4(data):
        raise MetadataError("it isn't an MP4 video")
    out = bytearray(data)
    boxes, movie = 0, False
    mpeg4 = b"mp4v" in data
    for kind, *_ in _boxes(out, 0, len(out)):
        boxes += 1
        if boxes > _TOP_BOXES_MOST:
            raise MetadataError("it is made of more boxes than any video is")
        movie = movie or kind == b"moov"
    if not movie:
        raise MetadataError("the video has no movie header")
    kept: str | None = None
    try:
        _blank_unplayed(out)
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
            _blank_encoder_text(out, payload, stop, mpeg4)
        elif kind in _STRUCTURAL and kind in _CHILDREN:
            _walk(out, payload, stop, kind)
        elif kind not in _STRUCTURAL:
            # Metadata, padding, and anything else no player needs.
            if _hides_a_table(out, kind, payload, stop):
                raise MetadataError(_TABLE_ASTRAY)
            _blank_box(out, box, payload, stop)
    if _blanked_what_plays(data, out):
        raise MetadataError(
            "its pictures or sound are kept in a part of the file that has to be blanked"
        )
    if kept is not None:
        raise TracksKept(kept, bytes(out))
    return bytes(out)
