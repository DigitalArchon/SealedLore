"""What a review of every file the app reads found, in the window (Dec 30
2026): each test fails on 80d55912 but where it says it is a guard."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from sealedlore.gui import window_saves  # noqa: E402
from sealedlore.models.image import GeneratedImage  # noqa: E402
from sealedlore.models.video import GeneratedVideo  # noqa: E402
from sealedlore.storage.paths import story_dir  # noqa: E402
from sealedlore.storage.picture_store import DiskPictures  # noqa: E402
from tests.test_images import PNG  # noqa: E402
from tests.test_review_3_6_kinds_fixfiles import CUT_OFF  # noqa: E402
from tests.test_review_3_6_storage_gui import app, disk_, farm  # noqa: E402, F401 - fixtures

# --- 4: what is paid for is on record and said, whatever the list of it holds ------------


def _landed(window, name: str = "new") -> GeneratedImage:
    """A picture as its job leaves it: its file kept, its record to add."""
    window.session.pictures.keep(f"images/{name}.png", PNG)
    return GeneratedImage(
        id=name,
        anchor_node_id="a1",
        file=f"images/{name}.png",
        prompt="The lane.",
        model="m",
        size="1k",
        cost=0.25,
        cost_reported=True,
    )


def test_a_picture_that_lands_beside_a_damaged_images_json_is_shown_and_said(farm):  # noqa: F811
    """The picture was drawn and charged, its file written, and the slot that
    files it raised on the damaged list: nothing shown, nothing said, and
    nothing tried again."""
    story_id, store = farm.session.story.id, farm.session.pictures
    folder = story_dir(story_id, farm.root)
    (folder / "images.json").write_bytes(CUT_OFF)

    farm._on_image_finished("job-1", story_id, [_landed(farm)], store)

    assert [image.id for image in farm._images] == ["new"]
    assert (folder / "images.json.broken").read_bytes() == CUT_OFF
    assert "images.json.broken" in farm.statusBar().currentMessage()
    assert not farm._unsaved


def test_a_video_accepted_beside_a_damaged_videos_json_can_be_asked_about_again(farm):  # noqa: F811
    story_id, store = farm.session.story.id, farm.session.pictures
    folder = story_dir(story_id, farm.root)
    (folder / "videos.json").write_bytes(CUT_OFF)
    pending = GeneratedVideo(
        id="clip",
        anchor_node_id="a1",
        status="pending",
        prompt="The lane.",
        model="vid-1",
        api="nanogpt",
        base_url="https://nano-gpt.com/api/v1",
        job_id="job-1",
        charged=1.5,
    )

    farm._on_video_accepted(story_id, pending, store)

    assert [(video.id, video.status) for video in store.videos()] == [("clip", "pending")]
    assert "videos.json.broken" in farm.statusBar().currentMessage()
    done = pending.model_copy(update={"status": "failed", "error": "The service gave up."})
    farm._on_video_finished(story_id, done, store)
    assert [video.status for video in store.videos()] == ["failed"]


@pytest.mark.parametrize("what", ["picture", "video accepted", "video"])
def test_whatever_stops_a_record_being_filed_it_is_kept_and_tried_again(
    farm,  # noqa: F811
    monkeypatch,
    capsys,
    what,
):
    """Only the disk's own refusals were waited out. Anything else that
    adding the record raised left the slot, and what was paid for with it."""
    story_id, store = farm.session.story.id, farm.session.pictures
    video = GeneratedVideo(
        id="clip",
        status="pending",
        prompt="p",
        model="v",
        api="nanogpt",
        base_url="https://nano-gpt.com/api/v1",
        job_id="j",
    )

    def refuse(*_args) -> None:
        raise RuntimeError("the list is in a state nobody foresaw")

    with monkeypatch.context() as patched:
        patched.setattr(DiskPictures, "add_images", refuse)
        patched.setattr(DiskPictures, "put_video", refuse)
        if what == "picture":
            farm._on_image_finished("job-1", story_id, [_landed(farm)], store)
        elif what == "video accepted":
            farm._on_video_accepted(story_id, video, store)
        else:
            farm._on_video_finished(story_id, video.model_copy(update={"status": "done"}), store)
        assert farm._unsaved[window_saves.PICTURES] == "the list is in a state nobody foresaw"
        assert "RuntimeError" in capsys.readouterr().err, "printed, as nothing expected it"
        farm._save_again()
        assert window_saves.PICTURES in farm._unsaved, "still waiting"
    farm._save_again()
    assert not farm._unsaved
    if what == "picture":
        assert [image.id for image in store.images()] == ["new"]
    else:
        assert [v.status for v in store.videos()] == ["pending" if "accepted" in what else "done"]
