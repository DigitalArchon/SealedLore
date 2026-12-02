"""New story from a premise: the model drafts the whole setup in one call.

The dialog runs its own worker, because there is no story yet for the
window's to belong to. It only drafts; the window saves the story, opens it
in Setup for the author to read, and then offers to start it.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace

from PySide6.QtCore import Qt, QThread
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from sealedlore.engine.authoring import parse_generated, reply_without_notes
from sealedlore.engine.draft_detail import STANDARD, DraftDetail
from sealedlore.engine.drafting import StoryDraft
from sealedlore.engine.plot_draft import DEPTHS, NO_NEWCOMERS, PlotWishes
from sealedlore.engine.prompt_texts import DEFAULT_TEXTS, PromptTexts
from sealedlore.gui.model_picker import Browse, ModelField, PrivacyOf
from sealedlore.gui.plot_wishes import PlotWishesForm
from sealedlore.gui.sizing import enter_only_on_buttons, may_discard, size_to_screen
from sealedlore.gui.worker import GenerationWorker
from sealedlore.gui.workers import WorkerThread, stop_then_let_go
from sealedlore.models.character import Character
from sealedlore.models.generation import ReasoningConfig
from sealedlore.models.story import NEW_STORY_PERSON, NEW_STORY_TENSE
from sealedlore.providers.base import ChatProvider
from sealedlore.storage.tavern_lore import lore_from_book

PREMISE_EXAMPLE = (
    "e.g. Four years after the dead rose. I play Jane, an ex-army medic who walks "
    "out of the snow into a small town that doesn't trust strangers. "
    "Bleak, tense, with room for dark humour."
)
WITH_CHARACTERS_EXAMPLE = (
    "e.g. {name} as a smuggler in a steampunk port city; I play their new partner. "
    "Slow-burn, wry, with a heist going wrong."
)
# How much the draft sets up (engine/draft_detail.py; the author, Nov 6 2026),
# each level with the numbers its words ask the model for, standard (the
# draft as it always was) in the middle.
WORLD_CHOICES = (
    ("basic", "Basic (100–300 words)"),
    (STANDARD, "Standard (300–900 words)"),
    ("detailed", "Detailed (900–1,600 words)"),
)
PEOPLE_CHOICES = (
    ("handful", "A handful (2–3, up to 3 more)"),
    (STANDARD, "Standard (2–6, a few more)"),
    ("lots", "Lots (5–8, 10–20 more)"),
)
DEPTH_CHOICES = (
    ("sketch", "Briefly (30 to 80 words)"),
    (STANDARD, "Standard (a fuller sheet)"),
    ("deep", "In depth (up to 500 words)"),
)
# How many characters of its choice each of those shows before the dialog
# would have to widen for it.
LEVEL_CHARACTERS = 14


class GenerateDialog(QDialog):
    def __init__(
        self,
        provider: ChatProvider,
        *,
        model: str,
        default_model: str,
        browse: Browse | None = None,
        texts: PromptTexts = DEFAULT_TEXTS,
        parent: QWidget | None = None,
        route_for: Callable[[str], dict] | None = None,
        reasoning_for: Callable[[str], ReasoningConfig] | None = None,
        characters: Sequence[Character] = (),
        choose: Callable[[list[Character]], list[Character] | None] | None = None,
        privacy_of: PrivacyOf | None = None,
    ) -> None:
        """`route_for`: the authoring route for the model drafting;
        `reasoning_for`: what the author's reasoning level asks of it.
        `characters`: the author's own (Your characters) the story is built
        around; `choose` lets them be chosen again (None: cancelled)."""
        super().__init__(parent)
        self.characters = list(characters)
        self._choose = choose
        self.setWindowTitle(
            f"A story with {self._names()}" if self.characters else "New story from a premise"
        )
        self._route_for = route_for or (lambda _model: {})
        self._reasoning_for = reasoning_for or (lambda _model: ReasoningConfig())
        # The author's edits for every story: a draft has no story of its own yet.
        self.texts = texts
        self.setMinimumWidth(620)
        size_to_screen(self, 0.45, 0.75)
        self.provider = provider
        self.default_model = default_model
        self.draft: StoryDraft | None = None
        self.warnings: list[str] = []
        self._thread: QThread | None = None
        self._worker: GenerationWorker | None = None
        self._received = 0
        self._thought = 0
        self._failure: str | None = None
        self._closing = False

        self.premise = QPlainTextEdit()
        self.premise.setPlaceholderText(
            WITH_CHARACTERS_EXAMPLE.format(name=self.characters[0].name)
            if self.characters
            else PREMISE_EXAMPLE
        )
        self.premise.setMinimumHeight(150)
        # Whom the story is built around, from Your characters.
        self.with_label = QLabel()
        self.with_label.setWordWrap(True)
        self.choose_button = QPushButton("Choose…")
        self.choose_button.setToolTip("Characters from Your characters to build the story around")
        self.choose_button.clicked.connect(self._choose_characters)
        self.choose_button.setVisible(choose is not None)

        self.model = ModelField(model, browse, privacy_of=privacy_of, role="authoring")
        self.model.setPlaceholderText(default_model or "the story's model")
        model_hint = QLabel(
            "Blank uses your chat model. A stronger one (e.g. anthropic/claude-opus-5) "
            "drafts a richer setup; the story is still played with your chat model."
        )
        model_hint.setObjectName("hintLabel")
        model_hint.setWordWrap(True)

        intro = QLabel(
            "Describe the story you want: the setting, who you'll play, the tone. The model "
            "drafts the world, cast, lore, opening and style in one go, and a plot too if "
            "you like. You can read and edit it all in Setup before you start, or use "
            "Story → Review settings… to have it changed."
        )
        intro.setWordWrap(True)

        # Indeterminate: a draft's length isn't known until it's written.
        self.busy_bar = QProgressBar()
        self.busy_bar.setRange(0, 0)
        self.busy_bar.setTextVisible(False)
        self.busy_bar.setMaximumHeight(6)
        self.busy_bar.hide()

        self.progress = QLabel()
        # Carries the endpoint's own error text; never render it as HTML.
        self.progress.setTextFormat(Qt.PlainText)
        self.progress.setObjectName("hintLabel")
        self.progress.setWordWrap(True)
        self.progress.hide()

        self.reply_view = QPlainTextEdit()
        self.reply_view.setReadOnly(True)
        self.reply_view.setObjectName("inspectorPayload")
        # Room to read it: a reply that couldn't be used may be most of a
        # story's setup, and it sat in a box four lines high.
        self.reply_view.setMinimumHeight(160)
        self.reply_view.hide()

        # Chosen before the draft, so the opening is written in them: a
        # second-person story drafted with a third-person opening is how the
        # author found the storyteller ignoring its person (Sept 2026).
        self.person = QComboBox()
        for label, value in (
            ("From the premise", None),
            ("First (I)", "first"),
            ("Second (you)", "second"),
            ("Third (he, she, they)", "third"),
        ):
            self.person.addItem(label, value)
        self.tense = QComboBox()
        for label, value in (("From the premise", None), ("Past", "past"), ("Present", "present")):
            self.tense.addItem(label, value)
        # A new story's own to begin with; "From the premise" leaves either to the draft.
        self.person.setCurrentIndex(self.person.findData(NEW_STORY_PERSON))
        self.tense.setCurrentIndex(self.tense.findData(NEW_STORY_TENSE))
        voice_hint = QLabel(
            "The opening is written in these, and they stay for the whole story once it "
            "begins. You can still change them in Setup before you start."
        )
        voice_hint.setObjectName("hintLabel")
        voice_hint.setWordWrap(True)

        # How much to set up: the three on one row across the form, so that
        # with the plot's choices open too the dialog keeps to its 810px.
        self.world = self._level(
            WORLD_CHOICES,
            "How long the world text is, and its lore: basic, up to 4 entries of 40 to 100 "
            "words; standard, 3 to 10 of 40 to 150; detailed, 10 to 20 of 80 to 200, on the "
            "places, peoples, organisations, history and customs",
        )
        self.people = self._level(
            PEOPLE_CHOICES,
            "How many main characters (the ones you can play, and those the story turns on), "
            "and how many others with a card of their own. Every main character's card is "
            "sent with every turn, and more takes longer to draft",
        )
        self.depth = self._level(
            DEPTH_CHOICES,
            "How much about each character. In depth: 250 to 500 words for a main character "
            "and 120 to 250 for another, with how they speak and a line or two they might say. "
            "A plot written for the story writes its own newcomers the same way, unless you "
            "choose otherwise for it",
        )
        detail = QWidget()
        detail_grid = QGridLayout(detail)
        detail_grid.setContentsMargins(0, 0, 0, 0)
        for column, label, combo in (
            (0, "World", self.world),
            (2, "People", self.people),
            (4, "About each", self.depth),
        ):
            detail_grid.addWidget(QLabel(label), 0, column)
            detail_grid.addWidget(combo, 0, column + 1)
            detail_grid.setColumnStretch(column + 1, 1)

        form = QFormLayout()
        if self.characters or choose is not None:
            with_row = QHBoxLayout()
            with_row.addWidget(self.with_label, 1)
            with_row.addWidget(self.choose_button)
            form.addRow("Built around", with_row)
            self._show_characters()
        # Person and tense share a row, and what more detail costs is in the
        # choices' tooltips: with the plot's own choices open the dialog keeps
        # to the 810px it opens at on a 1080p screen.
        voice = QHBoxLayout()
        voice.addWidget(self.person, 1)
        voice.addWidget(QLabel("Tense"))
        voice.addWidget(self.tense, 1)
        form.addRow("Person", voice)
        form.addRow("", voice_hint)
        form.addRow(detail)
        form.addRow("Model", self.model)
        form.addRow("", model_hint)
        # The author (Nov 2026): a drafted story had no plot unless they wrote
        # one by hand. Written by the same model once the story is set up
        # (Setup, then the plot, then Start: `MainWindow._then_plot`).
        self.plot = PlotWishesForm(offer_none=True)
        plot_hint = QLabel(
            "Written once you have looked the drafted story over in Setup, before it "
            "begins. Its world and characters come first; the plot is built from them."
        )
        plot_hint.setObjectName("hintLabel")
        plot_hint.setWordWrap(True)
        form.addRow("A plot", self.plot)
        form.addRow("", plot_hint)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.generate_button = QPushButton("Draft the story")
        self.generate_button.setObjectName("sendButton")
        self.buttons.addButton(self.generate_button, QDialogButtonBox.ActionRole)
        self.generate_button.clicked.connect(self._generate)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addWidget(self.premise, 1)
        layout.addLayout(form)
        layout.addWidget(self.busy_bar)
        layout.addWidget(self.progress)
        layout.addWidget(self.reply_view, 1)
        layout.addWidget(self.buttons)
        # The premise and the model as the dialog opened, to tell on Cancel
        # whether anything typed would be lost.
        self._typed = self._as_typed()

    @staticmethod
    def _level(choices: tuple[tuple[str, str], ...], tip: str) -> QComboBox:
        combo = QComboBox()
        for value, label in choices:
            combo.addItem(label, value)
        combo.setCurrentIndex(combo.findData(STANDARD))
        combo.setToolTip(tip)
        # Three to a row: each asks for room for its choice, not its longest
        # label, and takes any spare width; the list shows every label whole.
        combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(LEVEL_CHARACTERS)
        combo.view().setTextElideMode(Qt.ElideNone)
        combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        return combo

    def model_text(self) -> str:
        return self.model.text().strip()

    def detail(self) -> DraftDetail:
        """How much the author asked the draft to set up."""
        return DraftDetail(
            world=self.world.currentData(),
            people=self.people.currentData(),
            depth=self.depth.currentData(),
        )

    def _names(self) -> str:
        names = [character.name for character in self.characters]
        return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]

    def _show_characters(self) -> None:
        self.setWindowTitle(
            f"A story with {self._names()}" if self.characters else "New story from a premise"
        )
        self.premise.setPlaceholderText(
            WITH_CHARACTERS_EXAMPLE.format(name=self.characters[0].name)
            if self.characters
            else PREMISE_EXAMPLE
        )
        several = len(self.characters) > 1
        # Their lorebooks, which the drafter reads and the story's lore takes
        # whole (a story made from their cards; one they join keeps its own
        # world). Said here, with what the draft may switch off and why.
        lore = sum(
            len(lore_from_book(card.tavern.character_book, lambda text: text).entries)
            for card in self.characters
            if card.tavern and card.tavern.character_book
        )
        books = (
            f", and every entry of their lorebook{'s' if several else ''} ({lore}) as the "
            "story's lore. The draft reads all of it and builds the story to agree; any entry "
            "your premise leaves no place for (it sets them somewhere else) comes in switched "
            "off, for you to switch on"
            if lore
            else ""
        )
        self.with_label.setText(
            f"{self._names()}, as their card{'s have' if several else ' has'} them{books}. "
            "Say in the premise what kind of story, in what world, and whom you play."
            if self.characters
            else "Nobody yet: Choose… to build the story around characters of your own."
        )

    def _choose_characters(self) -> None:
        chosen = self._choose(list(self.characters)) if self._choose is not None else None
        if chosen is not None:
            self.characters = chosen
            self._show_characters()

    def _generate(self) -> None:
        premise = self.premise.toPlainText()
        if not premise.strip():
            self._show_progress("Write a premise first.")
            return
        model = self.model_text() or self.default_model
        self.draft = StoryDraft(
            self.provider,
            premise,
            model,
            person=self.person.currentData(),
            tense=self.tense.currentData(),
            texts=self.texts,
            route=self._route_for(model),
            reasoning=self._reasoning_for(model),
            characters=self.characters,
            detail=self.detail(),
        )
        self._received = 0
        self._thought = 0
        self._failure = None
        self.reply_view.hide()
        self._set_running(True)
        self._show_progress(f"Drafting with {self.draft.model}… this takes a minute or two.")

        worker = GenerationWorker(self.draft.stream, provider=self.provider)
        thread = WorkerThread(self)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.text_delta.connect(self._on_delta)
        worker.reasoning_delta.connect(self._on_reasoning)
        worker.failed.connect(self._on_failed)
        worker.finished.connect(thread.quit)
        # Cleanup on the thread, never the worker's own finished (CONTRIBUTING.md).
        thread.finished.connect(self._on_finished)
        self._worker, self._thread = worker, thread
        thread.start()

    def _set_running(self, running: bool) -> None:
        self.busy_bar.setVisible(running)
        self.premise.setReadOnly(running)
        for combo in (self.person, self.tense, self.world, self.people, self.depth):
            combo.setEnabled(not running)
        self.model.setReadOnly(running)
        self.choose_button.setEnabled(not running)
        self.plot.set_read_only(running)
        self.generate_button.setEnabled(not running)

    def _show_progress(self, text: str) -> None:
        self.progress.setText(text)
        self.progress.show()

    def _on_delta(self, text: str) -> None:
        self._received += len(text)
        # About six characters to a word, JSON punctuation included.
        self._show_progress(f"Drafting… about {self._received // 6:,} words so far.")

    def _on_reasoning(self, text: str) -> None:
        # A model that reasons first can think for minutes before it writes a
        # word of the draft: counted too, as the plot writer counts it, so the
        # line doesn't sit still meanwhile.
        self._thought += len(text)
        if not self._received:
            self._show_progress(
                f"Thinking the story through… about {self._thought // 6:,} words so far."
            )

    def _on_failed(self, message: str) -> None:
        self._failure = message

    def _on_finished(self) -> None:
        self._worker, self._thread = None, None
        self._set_running(False)
        if self._closing:
            super().reject()
            return
        if self._failure is not None:
            self._show_progress(f"The call failed: {self._failure}")
            return
        if self.draft is None or not self.draft.text.strip():
            self._show_progress("Stopped before anything was drafted.")
            return
        try:
            _, self.warnings = parse_generated(self.draft.text)
        except ValueError as exc:
            completed = self.draft.completed
            if completed is not None and completed.finish_reason == "length":
                reason = "it ran past the length limit and was cut off"
            else:
                reason = str(exc)
            self._show_progress(
                f"The draft couldn't be used: {reason}. Its reply is below; drafting "
                "again usually works."
            )
            # All of it but the storyteller's notes: the story's secrets, which
            # a draft that could be used would have kept from the author too.
            self.reply_view.setPlainText(reply_without_notes(self.draft.text))
            self.reply_view.show()
            return
        self.accept()

    def _closed_letting_go(self) -> None:
        """Its job didn't end in time after Cancel, and was let go of
        (gui/workers.stop_then_let_go): the dialog closes now. It used to
        stay until the job ended, if ever."""
        self._worker, self._thread = None, None
        super().reject()

    def _as_typed(self) -> list[str]:
        # By name, not `typed_texts`: the boxes are read-only while drafting.
        return [self.premise.toPlainText(), self.model.text(), self.plot.typed()]

    def plot_wishes(self) -> PlotWishes | None:
        """What the author wants of the story's plot (engine/plot_draft.py), or
        None. A story drafted briefly or in depth has the plot's newcomers
        written the same way, unless the plot's own choice says otherwise."""
        wishes = self.plot.wishes()
        depth = self.depth.currentData()
        if (
            wishes is not None
            and not wishes.depth
            and depth in DEPTHS
            and wishes.newcomers != NO_NEWCOMERS
        ):
            wishes = replace(wishes, depth=depth)
        return wishes

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt naming
        """Enter in a field never drafts (a paid call): it presses only a
        push button that has the focus (gui/sizing.py
        `enter_only_on_buttons`). Enter in Model drafted the story."""
        if not enter_only_on_buttons(self, event):
            super().keyPressEvent(event)

    def reject(self) -> None:
        """Cancel or Esc: a premise typed here is asked about before it is
        lost, a draft under way or not."""
        if not may_discard(self, self._typed, self._as_typed()):
            return
        if self._worker is not None:
            # Closing mid-draft aborts the call and creates no story. The stream
            # only notices at its next chunk, so close once the thread is done
            # rather than block here or destroy a running thread.
            self._closing = True
            self._worker.stop()
            self._show_progress("Stopping…")
            stop_then_let_go(
                self, self._thread, self._worker, self._on_finished, self._closed_letting_go
            )
            return
        super().reject()
