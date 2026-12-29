"""Pictures in the window: approval, the background job, the transcript, the background.

Offscreen, and never the network: the prompt writer is the scripted mock, the
image endpoint an httpx MockTransport, and the model listing is preset so the
dialog never fetches it.
"""

from __future__ import annotations

import base64
import os
import time
from pathlib import Path

import httpx
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from sealedlore.engine.images import ImageRequest  # noqa: E402
from sealedlore.gui.image_dialog import ImageDialog  # noqa: E402
from sealedlore.gui.main_window import MainWindow  # noqa: E402
from sealedlore.gui.ref_images import MAX_SIDE, picture_bytes  # noqa: E402
from sealedlore.gui.transcript import (  # noqa: E402
    FailedPictureWidget,
    ImageMessageWidget,
    PendingPictureWidget,
    PictureView,
)
from sealedlore.ids import utc_now_iso  # noqa: E402
from sealedlore.models.image import GeneratedImage, ImageRef, RefUse  # noqa: E402
from sealedlore.models.story import Story  # noqa: E402
from sealedlore.providers.images import ImageClient  # noqa: E402
from sealedlore.providers.mock import MockChatProvider  # noqa: E402
from sealedlore.storage.images import load_generated_images, write_story_file  # noqa: E402
from sealedlore.storage.repository import StoryBundle, save_story_bundle  # noqa: E402
from tests.conftest import make_exchange, pictures_read  # noqa: E402
from tests.test_images import LISTING, PNG  # noqa: E402


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def wait_for(app: QApplication, condition, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("timed out")
        app.processEvents()
        time.sleep(0.005)


def flush(app: QApplication) -> None:
    app.processEvents()
    app.sendPostedEvents(None, QEvent.DeferredDelete)


@pytest.fixture
def window(app, tmp_path: Path, story, cast) -> MainWindow:
    bundle = StoryBundle(story=story, cast=cast, nodes=make_exchange(2))
    bundle.story.active_leaf_id = "a1"
    cast[0].reference_images.append(ImageRef(id="ref-1", file="images/refs/serrik.png"))
    save_story_bundle(bundle, root=tmp_path)
    write_story_file(story.id, "images/refs/serrik.png", PNG, tmp_path)
    window = MainWindow(root=tmp_path, use_mock=True)
    window.config.image_models = LISTING["data"]
    window.config.image_models_fetched_at = utc_now_iso()
    window.open_story(story.id)
    pictures_read(window)
    yield window
    window.image_jobs.stop_all()
    window.image_jobs.wait_all()
    # A memory chat still open would ask before going, with no one to answer.
    window._chat_allows_close = lambda: True
    window.close()


def mock_image_client(delay: float = 0.0) -> ImageClient:
    def handler(_request: httpx.Request) -> httpx.Response:
        time.sleep(delay)
        return httpx.Response(
            200, json={"data": [{"b64_json": base64.b64encode(PNG).decode()}], "cost": 0.09}
        )

    return ImageClient(
        "https://nano-gpt.com/api/v1",
        "key",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )


def test_generate_sends_the_prompt_as_it_stands_in_the_dialog(app, window: MainWindow):
    dialog = ImageDialog(window.session, parent=window)
    dialog.model.setText("bytedance/seedream-v5.0-pro")
    dialog.size_choice.setCurrentText("1k")
    text = "  Serrik in the undercroft, torch raised.  \n"
    dialog.prompt.setPlainText(text)
    assert dialog.generate_button.isEnabled()
    assert "0.045" in dialog.generate_button.text()  # listed for 1k

    dialog._approve()
    request = dialog.request
    assert request is not None
    assert request.prompt == text
    assert request.model == "bytedance/seedream-v5.0-pro" and request.size == "1k"
    assert request.anchor_node_id == "a1"
    assert request.listed_price == pytest.approx(0.045)


def test_the_writer_fills_the_prompt_and_its_pictures(app, window: MainWindow):
    window.session.provider = MockChatProvider(
        ['{"references": ["R1"], "prompt": "The man in image 1 waits by the door."}']
    )
    dialog = ImageDialog(window.session, parent=window)
    dialog.direction.setPlainText("Serrik, waiting")
    dialog._write()
    wait_for(app, lambda: dialog._worker is None)
    assert dialog.prompt.toPlainText() == (
        "Photorealistic photograph, natural light, sharp focus. "
        "The man in image 1 waits by the door."
    )
    assert [use.owner_name for use in dialog._refs] == ["Serrik Vaun"]
    assert not dialog.warning.isVisible()

    # Dropping the picture the prompt names is flagged, not silently fixed.
    dialog.refs.setCurrentRow(0)
    dialog._remove_ref()
    assert "image 1" in dialog.warning.text()
    assert dialog.prompt.toPlainText() == (
        "Photorealistic photograph, natural light, sharp focus. "
        "The man in image 1 waits by the door."
    )


def test_a_scene_pictures_references_bring_back_no_words_of_the_scene(app, window: MainWindow):
    """Generate again on a picture made in a private scene, after it ended:
    its references were saved with their captions as the scene's writer saw
    them, one of them the start of another scene picture's prompt. That
    picture deleted, the saved caption would have gone to the story model's
    prompt writer with the next Write prompt. Each reference now takes the
    caption it is offered with now, or none."""
    marker = "ZQX-SCENE-WORDS"
    cast_ref = next(c.use for c in window.session.image_ref_choices() if c.use.caption == "")
    image = GeneratedImage(
        anchor_node_id="a1",
        file="images/gone.png",
        prompt="Two figures by a window.",
        model="hidream",
        size="1024x1024",
        private_span="span-ended",
        references=[
            RefUse(
                owner_kind="picture",
                owner_id="deleted-picture",
                owner_name="An earlier picture",
                ref_id="deleted-picture",
                file="images/deleted.png",
                caption=f"A note reading {marker}",
            ),
            cast_ref.model_copy(update={"caption": f"as in the scene, {marker}"}),
        ],
    )
    dialog = ImageDialog(window.session, prefill=image, parent=window)
    try:
        assert [use.ref_id for use in dialog._refs] == ["deleted-picture", cast_ref.ref_id]
        assert all(marker not in use.caption for use in dialog._refs)
        assert dialog._refs[1].caption == cast_ref.caption
    finally:
        dialog.deleteLater()


def test_a_story_can_add_a_picture_from_disk(app, window: MainWindow, tmp_path, monkeypatch):
    from PySide6.QtGui import QColor, QImage

    from sealedlore.gui import file_dialogs

    source = tmp_path / "gate.png"
    image = QImage(64, 48, QImage.Format_RGB32)
    image.fill(QColor("#336699"))
    assert image.save(str(source), "PNG")
    monkeypatch.setattr(file_dialogs, "open_file_name", lambda *a, **k: (str(source), ""))

    dialog = ImageDialog(window.session, parent=window)
    dialog.model.setText("bytedance/seedream-v5.0-pro")
    dialog._fill_add_menu()
    labels = [action.text() for action in dialog.add_ref.menu().actions() if action.text()]
    assert labels[-1] == "Add a picture from disk…"
    assert dialog.add_ref.isEnabled()

    before = len(dialog._refs)
    dialog._add_from_disk()
    added = window.session.story.reference_images
    assert len(added) == 1 and added[0].file.startswith("images/refs/")
    assert [use.ref_id for use in dialog._refs][before:] == [added[0].id]
    assert dialog._refs[-1].owner_kind == "story"
    # Kept with the story, and offered the next time the dialog opens.
    again = ImageDialog(window.session, parent=window)
    assert added[0].id in [choice.use.ref_id for choice in again._choices]


def test_a_model_that_takes_no_pictures_sends_none(app, window: MainWindow):
    dialog = ImageDialog(window.session, parent=window)
    dialog._set_refs([window.session.image_ref_choices()[0].use])
    dialog.model.setText("hidream")
    dialog.prompt.setPlainText("A duellist.")
    assert "takes no reference pictures" in dialog.warning.text()
    dialog._approve()
    assert dialog.request is not None and dialog.request.references == ()


def test_a_picture_is_drawn_in_the_background_and_lands_after_its_passage(app, window: MainWindow):
    request = ImageRequest(
        story_id=window.session.story.id,
        model="bytedance/seedream-v5.0-pro",
        prompt="A duellist.",
        size="16:9",
        n=1,
        references=(window.session.image_ref_choices()[0].use,),
        anchor_node_id="a0",
    )
    window.image_jobs.start(request, mock_image_client(delay=0.2))
    window.reload_transcript()
    flush(app)
    assert window.transcript.findChildren(PendingPictureWidget)
    # The story stays playable meanwhile.
    assert window.composer.input.isEnabled()

    wait_for(app, lambda: not window.image_jobs.pending())
    flush(app)
    images = load_generated_images(window.session.story.id, window.root)
    assert len(images) == 1 and images[0].prompt == "A duellist."
    pictures = window.transcript.findChildren(ImageMessageWidget)
    assert len(pictures) == 1
    assert not window.transcript.findChildren(PendingPictureWidget)
    # After passage a0, before the next author turn.
    column = window.transcript._layout
    order = [column.itemAt(i).widget() for i in range(column.count() - 1)]
    position = order.index(pictures[0])
    assert getattr(order[position - 1], "node_id", None) == "a0"
    assert window.images_panel.list.count() == 1


def test_a_picture_for_a_story_no_longer_open_goes_to_that_story(
    app, window: MainWindow, tmp_path: Path
):
    first = window.session.story.id
    other = Story(title="Other")
    save_story_bundle(StoryBundle(story=other), root=tmp_path)
    request = ImageRequest(
        story_id=first,
        model="hidream",
        prompt="p",
        size="1024x1024",
        n=1,
        references=(),
        anchor_node_id="a1",
    )
    window.image_jobs.start(request, mock_image_client(delay=0.2))
    window.open_story(other.id)
    wait_for(app, lambda: not window.image_jobs.pending())
    assert len(load_generated_images(first, tmp_path)) == 1
    assert load_generated_images(other.id, tmp_path) == []
    assert window.images_panel.list.count() == 0


def test_a_background_is_set_kept_and_cleared(app, window: MainWindow, tmp_path: Path):
    source = tmp_path / "bg.png"
    source.write_bytes(PNG)
    window._set_background_from(source)
    story = window.session.story
    assert story.background_image == "images/background.png"
    assert window.transcript.has_background
    assert window.clear_background_action.isEnabled()

    window.open_story(story.id)
    assert window.transcript.has_background

    window.clear_background()
    assert window.session.story.background_image is None
    assert not window.transcript.has_background

    # A file gone missing is simply no background.
    window.session.story.background_image = "images/missing.png"
    window._apply_background()
    assert not window.transcript.has_background


def test_a_background_edited_or_drawn_anew_lands_behind_the_story_once(
    app, window: MainWindow, tmp_path: Path
):
    """Media → the background → Edit… (or Draw a new background…): the
    picture drawn goes behind the story when it comes back, the background
    stands for it in Media rather than showing twice, and it is taken once:
    a background cleared afterwards stays cleared."""
    source = tmp_path / "bg.png"
    source.write_bytes(PNG)
    window._set_background_from(source)
    session = window.session
    old = session.story.background_image
    window.refresh_images()
    assert window.images_panel.list.item(0).data(Qt.UserRole) == "background"
    request = session.background_edit_request(
        session.picture_edit_prompt("at night", keep="thing"),
        model="bytedance/seedream-v5.0-pro",
        info=None,
        size="1k",
    )
    assert request.background and request.anchor_node_id is None
    assert [use.file for use in request.references] == [old]
    assert "Keep the same place or thing" in request.prompt
    window.image_jobs.start(request, mock_image_client(delay=0.3), session.pictures)
    window.reload_transcript()
    flush(app)
    # It pictures no passage: not drawn above the story's first message.
    assert not window.transcript.findChildren(PendingPictureWidget)
    wait_for(app, lambda: not window.image_jobs.pending())
    flush(app)
    window.reload_transcript()
    flush(app)
    assert not window.transcript.findChildren(ImageMessageWidget)
    drawn = [image for image in session.generated_images() if image.background]
    assert len(drawn) == 1
    assert session.story.background_drawn_as == drawn[0].id
    assert session.pictures.read(session.story.background_image) == PNG
    assert window.transcript.has_background
    ids = [
        window.images_panel.list.item(i).data(Qt.UserRole)
        for i in range(window.images_panel.list.count())
    ]
    assert ids == ["background"]  # not the drawing as well
    # Cleared: the drawing is the story's again, and opening the story
    # doesn't put it back.
    window.clear_background()
    assert session.story.background_drawn_as == ""
    window.open_story(session.story.id)
    assert window.session.story.background_image is None
    ids = [
        window.images_panel.list.item(i).data(Qt.UserRole)
        for i in range(window.images_panel.list.count())
    ]
    assert ids == [drawn[0].id]
    # Set as background from its menu: a copy that stands for it again.
    window._image_action("background", drawn[0].id)
    assert window.session.story.background_drawn_as == drawn[0].id


def test_a_large_picture_is_scaled_on_the_way_in(app, tmp_path: Path):
    image = QImage(3000, 1000, QImage.Format_RGB32)
    image.fill(QColor("darkslateblue"))
    path = tmp_path / "big.bmp"
    image.save(str(path))
    data, suffix = picture_bytes(path)
    assert suffix == ".jpg"
    scaled = QImage.fromData(data)
    assert max(scaled.width(), scaled.height()) == MAX_SIDE

    small = tmp_path / "small.png"
    small.write_bytes(PNG)
    assert picture_bytes(small) == (PNG, ".png")
    with pytest.raises(ValueError):
        (tmp_path / "not.png").write_bytes(b"text")
        picture_bytes(tmp_path / "not.png")


def test_the_prompt_writer_is_chosen_in_the_dialog_and_kept(app, window: MainWindow, monkeypatch):
    """Playtesting: the writer could be changed in Settings only, so in play it
    couldn't be found. Blank is the story model; a choice is kept."""
    from sealedlore.gui import window_images
    from sealedlore.models.config import ProviderConfig
    from sealedlore.storage.repository import load_config

    session = window.session
    session.provider = MockChatProvider(['{"references": [], "prompt": "One."}'] * 2)
    dialog = ImageDialog(session, parent=window)
    assert dialog.writer.text() == "" and dialog.writer_model() is None
    assert dialog.writer.placeholderText() == (session.model or "the story's model")
    dialog._write()
    wait_for(app, lambda: dialog._worker is None)
    assert session.provider.requests[-1].model == session.model

    dialog.writer.setText("zai-org/glm-5.3")
    assert "without the storyteller's cache" in dialog.write_button.toolTip()
    dialog._write()
    wait_for(app, lambda: dialog._worker is None)
    assert session.provider.requests[-1].model == "zai-org/glm-5.3"

    # Through the window: the choice becomes the setting, and sticks.
    class Picked(ImageDialog):
        def exec(self):  # noqa: A003 - Qt naming
            self.writer.setText("zai-org/glm-5.3")
            return 0

    monkeypatch.setattr(window_images, "ImageDialog", Picked)
    if window.config.active_provider() is None:
        window.config.providers.append(ProviderConfig(name="p", base_url="https://x.test/v1"))
        window.config.active_provider_name = "p"
    window.generate_image()
    assert window.config.image_prompt_model == "zai-org/glm-5.3"
    assert load_config(root=window.root).image_prompt_model == "zai-org/glm-5.3"
    assert ImageDialog(session, parent=window).writer.text() == "zai-org/glm-5.3"


# --- a chat kept in memory only --------------------------------------------------


def data_listing(root: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def test_a_memory_chat_keeps_its_pictures_in_memory_and_can_save_them(
    app, window: MainWindow, tmp_path: Path, tmp_path_factory, monkeypatch
):
    """The author (Sept 2026): pictures in a memory-only chat, kept in memory
    only, with a way to export them. Everything a picture touches (a
    reference from disk, the drawn picture, its log, the background) stays
    off the disk; Save all writes only where the author chose."""
    from PySide6.QtWidgets import QMessageBox

    from sealedlore.gui import file_dialogs
    from tests.test_chat_gui import make_chat

    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    outside = tmp_path_factory.mktemp("elsewhere")
    source = outside / "lighthouse.png"
    source.write_bytes(PNG)
    make_chat(window, monkeypatch, model="z-ai/glm-5.3", keep="memory")
    session = window.session
    assert session.memory_only
    before = data_listing(tmp_path)

    # A reference picture from disk, through the picture dialog.
    monkeypatch.setattr(file_dialogs, "open_file_name", lambda *a, **k: (str(source), ""))
    dialog = ImageDialog(session, parent=window)
    dialog._add_from_disk()
    ref = session.story.reference_images[0]
    assert session.pictures.read(ref.file) is not None
    dialog.deleteLater()

    # A picture drawn with it lands in the transcript and the Media tab.
    use = next(c.use for c in session.image_ref_choices() if c.use.ref_id == ref.id)
    request = ImageRequest(
        story_id=session.story.id,
        model="hidream",
        prompt="A lighthouse at dusk.",
        size="1024x1024",
        n=1,
        references=(use,),
        anchor_node_id=None,
    )
    window.image_jobs.start(request, mock_image_client(delay=0.1), session.pictures)
    wait_for(app, lambda: not window.image_jobs.pending())
    flush(app)
    assert len(session.generated_images()) == 1
    # The picture drawn, and the picture added from disk (shown in Media too).
    assert window.images_panel.list.count() == 2
    assert window.images_panel.save_all_button.isEnabled()
    assert any(p.picture is not None for p in window.transcript.findChildren(ImageMessageWidget))
    assert {"image_request", "image_response"} <= {e["kind"] for e in session.memory_log}

    # A background, from a file and from the picture made.
    window._set_background_from(source)
    assert window.transcript.has_background
    window._image_action("background", session.generated_images()[0].id)
    assert window.transcript.has_background

    assert data_listing(tmp_path) == before, "a memory chat's picture reached the disk"

    # Save all writes every picture where the author chose, and nowhere else.
    target = tmp_path_factory.mktemp("saved")
    monkeypatch.setattr(file_dialogs, "existing_directory", lambda *a, **k: str(target))
    window.save_all_pictures()
    saved = sorted(p.name for p in target.iterdir())
    assert len(saved) == 2 and saved[0].startswith("001-") and saved[1].startswith("added-1")
    assert data_listing(tmp_path) == before
    # And one picture at a time, from the picture's own menu.
    one = tmp_path_factory.mktemp("one") / "picture.png"
    monkeypatch.setattr(file_dialogs, "save_file_name", lambda *a, **k: (str(one), ""))
    window._image_action("save", session.generated_images()[0].id)
    assert one.read_bytes() == session.pictures.read(session.generated_images()[0].file)
    assert data_listing(tmp_path) == before

    # A picture still being drawn when the chat closes is lost with it.
    window.image_jobs.start(request, mock_image_client(delay=0.3), session.pictures)
    window.close_story()
    assert window.session is None
    wait_for(app, lambda: not window.image_jobs.pending())
    flush(app)
    assert session.pictures.images() == []
    assert data_listing(tmp_path) == before


def test_an_image_listing_fetched_in_a_memory_chat_stays_out_of_the_config(app, tmp_path: Path):
    from sealedlore.gui.image_jobs import ImageCatalog
    from sealedlore.models.config import Config
    from sealedlore.providers.images import parse_image_models

    config = Config()
    before = config.model_dump_json()
    memory = [True]
    catalog = ImageCatalog(config, tmp_path, in_memory=lambda: memory[0])
    found = parse_image_models(LISTING)
    catalog._on_finished(found)
    assert config.model_dump_json() == before, "the fetch reached the config"
    assert not config.image_models and config.image_models_fetched_at is None
    assert not list(tmp_path.iterdir()), "the fetch reached the disk"
    assert [info.id for info in catalog.models] == [info.id for info in found]
    # Out of the memory chat, a fetch is kept in the config as ever.
    memory[0] = False
    catalog._on_finished(found)
    assert config.image_models and config.image_models_fetched_at


def test_a_memory_chat_exports_and_comes_back_in_memory_or_saved(
    app, window: MainWindow, tmp_path: Path, tmp_path_factory, monkeypatch
):
    """The author: a memory chat can be exported, and its backup brought back
    in memory again (nothing written) or as an ordinary saved chat."""
    from PySide6.QtWidgets import QMessageBox

    from sealedlore.engine.prompt import TurnRequest
    from sealedlore.models.node import CHAT_USER_ID
    from tests.test_chat_gui import make_chat

    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    make_chat(window, monkeypatch, model="z-ai/glm-5.3", keep="memory")
    session = window.session
    session.provider.responses = ["A lamp on the point."]
    list(session.send(TurnRequest(speaker_id=CHAT_USER_ID, user_text="Your lighthouse?")))
    request = ImageRequest(
        story_id=session.story.id,
        model="hidream",
        prompt="A lighthouse.",
        size="1024x1024",
        n=1,
        references=(),
        anchor_node_id=None,
    )
    window.image_jobs.start(request, mock_image_client(), session.pictures)
    wait_for(app, lambda: not window.image_jobs.pending())
    window._update_controls()
    for action in (window.archive_action, window.markdown_action):
        assert action.isEnabled(), action.text()
    # Not offered at all (greyed, they were one more thing to read past).
    assert not window.restart_action.isVisible() and not window.export_action.isVisible()

    before = data_listing(tmp_path)
    backup = tmp_path_factory.mktemp("backups") / "chat.sealedlore-backup.json"
    monkeypatch.setattr(window, "_save_path", lambda *a: backup)
    window.export_story_archive()
    assert backup.is_file()
    window.close_story()
    assert data_listing(tmp_path) == before

    # Back into memory: nothing written; its picture, text and cost are back.
    monkeypatch.setattr(window, "_ask_memory_import", lambda title: "memory")
    window._import_archive(backup)
    again = window.session
    assert again.memory_only and again.path()[-1].content == "A lamp on the point."
    image = again.generated_images()[0]
    assert again.pictures.read(image.file) is not None
    assert {"image_request", "image_response"} <= {e["kind"] for e in again.memory_log}
    assert data_listing(tmp_path) == before
    window.close_story()

    # Cancel imports nothing.
    monkeypatch.setattr(window, "_ask_memory_import", lambda title: None)
    window._import_archive(backup)
    assert window.session is None and data_listing(tmp_path) == before

    # Saved: an ordinary chat on disk, with its picture.
    monkeypatch.setattr(window, "_ask_memory_import", lambda title: "disk")
    window._import_archive(backup)
    saved = window.session
    assert saved is not None and not saved.memory_only
    assert saved.story.chat_keep == "disk"
    assert len(load_generated_images(saved.story.id, tmp_path)) == 1
    window.close_story()


def test_an_ordinary_backup_is_imported_without_asking(app, window: MainWindow, tmp_path_factory):
    backup = tmp_path_factory.mktemp("backups") / "story.sealedlore-backup.json"
    window._save_path = lambda *a: backup
    window.export_story_archive()

    def never(title):
        raise AssertionError("asked where to keep an ordinary story")

    window._ask_memory_import = never
    window._import_archive(backup)
    assert window.session is not None and not window.session.memory_only


# --- a transcript picture is held no larger than it is shown ----------------------------


def plain_picture(width: int, height: int, fmt: str = "PNG") -> bytes:
    from sealedlore.gui.ref_images import _encoded

    image = QImage(width, height, QImage.Format_RGB32)
    image.fill(QColor("#336699"))
    return _encoded(image, fmt)


def test_a_picture_is_decoded_within_the_box_and_keeps_its_shape(app):
    from PySide6.QtCore import QSize

    from sealedlore.gui.ref_images import pixmap_of, pixmap_within

    box = QSize(920, 480)
    wide = pixmap_within(plain_picture(2048, 1152, "JPEG"), box)
    assert wide.size().toTuple() == (853, 480)
    tall = pixmap_within(plain_picture(896, 1152), box)
    assert tall.size().toTuple() == (373, 480)
    # One that fits is as it is in the file: never enlarged.
    small = plain_picture(300, 200)
    assert pixmap_within(small, box).size() == pixmap_of(small).size()
    assert pixmap_within(small, box).size().toTuple() == (300, 200)
    assert pixmap_within(None, box).isNull() and pixmap_within(b"not a picture", box).isNull()


def test_a_photo_held_sideways_is_upright_within_the_box(app):
    from PySide6.QtCore import QSize

    from sealedlore.gui.ref_images import pixmap_of, pixmap_within
    from sealedlore.storage.image_meta import strip_metadata
    from tests.test_image_meta import dirty_jpeg

    # Stored 64 wide and 48 high, to be shown turned: 48 wide and 64 high.
    for data in (dirty_jpeg(orientation=6), strip_metadata(dirty_jpeg(orientation=6))):
        assert pixmap_of(data).size().toTuple() == (48, 64)
        shown = pixmap_within(data, QSize(40, 32))
        assert shown.size().toTuple() == (24, 32)


def test_the_transcript_holds_a_picture_at_the_size_it_shows(app, window: MainWindow):
    from sealedlore.gui.transcript import PICTURE_MAX_HEIGHT, READING_WIDTH
    from sealedlore.models.image import GeneratedImage

    store = window.session.pictures
    store.write("images/big.png", plain_picture(2048, 1152))
    record = GeneratedImage(
        anchor_node_id="a1", file="images/big.png", prompt="p", model="m", size="2048x1152"
    )
    store.add_images([record])
    window._load_images()
    [(image, pixmap)] = window._pictures_for("a1")
    widget = ImageMessageWidget(image, pixmap)
    held = widget.picture._pixmap.size()
    assert held.width() <= READING_WIDTH and held.height() == PICTURE_MAX_HEIGHT
    # Shown at the size it was decoded, it is drawn as it is: no second copy.
    view = PictureView(widget.picture._pixmap)
    view.resize(READING_WIDTH, PICTURE_MAX_HEIGHT)
    view.grab()
    assert view._scaled is view._pixmap
    # A narrower column scales it down from what is held.
    view.resize(400, PICTURE_MAX_HEIGHT)
    view.grab()
    assert view._scaled.width() in (399, 400) and view._scaled.height() == 225


def test_a_picture_held_smaller_is_what_the_view_would_have_shown(app):
    """Scaled by the decoder instead, a JPEG came out softer (9-37% less fine
    detail on real pictures): it is read whole and scaled as the view scales."""
    from PySide6.QtCore import QSize, Qt

    from sealedlore.gui.ref_images import pixmap_of, pixmap_within
    from tests.test_image_meta import qt_picture

    for fmt in ("JPEG", "PNG"):
        data = qt_picture(fmt, width=256, height=192)
        shown = pixmap_of(data).scaled(QSize(80, 60), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        held = pixmap_within(data, QSize(100, 60))
        assert held.size().toTuple() == (80, 60)
        assert held.toImage() == shown.toImage()


def counted_decodes(monkeypatch) -> list[int]:
    from sealedlore.gui import picture_cache

    decoded: list[int] = []
    real = picture_cache.pixmap_of

    def counting(data):
        decoded.append(len(data))
        return real(data)

    monkeypatch.setattr(picture_cache, "pixmap_of", counting)
    return decoded


def shown_colour(window: MainWindow, image_id: str) -> str:
    flush(QApplication.instance())
    [widget] = [
        w for w in window.transcript.findChildren(ImageMessageWidget) if w.image_id == image_id
    ]
    image = widget.picture._pixmap.toImage()
    return image.pixelColor(image.width() // 2, image.height() // 2).name()


def test_a_rebuild_decodes_no_picture_again(app, window: MainWindow, monkeypatch):
    """Every rebuild (after each turn, a picture landing, Answers or Looks
    switched) read and decoded every picture it built: each is decoded once,
    and again only once its file has been written since."""
    from sealedlore.models.image import GeneratedImage

    store = window.session.pictures
    store.write("images/scene.png", plain_picture(2048, 1152))
    record = GeneratedImage(
        anchor_node_id="a1", file="images/scene.png", prompt="p", model="m", size="1k"
    )
    store.add_images([record])
    window._load_images()
    decoded = counted_decodes(monkeypatch)
    window.reload_transcript()
    assert len(decoded) == 1
    assert shown_colour(window, record.id) == "#336699"
    for _ in range(3):
        window.reload_transcript()
    assert len(decoded) == 1, "an unchanged picture is not decoded again"

    # The file written again (an edit, a picture under a name used before).
    image = QImage(2048, 1152, QImage.Format_RGB32)
    image.fill(QColor("#993322"))
    from sealedlore.gui.ref_images import _encoded

    store.write("images/scene.png", _encoded(image, "PNG"))
    window.reload_transcript()
    assert len(decoded) == 2
    assert shown_colour(window, record.id) == "#993322"
    window.reload_transcript()
    assert len(decoded) == 2


def test_another_story_s_pictures_are_not_kept_once_it_closes(app, window: MainWindow):
    from sealedlore.models.image import GeneratedImage

    store = window.session.pictures
    store.write("images/scene.png", PNG)
    store.add_images(
        [
            GeneratedImage(
                anchor_node_id="a1", file="images/scene.png", prompt="p", model="m", size="1k"
            )
        ]
    )
    window._load_images()
    window.reload_transcript()
    assert len(window.shown_pictures) == 1
    window._close_story()
    assert len(window.shown_pictures) == 0


def test_a_card_s_picture_with_no_passage_is_not_drawn_above_the_story(app, window: MainWindow):
    """Drawn for a card (the Start dialog's portraits) it goes on the card and
    in Media; it stacked above the opening. In the scene… has its passage."""
    from sealedlore.models.image import GeneratedImage

    store = window.session.pictures
    store.write("images/p.png", PNG)
    portrait = GeneratedImage(
        file="images/p.png", prompt="A man.", model="m", size="1k", card_id="char-serrik"
    )
    scene = GeneratedImage(
        anchor_node_id="a1",
        file="images/p.png",
        prompt="Him by a fire.",
        model="m",
        size="1k",
        card_id="char-serrik",
    )
    store.add_images([portrait, scene])
    window._load_images()
    assert window._pictures_for(None) == []
    assert [item[0].id for item in window._pictures_for("a1")] == [scene.id]


def test_a_picture_landing_leaves_the_card_being_typed_in_alone(app, window: MainWindow):
    """The review: a portrait landing reloaded the Cast page whole, and the
    cursor in the field being typed in jumped to its start, its undo lost."""
    from PySide6.QtGui import QTextCursor

    from sealedlore.models.image import GeneratedImage

    panel = window.cast_panel
    serrik = window.session.cast[0]
    panel.select_character(serrik.id)
    panel.summary.setPlainText("A tired man. He limps")
    cursor = panel.summary.textCursor()
    cursor.movePosition(QTextCursor.End)
    panel.summary.setTextCursor(cursor)
    at = panel.summary.textCursor().position()
    store = window.session.pictures
    store.write("images/new.png", PNG)
    store.add_images(
        [
            GeneratedImage(
                file="images/new.png",
                prompt="A man.",
                model="m",
                size="1k",
                card_id=serrik.id,
                card_first=True,
            )
        ]
    )
    window._take_card_pictures()
    assert panel.summary.textCursor().position() == at
    assert panel.summary.toPlainText() == "A tired man. He limps"
    assert serrik.reference_images[0].drawn_as  # landed, and shown
    assert not panel.portrait.picture.isHidden()


def counted_rebuilds(window: MainWindow, monkeypatch) -> list[int]:
    rebuilds: list[int] = []
    real = window.reload_transcript

    def counting() -> None:
        rebuilds.append(1)
        real()

    monkeypatch.setattr(window, "reload_transcript", counting)
    return rebuilds


def test_a_picture_landing_rebuilds_the_transcript_once(app, window: MainWindow, monkeypatch):
    """A card's picture landing rebuilt the transcript, then taking it onto
    its card rebuilt it again when an opening's pictures went in."""
    from sealedlore.models.image import GeneratedImage

    store = window.session.pictures
    rebuilds = counted_rebuilds(window, monkeypatch)

    def land(**fields) -> None:
        file = f"images/{len(rebuilds)}-{len(fields)}.png"
        store.write(file, PNG)
        record = GeneratedImage(file=file, prompt="A man.", model="m", size="1k", **fields)
        window._on_image_finished("job", window.session.story.id, [record], store)

    land(anchor_node_id="a1")
    assert len(rebuilds) == 1
    land(card_id="char-serrik", card_first=True)
    assert len(rebuilds) == 2
    assert window.session.cast[0].reference_images[0].drawn_as, "taken onto the card"
    # An opening's pictures waiting to go under it: taking the card's
    # picture puts them in and rebuilds; the landing adds no second one.
    waiting = [True]
    monkeypatch.setattr(
        window.session, "show_opening_pictures", lambda: bool(waiting and waiting.pop())
    )
    land(card_id="char-maela", card_first=True)
    assert len(rebuilds) == 3 and not waiting


def test_a_job_that_writes_the_opening_rebuilds_once_for_its_pictures(
    app, window: MainWindow, monkeypatch
):
    rebuilds = counted_rebuilds(window, monkeypatch)
    waiting = [True]
    loaded: list[int] = []
    monkeypatch.setattr(
        window.session, "show_opening_pictures", lambda: bool(waiting and waiting.pop())
    )
    real_load = window._load_images
    monkeypatch.setattr(window, "_load_images", lambda: loaded.append(len(rebuilds)) or real_load())
    window._finish_job()
    assert len(rebuilds) == 1 and not waiting
    assert loaded[0] == 0, "the opening's pictures are in before the rebuild"


def test_edit_on_a_failed_picture_rebuilds_the_transcript_once(
    app, window: MainWindow, monkeypatch
):
    """Edit… drew the new picture and rebuilt the transcript, then dismissed
    the failure and rebuilt it again."""
    from sealedlore.gui import window_images
    from sealedlore.models.config import ProviderConfig

    request = duellist_request(window)
    window.image_jobs.start(request, failing_image_client())
    wait_for(app, lambda: not window.image_jobs.pending())
    (widget,) = failed_widgets(app, window)

    class Approved(ImageDialog):
        def exec(self):  # noqa: A003 - Qt naming
            self.request = request
            return 1

    monkeypatch.setattr(window_images, "ImageDialog", Approved)
    if window.config.active_provider() is None:
        window.config.providers.append(ProviderConfig(name="p", base_url="https://x.test/v1"))
        window.config.active_provider_name = "p"
    monkeypatch.setattr(window.session, "image_client", lambda: mock_image_client(delay=0.5))
    rebuilds = counted_rebuilds(window, monkeypatch)
    window.transcript.failed_picture_action.emit(widget.job_id, "edit")
    assert len(rebuilds) == 1
    flush(app)
    assert not window.transcript.findChildren(FailedPictureWidget)
    assert len(window.transcript.findChildren(PendingPictureWidget)) == 1
    assert not window.image_jobs.failures
    wait_for(app, lambda: not window.image_jobs.pending())


def test_card_icons_read_each_picture_once(app, tmp_path, monkeypatch):
    """A story on disk makes its store anew each time it is asked: the cache
    took that for another story's and read every picture on every refresh.
    Each is read a few a tick once the list is built, and `ready` is told."""
    from PySide6.QtCore import QObject

    from sealedlore.gui.ref_images import CardIcons
    from sealedlore.storage import picture_store

    for story_id in ("s", "other"):
        picture_store.story_dir(story_id, tmp_path).mkdir(parents=True)
        write_story_file(story_id, "images/refs/a.png", PNG, tmp_path)
    reads: list[str] = []
    real = picture_store.DiskPictures.read
    monkeypatch.setattr(
        picture_store.DiskPictures,
        "read",
        lambda self, relative: reads.append(relative) or real(self, relative),
    )
    owner = QObject()
    told: list[int] = []
    icons = CardIcons(
        lambda: picture_store.DiskPictures("s", tmp_path), 24, lambda: told.append(1), owner
    )
    refs = [ImageRef(file="images/refs/a.png")]
    blank = icons.icon(refs)
    assert reads == [], "nothing read while the list is built"
    assert blank.pixmap(24, 24).toImage().pixelColor(12, 12).alpha() == 0
    wait_for(app, lambda: told)
    assert reads == ["images/refs/a.png"]
    assert icons.icon(refs).pixmap(24, 24).toImage().pixelColor(12, 12).alpha() > 0
    icons.icon(refs)
    flush(app)
    assert reads == ["images/refs/a.png"]
    other = CardIcons(
        lambda: picture_store.DiskPictures("other", tmp_path), 24, lambda: None, owner
    )
    other.icon(refs)
    wait_for(app, lambda: len(reads) == 2)


def test_save_all_saves_each_picture_once_and_no_hidden_card_s(
    app, window: MainWindow, tmp_path_factory, monkeypatch
):
    """The review: a picture drawn for a card was saved twice (by its id and
    by its card's name), a card the plot still hides was saved by name, and
    a GIF kept as PNG was saved under .gif."""
    from sealedlore.gui import file_dialogs
    from sealedlore.gui.image_dialog import named_for
    from sealedlore.models.image import GeneratedImage

    session = window.session
    store = session.pictures
    store.write("images/drawn.png", PNG)
    store.write("images/refs/drawn-copy.png", PNG)
    store.add_images(
        [GeneratedImage(id="drawn", file="images/drawn.png", prompt="p", model="m", size="1k")]
    )
    serrik, maela = session.cast[0], session.cast[1]
    serrik.reference_images.append(
        ImageRef(id="copy", file="images/refs/drawn-copy.png", drawn_as="drawn")
    )
    store.write("images/refs/secret.png", PNG)
    maela.reference_images.append(ImageRef(id="secret", file="images/refs/secret.png"))
    monkeypatch.setattr(type(session), "hidden_ids", lambda self: {maela.id})
    window.config.show_plot_spoilers = False
    window.refresh_images()
    story_ids = [
        window.images_panel.list.item(i).data(Qt.UserRole)
        for i in range(window.images_panel.list.count())
    ]
    assert "drawn" not in story_ids  # under its card only
    target = tmp_path_factory.mktemp("saved")
    monkeypatch.setattr(file_dialogs, "existing_directory", lambda *a, **k: str(target))
    window.save_all_pictures()
    saved = sorted(p.name for p in target.iterdir())
    assert not any(name.startswith("001-") for name in saved)  # not twice
    assert not any("maela" in name for name in saved)  # hidden
    assert "cast-serrik-vaun-2.png" in saved
    assert named_for("b.gif", PNG) == "b.png" and named_for("a.jpeg", b"\xff\xd8\xff") == "a.jpeg"


def test_the_media_tab_keeps_its_thumbnails(app, window: MainWindow, tmp_path: Path, monkeypatch):
    """Every listed picture was decoded afresh on every open of the Media
    tab and every picture that landed while it showed (the review, Oct 20
    2026), then read whole on every build to be told by its bytes: each is
    read once the page is built, kept by its file as it stands, and only what
    is listed is kept."""
    from sealedlore.gui import images_panel

    decoded = counted_decodes(monkeypatch)
    panel = window.images_panel
    panel._thumbs.forget()  # opening the story read it already
    window.refresh_images()
    assert decoded == [], "nothing decoded while the page is built"
    item = panel.cast_list.item(0)
    assert item.icon().isNull()
    wait_for(app, lambda: not item.icon().isNull())
    assert len(decoded) == 1  # Serrik's one picture
    assert item.icon().pixmap(images_panel.CARD_THUMB).width() == images_panel.CARD_THUMB
    window.refresh_images()
    window.refresh_images()
    pictures_read(window)
    assert len(decoded) == 1 and len(panel._thumbs._cache) == 1
    assert not panel.cast_list.item(0).icon().isNull(), "given at once when read before"

    # A picture landing on another card: that one alone is decoded.
    session = window.session
    write_story_file(session.story.id, "images/refs/maela.png", PNG, tmp_path)
    session.cast[1].reference_images.append(ImageRef(id="ref-2", file="images/refs/maela.png"))
    window.refresh_images()
    pictures_read(window)
    assert len(decoded) == 2 and len(panel._thumbs._cache) == 2
    # The same bytes under a new name are decoded once more; the old name's go.
    session.cast[1].reference_images[0].file = "images/refs/maela2.png"
    write_story_file(session.story.id, "images/refs/maela2.png", PNG, tmp_path)
    window.refresh_images()
    pictures_read(window)
    assert len(decoded) == 3 and len(panel._thumbs._cache) == 2
    # Nothing listed: nothing kept.
    panel.set_images([], None, set())
    assert len(panel._thumbs._cache) == 0 and len(decoded) == 3


def coloured(colour: str) -> bytes:
    from sealedlore.gui.ref_images import _encoded

    image = QImage(64, 64, QImage.Format_RGB32)
    image.fill(QColor(colour))
    return _encoded(image, "PNG")


def test_a_background_written_over_is_read_again_on_the_media_tab(
    app, window: MainWindow, monkeypatch
):
    """The background is written over under one name: the Media tab tells
    the new one by its file as it stands, not its name, and the old one's
    thumbnail goes."""
    session = window.session
    window._set_background_data(coloured("#cc2200"), ".png")
    pictures_read(window)
    decoded = counted_decodes(monkeypatch)
    panel = window.images_panel

    def background_colour() -> str:
        item = panel.list.item(0)
        assert item.data(Qt.UserRole) == "background"
        image = item.icon().pixmap(32, 32).toImage()
        return image.pixelColor(image.width() // 2, image.height() // 2).name()

    assert background_colour() == "#cc2200"
    window.refresh_images()
    assert decoded == []
    window._set_background_data(coloured("#2244cc"), ".png")
    assert session.story.background_image
    pictures_read(window)
    assert len(decoded) == 1 and background_colour() == "#2244cc"


def failing_image_client(
    error: Exception | None = None, calls: list | None = None, delay: float = 0.0
) -> ImageClient:
    def handler(request: httpx.Request) -> httpx.Response:
        time.sleep(delay)
        if calls is not None:
            calls.append(request)
        if error is not None:
            raise error
        return httpx.Response(500, text="the model is overloaded")

    return ImageClient(
        "https://nano-gpt.com/api/v1",
        "key",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )


def duellist_request(window: MainWindow, **changes) -> ImageRequest:
    return ImageRequest(
        **{
            "story_id": window.session.story.id,
            "model": "bytedance/seedream-v5.0-pro",
            "prompt": "A duellist.",
            "size": "16:9",
            "n": 1,
            "references": (),
            "anchor_node_id": "a0",
            "listed_price": 0.09,
            **changes,
        }
    )


def failed_widgets(app, window: MainWindow) -> list[FailedPictureWidget]:
    window.reload_transcript()
    flush(app)
    return window.transcript.findChildren(FailedPictureWidget)


def test_a_failed_picture_is_marked_where_it_was_meant_to_appear(app, window: MainWindow):
    """Live (Oct 2026): a Seedream picture took over five minutes, the wait
    gave up, and the only word was a status-bar notice that came and went.
    Now the failure stands where the picture would have been, until the
    author retries, edits or dismisses it."""
    window.image_jobs.start(duellist_request(window), failing_image_client())
    wait_for(app, lambda: not window.image_jobs.pending())
    flush(app)
    assert "Retry, Edit… and Dismiss" in window.statusBar().currentMessage()
    widgets = failed_widgets(app, window)
    assert len(widgets) == 1
    texts = " ".join(label.text() for label in widgets[0].findChildren(QLabel))
    assert "seedream-v5.0-pro" in texts and "HTTP 500" in texts
    # After passage a0, where the picture would have gone.
    column = window.transcript._layout
    order = [column.itemAt(i).widget() for i in range(column.count() - 1)]
    assert getattr(order[order.index(widgets[0]) - 1], "node_id", None) == "a0"
    # Dismiss takes it away.
    window.transcript.failed_picture_action.emit(widgets[0].job_id, "dismiss")
    assert not failed_widgets(app, window)
    assert not window.image_jobs.failures


def test_retry_sends_the_same_request_again(app, window: MainWindow, monkeypatch):
    request = duellist_request(window)
    window.image_jobs.start(request, failing_image_client())
    wait_for(app, lambda: not window.image_jobs.pending())
    (widget,) = failed_widgets(app, window)
    sent: list[ImageRequest] = []
    start = window.image_jobs.start

    def record(req, client, store=None):
        sent.append(req)
        return start(req, client, store)

    monkeypatch.setattr(window.image_jobs, "start", record)
    monkeypatch.setattr(window.session, "image_client", mock_image_client)
    window.transcript.failed_picture_action.emit(widget.job_id, "retry")
    assert sent == [request]
    wait_for(app, lambda: not window.image_jobs.pending())
    flush(app)
    assert not failed_widgets(app, window)
    assert len(load_generated_images(window.session.story.id, window.root)) == 1


def test_edit_opens_the_dialog_with_the_request_and_replaces_the_failure(
    app, window: MainWindow, monkeypatch
):
    use = window.session.image_ref_choices()[0].use
    window.image_jobs.start(
        duellist_request(window, references=(use,), direction="by torchlight"),
        failing_image_client(),
    )
    wait_for(app, lambda: not window.image_jobs.pending())
    (widget,) = failed_widgets(app, window)
    asked: list[dict] = []

    def generate_image(**kwargs):
        asked.append(kwargs)
        return False  # cancelled: the failure stays

    monkeypatch.setattr(window, "generate_image", generate_image)
    window.transcript.failed_picture_action.emit(widget.job_id, "edit")
    (kwargs,) = asked
    prefill = kwargs["prefill"]
    assert kwargs["anchor_id"] == "a0"
    assert prefill.prompt == "A duellist." and prefill.direction == "by torchlight"
    assert prefill.model == "bytedance/seedream-v5.0-pro" and prefill.size == "16:9"
    assert prefill.references == [use]
    # Replaced once the new one is drawing (generate_image dismisses it:
    # test_edit_on_a_failed_picture_rebuilds_the_transcript_once).
    assert kwargs["replaces"] == widget.job_id
    assert len(failed_widgets(app, window)) == 1


def test_a_picture_that_timed_out_says_it_may_still_be_charged(app, window: MainWindow):
    calls: list = []
    client = failing_image_client(httpx.ReadTimeout("The read operation timed out"), calls)
    window.image_jobs.start(duellist_request(window), client)
    wait_for(app, lambda: not window.image_jobs.pending())
    flush(app)
    # Never sent twice: it may be being made.
    assert len(calls) == 1
    (failure,) = window.image_jobs.failures.values()
    assert failure.timed_out
    assert "may still finish it" in window.statusBar().currentMessage()
    (widget,) = failed_widgets(app, window)
    texts = " ".join(label.text() for label in widget.findChildren(QLabel))
    assert "20 minutes" in texts and "charge" in texts


def test_a_stopped_picture_or_one_with_no_passage_leaves_no_mark(app, window: MainWindow):
    window.image_jobs.start(
        duellist_request(window, anchor_node_id=None, background=True), failing_image_client()
    )
    job = window.image_jobs.start(duellist_request(window), failing_image_client(delay=0.5))
    window.image_jobs.stop(job)
    wait_for(app, lambda: not window.image_jobs.pending())
    flush(app)
    assert not window.image_jobs.failures
    assert not failed_widgets(app, window)
