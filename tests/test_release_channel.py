"""What a release points its users at: the manual of their own version, and
updates from stable releases only."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_help_opens_the_manual_of_the_version_running():
    """Help → User manual opened master's manual, which describes features a
    release doesn't have from the first commit after it."""
    from sealedlore.gui.main_window import manual_url

    base = "https://github.com/DigitalArchon/SealedLore/blob/"
    assert manual_url("3.6.0") == base + "v3.6.0/docs/manual.md"
    assert manual_url("3.6.0b2") == base + "v3.6.0b2/docs/manual.md"
    assert manual_url("3.6.0rc1") == base + "v3.6.0rc1/docs/manual.md"
    assert manual_url("unknown") == base + "master/docs/manual.md"


def test_betas_and_release_candidates_are_published_as_pre_releases():
    """The AppImage's update information follows GitHub's "latest" release,
    and every beta was published as an ordinary release: after a stable one,
    the next beta would have been offered to everyone on it."""
    workflow = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    test = re.search(r'if \[\[ "\$\{GITHUB_REF_NAME#v\}" =~ (\S+) \]\]', workflow)
    assert test, "release.yml no longer decides which tags are pre-releases"
    pattern = test.group(1)
    for tag, pre in (("3.6.0b2", True), ("3.6.0rc1", True), ("4.0.0a1", True), ("3.6.0", False)):
        assert bool(re.search(pattern, tag)) is pre, tag
    assert '"${prerelease[@]}"' in workflow.split("gh release create", 1)[1].split("\n\n", 1)[0]
    build = (ROOT / "packaging/appimage/build.sh").read_text(encoding="utf-8")
    assert "|latest|" in build
