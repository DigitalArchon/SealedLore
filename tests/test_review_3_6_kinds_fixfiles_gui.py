"""What a review of every file the app reads found, in the window (Dec 30
2026): each test fails on 80d55912 but where it says it is a guard."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QDialog, QInputDialog  # noqa: E402

from sealedlore.gui import window_images, window_saves  # noqa: E402
from sealedlore.gui.main_window import MainWindow  # noqa: E402
from sealedlore.models.character import Character  # noqa: E402
from sealedlore.models.config import MediaEndpoint  # noqa: E402
from sealedlore.models.image import GeneratedImage  # noqa: E402
from sealedlore.models.video import GeneratedVideo  # noqa: E402
from sealedlore.storage.paths import story_dir  # noqa: E402
from sealedlore.storage.picture_store import DiskPictures  # noqa: E402
from sealedlore.storage.repository import load_config  # noqa: E402
from tests.test_chat_gui import listing, make_chat, wait_for  # noqa: E402
from tests.test_chat_gui import window as chats  # noqa: E402, F401 - a fixture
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


# --- 7 and 8: a damaged file is said by its name, where nothing was said at all ----------


@pytest.mark.parametrize("held", [b"null", b"7", b'[{"id": 4'])
def test_a_story_with_a_damaged_list_file_says_which_file(farm, monkeypatch, held):  # noqa: F811
    """`null` in lore.json: the story didn't open, the window stayed as it
    was and nothing was said (a TypeError went to the terminal). A file cut
    short was said in the parser's words, which named no file."""
    story_id = farm.session.story.id
    farm.close_story()
    (story_dir(story_id, farm.root) / "lore.json").write_bytes(held)
    warned: list[str] = []
    monkeypatch.setattr(farm, "_warn_plain", lambda _title, text: warned.append(text))

    farm.open_story(story_id)

    assert farm.session is None
    assert len(warned) == 1 and warned[0].startswith("lore.json can't be read: ")
    assert "Nothing in the folder was changed" in warned[0]
    assert (story_dir(story_id, farm.root) / "lore.json").read_bytes() == held


def test_the_lores_vectors_cut_short_open_the_story_and_say_so(farm):  # noqa: F811
    story_id = farm.session.story.id
    farm.close_story()
    (story_dir(story_id, farm.root) / "embeddings.json").write_bytes(b'[{"content_hash": "h')
    farm.open_story(story_id)
    assert farm.session is not None and len(farm.session.nodes) == 4
    assert "embeddings.json" in farm.statusBar().currentMessage()


def test_your_characters_with_null_for_their_list_say_which_file(app, tmp_path, monkeypatch):  # noqa: F811
    """`null` in characters/cast.json: the page didn't open and nothing was
    said. It is read as any other damage there: said by the file's name, and
    nothing kept or changed until it can be read."""
    root = tmp_path / "data"
    folder = root / "characters"
    folder.mkdir(parents=True)
    (folder / "story.json").write_text(
        '{"id": "your-characters", "title": "Your characters"}', encoding="utf-8"
    )
    (folder / "cast.json").write_bytes(b"null")
    window = MainWindow(root=root, use_mock=True)
    try:
        warned: list[str] = []
        monkeypatch.setattr(window, "_warn_plain", lambda _title, text: warned.append(text))
        window.show_collection(True)
        said = window.collection_page.stats.text()
        assert "cast.json can't be read: it holds nothing (null) where a list belongs)" in said
        monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("Marcus", True))
        window.collection_page.new_button.click()
        assert warned and (folder / "cast.json").read_bytes() == b"null"
    finally:
        window.close()


# --- a memory-only chat teaches the settings nothing -------------------------------------


@pytest.mark.parametrize("keep", ["memory", "disk"])
def test_a_portrait_model_picked_in_a_memory_only_chat_is_never_written(
    app,  # noqa: F811
    chats,  # noqa: F811
    monkeypatch,
    tmp_path,
    keep,
):
    """Draw pictures for the cards… in a chat kept in memory only, another
    model picked there: config.json was rewritten with it at that moment,
    though such a chat leaves nothing on this computer. The pick holds for
    that drawing and no longer. (On disk, a guard: it is kept as before.)"""
    chats.config.image_endpoint = MediaEndpoint(
        base_url="https://pictures.example/v1", api_key="k-img"
    )
    chats._save_config()
    make_chat(chats, monkeypatch, model="z-ai/glm-5.3", keep=keep)
    session = chats.session
    assert session.memory_only is (keep == "memory")
    session.cast.append(Character(name="Marcus Hale", full_description="Tall, in a grey coat."))
    was, before = chats.config.portrait_model, listing(tmp_path)

    class Portraits(window_images.PortraitsDialog):
        def exec(self):
            wait_for(app, lambda: not self.writing())  # its prompts, by the mock
            return QDialog.Accepted

        def chosen_model(self):
            return "another/portrait-model"

        def requests(self):
            return []

    monkeypatch.setattr(window_images, "PortraitsDialog", Portraits)
    chats.draw_card_pictures()

    if keep == "memory":
        assert listing(tmp_path) == before, "a memory-only chat wrote to disk"
        assert chats.config.portrait_model == was, "nor kept for a later save to write"
    else:
        assert load_config(tmp_path).portrait_model == "another/portrait-model"
