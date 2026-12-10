#!/usr/bin/env bash
# The tor files a release carries for good, when it is the release tools.sh's
# TOR_FALLBACK_URL names (the one that first brought this tor):
#
#   packaging/appimage/tor-release-files.sh <tag> <folder>
#
# deb.torproject.org keeps only the current tor. Once it has moved on, a build
# of an older tag takes the package from that release, and THIRD-PARTY-NOTICES.md
# says the Debian source's .dsc and .diff.gz are there too. A published release
# can't be added to, so release.yml puts the three into the draft. This writes
# them into <folder> under the names GitHub keeps (no "~" or "+"), each checked
# against its pin; for any other tag it writes nothing. Network:
# deb.torproject.org, over https, for what the build's cache doesn't hold.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=packaging/appimage/tools.sh
source "$HERE/tools.sh"
tag="${1:?the tag}"
folder="${2:?the folder}"

case "$TOR_FALLBACK_URL" in
    */releases/download/"$tag"/*) ;;
    *)
        echo "tor's package falls back on another release than $tag: nothing to attach"
        exit 0
        ;;
esac
if [ "${TOR_DEB//[~+]/.}" != "${TOR_FALLBACK_URL##*/}" ]; then
    echo "TOR_FALLBACK_URL doesn't name $TOR_DEB as GitHub keeps it" >&2
    exit 1
fi

pool="${TOR_URL%/*}"
mkdir -p "$folder"
for pin in "$TOR_DEB $TOR_SHA256" "$TOR_DSC $TOR_DSC_SHA256" "$TOR_DIFF $TOR_DIFF_SHA256"; do
    read -r file sum <<< "$pin"
    asset="$folder/${file//[~+]/.}"
    if [ -f "$CACHE/debs/$file" ]; then
        cp "$CACHE/debs/$file" "$asset"
    fi
    fetch_any "$asset" "$sum" "$pool/$file"
    echo "$(basename "$asset")"
done
