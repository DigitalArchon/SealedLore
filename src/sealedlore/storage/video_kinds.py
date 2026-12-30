"""What a video's track is, by the names it gives: its handler's type, and
the types of the entries that describe its samples. Pictures, sound, or
neither (subtitles, a timecode, where a camera was): `storage.video_meta`
blanks the last, so a name missing here costs a track its pictures."""

from __future__ import annotations


def _named(names: str) -> frozenset[bytes]:
    """Sample entry types from their names: four bytes each, a name of
    three ending in a space (`raw ` is written "raw")."""
    return frozenset(name.ljust(4).encode("ascii") for name in names.split())


# A track's handler types for pictures and for sound (`auxv`: a video's
# alpha or depth, pictures too). A track of any other kind, or that names no
# handler at all, is blanked with its samples unless its sample entries are
# for pictures or sound all the same.
SEEN_OR_HEARD = {b"vide", b"auxv", b"soun"}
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
    _named(
        "avc1 avc2 avc3 avc4 hvc1 hev1 vvc1 vvi1 mp4v vp08 vp09 av01 encv dvh1 dvhe dvav dva1 "
        "dav1 s263 mjp2 "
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


def is_sound(kind: bytes) -> bool:
    """A sample entry of sound, by its type, as ffmpeg tells: small letters
    or capitals alike, and a WAV's kind of sound as two letters and a number."""
    return kind.upper() in _SOUNDS or kind[:2] in (b"ms", b"TS")


def is_pictures(kind: bytes) -> bool:
    return not is_sound(kind) and kind.upper() in _PICTURES
