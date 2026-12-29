"""What a review of every file the app reads found, when the file is damaged or
someone else's (Dec 30 2026): each test fails on 80d55912 but where it says it
is a guard. Every file is made here."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sealedlore.models.image import GeneratedImage
from sealedlore.models.video import GeneratedVideo
from sealedlore.storage.paths import story_dir
from sealedlore.storage.picture_store import DiskPictures
from sealedlore.storage.repository import save_story_bundle
from tests.test_images import PNG
from tests.test_saving import bundle_of, chain

# --- 4: a picture or video paid for, beside a list of them that can't be read -----------


def _story(tmp_path: Path) -> tuple[DiskPictures, Path]:
    bundle = bundle_of(chain(2))
    save_story_bundle(bundle, root=tmp_path)
    return DiskPictures(bundle.story.id, tmp_path), story_dir(bundle.story.id, tmp_path)


def _picture(name: str = "new") -> GeneratedImage:
    return GeneratedImage(
        id=name, file=f"images/{name}.png", prompt="The lane.", model="m", size="1k"
    )


CUT_OFF = b'[\n  {\n    "id": "old",\n    "file": "images/o'
DAMAGED = [CUT_OFF, b"", b"null", b"7", b'"the lane"', b"{}", b"\xff\xfe[]", b'[{"id": 4}]']


@pytest.mark.parametrize("damage", DAMAGED)
def test_a_picture_paid_for_is_recorded_though_images_json_cant_be_read(tmp_path, damage):
    """A picture came back, drawn and paid for, to a story whose images.json a
    disk fault had cut short: adding its record read the file first, that
    raised where nothing caught it, and the picture was in no list. The file
    is set aside as it is and a new list begun."""
    store, folder = _story(tmp_path)
    (folder / "images.json").write_bytes(damage)
    store.keep("images/new.png", PNG)

    store.add_images([_picture()])

    assert [image.id for image in store.images()] == ["new"]
    assert (folder / "images.json.broken").read_bytes() == damage
    said = store.take_notices()
    assert len(said) == 1 and "images.json.broken" in said[0]
    assert "\n" not in said[0] and "pydantic" not in said[0]
    assert store.take_notices() == [], "said once"


def test_the_records_that_can_be_read_are_kept_when_one_cant(tmp_path):
    """One record of the wrong shape (a hand edit) no longer costs the list
    every other picture: what can be read goes into the new list."""
    store, folder = _story(tmp_path)
    store.add_images([_picture("first"), _picture("second")])
    records = json.loads((folder / "images.json").read_text(encoding="utf-8"))
    records.insert(1, {"id": "torn", "file": 12})
    damaged = json.dumps(records).encode("utf-8")
    (folder / "images.json").write_bytes(damaged)
    with pytest.raises(ValueError, match=r"images\.json can't be read \(record 2, "):
        store.images()

    store.add_images([_picture()])

    assert [image.id for image in store.images()] == ["first", "second", "new"]
    assert (folder / "images.json.broken").read_bytes() == damaged
    assert "the 2 records of it that could be read" in store.take_notices()[0]


def test_a_video_accepted_keeps_its_record_though_videos_json_cant_be_read(tmp_path):
    """A video is paid for when the service accepts it, and its record is
    what lets it be asked about again: beside a videos.json that couldn't be
    read it was never written, and the video was never fetched."""
    store, folder = _story(tmp_path)
    (folder / "videos.json").write_bytes(CUT_OFF)
    pending = GeneratedVideo(
        id="clip",
        status="pending",
        prompt="The lane.",
        model="vid-1",
        api="nanogpt",
        base_url="https://nano-gpt.com/api/v1",
        job_id="job-1",
        charged=1.5,
    )

    store.put_video(pending)

    assert [(video.id, video.status, video.job_id) for video in store.videos()] == [
        ("clip", "pending", "job-1")
    ]
    assert (folder / "videos.json.broken").read_bytes() == CUT_OFF
    assert "videos.json.broken" in store.take_notices()[0]
    store.put_video(pending.model_copy(update={"status": "done", "file": "images/videos/c.mp4"}))
    assert [video.status for video in store.videos()] == ["done"]
    assert store.take_notices() == [] and not (folder / "videos.json.broken-2").exists()


def test_a_second_damaged_list_never_goes_over_the_first_one_kept(tmp_path):
    store, folder = _story(tmp_path)
    (folder / "images.json").write_bytes(CUT_OFF)
    store.add_images([_picture("one")])
    (folder / "images.json").write_bytes(b"[{torn")
    store.add_images([_picture("two")])
    assert (folder / "images.json.broken").read_bytes() == CUT_OFF
    assert (folder / "images.json.broken-2").read_bytes() == b"[{torn"
    assert [image.id for image in store.images()] == ["two"]


def test_a_list_the_disk_wont_open_is_left_as_it_is(tmp_path):
    """A guard: a file that couldn't be opened wasn't read, so it is never
    set aside or written over; the caller is told it is the disk's doing and
    tries again."""
    store, folder = _story(tmp_path)
    (folder / "images.json").mkdir()
    (folder / "images.json" / "kept.txt").write_text("mine", encoding="utf-8")
    with pytest.raises(OSError):
        store.add_images([_picture()])
    assert (folder / "images.json" / "kept.txt").read_text(encoding="utf-8") == "mine"
    assert not (folder / "images.json.broken").exists()
