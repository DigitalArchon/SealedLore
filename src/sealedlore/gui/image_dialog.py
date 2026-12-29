"""Generate image: write a prompt, show the author everything, send only what they approve.

The dialog is the approval. Everything the request will carry is on screen:
the model, the size, how many pictures, the price, the reference pictures in
the order they are numbered, and the whole prompt, which the author may
change freely. Generate builds the request from exactly that (the prompt's
text as it stands, not even trimmed) and nothing changes it afterwards.

Writing the prompt is a call on the story's own model (`write_image_prompt`),
run on the dialog's worker; the picture is drawn in the background after the
dialog closes (`gui.image_jobs`).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QThread
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from sealedlore.engine.image_prompt import ImagePromptDraft, mentioned_numbers
from sealedlore.engine.image_variants import (
    family_id,
    family_of,
    fitting_model,
    picture_support,
    version_words,
)
from sealedlore.engine.images import ImageRequest
from sealedlore.engine.picture_styles import DEFAULT_LABEL, picture_words, style_label
from sealedlore.engine.places import PLACE_CAPTION, PLACE_CAPTION_AGAIN, place_size, place_title
from sealedlore.engine.portraits import picture_size, portrait_size
from sealedlore.engine.session import StorySession
from sealedlore.engine.session_images import DEFAULT_MAX_REFS
from sealedlore.engine.session_portraits import PORTRAIT_CAPTION
from sealedlore.gui import file_dialogs
from sealedlore.gui.cast_board import Thumbs
from sealedlore.gui.crop_dialog import cropped_picture
from sealedlore.gui.image_jobs import ImageCatalog
from sealedlore.gui.image_picker import ImagePickerDialog, pick_image_model
from sealedlore.gui.model_picker import ModelField
from sealedlore.gui.picture_cache import FIT
from sealedlore.gui.picture_style import (
    DEFAULT_TIP,
    WRITER_CHOOSES,
    WRITER_CHOOSES_TIP,
    PictureStyleField,
)
from sealedlore.gui.picture_words import SCENE_OVER, WORDS_ONLY
from sealedlore.gui.plain_text import literal, plain_tip
from sealedlore.gui.ref_images import (
    PICTURE_FILTER,
    THUMB,
    pixmap_of,
    store_reference,
)
from sealedlore.gui.sizing import GrowingText, enter_only_on_buttons, size_to_screen
from sealedlore.gui.worker import GenerationWorker, as_job
from sealedlore.gui.workers import WorkerThread, stop_then_let_go
from sealedlore.models.character import Character
from sealedlore.models.image import GeneratedImage, ImageRef, RefUse
from sealedlore.models.lore import LoreEntry
from sealedlore.providers.images import ImageModelInfo, parse_image_models
from sealedlore.providers.local_images import where_drawn
from sealedlore.storage.image_meta import raster_kind
from sealedlore.storage.picture_store import file_name
from sealedlore.storage.video_meta import VIDEO_SUFFIXES, video_kind

DIRECTION_HINT = (
    "Optional. Blank pictures what is happening now. Or say what you want:\n"
    "“The current scene, with the focus on my character in combat.”\n"
    "“Ignore the background chatter: a portrait of her reaction to what I just said.”"
)


# The caption a picture of a character in the scene is given on their card.
SCENE_CAPTION = "in the scene"


class ImageDialog(QDialog):
    def __init__(
        self,
        session: StorySession,
        *,
        anchor_id: str | None = None,
        prefill: GeneratedImage | None = None,
        catalog: ImageCatalog | None = None,
        browse: Callable[[str], str | None] | None = None,
        parent: QWidget | None = None,
        card: Character | None = None,
        background: bool = False,
        place_mode: bool = False,
        place: LoreEntry | None = None,
        location: str = "",
        source: ImageRef | None = None,
    ) -> None:
        """`card`: a picture of this character alone, as they are now in the
        story (In the scene… on their card): the direction says so, their
        pictures go as references, and the picture is added to their card.
        `background`: a picture to stand behind the story's text (Media →
        the background → Draw a new background…): the direction says so, it
        is wide, and it becomes the background once drawn. `place_mode`: a
        picture of the place the scene is at (`location`), nobody in it,
        for its lore entry `place` (made on Generate when there is none),
        shown behind the story while the scene is there; with a picture
        already, the same place again as it is now, the last picture sent as
        a reference (engine/places.py). `source`: a picture kept on the card
        or the place from a picture of the story (engine/picture_use.py):
        it goes as the one reference, and the direction asks for a portrait
        of the person it shows, or the place it shows with nobody in it; the
        drawing becomes the portrait, or the place's current picture."""
        super().__init__(parent)
        self.card = card
        self.background = background
        self.place_mode = place_mode
        self.place = place
        self.location = location
        self.source = source
        self.again = place is not None and bool(place.reference_images)
        # A lore entry made for the place on Generate: the window refreshes.
        self.made_place = False
        if card is not None and source is not None:
            title = f"A portrait of {card.name} from the picture"
        elif card is not None:
            title = f"{card.name} in the scene"
        elif place_mode and source is not None:
            title = f"{place.title if place is not None else 'The place'} from the picture"
        elif place_mode:
            name = place.title if place is not None else place_title(location) or "this place"
            title = f"New picture of {name}" if self.again else f"Picture of {name}"
        else:
            title = "Draw the background" if background else "Draw a picture"
        self.setWindowTitle(title)
        self._browse = browse
        self.setMinimumWidth(720)
        size_to_screen(self, 0.55, 0.88)
        self.session = session
        # The private scene this is opened in: what is typed here is its.
        self._scene = session.open_span
        # The references' thumbnails, each read once while the dialog lives,
        # a few a tick (a list made again as they change read them all).
        self._thumbs = Thumbs(lambda: session.pictures, lambda: None, self, shape=FIT)
        self.anchor_id = anchor_id or session.story.active_leaf_id
        self.request: ImageRequest | None = None
        self._choices = session.image_ref_choices(self.anchor_id)
        self._refs: list[RefUse] = []
        # The author changed the references after the prompt was written.
        self._refs_edited = False
        self._written_with: list[str] | None = None
        self._worker: GenerationWorker | None = None
        self._thread: QThread | None = None
        self._closing = False
        self._draft: ImagePromptDraft | None = None
        self._failure: str | None = None
        # The prompt as the writer last gave it, the style line it was given,
        # and a style chosen while it was being written.
        self._written_prompt: str | None = None
        # The prompt it opened with (Generate again, Edit…): not the author's
        # typing, nothing to ask about on Cancel. Set once filled in.
        self._opened_prompt: str | None = None
        self._written_lead = ""
        self._writing_lead = ""
        self._again = False
        self._catalog = catalog
        # The catalog's listing when there is one: during a memory-only chat
        # a fresh one is held there, not in the config.
        self._models: list[ImageModelInfo] = (
            catalog.models
            if catalog is not None
            else parse_image_models({"data": session.config.image_models})
        )

        self._build()
        if card is not None:
            self._for_card(card)
        if background and prefill is None:
            self.direction.setPlainText(session.texts["pictures.background"])
        if place_mode and prefill is None:
            self._for_place()
        if prefill is not None:
            self._prefill(prefill)
            self._opened_prompt = self.prompt.toPlainText()
        # A place's picture is a card's: the portrait model draws it (FLUX.3
        # Klein by default; the author, Oct 24 2026: Klein for all of these).
        first_model = (
            session.config.portrait_model
            if place_mode or source is not None
            else session.config.image_model
        )
        self._fill_models(prefill.model if prefill is not None else first_model)
        if prefill is not None:
            self._select_size(prefill.size)
        self._sync()
        if catalog is not None:
            catalog.changed.connect(self._on_listing)
            catalog.ensure()

    # --- layout -------------------------------------------------------------

    def _build(self) -> None:
        where = "the moment the story is at now"
        if self.anchor_id and self.anchor_id != self.session.story.active_leaf_id:
            where = "the moment the chosen passage ends on"
        what = f"A picture of {where}."
        if self.background:
            what = (
                "A picture to stand behind the story's text: it becomes the background once "
                "it is drawn, and the old one stays in Media when it was drawn here."
            )
        if self.card is not None and self.source is not None:
            what = (
                f"A portrait of {self.card.name} drawn from the part of the picture you kept, "
                "which goes with the prompt as image 1: it becomes their portrait, and the "
                "part stays among their pictures."
            )
        elif self.place_mode and self.source is not None:
            what = (
                "A picture of the place shown in the part you kept, which goes with the "
                "prompt as image 1, with nobody in it: it becomes the place's picture, shown "
                "behind the story's text while the story is there, and the part stays among "
                "the place's pictures."
            )
        elif self.place_mode:
            what = (
                "A picture of the place itself, as it is now, with nobody in it: it goes on "
                "the place's lore entry (made for it if there is none) and stands behind the "
                "story's text while the story is there."
                + (
                    " The place's last picture goes with the prompt, so the model keeps the "
                    "place and shows what has changed."
                    if self.again
                    else ""
                )
            )
        intro = QLabel(
            f"{what} A model that has read the story writes a prompt; you check and edit "
            "it, and nothing is sent until you press Generate. The picture is drawn in the "
            "background while you play on."
        )
        intro.setWordWrap(True)
        intro.setObjectName("hintLabel")
        # In a private scene the prompt is written by the private model, but
        # the picture is made elsewhere and kept with the story.
        self.private_warning = QLabel(
            "Private scene: the prompt is written by your private model, but the image "
            "model below is not private. The prompt and any "
            "reference pictures are sent to it, and the picture and its prompt are saved "
            "with the story on disk, even if the scene is kept in memory only (your "
            "direction above is then not saved)."
        )
        self.private_warning.setObjectName("warningLabel")
        self.private_warning.setWordWrap(True)
        tee_chat = self.session.tee_chat
        if tee_chat:
            kept = (
                "kept in memory with the chat, never on disk"
                if self.session.memory_only
                else "saved with the chat"
            )
            self.private_warning.setText(
                "TEE chat: the prompt is written by the chat's own model, but the image "
                "model below is not private. The prompt and any reference pictures are sent "
                f"to it, and the picture and its prompt are {kept}."
            )
        drawn = self._drawn_where()
        if drawn:
            # A server of the author's own: the picture never leaves.
            kept = (
                "kept in memory with the chat, never on disk"
                if tee_chat and self.session.memory_only
                else "saved with the " + ("chat" if tee_chat else "story on disk")
            )
            self.private_warning.setText(
                ("TEE chat" if tee_chat else "Private scene")
                + ": the prompt is written by "
                + ("the chat's own model" if tee_chat else "your private model")
                + f", and the picture is drawn {drawn}, by your own server: the prompt and "
                f"any reference pictures go nowhere else. The picture and its prompt are {kept}."
            )
            self.private_warning.setObjectName("hintLabel")
        self.private_warning.setVisible(self.session.in_private or tee_chat)

        self.direction = GrowingText(lines=3, most=8)
        self.direction.setPlaceholderText(DIRECTION_HINT)
        self.write_button = QPushButton("Write prompt")
        self.write_button.clicked.connect(self._write)
        # Who writes the prompt: blank is the story model. Playtesting: the
        # setting was in Settings → Models only, so in play it couldn't be
        # found. A choice here is kept as that same setting.
        # Labelled by its endpoint: a private scene's on the scene's own.
        self.writer = ModelField(
            self.session.prompt_writer_chosen(),
            self._browse,
            privacy_of=self.session.privacy,
            role="image_prompt",
        )
        self.writer.setPlaceholderText(self.session.model or "the story's model")
        if self.session.in_private:
            self.writer.setText(self.session.open_span.model)
            self.writer.setReadOnly(True)
        elif tee_chat:
            # A TEE chat's prompt is written by its own model (session_images).
            self.writer.setText(self.session.model)
            self.writer.setReadOnly(True)
        self.writer.textChanged.connect(lambda _text: self._show_writer())
        self._show_writer()
        # The style, the story's unless changed for this picture alone (the
        # author, Nov 3 2026: "a glamorous or anime style picture of a scene").
        story = self.session.story
        self.style = PictureStyleField(
            story.picture_style,
            story.image_style,
            texts=self.session.texts,
            default=(WRITER_CHOOSES, WRITER_CHOOSES_TIP)
            if story.chat
            else (DEFAULT_LABEL, DEFAULT_TIP),
        )
        self.style.changed.connect(self._on_style_changed)
        self.style_note = QLabel(
            "For this picture only."
            if story.chat
            else "For this picture only: the story's own is "
            f"{style_label(story.picture_style, story.image_style)} (Story → Setup… → About)."
        )
        self.style_note.setObjectName("hintLabel")
        self.style_note.setWordWrap(True)
        self.busy = QProgressBar()
        self.busy.setRange(0, 0)
        self.busy.setMaximumHeight(6)
        self.busy.setTextVisible(False)
        self.busy.hide()
        self.status = QLabel("")
        self.status.setObjectName("hintLabel")
        self.status.setWordWrap(True)
        self.status.hide()

        self.prompt = GrowingText(lines=8, most=30, fill=True)
        self.prompt.setPlaceholderText(
            "Press Write prompt, or write your own. This text is sent exactly as it is here."
        )
        self.prompt.textChanged.connect(self._sync)

        self.refs = QListWidget()
        self.refs.setObjectName("refImageList")
        self.refs.setViewMode(QListWidget.IconMode)
        self.refs.setFlow(QListWidget.LeftToRight)
        self.refs.setWrapping(False)
        self.refs.setMovement(QListWidget.Static)
        self.refs.setIconSize(QSize(THUMB, THUMB))
        self.refs.setFixedHeight(THUMB + 44)
        self.refs.setGridSize(QSize(THUMB + 64, THUMB + 28))
        self.refs.setWordWrap(False)
        self.refs.setTextElideMode(Qt.ElideRight)
        self.refs.setSelectionMode(QAbstractItemView.SingleSelection)
        self.refs.currentRowChanged.connect(lambda _row: self._sync_ref_buttons())
        self.add_ref = QToolButton()
        self.add_ref.setText("Add…")
        self.add_ref.setPopupMode(QToolButton.InstantPopup)
        self.add_ref.setMenu(QMenu(self.add_ref))
        self.add_ref.menu().aboutToShow.connect(self._fill_add_menu)
        self.remove_ref = QToolButton()
        self.remove_ref.setText("Remove")
        self.remove_ref.clicked.connect(self._remove_ref)
        self.left_ref = QToolButton()
        self.left_ref.setText("◀")
        self.left_ref.setToolTip("Move earlier: a lower image number")
        self.left_ref.clicked.connect(lambda: self._move_ref(-1))
        self.right_ref = QToolButton()
        self.right_ref.setText("▶")
        self.right_ref.setToolTip("Move later: a higher image number")
        self.right_ref.clicked.connect(lambda: self._move_ref(1))
        ref_buttons = QHBoxLayout()
        ref_buttons.setContentsMargins(0, 0, 0, 0)
        for button in (self.add_ref, self.remove_ref, self.left_ref, self.right_ref):
            ref_buttons.addWidget(button)
        ref_buttons.addStretch(1)
        self.ref_note = QLabel("")
        self.ref_note.setObjectName("hintLabel")
        self.ref_note.setWordWrap(True)

        # Typed, or chosen with Browse… from a searchable table, as a text
        # model is (gui/image_picker.py).
        self.model = ModelField(
            "",
            self._browse_image_models if self._catalog is not None else None,
            pictures=self._picture_support,
        )
        self.model.setMinimumWidth(260)
        self.model.textChanged.connect(self._on_model_changed)
        self.size_choice = QComboBox()
        self.size_choice.setEditable(True)
        self.size_choice.currentTextChanged.connect(self._sync)
        self.count = QSpinBox()
        self.count.setRange(1, 4)
        self.count.setValue(self.session.config.image_count)
        self.count.valueChanged.connect(self._sync)
        self.price = QLabel("")
        self.price.setObjectName("hintLabel")
        settings = QHBoxLayout()
        settings.addWidget(QLabel("Model"))
        settings.addWidget(self.model, 1)
        settings.addWidget(QLabel("Size"))
        settings.addWidget(self.size_choice)
        settings.addWidget(QLabel("Pictures"))
        settings.addWidget(self.count)

        self.warning = QLabel("")
        self.warning.setObjectName("warningLabel")
        self.warning.setWordWrap(True)
        self.warning.hide()

        self.buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.generate_button = QPushButton("Generate")
        self.generate_button.setObjectName("sendButton")
        # Enter in a field never draws (`keyPressEvent`): turning the default
        # off here wasn't enough, the button box makes it default on show.
        self.generate_button.setAutoDefault(False)
        self.buttons.addButton(self.generate_button, QDialogButtonBox.AcceptRole)
        self.generate_button.clicked.connect(self._approve)
        self.buttons.rejected.connect(self.reject)

        direction_row = QHBoxLayout()
        direction_row.addWidget(self.direction, 1)
        direction_row.addWidget(self.write_button, 0, Qt.AlignTop)

        form = QFormLayout()
        if self.place_mode:
            # The entry the picture goes on: named here for a new one.
            self.place_name = QLineEdit(
                self.place.title if self.place is not None else place_title(self.location)
            )
            self.place_name.setMaxLength(60)
            self.place_name.setReadOnly(self.place is not None)
            self.place_name.setToolTip(
                "The lore entry the picture is kept on: the one the scene's location names, "
                "or a new one by this name."
            )
            form.addRow("Place", self.place_name)
        form.addRow("Direction", direction_row)
        form.addRow("Style", self.style)
        form.addRow("", self.style_note)
        form.addRow("Prompt written by", self.writer)
        form.addRow("", self.busy)
        form.addRow("", self.status)
        form.addRow("Prompt", self.prompt)
        refs_box = QVBoxLayout()
        refs_box.setContentsMargins(0, 0, 0, 0)
        refs_box.addWidget(self.refs)
        refs_box.addLayout(ref_buttons)
        refs_box.addWidget(self.ref_note)
        refs_host = QWidget()
        refs_host.setLayout(refs_box)
        form.addRow("References", refs_host)
        form.addRow("", settings)
        form.addRow("", self.price)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addWidget(self.private_warning)
        layout.addLayout(form)
        layout.addWidget(self.warning)
        layout.addWidget(self.buttons)

    def _for_card(self, card: Character) -> None:
        """In the scene…: the direction, and the character's own pictures as
        the references (their portrait first), kept whatever the writer
        lists. With a `source`, a portrait from that picture alone."""
        if self.source is not None:
            self.direction.setPlainText(self.session.picture_from_direction(card))
            self._set_refs([self._source_use(card)])
        else:
            self.direction.setPlainText(self.session.scene_direction(card))
            uses = [c.use for c in self._choices if c.use.owner_id == card.id]
            self._set_refs(uses[: max(1, self._max_refs())])
        self._refs_edited = True
        self._written_with = [use.ref_id for use in self._refs]

    def _source_use(self, card) -> RefUse:
        """The kept part as the one reference (it is on the card now)."""
        source = self.source
        found = [c.use for c in self._choices if c.use.ref_id == source.id]
        if found:
            return found[0]
        person = isinstance(card, Character)
        return RefUse(
            owner_kind="character" if person else "lore",
            owner_id=card.id,
            owner_name=card.name if person else card.title,
            ref_id=source.id,
            file=source.file,
            caption=source.caption,
        )

    def _for_place(self) -> None:
        """A picture of the place: the direction, and for a place with a
        picture already, that picture as the reference (the same place as
        it is now). With a `source`, the place shown in that picture."""
        if self.source is not None and self.place is not None:
            self.direction.setPlainText(self.session.picture_from_direction(self.place))
            self._set_refs([self._source_use(self.place)])
            self._refs_edited = True
            self._written_with = [use.ref_id for use in self._refs]
            return
        name = self.place.title if self.place is not None else place_title(self.location)
        self.direction.setPlainText(self.session.place_direction(name, again=self.again))
        if self.again and self.place is not None:
            last = self.place.reference_images[-1]
            uses = [c.use for c in self._choices if c.use.ref_id == last.id]
            if not uses:
                uses = [
                    RefUse(
                        owner_kind="lore",
                        owner_id=self.place.id,
                        owner_name=self.place.title,
                        ref_id=last.id,
                        file=last.file,
                        caption=last.caption,
                    )
                ]
            self._set_refs(uses[:1])
            self._refs_edited = True
            self._written_with = [use.ref_id for use in self._refs]

    def _prefill(self, image: GeneratedImage) -> None:
        open_span = self.session.open_span
        in_its_scene = image.private_span is None or (
            open_span is not None and open_span.id == image.private_span
        )
        if in_its_scene:
            self.direction.setPlainText(image.direction)
        # A direction from a private scene that has ended is never offered to
        # another model's prompt writer: the approved prompt alone comes back.
        self.prompt.setPlainText(image.prompt)
        refs = list(image.references)
        if not in_its_scene:
            # Nor are its references' captions as the scene's writer saw them:
            # one from a scene picture since deleted held the start of its
            # prompt. Each takes the caption it is offered with now, or none.
            now = {choice.use.ref_id: choice.use.caption for choice in self._choices}
            refs = [use.model_copy(update={"caption": now.get(use.ref_id, "")}) for use in refs]
        self._set_refs(refs)
        self._written_with = [use.ref_id for use in image.references]

    # --- the image models ---------------------------------------------------

    def sent_model(self) -> str:
        """The version of the chosen model the request goes to: its edit
        version when pictures go with the prompt and it takes none, its text
        version when none go and it is an edit version
        (engine/image_variants.py)."""
        return fitting_model(self.model.text().strip(), len(self._refs), self._models)

    def _info(self) -> ImageModelInfo | None:
        wanted = self.sent_model()
        return next((info for info in self._models if info.id == wanted), None)

    def _picture_support(self, model: str) -> tuple[str, str]:
        return picture_support(model, self._models)

    def _fill_models(self, selected: str) -> None:
        # The model, never one of its versions (they are chosen for what is sent).
        selected = family_id(selected, self._models)
        self.model.blockSignals(True)
        self.model.setText(selected)
        self.model.blockSignals(False)
        self._on_model_changed()

    def _browse_image_models(self, current: str) -> str | None:
        return pick_image_model(self._catalog, current, self)

    def _on_model_changed(self, *_args) -> None:
        info = self._info()
        self.model.setToolTip(
            ImagePickerDialog._describe(info)
            if info is not None
            else "The model that draws: type its id, or Choose… from the endpoint's image models."
        )
        current = self.size_choice.currentText()
        self.size_choice.blockSignals(True)
        self.size_choice.clear()
        sizes = list(info.resolutions) if info is not None else []
        for size in sizes:
            price = info.price(size) if info is not None else None
            self.size_choice.addItem(size)
            if price is not None:
                self.size_choice.setItemData(
                    self.size_choice.count() - 1,
                    plain_tip(f"${price:.3f} a picture"),
                    Qt.ToolTipRole,
                )
        wanted = current or self.session.config.image_size
        if self.background and not current and info is not None:
            wanted = picture_size(info, landscape=True)  # wide, behind the text
        elif self.place_mode and not current and info is not None:
            wanted = place_size(info)  # wide, or the largest square (Klein)
        elif self.card is not None and self.source is not None and not current and info is not None:
            wanted = portrait_size(info)  # a portrait, tall where the model draws one
        if wanted not in sizes and sizes:
            wanted = (
                self.session.config.image_size
                if self.session.config.image_size in sizes
                else sizes[0]
            )
        self.size_choice.setCurrentText(wanted)
        self.size_choice.blockSignals(False)
        self.count.setMaximum(info.max_outputs if info is not None else 4)
        self._set_refs(self._refs)
        self._sync()

    def _select_size(self, size: str) -> None:
        self.size_choice.setCurrentText(size)

    def _on_listing(self) -> None:
        if self._catalog is None:
            return
        self._models = self._catalog.models
        self._fill_models(self.model.text().strip() or self.session.config.image_model)
        self.model.show_pictures()

    # --- references ---------------------------------------------------------

    def _max_refs(self) -> int:
        # The model as a whole: its edit version takes them when they go.
        family = family_of(self.model.text().strip(), self._models)
        return family.max_pictures if family is not None else DEFAULT_MAX_REFS

    def _set_refs(self, refs: list[RefUse]) -> None:
        self._refs = refs
        self._thumbs.cancel_fills()  # their items go now
        self.refs.clear()
        for number, use in enumerate(refs, start=1):
            caption = f" ({use.caption})" if use.caption else ""
            item = QListWidgetItem(f"{number} · {use.owner_name}")
            item.setToolTip(f"image {number}: {use.owner_name}{caption}")
            self.refs.addItem(item)
            self._thumbs.fill(
                use.file, THUMB, THUMB, lambda pixmap, item=item: item.setIcon(QIcon(pixmap))
            )
        self._sync_ref_buttons()
        self._sync()

    def _sync_ref_buttons(self) -> None:
        row = self.refs.currentRow()
        # Not while the prompt is written: the writer's own list takes their
        # place when it comes, and one added meanwhile was lost with no word.
        free = self._worker is None
        # A picture can always be added from disk, so there is always a choice.
        self.add_ref.setEnabled(free and self._max_refs() > 0)
        self.remove_ref.setEnabled(free and row >= 0)
        self.left_ref.setEnabled(free and row > 0)
        self.right_ref.setEnabled(free and 0 <= row < len(self._refs) - 1)

    def _fill_add_menu(self) -> None:
        menu = self.add_ref.menu()
        menu.clear()
        used = {use.ref_id for use in self._refs}
        for choice in self._choices:
            if choice.use.ref_id in used:
                continue
            use = choice.use
            label = use.owner_name + (f" — {use.caption}" if use.caption else "")
            action = menu.addAction(literal(label) + ("  (in the scene)" if choice.present else ""))
            action.triggered.connect(lambda _checked=False, u=use: self._add(u))
        # Any picture can be added, in a story as in a chat: one that belongs
        # to no card (a place, an object, a pose) had no way in. It was a
        # chat's alone, since a chat has no cards to hold pictures.
        if not menu.isEmpty():
            menu.addSeparator()
        menu.addAction("Add a picture from disk…").triggered.connect(self._add_from_disk)

    def _add_from_disk(self) -> None:
        """The story's own reference picture, on no card: copied into the
        story, kept on it (`Story.reference_images`), and attached here."""
        path, _ = file_dialogs.open_file_name(
            self, "Add a reference picture", str(Path.home()), PICTURE_FILTER
        )
        if not path:
            return
        session = self.session
        try:
            picture = cropped_picture(self, Path(path))
            if picture is None:
                return
            ref = store_reference(*picture, session.pictures)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Couldn't add the picture", str(exc))
            return
        session.story.reference_images.append(ref)
        session.save()
        self._choices = session.image_ref_choices(self.anchor_id)
        added = next((c.use for c in self._choices if c.use.ref_id == ref.id), None)
        if added is not None:
            self._add(added)

    def _add(self, use: RefUse) -> None:
        self._refs_edited = True
        self._set_refs([*self._refs, use])

    def _remove_ref(self) -> None:
        row = self.refs.currentRow()
        if row >= 0:
            self._refs_edited = True
            self._set_refs([use for i, use in enumerate(self._refs) if i != row])

    def _move_ref(self, step: int) -> None:
        row = self.refs.currentRow()
        target = row + step
        if row < 0 or not 0 <= target < len(self._refs):
            return
        refs = list(self._refs)
        refs[row], refs[target] = refs[target], refs[row]
        self._refs_edited = True
        self._set_refs(refs)
        self.refs.setCurrentRow(target)

    # --- writing the prompt ---------------------------------------------------

    def writer_model(self) -> str | None:
        """The writer chosen here, None for the story model (or in private, or
        in a TEE chat, whose own model writes)."""
        if self.session.in_private or self.session.tee_chat:
            return None
        return self.writer.text().strip() or None

    def _writer_name(self) -> str:
        if self.session.in_private:
            return self.session.open_span.model
        return self.writer_model() or self.session.model

    def _show_writer(self) -> None:
        name = self._writer_name()
        if self.session.in_private:
            tip = f"Your private model, {name}, writes the prompt from the scene."
        elif name == self.session.model:
            tip = f"Ask {name} to write the prompt from the story (one call on its cached prompt)."
        else:
            tip = (
                f"Ask {name} to write the prompt from the story. It isn't the story's model, "
                "so it reads the whole story without the storyteller's cache."
            )
        self.write_button.setToolTip(tip)
        self.writer.setToolTip(
            tip if self.session.in_private else tip + " Blank: the story's model."
        )

    def _write(self) -> None:
        if self._worker is not None:
            return
        if self.session.open_span is not self._scene:
            self._show_status(SCENE_OVER)  # never to the story's own model
            return
        direction = self.direction.toPlainText().strip()
        fixed = list(self._refs) if self._refs_edited else None
        max_refs = self._max_refs()
        session = self.session
        anchor = self.anchor_id
        model = self.writer_model()
        style = self.style.value()
        self._writing_lead = picture_words(session.story, session.texts, style)[0]
        self._draft, self._failure = None, None

        @as_job
        def job():
            self._draft = session.write_image_prompt(
                direction,
                anchor_id=anchor,
                max_refs=max_refs,
                fixed=fixed,
                model=model,
                style=style,
            )

        writer_provider = session.private_provider if session.in_private else session.provider
        worker = GenerationWorker(job, provider=writer_provider)
        thread = WorkerThread(self, session=session)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.failed.connect(self._on_write_failed)
        worker.finished.connect(thread.quit)
        thread.finished.connect(self._on_written)
        self._worker, self._thread = worker, thread
        self._set_running(True)
        self._show_status(f"Writing the prompt with {self._writer_name()}…")
        thread.start()

    def _on_write_failed(self, message: str) -> None:
        self._failure = message

    def _on_written(self) -> None:
        self._worker, self._thread = None, None
        self._set_running(False)
        if self._closing:
            super().reject()
            return
        if self._failure is not None:
            self._show_status(f"The prompt couldn't be written: {self._failure}")
            return
        draft = self._draft
        if draft is None:
            self._show_status("Stopped before a prompt was written.")
            return
        self.prompt.setPlainText(draft.prompt)
        self._written_prompt, self._written_lead = draft.prompt, self._writing_lead
        if self._again:
            # A style chosen while this was written: written again in it.
            self._again = False
            self._write()
            return
        self._refs_edited = False
        self._set_refs(list(draft.references))
        self._written_with = [use.ref_id for use in draft.references]
        note = "Check the prompt and the pictures, change anything, then Generate."
        if draft.dropped:
            note += (
                f" (Left out references it named that weren't offered: {', '.join(draft.dropped)}.)"
            )
        self._show_status(note)

    def _on_style_changed(self) -> None:
        """Another style for this picture: a prompt the writer gave and nobody
        changed is written again in it; one the author changed has its style
        line swapped when it still opens with the old one, else is left as
        they wrote it."""
        if self._worker is not None:
            self._again = True
            return
        text = self.prompt.toPlainText()
        if not text.strip():
            return  # Write prompt will use it
        if text == self._written_prompt:
            self._write()
            return
        session = self.session
        words = picture_words(session.story, session.texts, self.style.value())[0]
        old = self._written_lead
        if old and text.startswith(f"{old}. "):
            rest = text[len(old) + 2 :]
            self.prompt.setPlainText(f"{words}. {rest}" if words else rest)
            self._written_lead = words
            self._show_status(
                "Its style line is changed. Write prompt writes the rest for the style too."
            )
        else:
            self._show_status(
                "The prompt is as you wrote it: change its style there, or press Write prompt."
            )

    def _set_running(self, running: bool) -> None:
        self.busy.setVisible(running)
        self.write_button.setEnabled(not running)
        self.direction.setReadOnly(running)
        self.prompt.setReadOnly(running)
        self._sync()  # Generate by the same rules as always (a model, a size)

    def _show_status(self, text: str) -> None:
        self.status.setText(text)
        self.status.show()

    # --- checks and approval --------------------------------------------------

    def _problems(self) -> list[str]:
        problems: list[str] = []
        info = self._info()
        text = self.prompt.toPlainText()
        if not self.model.text().strip():
            problems.append("No model: choose the one that draws the picture (Model, below).")
        if info is not None and self._refs and info.max_inputs == 0:
            problems.append(
                f"{info.name} takes no reference pictures: they won't be sent. Remove them, "
                "or choose a model that takes them."
            )
        elif info is not None and len(self._refs) > info.max_inputs:
            problems.append(f"{info.name} takes at most {info.max_inputs} reference pictures.")
        numbers = mentioned_numbers(text)
        beyond = sorted(n for n in numbers if n > len(self._sent_refs()))
        if beyond:
            names = ", ".join(f"image {n}" for n in beyond)
            count = len(self._sent_refs())
            attached = f"{count} picture{'s are' if count != 1 else ' is'} attached"
            problems.append(f"The prompt mentions {names}, but {attached}.")
        if (
            self._written_with is not None
            and [use.ref_id for use in self._refs] != self._written_with
            and numbers
        ):
            problems.append(
                "The pictures changed since the prompt was written; it refers to them by "
                "number, so check it matches (or press Write prompt again)."
            )
        return problems

    def _drawn_where(self) -> str:
        """ "on this computer" or "on your own network" when pictures are drawn
        by a server of the author's own there (providers/local_images.py)."""
        media = self.session.config.images()
        return where_drawn(media.api, media.base_url) if media is not None else ""

    def _sent_refs(self) -> list[RefUse]:
        info = self._info()
        if info is not None and info.max_inputs == 0:
            return []
        return list(self._refs)

    def _sync(self, *_args) -> None:
        info = self._info()
        size = self.size_choice.currentText().strip()
        n = self.count.value()
        price = info.price(size) if info is not None else None
        drawn = self._drawn_where()
        if price == 0 and drawn:
            self.price.setText(f"No charge: drawn {drawn}, by your own server.")
            self.generate_button.setText(self._generate_word())
        elif price is not None:
            self.price.setText(
                f"${price:.3f} a picture × {n} = about ${price * n:.3f}, as listed by the endpoint"
            )
            self.generate_button.setText(f"{self._generate_word()} (~${price * n:.3f})")
        else:
            self.price.setText(
                "Price unknown: the endpoint lists no price a picture for this model "
                "(OpenRouter prices some by the image token or the megapixel). What it "
                "charges is kept once the picture is made."
            )
            self.generate_button.setText(self._generate_word())
        sent = self.sent_model()
        if sent and sent != self.model.text().strip():
            self.price.setText(self.price.text() + " · " + version_words(sent, len(self._refs)))
        accepts = info is None or info.max_inputs > 0
        sending = len(self._sent_refs())
        if not self._choices:
            self.ref_note.setText(
                f"{WORDS_ONLY} There are no reference pictures in this story yet: add them "
                "to characters and lore entries (the Cast board and the Lore page) to keep "
                "their look."
            )
        elif not accepts:
            self.ref_note.setText(f"{WORDS_ONLY} This model takes no reference pictures.")
        elif not sending:
            self.ref_note.setText(f"{WORDS_ONLY} Add… a picture to keep a look.")
        else:
            what = "this picture" if sending == 1 else f"these {sending} pictures"
            self.ref_note.setText(
                f"Sent with the prompt: {what}, numbered as shown. The prompt refers to them "
                "as “image 1”, “image 2”…"
            )
        problems = self._problems()
        self.warning.setText("\n".join(problems))
        self.warning.setVisible(bool(problems))
        running = self._worker is not None
        # Off with no model, and the warning says so: on, it did nothing.
        model = bool(self.model.text().strip())
        self.generate_button.setEnabled(
            not running and bool(self.prompt.toPlainText().strip()) and bool(size) and model
        )
        self.generate_button.setToolTip("" if model else "Choose the model that draws it first.")
        self._sync_ref_buttons()

    def _generate_word(self) -> str:
        return "Generate anyway" if self.session.in_private else "Generate"

    def _approve(self) -> None:
        text = self.prompt.toPlainText()
        size = self.size_choice.currentText().strip()
        model = self.model.text().strip()
        if not text.strip() or not size or not model:
            return
        info = self._info()
        card_id = self.card.id if self.card is not None else None
        card_first = False
        card_caption = SCENE_CAPTION if self.card is not None else ""
        if self.card is not None and self.source is not None:
            # Drawn from the part kept: it is the portrait now.
            card_first, card_caption = True, PORTRAIT_CAPTION
        if self.place_mode:
            # The entry the picture is kept on, made now when there is none.
            if self.place is None:
                self.place = self.session.ensure_place_entry(self.place_name.text(), self.location)
                self.made_place = True
            card_id = self.place.id
            # A first picture goes first; after that the newest, last, is the
            # place's (engine/places.py). Drawn from a kept part, the part
            # is already on the entry: the drawing goes after it, newest.
            card_first = not self.place.reference_images
            card_caption = PLACE_CAPTION_AGAIN if self.again else PLACE_CAPTION
        self.request = ImageRequest(
            story_id=self.session.story.id,
            # The version the pictures sent call for (what the price line said).
            model=self.sent_model(),
            # Exactly what is on screen.
            prompt=text,
            size=size,
            n=self.count.value(),
            references=tuple(self._sent_refs()),
            # A background pictures no passage: it stands behind them all;
            # nor does a place's picture, kept on its entry, nor a portrait
            # drawn from a kept part.
            anchor_node_id=(
                None
                if self.background or self.place_mode or self.source is not None
                else self.anchor_id
            ),
            direction=self.direction.toPlainText().strip(),
            listed_price=info.price(size) if info is not None else None,
            private_span=self._scene.id if self._scene is not None else None,
            # A memory-only scene's direction describes the scene: not written down.
            direction_kept=not (self._scene is not None and self._scene.keep == "memory"),
            card_id=card_id,
            card_first=card_first,
            card_caption=card_caption,
            background=self.background,
        )
        self.accept()

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt naming
        """Enter in a field never sends the picture: it presses only a push
        button that has the focus (gui/sizing.py `enter_only_on_buttons`).
        Enter in Model, Size, Pictures or Prompt written by drew and paid."""
        if not enter_only_on_buttons(self, event):
            super().keyPressEvent(event)

    def _closed_letting_go(self) -> None:
        """Its job didn't end in time after Cancel, and was let go of
        (gui/workers.stop_then_let_go): the dialog closes now. It used to
        stay until the job ended, if ever."""
        self._worker, self._thread = None, None
        super().reject()

    def reject(self) -> None:
        if self._worker is not None:
            self._closing = True
            self._worker.stop()
            self._show_status("Stopping…")
            stop_then_let_go(
                self, self._thread, self._worker, self._on_written, self._closed_letting_go
            )
            return
        text = self.prompt.toPlainText()
        if text.strip() and text not in (self._written_prompt, self._opened_prompt):
            # A prompt changed by hand: asked about before it is lost.
            answer = QMessageBox.question(
                self,
                "Discard your prompt?",
                "Close without drawing? The changes you made to the prompt are lost.",
                QMessageBox.Discard | QMessageBox.Cancel,
                QMessageBox.Cancel,
            )
            if answer != QMessageBox.Discard:
                return
        super().reject()


class FitPicture(QWidget):
    """A picture scaled to fit the widget, both ways."""

    def __init__(self, pixmap: QPixmap) -> None:
        super().__init__()
        self._pixmap = pixmap

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt naming
        return self._pixmap.size().scaled(1100, 800, Qt.KeepAspectRatio)

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt naming
        if self._pixmap.isNull():
            return
        # Smaller to fit, never larger than the picture is: a small one blown
        # up to the window only blurred.
        room = self._pixmap.size().boundedTo(self.size())
        scaled = self._pixmap.scaled(room, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        painter = QPainter(self)
        painter.drawPixmap(
            (self.width() - scaled.width()) // 2, (self.height() - scaled.height()) // 2, scaled
        )


class ImageViewer(QDialog):
    """A picture full size, with its prompt."""

    def __init__(
        self, image: GeneratedImage, data: bytes | None, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Picture · {image.model.rsplit('/', 1)[-1]} · {image.size}")
        self._data = data
        self._name = file_name(image.file)
        picture = FitPicture(pixmap_of(data))
        prompt = QPlainTextEdit(image.prompt)
        prompt.setReadOnly(True)
        prompt.setMaximumHeight(110)
        refs = ", ".join(
            f"image {i}: {use.owner_name}" for i, use in enumerate(image.references, start=1)
        )
        details = QLabel(refs or "No reference pictures.")
        details.setObjectName("hintLabel")
        details.setWordWrap(True)
        save = QPushButton("Save as…")
        save.clicked.connect(self._save)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addWidget(details, 1)
        row.addWidget(save)
        row.addWidget(close)
        layout = QVBoxLayout(self)
        layout.addWidget(picture, 1)
        layout.addWidget(prompt)
        layout.addLayout(row)
        self.resize(1000, 800)

    def _save(self) -> None:
        save_picture_as(self, self._data, self._name)


def show_whole(parent: QWidget, title: str, data: bytes | None) -> None:
    """A picture full size, fitted to a window of its own (deleted on close,
    with its picture)."""
    if not data:
        return
    dialog = QDialog(parent)
    dialog.setAttribute(Qt.WA_DeleteOnClose)
    dialog.setWindowTitle(title)
    layout = QVBoxLayout(dialog)
    layout.addWidget(FitPicture(pixmap_of(data)))
    size_to_screen(dialog, 0.6, 0.8)
    dialog.exec()


# Extensions that say the same kind (the first is what `raster_kind` and
# `video_kind` answer).
_SAME_KIND = {".jpg": (".jpg", ".jpeg"), ".tiff": (".tiff", ".tif"), ".heic": (".heic", ".heif")}
NOT_A_PICTURE = (
    "This file isn't a picture or a video SealedLore knows the kind of, so it wasn't saved: "
    "a file is only saved under the name of what it is."
)


def named_for(name: str, data: bytes) -> str | None:
    """A file name with the extension its bytes call for: a GIF from someone
    else's scenario is kept as PNG, under the name it came with. None for
    bytes that are neither a picture nor a video: a record names its file as
    it likes (a backup is anyone's), and a program or a launcher under
    "images/" was saved out as `holiday.png.exe` or `.desktop`, as named."""
    kind = raster_kind(data) or video_kind(data)
    if kind is None:
        return None
    path = Path(name)
    if path.suffix.lower() in (_SAME_KIND.get(kind) or VIDEO_SUFFIXES.get(kind) or (kind,)):
        return name
    return path.stem + kind


def save_picture_as(parent: QWidget, data: bytes | None, name: str) -> None:
    """Save a stored picture wherever the author chooses."""
    if data is None:
        return
    named = named_for(name, data)
    if named is None:
        from PySide6.QtWidgets import QMessageBox

        QMessageBox.warning(parent, "Not saved", NOT_A_PICTURE)
        return
    name = named
    suffix = Path(name).suffix
    from sealedlore.gui import user_files

    kind = raster_kind(data) or video_kind(data) or suffix
    target = user_files.where_to_save(
        parent,
        "Save picture",
        str(Path.home() / name),
        f"Pictures (*{suffix})",
        endings=_SAME_KIND.get(kind) or VIDEO_SUFFIXES.get(kind) or (kind,),
        ending=suffix,
    )
    if target is not None:
        try:
            # Whole or not at all: a disk that filled part-way left half of it
            # over a good one. On a network share, off the window's thread.
            user_files.write_bytes(target, data, parent=parent)
        except user_files.Cancelled:
            return
        except OSError as exc:
            from PySide6.QtWidgets import QMessageBox

            QMessageBox.warning(parent, "Couldn't save", str(exc))
