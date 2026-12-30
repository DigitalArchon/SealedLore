"""Draw again… and Edit… on a card's picture (a character's or a lore
entry's): the author's ask, Oct 15 2026. A picture drawn again, or a copy
with something changed (a scar, other clothes, another background, years
older), is added to the card's pictures; the original stays until the author
removes it. Edit… works the same on a picture of the story (the new one goes
after the same passage) and on the background (the new one goes behind the
story once drawn): the Media page offers it on every picture.

Draw again sends the picture's own prompt (kept on the card when it was
drawn here; otherwise one is written from the card), by the same model or
another. Edit sends the picture itself with the change, to a model that can
be given a picture: the picture's own model when it can, else the default
edit model. Either way the dialog shows the whole request and its price, and
nothing is sent before Draw; the prompt is sent exactly as it stands.

An edit of a character's picture is also how another look is drawn
(engine/looks.py): its Look and Expression or pose start as the picture's
own, a changed one becomes the change asked for (`sheet_change`), and the
new picture is labelled with them.

An edit can also redraw the picture in another style (`restyle_prompt`, its
own prompt: an edit's "change nothing else" kept John a photograph under
"anime") and show more or less of a character (`reframe_change`, labelled
with its framing); the author, Nov 3 2026: imported pictures "quickly
modify them to suit the style", and a full-body version of a portrait.
"""

from __future__ import annotations

import html
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass

from PySide6.QtCore import Qt, QThread
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QVBoxLayout,
    QWidget,
)

from sealedlore.engine.image_variants import (
    family_of,
    fitting_model,
    picture_support,
    version_words,
)
from sealedlore.engine.images import ImageRequest
from sealedlore.engine.look_sheet import sheet_change
from sealedlore.engine.looks import COMMON_EXPRESSIONS, COMMON_LOOKS, labels_in_use
from sealedlore.engine.picture_styles import style_key, style_label, style_words
from sealedlore.engine.portraits import (
    DEFAULT_FRAMING,
    FRAMING_LABELS,
    FRAMINGS,
    Card,
    card_size,
    reframe_change,
    size_like,
)
from sealedlore.gui.cast_board import Thumbs, shown_in
from sealedlore.gui.image_jobs import ImageCatalog
from sealedlore.gui.model_picker import ModelField
from sealedlore.gui.picture_cache import FIT
from sealedlore.gui.picture_style import KEEP, PictureStyleField
from sealedlore.gui.picture_words import WORDS_ONLY
from sealedlore.gui.portraits_dialog import card_name
from sealedlore.gui.ref_images import shape_of
from sealedlore.gui.sizing import GrowingText, enter_only_on_buttons, may_discard, size_to_screen
from sealedlore.gui.worker import GenerationWorker, as_job
from sealedlore.gui.workers import WorkerThread, stop_then_let_go
from sealedlore.models.character import Character
from sealedlore.models.config import RECOMMENDED_IMAGE_MODELS, recommended_model
from sealedlore.models.image import GeneratedImage, ImageRef, RefUse
from sealedlore.providers.images import ImageModelInfo

THUMB_SIDE = 160
_SAME = "The model works from it, so the face and everything you don't change stay."
# The caption a picture drawn again is given on its card.
AGAIN_CAPTION = "drawn again"


@dataclass(frozen=True)
class VariantSubject:
    """What Draw again… or Edit… is of: a card's picture (`card`, `source`),
    a picture of the story (`image`), or the background (`background`)."""

    name: str
    # The picture in the story's pictures, and how it was drawn here (blank
    # for a picture from a file).
    file: str
    prompt: str = ""
    model: str = ""
    card: Card | None = None
    source: ImageRef | None = None
    image: GeneratedImage | None = None
    background: bool = False
    # The pictures it was drawn from, sent with its prompt (an edit's
    # picture, In the scene…'s): drawn again without them, "Edit this
    # picture" and "the man in image 1" came out as anyone at all.
    references: tuple[RefUse, ...] = ()

    @classmethod
    def of_card(
        cls, card: Card, source: ImageRef, drawn: GeneratedImage | None = None
    ) -> VariantSubject:
        """`drawn`: the picture drawn for the story it is a copy of
        (`ImageRef.drawn_as`), whose references go again with its prompt."""
        return cls(
            name=card_name(card),
            file=source.file,
            prompt=source.prompt,
            model=source.model,
            card=card,
            source=source,
            references=tuple(drawn.references) if drawn is not None else (),
        )

    @classmethod
    def of_picture(cls, image: GeneratedImage) -> VariantSubject:
        return cls(
            name="the picture", file=image.file, prompt=image.prompt, model=image.model, image=image
        )

    @classmethod
    def of_background(cls, file: str, drawn: GeneratedImage | None) -> VariantSubject:
        """The background; `drawn`, the picture drawn here it is a copy of."""
        return cls(
            name="the background",
            file=file,
            prompt=drawn.prompt if drawn is not None else "",
            model=drawn.model if drawn is not None else "",
            background=True,
        )

    @property
    def keep(self) -> str:
        """What an edit keeps (`portraits.EDIT_KEEPS`)."""
        if self.card is not None:
            return "person" if isinstance(self.card, Character) else "thing"
        return "thing" if self.background else "scene"


class PictureVariantDialog(QDialog):
    def __init__(
        self,
        session,
        subject: VariantSubject | Card,
        source: ImageRef | None = None,
        *,
        edit: bool,
        catalog: ImageCatalog | None,
        browse: Callable[[str], str | None] | None,
        parent: QWidget | None = None,
        wanted: str = "",
    ) -> None:
        """`subject`: what it is of; a card with its picture as `source`
        stands for `VariantSubject.of_card`. Only a card's picture is drawn
        again here (a picture of the story is drawn again in the picture
        dialog, with its references). `wanted`: another look's labels to
        start from, "look · expression" (one alone is the expression), as a
        choice of looks found missing."""
        super().__init__(parent)
        if not isinstance(subject, VariantSubject):
            assert source is not None
            drawn = None
            if source.drawn_as:
                # A list of drawn pictures that can't be read raised out of
                # the dialog as it was made: then it is a picture from a file.
                with suppress(ValueError):
                    drawn = next(
                        (i for i in session.generated_images() if source.drawn_as == i.id), None
                    )
            subject = VariantSubject.of_card(subject, source, drawn)
        assert edit or subject.card is not None
        # What it was drawn from, of what is still there to send.
        store = session.pictures
        self._from = [] if edit else [u for u in subject.references if store.read(u.file)]
        self._gone = 0 if edit else len(subject.references) - len(self._from)
        self.session = session
        self.subject, self.edit = subject, edit
        self.card, self.source = subject.card, subject.source
        self._catalog = catalog
        self._closing = False
        self._hand_edited = False
        self._prompts: dict[str, str] = {}
        name = subject.name
        if subject.card is None:
            self.setWindowTitle(f"Change {name}")
        else:
            self.setWindowTitle(
                f"Change a picture of {name}" if edit else f"Same prompt again: {name}"
            )
        self.setMinimumWidth(620)
        size_to_screen(self, 0.45, 0.8)

        picture = QLabel()
        picture.setAlignment(Qt.AlignCenter)
        store = session.pictures
        data = store.read(subject.file) if store is not None else None
        # The picture's own shape: an edit is drawn in the size nearest it.
        # From its header: the picture itself is read once the dialog is up
        # (cast_board.Thumbs), and was decoded here twice.
        shape = shape_of(data)
        self._shape = (shape.width(), shape.height()) if shape.isValid() else (0, 0)
        self._thumbs = Thumbs(lambda: session.pictures, lambda: None, self, shape=FIT)
        if data:
            self._thumbs.fill(subject.file, THUMB_SIDE, THUMB_SIDE, shown_in(picture))
        if subject.background:
            goes = "The new picture becomes the background once it is drawn"
            stays = "this one stays in Media when it was drawn here"
        elif subject.image is not None:
            goes = "The new picture goes after the same passage, and in Media"
            stays = "this one stays until you delete it"
        else:
            goes = "The new picture is added to the card's pictures"
            stays = "this one stays until you remove it"
        intro = QLabel(
            "A copy of this picture with what you say changed: the picture itself is sent "
            f"with the prompt, so it stays the same. {goes}; {stays}."
            if edit
            else "Another take from this picture's own prompt, by the same model or another. "
            f"{goes}; {stays}."
        )
        intro.setWordWrap(True)
        # What goes with the prompt, said plainly (the author, Oct 18 2026:
        # "you can't clearly tell if a reference picture is being used").
        self.sends = QLabel()
        self.sends.setObjectName("sentWithPrompt")
        self.sends.setWordWrap(True)
        self.sends.setTextFormat(Qt.RichText)

        self.change = QLineEdit()
        if subject.keep == "person":
            examples = (
                "a fresh scar down his left cheek · twenty years older · a dark suit at dinner"
            )
        elif subject.keep == "scene":
            examples = "at night · in pouring rain · everyone soaked and laughing"
        else:
            examples = "at night, in a storm · burned out and abandoned · in high summer"
        self.change.setPlaceholderText(examples)
        self.change.textChanged.connect(self._compose)
        # Another look: a character's picture, labelled as it is drawn.
        self.labelled = edit and subject.keep == "person" and subject.source is not None
        self.look: QComboBox | None = None
        self.expression: QComboBox | None = None
        if self.labelled:
            looks, expressions = labels_in_use(subject.card.reference_images)
            look, expression = subject.source.look, subject.source.expression
            parts = [part.strip() for part in wanted.split("·") if part.strip()]
            if len(parts) >= 2:
                look, expression = parts[0], parts[1]
            elif parts:
                expression = parts[0]
            self.look = self._labels_box(looks, COMMON_LOOKS, look)
            self.expression = self._labels_box(expressions, COMMON_EXPRESSIONS, expression)
        # Another style, and for a character's picture, another framing.
        self.style: PictureStyleField | None = None
        self.framing: QComboBox | None = None
        if edit:
            story = session.story
            # Your own words… starts with the story's, so its own style (and its
            # picture) is one choice away.
            self.style = PictureStyleField(
                KEEP,
                "" if story.picture_style else story.image_style,
                texts=session.texts,
                keep=True,
                picture=bool(story.style_picture),
            )
            self.style.changed.connect(self._compose)
        if self.labelled:
            self.framing = QComboBox()
            self.framing.addItem("Keep its framing", "")
            for framing in FRAMINGS:
                self.framing.addItem(FRAMING_LABELS[framing], framing)
            self.framing.setToolTip("How much of them the new picture shows")
            self.framing.currentIndexChanged.connect(self._compose)
        self.prompt = GrowingText(lines=6, most=30, fill=True)
        self.prompt.setPlaceholderText("This text is sent exactly as it is here.")
        self.prompt.textChanged.connect(self._on_prompt_edited)
        self.model = ModelField(
            self._first_model(),
            browse,
            recommended=RECOMMENDED_IMAGE_MODELS["picture_edit" if edit else "portrait_model"],
            pictures=self._picture_support,
        )
        self.model.textChanged.connect(self._sync)
        self.note = QLabel()
        self.note.setObjectName("hintLabel")
        self.note.setWordWrap(True)
        self.busy = QProgressBar()
        self.busy.setRange(0, 0)
        self.busy.setTextVisible(False)
        self.busy.setMaximumHeight(6)
        self.busy.hide()

        form = QFormLayout()
        if self.labelled:
            form.addRow("Look", self.look)
            form.addRow("Expression or pose", self.expression)
            if subject.source.look or subject.source.expression:
                form.addRow(
                    "",
                    self._hint(
                        "This picture's own: change either for a new look. The new picture "
                        "is labelled with them."
                    ),
                )
            else:
                form.addRow("", self._hint("The new picture is labelled with them."))
        if self.framing is not None:
            form.addRow("Framing", self.framing)
        if self.style is not None:
            story = session.story
            form.addRow("Style", self.style)
            form.addRow(
                "",
                self._hint(
                    "Redraw it in another style, keeping what it shows. The story's own is "
                    f"{style_label(story.picture_style, story.image_style)}."
                ),
            )
        if edit:
            form.addRow("What else to change" if self.labelled else "What to change", self.change)
        form.addRow("Prompt", self.prompt)
        form.addRow("Drawn by", self.model)
        form.addRow(self.note)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.draw_button = self.buttons.addButton("Draw", QDialogButtonBox.AcceptRole)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(picture)
        layout.addWidget(intro)
        layout.addWidget(self.sends)
        layout.addLayout(form)
        layout.addWidget(self.busy)
        layout.addWidget(self.buttons)

        self._thread: QThread | None = None
        self._worker: GenerationWorker | None = None
        if edit:
            self._compose()
        elif subject.prompt:
            self._set_prompt(subject.prompt)
        else:
            self._write()  # a picture from a file: a prompt from the card
        if catalog is not None:
            catalog.changed.connect(self._sync)
            catalog.ensure()
        self._sync()
        # As it opened: Cancel asks only about what was typed since.
        self._opened = self._typed()

    @staticmethod
    def _hint(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("hintLabel")
        label.setWordWrap(True)
        return label

    def _labels_box(self, in_use, common, value: str) -> QComboBox:
        combo = QComboBox()
        combo.setEditable(True)
        combo.addItem("")
        seen = set()
        for word in (*in_use, *common):
            if word.lower() not in seen:
                seen.add(word.lower())
                combo.addItem(word)
        combo.setCurrentText(value)
        combo.currentTextChanged.connect(self._compose)
        return combo

    def labels(self) -> tuple[str, str]:
        """The new picture's (look, expression), blank when not labelled."""
        if self.look is None or self.expression is None:
            return "", ""
        return (
            " ".join(self.look.currentText().split()),
            " ".join(self.expression.currentText().split()),
        )

    def _label_change(self) -> str:
        """The change the labels ask for: those that differ from the picture's."""
        if not self.labelled:
            return ""
        look, expression = self.labels()
        source = self.subject.source
        card = self.subject.card
        return sheet_change(
            card if isinstance(card, Character) else None,
            look=look if look.lower() != source.look.lower() else "",
            expression=expression if expression.lower() != source.expression.lower() else "",
            texts=self.session.texts,
        )

    def chosen_framing(self) -> str:
        """The framing asked for when it differs from the picture's own, else
        "" (kept)."""
        chosen = self.framing.currentData() if self.framing is not None else ""
        own = self.subject.source.framing if self.subject.source is not None else ""
        return chosen if chosen and chosen != own else ""

    def restyle_words(self) -> str:
        """The words of the style it is redrawn in, "" when kept: the default
        is realistic, a chat's too."""
        if self.style is None:
            return ""
        chosen, own = self.style.value()
        if chosen == KEEP:
            return ""
        texts = self.session.texts
        return style_words(chosen, own, texts) or texts["pictures.style.default"].rstrip(".")

    def style_reference(self):
        """The story's style picture, when redrawn in the story's own style
        with it (`style_reference`; With its picture)."""
        if self.style is None or not self.restyle_words() or not self.style.picture_wanted():
            return None
        return self.session.style_reference(self.style.value())

    def _first_model(self) -> str:
        """Drawing again: the picture's own model, else the portrait model.
        Editing: the picture's own model if it can be given a picture, else
        the portrait model if it can, else the recommended edit model."""
        config = self.session.config
        own = self.subject.model or config.portrait_model
        if not self.edit:
            family = self._family(own)
            return family.id if family is not None else own
        for model in (self.subject.model, config.portrait_model):
            family = self._family(model)
            if model and family is not None and family.takes_pictures:
                return family.id  # the model, never one of its versions
        return RECOMMENDED_IMAGE_MODELS["picture_edit"][0].id

    # --- the prompt ------------------------------------------------------------------

    def _set_prompt(self, text: str) -> None:
        self.prompt.blockSignals(True)
        self.prompt.setPlainText(text)
        self.prompt.blockSignals(False)
        self._sync()

    def _compose(self, *_args) -> None:
        """The edit's prompt from the change (the labels' and the author's
        words), until the author writes in the prompt itself."""
        if not hasattr(self, "prompt"):
            return  # the labels are filled before the prompt exists
        if self.edit and not self._hand_edited:
            framing = self.chosen_framing()
            reframe = reframe_change(framing, self.session.texts) if framing else ""
            parts = (self._label_change(), reframe, self.change.text())
            change = " ".join(part for part in parts if part)
            self._set_prompt(
                self.session.picture_edit_prompt(
                    change,
                    keep=self.subject.keep,
                    style=self.restyle_words(),
                    reference=2 if self.style_reference() is not None else 0,
                )
            )
        else:
            self._sync()

    def _on_prompt_edited(self) -> None:
        self._hand_edited = True
        self._sync()

    def _write(self) -> None:
        characters = [self.card] if isinstance(self.card, Character) else []
        lore = [] if characters else [self.card]

        @as_job
        def job():
            self._prompts, _problem = self.session.write_card_prompts(characters, lore)

        self.prompt.setEnabled(False)
        self.prompt.setPlaceholderText("Writing a prompt from the card…")
        self.busy.show()
        worker = GenerationWorker(job, provider=self.session.provider)
        thread = WorkerThread(self, session=self.session)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.failed.connect(self._on_write_failed)
        worker.finished.connect(thread.quit)
        thread.finished.connect(self._on_written)
        self._worker, self._thread = worker, thread
        thread.start()

    def _on_write_failed(self, message: str) -> None:
        self._failure = message

    def _on_written(self) -> None:
        self._worker, self._thread = None, None
        if self._closing:
            super().reject()
            return
        self.busy.hide()
        self.prompt.setEnabled(True)
        failure = getattr(self, "_failure", None)
        self.prompt.setPlaceholderText(
            f"The prompt couldn't be written ({failure}): write one here, sent exactly as it is."
            if failure
            else "This text is sent exactly as it is here."
        )
        self._set_prompt(self._prompts.get(self.card.id, ""))

    # --- the model and the price -------------------------------------------------

    def _info(self, model: str) -> ImageModelInfo | None:
        if self._catalog is None:
            return None
        return next((m for m in self._catalog.models if m.id == model), None)

    def pictures_sent(self) -> int:
        """How many pictures go with the prompt: the picture itself for an
        edit, else those it was drawn from (as many as can be sent)."""
        return 1 if self.edit else len(self._from)

    def sent_model(self) -> str:
        """The chosen model's version the request goes to, for whether a
        picture goes with it (engine/image_variants.py)."""
        listing = self._catalog.models if self._catalog is not None else []
        return fitting_model(self.model.text().strip(), self.pictures_sent(), listing)

    def _picture_support(self, model: str) -> tuple[str, str]:
        listing = self._catalog.models if self._catalog is not None else []
        return picture_support(model, listing)

    def _family(self, model: str):
        listing = self._catalog.models if self._catalog is not None else []
        return family_of(model, listing)

    def model_info(self) -> ImageModelInfo | None:
        return self._info(self.sent_model())

    def size(self) -> str:
        """A card's size, or, for a picture of the story or the background,
        the size the model lists nearest the picture's own shape."""
        info = self.model_info()
        if self.card is not None:
            own = self.source.framing if self.source is not None else ""
            return card_size(self.card, info, self.chosen_framing() or own or DEFAULT_FRAMING)
        return size_like(info, *self._shape)

    def _sync(self, *_args) -> None:
        self.model.show_pictures()
        model = self.sent_model()
        info = self.model_info()
        size = self.size()
        each = info.price(size) if info is not None else None
        role = "picture_edit" if self.edit else "portrait_model"
        known = recommended_model(role, model)
        cannot = self.edit and info is not None and not info.accepts_images
        takes = info.max_inputs if info is not None else None
        drawn_from = len(self._from)
        if drawn_from and takes == 0:
            cannot = True
        price = f"about ${each:.3f}" if each is not None else "price not listed"
        if each is not None and (self.edit or drawn_from):
            # Listed for what is drawn; FLUX.2 klein charged $0.016, not
            # $0.010, with a picture sent (design/images.md).
            price += ", and a picture sent with it may cost more"
        parts = [f"{model or 'No model'}: {price}"]
        if model and model != self.model.text().strip():
            parts[0] += " (" + version_words(model, self.pictures_sent()) + ")"
        if cannot and drawn_from:
            parts.append(
                f"It was drawn from {_pictures(drawn_from)}, sent with its prompt, and this "
                "model can't be given a picture: choose another."
            )
        elif cannot:
            parts.append(
                "It can't be given a picture, so it can't edit one: choose another "
                "(Recommended lists those that edited well)."
            )
        else:
            sent = self._from[:takes] if takes is not None else self._from
            names = ", ".join(f"image {i}: {use.owner_name}" for i, use in enumerate(sent, 1))
            if drawn_from and takes is not None and takes < drawn_from:
                parts.append(f"Only the first {_pictures(takes)} it was drawn from can be sent")
            elif drawn_from == 1:
                parts.append("The picture it was drawn from goes with it")
            elif drawn_from:
                parts.append(f"The {drawn_from} pictures it was drawn from go with it")
            if sent:
                parts[-1] += f" ({names})"
            if self._gone or len(sent) < drawn_from:
                # Numbered as sent: the prompt's "image 2" may now be another.
                verb = "is" if self._gone == 1 else "are"
                gone = f"{_pictures(self._gone).capitalize()} it was drawn from {verb} gone. "
                gone = gone if self._gone else ""
                parts.append(
                    f"{gone}The prompt's image numbers may not match what is sent: check it"
                )
            if known is not None:
                parts.append(known.note)
        self.note.setText(". ".join(parts))
        self.sends.setText(self._sends_words(takes))
        ready = self._worker is None and bool(model) and bool(self.prompt.toPlainText().strip())
        if self.edit:
            # Something to change: words, labels, the prompt by hand, or only
            # another style or framing (the lab walk found Draw off for those).
            ready = ready and bool(
                self.change.text().strip()
                or self._label_change()
                or self._hand_edited
                or self.restyle_words()
                or self.chosen_framing()
            )
        self.draw_button.setEnabled(ready and not cannot)

    def _sends_words(self, takes: int | None) -> str:
        """What goes with the prompt, for the line under the intro."""
        if self.edit:
            return f"<b>Sent with the prompt:</b> this picture, as image 1. {_SAME}"
        sent = self._from[:takes] if takes is not None else self._from
        if not sent:
            return f"<b>Sent with the prompt:</b> {html.escape(WORDS_ONLY[22:])}"
        names = ", ".join(
            f"image {i}: {html.escape(use.owner_name)}" for i, use in enumerate(sent, 1)
        )
        what = "the picture" if len(sent) == 1 else f"the {len(sent)} pictures"
        return (
            f"<b>Sent with the prompt:</b> {what} it was drawn from ({names}), as when it was "
            "first drawn. This picture itself isn't sent."
        )

    # --- the result ------------------------------------------------------------------

    def chosen_model(self) -> str:
        return self.model.text().strip()

    def request(self) -> ImageRequest:
        """The approved request: the prompt exactly as it stands."""
        # The version the dialog priced and named (what goes with it decides).
        prompt, model, info = self.prompt.toPlainText(), self.sent_model(), self.model_info()
        restyled = self.restyle_words()
        style_use = self.style_reference() if self.edit else None
        if self.subject.image is not None:
            return self.session.picture_edit_request(
                self.subject.image,
                prompt,
                model=model,
                info=info,
                size=self.size(),
                style_reference=style_use,
            )
        if self.subject.background:
            return self.session.background_edit_request(
                prompt, model=model, info=info, size=self.size(), style_reference=style_use
            )
        caption = " ".join(self.change.text().split()) if self.edit else AGAIN_CAPTION
        takes = info.max_inputs if info is not None else len(self._from)
        look, expression = self.labels()
        if not self.labelled and self.source is not None and not self.edit:
            # Drawn again: the same look as the picture it was drawn from.
            look, expression = self.source.look, self.source.expression
        return self.session.card_request(
            self.card,
            prompt,
            model=model,
            info=info,
            first=False,
            caption=caption or ("" if look or expression else "edited"),
            source=self.source if self.edit else None,
            references=self._from[:takes],
            look=look,
            expression=expression,
            framing=self.chosen_framing(),
            style=style_key(*self.style.value()) if self.style is not None and restyled else "",
            style_reference=style_use,
        )

    def _closed_letting_go(self) -> None:
        """Its job didn't end in time after Cancel, and was let go of
        (gui/workers.stop_then_let_go): the dialog closes now. It used to
        stay until the job ended, if ever."""
        self._worker, self._thread = None, None
        super().reject()

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt naming
        """Enter in a field never draws: it presses only a push button that
        has the focus (gui/sizing.py `enter_only_on_buttons`). Enter after
        typing What else to change drew at once."""
        if not enter_only_on_buttons(self, event):
            super().keyPressEvent(event)

    def _typed(self) -> list[str]:
        """What the author has written or chosen here: the change, the
        labels, and the prompt once changed by hand (the dialog's own
        composing of it, or the writer's, isn't theirs)."""
        prompt = self.prompt.toPlainText() if self._hand_edited else ""
        return [self.change.text(), prompt, *self.labels()]

    def reject(self) -> None:
        """Cancel or Esc: what was typed is asked about before it is lost,
        as the picture dialog asks about its prompt."""
        if not may_discard(self, self._opened, self._typed()):
            return
        if self._worker is not None:
            self._closing = True
            self._worker.stop()
            stop_then_let_go(
                self, self._thread, self._worker, self._on_written, self._closed_letting_go
            )
            return
        super().reject()


def _pictures(count: int) -> str:
    return "one picture" if count == 1 else f"{count} pictures"
