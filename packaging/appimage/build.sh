#!/usr/bin/env bash
# Build SealedLore as a single-file AppImage: dist/SealedLore-<version>-x86_64.AppImage,
# its checksum beside it (….AppImage.sha256) and its zsync file (….AppImage.zsync,
# from which an AppImage updater fetches only the blocks that changed).
#
#   packaging/appimage/build.sh         build HEAD
#   packaging/appimage/build.sh check   build HEAD twice from scratch, each in a folder of
#                                       its own, and compare the two (see "check" below)
#
# DIST=dir puts the AppImage somewhere other than dist/; BUILD_DIR and CACHE_DIR
# move the working folder (build/appimage) and its downloads (its cache).
#
# Runs on any x86_64 Linux with bash, git, curl, tar, dpkg-deb, sha256sum,
# file, objdump (binutils) and ldd. Downloads (HTTPS only, every one checked
# against a pinned sum or hash) are cached in build/appimage/cache, so a
# rebuild after a code change is quick.
#
# The build is reproducible: the same commit gives the same bytes, on any
# machine, in any folder, so anyone can rebuild a release and compare its
# checksum with the published one. What makes it so:
#   - it builds the commit, not the working tree: HEAD's files as committed,
#     read from git's objects (uncommitted changes to tracked files stop the
#     build), and every timestamp inside is the commit's time
#     (SOURCE_DATE_EPOCH);
#   - every input is pinned by checksum: the Python base, the Debian
#     libraries, the tokenizer's data, uv, appimagetool and the AppImage
#     runtime (tools.sh), every
#     package by hash (requirements.lock, from requirements.in by lock.sh),
#     and the build backend (build-requirements.lock);
#   - nothing of the builder's machine gets in: no file owners, modes or
#     extended attributes, no pip or uv settings, no build-folder paths (pip
#     writes them into console scripts and direct_url.json; both go, and the
#     build fails if any path is left). Compiled .pyc files are hash-checked,
#     not dated, and compiled in one process with a fixed hash seed.
#
# What goes in:
#   - a relocatable CPython 3.12 built for glibc 2.28 (python-appimage). The
#     floor that matters is PySide6's: 6.10 and later are built for glibc 2.34,
#     so the result runs on Ubuntu 22.04 / Debian 12 / Fedora 35 / RHEL 9 and
#     newer. PySide6 6.9 would reach glibc 2.28, but it isn't what the tests
#     run against;
#   - SealedLore and its packages, at the versions this repo is tested with,
#     and PySide6-Essentials rather than PySide6: the add-ons are hundreds of
#     megabytes the app never imports. Of Essentials, only what the app loads
#     (trim_qt.py); of the packages, none only tokenizers' unused downloader
#     needs (lock.sh's NOT_SHIPPED);
#   - the X11 helper libraries Qt's xcb plugin needs and many systems lack,
#     taken from Debian 11 (built for glibc <= 2.17) rather than from whatever
#     machine runs this script — a host's copy can need a newer glibc than the
#     systems the AppImage is for (Ubuntu 24.04's libxcb-cursor needs 2.38);
#   - Tinfoil's V3 verifier: tinfoil 0.16.1 alone, by hash from
#     tinfoil-v3.lock, in usr/lib/tinfoil-v3, run in a process of its own on
#     the app's packages (providers/tinfoil_v3.py: it can't share one with the
#     tinfoil 0.15.0 NanoGPT's relay needs);
#   - tor, for phone access: the tor program of the Tor Project's own Ubuntu
#     22.04 package and the Ubuntu 22.04 packages of exactly the libraries it
#     loads, in usr/lib/tor, run only while phone access is on;
#   - the tokenizer's data file, so the first run on a new machine works offline;
#   - SealedLore's licence and the third-party notices (THIRD-PARTY-NOTICES.md,
#     with the licence texts in licenses/ and each Debian library's copyright
#     file) in usr/share/licenses/sealedlore. The build fails if a Python
#     package ships without a licence text (notices.py).
#
# Bumping the Python base, a Debian library, the runtime or tor: update the
# versions THIRD-PARTY-NOTICES.md names, and the texts in licenses/ if they
# changed. For tor, also the source the notices name (Tor's tarball and the
# Debian source package of that version), the libraries' packages, and
# BUNDLED_LIBRARIES in phone/torrc.py if what tor loads changes (the build
# takes exactly those and stops if tor loads any other);
# packaging/appimage/check-tor-debs.sh checks the pins against the signed
# indexes.
set -euo pipefail
umask 022

HERE="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=packaging/appimage/tools.sh
source "$HERE/tools.sh"
APPDIR="$BUILD/SealedLore.AppDir"
SRC="$BUILD/source"
DIST="${DIST:-$REPO/dist}"

case "${1:-build}" in
    build) ;;
    check)
        # Is the build reproducible here? HEAD built twice from scratch, each in a
        # folder of its own: the first with this cache, the second with none of its
        # package caches (pip's wheels are fetched again, uv builds SealedLore's own
        # anew), only the pinned downloads, each checked by its sum as it is used.
        # The same bytes, or it isn't. (As the author's DA apps' build-appimage.sh
        # check does.)
        WORK="$(mktemp -d)"
        trap 'rm -rf "$WORK"' EXIT
        BUILD_DIR="$WORK/a" CACHE_DIR="$CACHE" DIST="$WORK/a/dist" "$HERE/build.sh" build
        mkdir -p "$WORK/b/cache"
        find "$CACHE" -maxdepth 1 -type f ! -name '*.part' -exec cp {} "$WORK/b/cache/" \;
        if [ -d "$CACHE/debs" ]; then
            cp -r "$CACHE/debs" "$WORK/b/cache/debs"
        fi
        BUILD_DIR="$WORK/b" CACHE_DIR="$WORK/b/cache" DIST="$WORK/b/dist" "$HERE/build.sh" build
        a="$(cut -d' ' -f1 "$WORK"/a/dist/*.sha256)"
        b="$(cut -d' ' -f1 "$WORK"/b/dist/*.sha256)"
        mkdir -p "$DIST"
        if [ "$a" = "$b" ] && cmp -s "$WORK"/a/dist/*.zsync "$WORK"/b/dist/*.zsync; then
            cp "$WORK"/a/dist/* "$DIST/"
            echo "Reproducible: both builds are $a"
            exit 0
        fi
        rm -rf "$DIST/check-a" "$DIST/check-b"
        cp -r "$WORK/a/dist" "$DIST/check-a"
        cp -r "$WORK/b/dist" "$DIST/check-b"
        echo "NOT reproducible: $a vs $b (compare them with diffoscope: $DIST/check-a, $DIST/check-b)" >&2
        exit 1
        ;;
    *)
        echo "usage: $0 [build|check]" >&2
        exit 2
        ;;
esac

PYTHON_APPIMAGE="python3.12.15-cp312-cp312-manylinux_2_28_x86_64.AppImage"
PYTHON_URL="https://github.com/niess/python-appimage/releases/download/python3.12/$PYTHON_APPIMAGE"
PYTHON_SHA256="929ce69b45955bfc74af81fd65a65c3ad240593c99b3574466a94ebf0f987ebf"
# The tokenizer's data (engine/tokens.py DEFAULT_ENCODING), fetched as every
# other download is: tiktoken's own fetch is requests.get, which follows a
# redirect anywhere, plain http included. Its sum is the one tiktoken checks
# (tiktoken_ext/openai_public.py), and its name in the AppImage the one
# tiktoken caches it under (the sha1 of its address), so nothing inside differs.
TIKTOKEN_URL="https://openaipublic.blob.core.windows.net/encodings/o200k_base.tiktoken"
TIKTOKEN_SHA256="446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d"
DEBIAN_POOL="https://deb.debian.org/debian/pool/main"
DEBIAN_LIBS=(
    # path in the pool                                              sha256
    "x/xcb-util-cursor/libxcb-cursor0_0.1.1-4_amd64.deb             bab731cd0143303f77461dd0a03ad20807bd3d767d5d6af6a11ff99c3b7aeac3"
    "x/xcb-util-wm/libxcb-icccm4_0.4.1-1.1_amd64.deb                f323194cb04cd4e5ae064fafec39db6dcf8a431cbd65a0bc53fa6c359862d8ff"
    "x/xcb-util-image/libxcb-image0_0.4.0-1+b3_amd64.deb            36a381bb18c9f349a53457c66b3d1825631f3e50c4f6c12326cf05257302172d"
    "x/xcb-util-keysyms/libxcb-keysyms1_0.4.0-1+b2_amd64.deb        aed1436db9a3e63b10d00c4ed16248b5c82b5dd2963a83a761f406af65eb4b49"
    "x/xcb-util-renderutil/libxcb-render-util0_0.3.9-1+b1_amd64.deb be4b38a63e65c84e2f1322f044d05a9baa677e0f3dc68b742a0a109a3ff40ae9"
    "x/xcb-util/libxcb-util1_0.4.0-1+b1_amd64.deb                   4c48af51fb2ac1be0490067e7450aeda27bf6c6c395165de02199eee4835336f"
    # Qt calls only xkbcommon's 0.5-era API, all present in 1.0.3; bundling the
    # pair keeps xkbcommon-x11 matched to the xkbcommon it was built with.
    "libx/libxkbcommon/libxkbcommon0_1.0.3-2_amd64.deb              d74d0b9f0a6641b44c279644c7ac627fa7a9b92350b7c6ff37da94352885bcfc"
    "libx/libxkbcommon/libxkbcommon-x11-0_1.0.3-2_amd64.deb         c786f80d1a5405e96167ebbebdd7d100b356c0a3ae0f87fb6f65f05f2e723f72"
    # What xkbcommon-x11 needs of the X server's keyboard extension. Every
    # full X11 desktop has it, a minimal one doesn't: the AppImage catalog's
    # test (Ubuntu 22.04, Xvfb) and Ubuntu 26.04 forced onto X11 stopped at
    # the X11 check for it alone (Nov 8 2026).
    "libx/libxcb/libxcb-xkb1_1.14-3_amd64.deb                       91d9359576312d2d868114b49d4fddeb264542fe98d5dbb7bd0b7f61cec86562"
)

# The oldest glibc the AppImage runs on; anything inside needing more fails the build.
GLIBC_FLOOR="2.34"

log() { printf '\n==> %s\n' "$*"; }

log "Source: the commit"
if ! git -C "$REPO" diff --quiet HEAD --; then
    echo "uncommitted changes to tracked files: the build is of a commit, so commit" >&2
    echo "them (or stash them) first" >&2
    exit 1
fi
COMMIT="$(git -C "$REPO" rev-parse HEAD)"
SOURCE_DATE_EPOCH="$(git -C "$REPO" log -1 --format=%ct HEAD)"
export SOURCE_DATE_EPOCH
rm -rf "$SRC" "$APPDIR" "$BUILD/wheel"
mkdir -p "$SRC" "$CACHE" "$DIST"
# HEAD's files exactly as committed, from git's object store. git archive would
# pass each through this machine's git settings first (core.autocrlf, core.eol,
# the filters and ident its attributes name, tar.umask), and a verifier's own
# settings would change the AppImage, or stop it. Only plain files are taken:
# the tree has nothing else. (DA Assistant's build, d4153ff.)
git -C "$REPO" ls-tree -r -z HEAD | while IFS= read -r -d '' entry; do
    read -r fmode ftype oid <<<"${entry%%$'\t'*}"
    path="${entry#*$'\t'}"
    case "$fmode" in
        100644 | 100755) ;;
        *)
            echo "$path is a $ftype of mode $fmode, which the build does not take" >&2
            exit 1
            ;;
    esac
    mkdir -p "$SRC/$(dirname "$path")"
    git -C "$REPO" cat-file blob "$oid" >"$SRC/$path"
    chmod "${fmode#100}" "$SRC/$path"
done
VERSION="$(sed -n 's/^version = "\(.*\)"/\1/p' "$SRC/pyproject.toml" | head -1)"
OUTPUT="$DIST/SealedLore-$VERSION-x86_64.AppImage"
echo "$COMMIT, version $VERSION"

log "Python base"
fetch "$PYTHON_URL" "$CACHE/$PYTHON_APPIMAGE" "$PYTHON_SHA256"
chmod +x "$CACHE/$PYTHON_APPIMAGE"
# --appimage-extract needs no FUSE, so this works in containers too.
(cd "$BUILD" && rm -rf squashfs-root && "$CACHE/$PYTHON_APPIMAGE" --appimage-extract >/dev/null)
mv "$BUILD/squashfs-root" "$APPDIR"
# The extractor makes every folder 0700, whatever the base stores (0755) and
# whatever the umask. Packed by root (-all-root), those folders were root's
# alone: a launch through FUSE never checks, but one the kernel mounts does
# (firejail --appimage, the AppImage catalog's test), and an ordinary user
# couldn't reach AppRun ("Permission denied"). Every release to 3.1.0b2 had
# 76 such folders, the AppImage's root among them.
find "$APPDIR" -type d -exec chmod 755 {} +
# Its own launcher, desktop entry and icon give way to SealedLore's.
rm -f "$APPDIR"/AppRun "$APPDIR"/*.desktop "$APPDIR"/*.png "$APPDIR"/.DirIcon
rm -rf "$APPDIR/usr/share/applications" "$APPDIR/usr/share/metainfo" "$APPDIR/usr/share/icons"
PYTHON="$APPDIR/opt/python3.12/bin/python3.12"

log "SealedLore and its packages"
# No .pyc is written while building (they are compiled once, at the end), and
# nothing of this machine's Python or pip settings applies.
export PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 PYTHONHASHSEED=0
unset PYTHONHOME PYTHONPATH
BIN="$APPDIR/opt/python3.12/bin"
base_bin="$(ls "$BIN")"
PIP=("$PYTHON" -s -P -m pip install --quiet --isolated --disable-pip-version-check
     --no-warn-script-location --no-compile --no-deps --only-binary=:all:
     --cache-dir "$CACHE/pip")
# Every package, by hash; pip refuses anything the lock doesn't name.
"${PIP[@]}" --require-hashes -r "$SRC/packaging/appimage/requirements.lock"
# SealedLore itself, as a wheel built with the pinned backend. --no-deps: the
# project names PySide6 (the whole thing); Essentials is what it actually
# uses, installed above.
fetch_uv
"$UV" build --quiet --wheel --python "$PYTHON" --out-dir "$BUILD/wheel" \
    --build-constraints "$SRC/packaging/appimage/build-requirements.lock" --require-hashes "$SRC"
"${PIP[@]}" "$BUILD"/wheel/sealedlore-"$VERSION"-*.whl
"$PYTHON" -s -P -c "import sealedlore.gui.app, PySide6.QtWidgets, tiktoken, numpy, httpx, pydantic"
SITE="$("$PYTHON" -s -P -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')"
# --no-deps installs what the lock names and nothing it doesn't, so a package
# the lock leaves out (lock.sh's NOT_SHIPPED) is one nothing shipped may need:
# every package's requirements must be installed, at a version they accept,
# but for the two below.
"$PYTHON" -s -P - "$SITE" <<'REQUIRES'
import importlib.metadata as md
import re
import sys

from packaging.requirements import Requirement

# What a shipped package asks for that the AppImage holds otherwise, or never calls.
EXCUSED = {
    # The project names PySide6, all of it: Essentials and the add-ons' Qt
    # Multimedia are what it uses.
    ("sealedlore", "pyside6"),
    # Tokenizer.from_pretrained's downloader, which the app never calls:
    # providers/local_embeddings.py reads the tokenizer.json it fetched itself.
    ("tokenizers", "huggingface-hub"),
}


def normalise(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


dists = list(md.distributions(path=[sys.argv[1]]))
have = {normalise(d.metadata["Name"]): d.version for d in dists}
unmet = []
for dist in sorted(dists, key=lambda d: normalise(d.metadata["Name"])):
    name = normalise(dist.metadata["Name"])
    for text in dist.requires or []:
        wanted = Requirement(text)
        if wanted.marker and not wanted.marker.evaluate({"extra": ""}):
            continue
        need = normalise(wanted.name)
        if (name, need) in EXCUSED:
            continue
        if need not in have:
            unmet.append(f"{name} needs {wanted}, which isn't installed")
        elif not wanted.specifier.contains(have[need], prereleases=True):
            unmet.append(f"{name} needs {wanted}, and {need} is {have[need]}")
if unmet:
    sys.exit("\n".join(unmet) + "\n(lock.sh's NOT_SHIPPED leaves out something a package needs)")
REQUIRES
# pip writes the build folder's path into the console scripts it adds (their
# first line) and into direct_url.json, and each one's hash into the package's
# RECORD. AppRun runs `python -m`, so the scripts go; direct_url.json only
# says where the wheel was installed from. Their RECORD lines go with them:
# left in, the scripts' hashes still differed from one folder to another.
for script in "$BIN"/*; do
    name="$(basename "$script")"
    grep -qxF "$name" <<<"$base_bin" && continue
    rm -f "$script"
    sed -i "\\|^\\.\\./\\.\\./\\.\\./bin/$name,|d" "$SITE"/*.dist-info/RECORD
done
find "$SITE" -path '*.dist-info/direct_url.json' -delete
sed -i '/\/direct_url\.json,/d' "$SITE"/*.dist-info/RECORD

log "Tinfoil's V3 verifier (tinfoil 0.16.1, a folder of its own)"
# tinfoil 0.16.1 alone, by hash, where AppRun points the app (SEALEDLORE_TINFOIL_V3).
# Its requirements are the app's own packages, which its process runs on: each
# must be installed at a version it accepts, as for every shipped package.
TINFOIL_V3="$APPDIR/usr/lib/tinfoil-v3"
"${PIP[@]}" --require-hashes --target "$TINFOIL_V3" -r "$SRC/packaging/appimage/tinfoil-v3.lock"
find "$TINFOIL_V3" -path '*.dist-info/direct_url.json' -delete
sed -i '/\/direct_url\.json,/d' "$TINFOIL_V3"/*.dist-info/RECORD
"$PYTHON" -s -P - "$TINFOIL_V3" "$SITE" <<'TINFOIL_V3'
import importlib.metadata as md
import sys
from pathlib import Path

from packaging.requirements import Requirement

folder, site = Path(sys.argv[1]), sys.argv[2]
held = sorted(p.name for p in folder.iterdir())
if held != ["tinfoil", "tinfoil-0.16.1.dist-info"]:
    sys.exit(f"the V3 verifier's folder holds {held}, not tinfoil 0.16.1 alone")
have = {d.metadata["Name"].lower().replace("_", "-"): d.version for d in md.distributions(path=[site])}
(dist,) = md.distributions(path=[str(folder)])
for text in dist.requires or []:
    wanted = Requirement(text)
    if wanted.marker and not wanted.marker.evaluate({"extra": ""}):
        continue
    name = wanted.name.lower().replace("_", "-")
    if name not in have or not wanted.specifier.contains(have[name], prereleases=True):
        sys.exit(f"tinfoil 0.16.1 needs {wanted}; the app ships {name} {have.get(name)}")
print("tinfoil 0.16.1 alone, its requirements the app's")
TINFOIL_V3

log "Trimming what the app never loads"
QT="$SITE/PySide6"
# Of the add-ons, only video playback (gui/video_view.py): QtMultimedia, its
# FFmpeg plugin, and FFmpeg's libraries by the name they are loaded by (the
# wheel carries each three times over, as .so, .so.N and .so.N.x.y, since a
# wheel can't hold links). Everything else the add-ons put in is deleted, by
# the add-ons' own list of their files (less those Essentials installs too),
# and a file kept that isn't there
# stops the build. The add-ons' dist-info stays, for the notices.
"$PYTHON" -s -P - "$SITE" <<'ADDONS'
import csv
import re
import sys
from pathlib import Path

site = Path(sys.argv[1])
record = next(site.glob("pyside6_addons-*.dist-info")) / "RECORD"
# Files both wheels install (PySide6/__init__.py among them) are Essentials'.
essentials = {
    row[0]
    for row in csv.reader(
        (next(site.glob("pyside6_essentials-*.dist-info")) / "RECORD").read_text().splitlines()
    )
}
KEEP = [
    "PySide6/QtMultimedia.abi3.so",
    "PySide6/Qt/lib/libQt6Multimedia.so.6",
    "PySide6/Qt/plugins/multimedia/libffmpegmediaplugin.so",
    r"PySide6/Qt/lib/libQt6FFmpegStub-[a-z0-9-]+\.so\.\d+",
    r"PySide6/Qt/lib/lib(avcodec|avformat|avutil|swresample|swscale)\.so\.\d+",
]
keep = [re.compile(pattern.replace(".abi3", r"\.abi3") + "$") for pattern in KEEP]
kept, removed = set(), 0
for row in csv.reader(record.read_text().splitlines()):
    name = row[0]
    if ".dist-info/" in name or name in essentials:
        continue
    if any(pattern.fullmatch(name) for pattern in keep):
        kept.add(name)
        continue
    path = site / name
    if path.is_file():
        path.unlink()
        removed += 1
wanted = {"libQt6Multimedia", "libffmpegmediaplugin", "QtMultimedia.abi3", "libavcodec", "libavformat",
          "libavutil", "libswresample", "libswscale"}
found = {Path(name).name.split(".so")[0] for name in kept}
if not wanted <= found:
    sys.exit(f"the add-ons lack what video needs: {sorted(wanted - found)}")
print(f"kept {len(kept)} of the add-ons' files, removed {removed}")
ADDONS
find "$QT" -type d -empty -delete
# Qt's developer tools and headers: designer, linguist, the QML tooling, and
# the CMake files and headers bindings are built against.
rm -rf "$QT"/{include,typesystems,glue,scripts,examples,doc,lib/cmake} \
       "$QT"/{assistant,designer,linguist,lrelease,lupdate,qmlformat,qmllint,qmlls,balsam,balsamui,svgtoqml} \
       "$QT"/Qt/libexec "$SITE"/shiboken6/{include,lib/cmake}
# Of Essentials, only what the app loads (trim_qt.py says what that is): the
# bindings it imports, the plugins of the kinds a desktop window, the network
# and video load, and the libraries those need (3.5.0b1's 241 MB of PySide6
# to 136). It stops the build if anything kept needs a library that isn't there.
"$PYTHON" -s "$SRC/packaging/appimage/trim_qt.py" "$SITE"
find "$QT" "$SITE/shiboken6" -type d -empty -delete
# ONNX Runtime's model tools (transformer optimisers, quantisation, the
# converters): the app only runs a model (providers/local_embeddings.py), and
# importing onnxruntime loads none of them.
rm -rf "$SITE"/onnxruntime/{transformers,quantization,tools}
"$PYTHON" -s -P -m pip uninstall --quiet --yes pip setuptools wheel 2>/dev/null || true
# No package that exists to send telemetry ships, in the app's Python or the
# V3 verifier's folder (no_telemetry.DENIED_DISTRIBUTIONS, the same list
# tests/test_no_telemetry.py holds every lock to), checked with the module as
# this commit installed it: the build stops, naming them.
"$PYTHON" -I - "$SITE/sealedlore/no_telemetry.py" "$TINFOIL_V3" <<'TELEMETRY'
import importlib.metadata
import importlib.util
import sys

spec = importlib.util.spec_from_file_location("no_telemetry", sys.argv[1])
no_telemetry = importlib.util.module_from_spec(spec)
spec.loader.exec_module(no_telemetry)
names = [d.metadata["Name"] for d in importlib.metadata.distributions()]
names += [d.metadata["Name"] for d in importlib.metadata.distributions(path=sys.argv[2:])]
found = no_telemetry.denied(names)
if found:
    sys.exit("The AppImage would carry packages that send telemetry: " + ", ".join(found))
print(f"no package that sends telemetry among the {len(names)} shipped")
TELEMETRY
# Parts of the Python base the app never imports, with the libraries only they
# use: readline and gdbm are GPL, crypt's libxcrypt is LGPL, and Tk is the
# toolkit the app doesn't use. Fewer licences to carry, and ~8 MB less.
STDLIB="$APPDIR/opt/python3.12/lib/python3.12"
rm -f "$STDLIB"/lib-dynload/{readline,_gdbm,_dbm,_crypt,_curses,_curses_panel,_tkinter}.cpython-*.so
rm -f "$APPDIR"/usr/lib/{libreadline,libgdbm,libgdbm_compat,libcrypt,libncursesw,libpanelw,libtinfo,libtcl8.6,libtk8.6,libXft,libXrender}.so*
rm -rf "$APPDIR/usr/share/tcltk" "$STDLIB"/{tkinter,idlelib,turtledemo,turtle.py}
# The base's usr/bin links to pip, gone now.
find "$APPDIR/usr/bin" -xtype l -delete
find "$APPDIR" -name "__pycache__" -type d -prune -exec rm -rf {} +
# Every Python file, the standard library and the packages with SealedLore's
# own: the AppImage is mounted read-only, so what isn't compiled here is
# compiled again at every launch and never kept (with only SealedLore's
# compiled, that was more than half the time the imports took).
# Hash-checked rather than dated, named without the build folder (-s), and in
# this one process: marshal's output can depend on what the process compiled
# before, so parallel workers (-j) would make it vary. compileall takes each
# folder's files in sorted order.
"$PYTHON" -s -P -m compileall -q --invalidation-mode checked-hash -s "$APPDIR" "$STDLIB" \
    "$TINFOIL_V3" >/dev/null
# None left out (a file that doesn't compile stops the build above), and none
# without its source: Python runs the compiled file, so one with no source
# beside it to be checked against is code nobody can read.
uncompiled="$("$PYTHON" -s -P - "$APPDIR" <<'CHECK'
import sys
from importlib.util import cache_from_source
from pathlib import Path

root = Path(sys.argv[1])
sources = {path for path in root.rglob("*.py") if path.is_file()}
compiled = {path for path in root.rglob("*.pyc")}
expected = {Path(cache_from_source(str(path))) for path in sources}
for path in sorted(expected - compiled):
    print(f"not compiled: {path.relative_to(root)}")
for path in sorted(compiled - expected):
    print(f"compiled, with no source: {path.relative_to(root)}")
CHECK
)"
if [ -n "$uncompiled" ]; then
    echo "$uncompiled" >&2
    exit 1
fi

log "X11 helper libraries (Debian 11)"
# Their own folder, the only one AppRun puts on LD_LIBRARY_PATH. usr/lib holds
# the Python base's libraries (an old liblzma, libtinfo, OpenSSL 1.1), which
# Python finds through its RUNPATH; exported, they would override the system's
# copies for everything Qt loads, libsystemd included.
X11LIB="$APPDIR/usr/lib/x11"
LICENCES="$APPDIR/usr/share/licenses/sealedlore"
mkdir -p "$X11LIB" "$CACHE/debs"
for entry in "${DEBIAN_LIBS[@]}"; do
    read -r path sum <<<"$entry"
    deb="$CACHE/debs/$(basename "$path")"
    fetch "$DEBIAN_POOL/$path" "$deb" "$sum"
    rm -rf "$CACHE/debs/x" && dpkg-deb -x "$deb" "$CACHE/debs/x"
    cp -a "$CACHE"/debs/x/usr/lib/x86_64-linux-gnu/*.so.* "$X11LIB/"
    # Their MIT/X11 licences ask for the notice to go with every copy.
    pkg="$(basename "$path" | cut -d_ -f1)"
    install -D -m 644 "$CACHE/debs/x/usr/share/doc/$pkg/copyright" "$LICENCES/debian/$pkg/copyright"
done
rm -rf "$CACHE/debs/x"

log "Tor, for phone access (tor $TOR_VERSION, the Tor Project's Ubuntu 22.04 package)"
# tor and exactly the libraries it loads (BUNDLED_LIBRARIES: every one but
# glibc's), from the Ubuntu 22.04 packages tools.sh pins. tor has no RUNPATH, so
# it finds them through LD_LIBRARY_PATH, which the app sets to this folder for
# tor alone (phone/torrc.py tor_environment). In a folder of their own, never
# usr/lib or usr/lib/x11: this OpenSSL 3 and libsystemd must not stand in for
# anything else's. Only the program: no service, configuration or geoip files
# (an onion service needs none).
TORDIR="$APPDIR/usr/lib/tor"
read -r -a TOR_LIBS <<<"$("$PYTHON" -s -P -c \
    'from sealedlore.phone.torrc import BUNDLED_LIBRARIES; print(*BUNDLED_LIBRARIES)')"
rm -rf "$CACHE/tor-x" && mkdir -p "$CACHE/tor-x" "$CACHE/debs" "$TORDIR" "$LICENCES/tor"
fetch_any "$CACHE/debs/$TOR_DEB" "$TOR_SHA256" "$TOR_URL" "$TOR_FALLBACK_URL"
dpkg-deb -x "$CACHE/debs/$TOR_DEB" "$CACHE/tor-x"
install -m 755 "$CACHE/tor-x/usr/bin/tor" "$TORDIR/tor"
install -D -m 644 "$CACHE/tor-x/usr/share/doc/tor/copyright" "$LICENCES/tor/tor/copyright"
for entry in "${TOR_LIBRARY_DEBS[@]}"; do
    read -r file sum <<<"$entry"
    fetch "$UBUNTU_FILES/${file//\~/%7E}" "$CACHE/debs/$file" "$sum"
    rm -rf "$CACHE/tor-x/lib" && mkdir -p "$CACHE/tor-x/lib"
    dpkg-deb -x "$CACHE/debs/$file" "$CACHE/tor-x/lib"
    pkg="${file%%_*}"
    # Each package's Debian copyright file, its licence (the texts it names in
    # /usr/share/common-licenses are in texts/).
    install -D -m 644 "$CACHE/tor-x/lib/usr/share/doc/$pkg/copyright" "$LICENCES/tor/$pkg/copyright"
    for lib in "${TOR_LIBS[@]}"; do
        for dir in lib/x86_64-linux-gnu usr/lib/x86_64-linux-gnu; do
            if [ -e "$CACHE/tor-x/lib/$dir/$lib" ]; then
                install -m 644 "$(readlink -f "$CACHE/tor-x/lib/$dir/$lib")" "$TORDIR/$lib"
            fi
        done
    done
done
for lib in "${TOR_LIBS[@]}"; do
    [ -f "$TORDIR/$lib" ] || { echo "no package brought $lib for tor" >&2; exit 1; }
done
rm -rf "$CACHE/tor-x"

log "Tokenizer data"
TIKTOKEN_DIR="$APPDIR/usr/share/sealedlore/tiktoken"
fetch "$TIKTOKEN_URL" "$CACHE/o200k_base.tiktoken" "$TIKTOKEN_SHA256"
install -D -m 644 "$CACHE/o200k_base.tiktoken" \
    "$TIKTOKEN_DIR/$(printf '%s' "$TIKTOKEN_URL" | sha1sum | cut -d' ' -f1)"
# tiktoken finds it there, and fetches nothing: any request would go to a
# proxy that isn't there, and fail the build.
HTTPS_PROXY=http://127.0.0.1:9 HTTP_PROXY=http://127.0.0.1:9 NO_PROXY= \
    TIKTOKEN_CACHE_DIR="$TIKTOKEN_DIR" "$PYTHON" -s -P -c \
    "from sealedlore.engine.tokens import DEFAULT_ENCODING; import tiktoken; tiktoken.get_encoding(DEFAULT_ENCODING)"
if [ "$(find "$TIKTOKEN_DIR" -type f | wc -l)" != 1 ]; then
    echo "tiktoken wrote a file of its own beside the pinned one:" >&2
    ls -l "$TIKTOKEN_DIR" >&2
    exit 1
fi

log "Licences and third-party notices"
install -m 644 "$SRC/LICENSE" "$LICENCES/LICENSE"
mkdir -p "$LICENCES/texts"
install -m 644 "$SRC"/packaging/appimage/licenses/*.txt "$LICENCES/texts/"
"$PYTHON" -s "$SRC/packaging/appimage/notices.py" \
    "$SRC/packaging/appimage/THIRD-PARTY-NOTICES.md" "$LICENCES/THIRD-PARTY-NOTICES.md"

log "Sample stories and the plot format guide"
mkdir -p "$APPDIR/usr/share/sealedlore/samples"
cp "$SRC"/SampleStories/*.md "$APPDIR/usr/share/sealedlore/samples/"
# The pictures the samples' cards name (`- picture:`), in the folder beside them.
if [ -d "$SRC/SampleStories/pictures" ]; then
    cp -r "$SRC/SampleStories/pictures" "$APPDIR/usr/share/sealedlore/samples/"
fi

log "Launcher, desktop entry, icon"
install -m 755 "$SRC/packaging/appimage/AppRun" "$APPDIR/AppRun"
cp "$SRC/packaging/sealedlore.svg" "$APPDIR/sealedlore.svg"
ln -sf sealedlore.svg "$APPDIR/.DirIcon"
mkdir -p "$APPDIR/usr/share/icons/hicolor/scalable/apps"
cp "$SRC/packaging/sealedlore.svg" "$APPDIR/usr/share/icons/hicolor/scalable/apps/sealedlore.svg"
# The repo's entry, minus its template comments, with the AppImage's own
# launcher and an icon. Integration tools rewrite Exec to the AppImage's path.
grep -v '^#' "$SRC/sealedlore.desktop" \
    | sed 's|^Exec=.*|Exec=sealedlore|' > "$APPDIR/sealedlore.desktop"
# What AppImage managers (Gear Lever, AppImageLauncher, Shelly) read as the
# version: the key in the embedded desktop entry.
echo "X-AppImage-Version=$VERSION" >> "$APPDIR/sealedlore.desktop"

log "Checking the result"
# Everything inside readable by whoever runs it, whoever mounts it: every
# folder 755, every file 644 or 755 (see the Python base's step).
modes="$(find "$APPDIR" \( \( -type d ! -perm 755 \) -o \( -type f ! -perm 644 ! -perm 755 \) \) \
    -printf '%m /%P\n' | head -20)"
if [ -n "$modes" ]; then
    echo "not readable by everyone (folders must be 755, files 644 or 755):" >&2
    echo "$modes" >&2
    exit 1
fi
# Every ELF inside must run on the glibc floor.
floor="$(find "$APPDIR" -type f \( -name '*.so*' -o -perm -u+x \) -exec sh -c \
    'file -b "$1" | grep -q ELF && objdump -T "$1" 2>/dev/null' _ {} \; \
    | grep -o 'GLIBC_[0-9][0-9.]*' | sed 's/GLIBC_//' | sort -uV | tail -1)"
echo "highest glibc symbol needed: $floor"
if [ "$(printf '%s\n%s\n' "$floor" "$GLIBC_FLOOR" | sort -V | tail -1)" != "$GLIBC_FLOOR" ]; then
    echo "something inside needs glibc $floor, above the $GLIBC_FLOOR floor" >&2
    exit 1
fi
# The xcb plugin's libraries must all resolve from the AppImage or the core X
# libraries every X11 desktop has.
missing="$(LD_LIBRARY_PATH="$X11LIB" ldd "$QT/Qt/plugins/platforms/libqxcb.so" | grep 'not found' || true)"
if [ -n "$missing" ]; then
    echo "the xcb plugin can't resolve: $missing" >&2
    exit 1
fi

# What was trimmed must not be missed: the app still imports, and nothing left
# in the Python base needs a library that went.
"$PYTHON" -s -P -c "import sealedlore.gui.app, ssl, hashlib, sqlite3, lzma, bz2, ctypes, dbm"
# Video: QtMultimedia loads, and its FFmpeg plugin resolves (from the
# AppImage, or libraries every desktop with sound has: libpulse, X11). QtTest
# is what the lab walk drives the window with.
"$PYTHON" -s -P -c "import PySide6.QtMultimedia, PySide6.QtTest"
missing="$(LD_LIBRARY_PATH="$X11LIB" ldd "$QT/Qt/plugins/multimedia/libffmpegmediaplugin.so" \
    | grep 'not found' || true)"
if [ -n "$missing" ]; then
    echo "the FFmpeg plugin can't resolve: $missing" >&2
    exit 1
fi
# The built-in embeddings load and run as the app loads them, with neither the
# hub nor onnxruntime's tools: local_embeddings._model reads a tokenizer file
# (a small one made here) and opens an ONNX session on the CPU (onnxruntime's
# own sample model in the model's place), and both then run.
EMBED="$BUILD/embeddings-check"
rm -rf "$EMBED" && mkdir -p "$EMBED"
"$PYTHON" -s -P - "$EMBED" <<'EMBEDDINGS'
import sys
from pathlib import Path

import numpy
import onnxruntime.datasets
from tokenizers import Tokenizer, models, pre_tokenizers

from sealedlore.providers import local_embeddings

folder = Path(sys.argv[1])
made = Tokenizer(models.WordLevel({"[UNK]": 0, "the": 1, "farmhouse": 2}, unk_token="[UNK]"))
made.pre_tokenizer = pre_tokenizers.Whitespace()
made.save(str(folder / "tokenizer.json"))
sample = Path(onnxruntime.datasets.get_example("mul_1.onnx"))
(folder / "model_int8.onnx").write_bytes(sample.read_bytes())
tokenizer, session = local_embeddings._model(folder)
ids = [e.ids for e in tokenizer.encode_batch(["the farmhouse", "snow"])]
x = numpy.arange(1, 7, dtype=numpy.float32).reshape(3, 2)
(y,) = session.run(None, {"X": x})
if ids != [[1, 2], [0]] or not numpy.array_equal(y, x * x):
    sys.exit(f"the built-in embeddings' runtime gave {ids} and {y.tolist()}")
print(f"onnxruntime {onnxruntime.__version__} on {session.get_providers()}, its tokenizer read")
EMBEDDINGS
rm -rf "$EMBED"
# Tinfoil's V3 verifier runs as the app runs it, from the AppImage's own folder
# and Python, and verifies the recorded document as of when it was received;
# its post-quantum key loads with the bundled cryptography; and the relay's
# SDK is still tinfoil 0.15.0.
"$PYTHON" -s -P - "$TINFOIL_V3" "$SRC/tests/data/tinfoil" <<'V3CHECK'
import datetime as dt
import importlib.metadata as md
import json
import sys
from pathlib import Path

from sealedlore.providers import tinfoil_v3

folder, data = Path(sys.argv[1]), Path(sys.argv[2])
record = json.loads((data / "v3_capture.json").read_text(encoding="utf-8"))
facts = tinfoil_v3.verify(
    (data / "v3_document.json").read_bytes(),
    bytes.fromhex(record["nonce"]),
    folder,
    at=dt.datetime.fromisoformat(record["received_at"]),
)
key, suite = tinfoil_v3.sealing_key(facts)
if suite != tinfoil_v3.MLKEM768_X25519:
    sys.exit(f"the recorded document's key seals with {suite}, not post-quantum")
if md.version("tinfoil") != "0.15.0":
    sys.exit(f"the app's own tinfoil is {md.version('tinfoil')}, not the relay's 0.15.0")
print(f"V3 verifier: {facts.code_tag} on {facts.hardware}, sealed {suite}")
V3CHECK
# Phone access: QtNetwork (in Essentials) and what it loads on first use; and
# the bundled tor, run with the environment the app gives it (from one holding
# AppRun's library path, which tor must not inherit), says it is the version
# pinned and finds its libraries in its own folder, never the system's.
"$PYTHON" -s -P -c "import PySide6.QtNetwork, sealedlore.gui.phone_server, sealedlore.gui.tor_service"
"$PYTHON" -s -P - "$TORDIR/tor" "$TOR_VERSION" <<'TOR'
import re
import subprocess
import sys
from pathlib import Path

from sealedlore.phone.torrc import BUNDLED_LIBRARIES, tor_environment

tor, version = Path(sys.argv[1]), sys.argv[2]
env = tor_environment(tor, {"HOME": "/nonexistent", "PATH": "/usr/bin:/bin", "LD_LIBRARY_PATH": "/x11"})
if env.get("LD_LIBRARY_PATH") != str(tor.parent):
    sys.exit(f"the app wouldn't give tor its own libraries: {env}")
said = subprocess.run([tor, "--version"], env=env, capture_output=True, text=True, check=True).stdout
if not re.match(rf"Tor version {re.escape(version)}[ .]", said):
    sys.exit(f"the bundled tor says {said!r}, not version {version}")
if "GNU General Public License" not in said:
    sys.exit(f"the bundled tor isn't the --enable-gpl build the notices say: {said!r}")
modules = subprocess.run([tor, "--list-modules"], env=env, capture_output=True, text=True, check=True).stdout
if "pow: yes" not in modules.splitlines():
    sys.exit(f"the bundled tor has no onion-service proof-of-work defence: {modules!r}")
# Every library it loads is its own, but glibc's (the system's, as every program's).
GLIBC = {"linux-vdso.so.1", "libc.so.6", "libm.so.6", "libdl.so.2", "libpthread.so.0", "librt.so.1"}
links = subprocess.run(["ldd", tor], env=env, capture_output=True, text=True, check=True).stdout
loaded = set()
for line in links.splitlines():
    name, _, found = line.strip().partition(" => ")
    name = name.split(" ")[0]
    if "not found" in found:
        sys.exit(f"tor can't resolve {name}")
    if name.startswith("/") or name in GLIBC:
        continue
    loaded.add(name)
    if not found.startswith(f"{tor.parent}/"):
        sys.exit(f"tor would load {name} from {found}, not its own folder")
if loaded != set(BUNDLED_LIBRARIES):
    sys.exit(f"tor loads {sorted(loaded)}, BUNDLED_LIBRARIES says {sorted(BUNDLED_LIBRARIES)}")
print(said.splitlines()[0], "with pow, its", len(loaded), "libraries its own")
TOR
missing="$(find "$APPDIR/usr/lib" "$STDLIB/lib-dynload" -maxdepth 1 -name '*.so*' -type f \
    -exec ldd {} \; 2>/dev/null | grep 'not found' || true)"
if [ -n "$missing" ]; then
    echo "the Python base can't resolve: $missing" >&2
    exit 1
fi

# Nothing inside may name the folder it was built in, or the checkout: that is
# the builder's machine showing through, and a rebuild elsewhere would differ.
leaks="$(grep -rlF -e "$REPO" -e "$BUILD" "$APPDIR" || true)"
if [ -n "$leaks" ]; then
    echo "files carry the build folder's path ($REPO or $BUILD):" >&2
    echo "$leaks" >&2
    exit 1
fi

log "Packing"
TOOL="$CACHE/appimagetool-$APPIMAGETOOL_VERSION-x86_64.AppImage"
RUNTIME="$CACHE/runtime-$RUNTIME_VERSION-x86_64"
fetch "$APPIMAGETOOL_URL" "$TOOL" "$APPIMAGETOOL_SHA256"
fetch "$RUNTIME_URL" "$RUNTIME" "$RUNTIME_SHA256"
chmod +x "$TOOL"
# Every file dated to the commit (mksquashfs also reads SOURCE_DATE_EPOCH, and
# refuses its own time options beside it), owned by root, without extended
# attributes.
find "$APPDIR" -exec touch -h -d "@$SOURCE_DATE_EPOCH" {} +
rm -f "$OUTPUT" "$OUTPUT.sha256" "$OUTPUT.zsync"
# Update information, in the runtime's .upd_info section, where AppImageUpdate,
# Gear Lever and AppImageLauncher look for it: the latest GitHub release's
# .zsync, from which they fetch only the blocks that changed. Reading it is
# theirs to do, when the user asks; SealedLore itself never looks for updates.
UPDATE_INFO="gh-releases-zsync|DigitalArchon|SealedLore|latest|SealedLore-*-x86_64.AppImage.zsync"
NAME="$(basename "$OUTPUT")"
# appimagetool writes its .zsync into the folder it runs in, so it runs in the
# AppImage's, with every path made absolute first.
OUT_DIR="$(cd "$(dirname "$OUTPUT")" && pwd)"
APPDIR_PATH="$(cd "$APPDIR" && pwd)"
TOOL_PATH="$(cd "$(dirname "$TOOL")" && pwd)/$(basename "$TOOL")"
RUNTIME_PATH="$(cd "$(dirname "$RUNTIME")" && pwd)/$(basename "$RUNTIME")"
(cd "$OUT_DIR" && ARCH=x86_64 VERSION="$VERSION" APPIMAGE_EXTRACT_AND_RUN=1 "$TOOL_PATH" \
    --no-appstream --runtime-file "$RUNTIME_PATH" -u "$UPDATE_INFO" \
    --mksquashfs-opt -all-root --mksquashfs-opt -no-xattrs \
    "$APPDIR_PATH" "$NAME" >/dev/null)
# That .zsync is dated with the moment appimagetool wrote the AppImage
# (zsyncmake reads the file's time), so it is made again from the AppImage
# dated to the commit, with appimagetool's own zsyncmake (static, so the same
# on any machine; it writes the time in UTC): the same bytes on every build.
ZSYNC_TOOL="$BUILD/appimagetool"
rm -rf "$ZSYNC_TOOL"
mkdir -p "$ZSYNC_TOOL"
(cd "$ZSYNC_TOOL" && "$TOOL_PATH" --appimage-extract usr/bin/zsyncmake >/dev/null)
touch -d "@$SOURCE_DATE_EPOCH" "$OUTPUT"
(cd "$OUT_DIR" && rm -f "$NAME.zsync" &&
    "$ZSYNC_TOOL/squashfs-root/usr/bin/zsyncmake" -u "$NAME" -o "$NAME.zsync" "$NAME" >/dev/null)
(cd "$OUT_DIR" && sha256sum "$NAME" >"$NAME.sha256")
echo
echo "Built $OUTPUT ($(du -h "$OUTPUT" | cut -f1)) from $COMMIT"
cat "$OUTPUT.sha256"
