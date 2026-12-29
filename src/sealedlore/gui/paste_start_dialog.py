"""Start from your own text: paste a scenario, check where each paragraph
goes, and start (engine/paste_start.py).

The author (Dec 2026): a Simple Chat is quicker to get into than a story,
because a whole scenario can be pasted in and played at once. This is that
quickness for a story. The model only places the author's paragraphs; the
second page shows where each went, and any of them can be moved. Nothing is
sent until Start, and the author's opening turn is left in the box to send.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from sealedlore.engine.paste_sorting import PasteSorting
from sealedlore.engine.paste_start import (
    CHARACTER,
    INSTRUCTIONS,
    LEFT_OUT,
    MOST_PARAGRAPHS,
    OPENING,
    WORLD,
    PastedStory,
    PasteSort,
    Person,
    scenario_from_paste,
    shown,
    unsorted,
)
from sealedlore.engine.prompt_texts import DEFAULT_TEXTS, PromptTexts
from sealedlore.gui.model_picker import Browse, ModelField, PrivacyOf
from sealedlore.gui.plain_text import short
from sealedlore.gui.sizing import GrowingText, enter_only_on_buttons, may_discard, size_to_screen
from sealedlore.gui.worker import GenerationWorker
from sealedlore.gui.workers import WorkerThread, stop_then_let_go
from sealedlore.models.generation import ReasoningConfig
from sealedlore.providers.base import ChatProvider

TITLE = "Start from your own text"
ABOUT = (
    "Paste your scenario as you would give it to a chat: the world and its rules, who you play, "
    "who else is there, and your first turn. Each paragraph is put where a story keeps it (the "
    "world, a person's own card, your opening turn), never rewritten, and you check it before "
    "you start. Nothing is sent to the storyteller until you send your first turn."
)
SORT_LABEL = "Sort it"
START_LABEL = "Start"
CHECK_ABOUT = (
    "Each paragraph is where the model put it. Change any that are wrong: a person's own history "
    "belongs on their card, where the others in the story don't simply know it."
)
NOBODY = "Nobody: I'll direct the story"
# What each place says in a paragraph's list; a person's card is "<name>'s card".
PLACE_WORDS = {
    WORLD: "The world",
    OPENING: "Your opening turn",
    INSTRUCTIONS: "Notes for the storyteller",
    LEFT_OUT: "Left out",
}


def _key(place: str, who: str = "") -> str:
    # A combo's data is a string: PySide6 gives None back for a tuple.
    return f"{CHARACTER}:{who}" if place == CHARACTER else place


def _place(key: str) -> tuple[str, str]:
    if key.startswith(f"{CHARACTER}:"):
        return CHARACTER, key.split(":", 1)[1]
    return key, ""


class PasteStartDialog(QDialog):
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
        privacy_of: PrivacyOf | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(TITLE)
        self.provider = provider
        self.default_model = default_model
        self.texts = texts
        self._route_for = route_for or (lambda _model: {})
        self._reasoning_for = reasoning_for or (lambda _model: ReasoningConfig())
        self.sorting: PasteSorting | None = None
        self.sort: PasteSort | None = None
        # What Start made: the story's base and the author's opening turn.
        self.made: PastedStory | None = None
        self._worker = None
        self._thread = None
        self._failure: str | None = None
        self._closing = False
        self._people: list[Person] = []

        layout = QVBoxLayout(self)
        self.pages = QStackedWidget()
        layout.addWidget(self.pages, 1)
        self.pages.addWidget(self._text_page(model, browse, privacy_of))
        self.pages.addWidget(self._check_page())
        size_to_screen(self, 0.55, 0.8, at_least=QSize(860, 640))
        self._typed = self._as_typed()

    # --- the first page: the text ----------------------------------------

    def _text_page(
        self, model: str, browse: Browse | None, privacy_of: PrivacyOf | None
    ) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        about = QLabel(ABOUT)
        about.setWordWrap(True)
        about.setObjectName("hintLabel")
        layout.addWidget(about)
        form = QFormLayout()
        self.title = QLineEdit()
        self.title.setPlaceholderText("Left blank, the model suggests one")
        form.addRow("Title", self.title)
        self.model = ModelField(model, browse, privacy_of=privacy_of, role="authoring")
        self.model.setPlaceholderText(self.default_model or "the story's model")
        form.addRow("Sorted by", self.model)
        layout.addLayout(form)
        self.paste = GrowingText(lines=14, most=40, fill=True)
        self.paste.setPlaceholderText("Paste or write your scenario here.")
        layout.addWidget(self.paste, 1)
        self.busy_bar = QProgressBar()
        self.busy_bar.setRange(0, 0)
        self.busy_bar.setTextVisible(False)
        self.busy_bar.setMaximumHeight(6)
        self.busy_bar.hide()
        layout.addWidget(self.busy_bar)
        self.progress = QLabel()
        self.progress.setWordWrap(True)
        self.progress.hide()
        layout.addWidget(self.progress)
        buttons = QDialogButtonBox()
        self.sort_button = buttons.addButton(SORT_LABEL, QDialogButtonBox.AcceptRole)
        self.sort_button.setDefault(True)
        self.sort_button.clicked.connect(self._sort)
        self.cancel_button = buttons.addButton(QDialogButtonBox.Cancel)
        self.cancel_button.clicked.connect(self.reject)
        layout.addWidget(buttons)
        self.paste.textChanged.connect(self._sync_sort_button)
        self._sync_sort_button()
        return page

    def _sync_sort_button(self) -> None:
        self.sort_button.setEnabled(self._worker is None and bool(self.paste.toPlainText().strip()))

    def model_text(self) -> str:
        return self.model.text().strip()

    def _show_progress(self, text: str) -> None:
        self.progress.setText(text)
        self.progress.show()

    def _set_running(self, running: bool) -> None:
        self.busy_bar.setVisible(running)
        self.paste.setReadOnly(running)
        self.title.setReadOnly(running)
        self.model.setEnabled(not running)
        self.cancel_button.setText("Stop" if running else "Cancel")
        self._sync_sort_button()

    def _sort(self) -> None:
        if self._worker is not None:
            return
        model = self.model_text() or self.default_model
        try:
            self.sorting = PasteSorting(
                self.provider,
                self.paste.toPlainText(),
                model,
                texts=self.texts,
                route=self._route_for(model),
                reasoning=self._reasoning_for(model),
            )
        except ValueError as exc:
            self._show_progress(str(exc).capitalize() + ".")
            return
        self._failure = None
        self._show_progress(f"Sorting {len(self.sorting.parts)} paragraphs with {model}…")
        worker = GenerationWorker(self.sorting.stream, provider=self.provider)
        thread = WorkerThread(self)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.failed.connect(self._on_failed)
        worker.finished.connect(thread.quit)
        # Cleanup on the thread, never the worker's own finished (CONTRIBUTING.md).
        thread.finished.connect(self._on_finished)
        self._worker, self._thread = worker, thread
        self._set_running(True)
        thread.start()

    def _on_failed(self, message: str) -> None:
        self._failure = message

    def _on_finished(self) -> None:
        stopped = self._worker is not None and self._worker.stopping
        self._worker, self._thread = None, None
        self._set_running(False)
        if self._closing:
            super().reject()
            return
        sorting = self.sorting
        if sorting is None:
            return
        if stopped or (self._failure is None and not sorting.text.strip()):
            self._show_progress("Stopped before anything was sorted.")
            return
        note = ""
        if self._failure is not None:
            sort, note = unsorted(sorting.parts), f"The call failed: {self._failure}"
        else:
            try:
                sort = sorting.result()
            except ValueError as exc:
                sort, note = unsorted(sorting.parts), f"The model's reply couldn't be read: {exc}"
        if note:
            note += (
                ". Everything is in the world for now: add the people with Add a person…, "
                "then move their paragraphs and your opening turn."
            )
        elif len(sorting.parts) > MOST_PARAGRAPHS:
            note = (
                f"Only the first {MOST_PARAGRAPHS} paragraphs were sorted; the rest are in the "
                "world. Move any that belong elsewhere."
            )
        self._show_check(sort, note)

    # --- the second page: where each paragraph goes -----------------------

    def _check_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        about = QLabel(CHECK_ABOUT)
        about.setWordWrap(True)
        about.setObjectName("hintLabel")
        layout.addWidget(about)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.hide()
        layout.addWidget(self.note)
        form = QFormLayout()
        self.check_title = QLineEdit()
        form.addRow("Title", self.check_title)
        self.player = QComboBox()
        form.addRow("You play", self.player)
        self.location = QLineEdit()
        self.location.setPlaceholderText("Where the story begins")
        form.addRow("Where it begins", self.location)
        self.situation = QLineEdit()
        self.situation.setPlaceholderText("What is happening as it begins (optional)")
        form.addRow("What is happening", self.situation)
        people_row = QHBoxLayout()
        self.people = QListWidget()
        self.people.setToolTip("Ticked: there when the story begins")
        self.people.setMaximumHeight(140)
        people_row.addWidget(self.people, 1)
        add = QPushButton("Add a person…")
        add.clicked.connect(self._add_person)
        people_row.addWidget(add, 0, Qt.AlignTop)
        form.addRow("People (ticked: there at the start)", people_row)
        layout.addLayout(form)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Goes to", "Paragraph"])
        self.table.verticalHeader().setVisible(True)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.setWordWrap(True)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        layout.addWidget(self.table, 1)
        buttons = QDialogButtonBox()
        back = buttons.addButton("Back", QDialogButtonBox.ResetRole)
        back.clicked.connect(lambda: self.pages.setCurrentIndex(0))
        self.start_button = buttons.addButton(START_LABEL, QDialogButtonBox.AcceptRole)
        self.start_button.clicked.connect(self._start)
        cancel = buttons.addButton(QDialogButtonBox.Cancel)
        cancel.clicked.connect(self.reject)
        layout.addWidget(buttons)
        return page

    def _show_check(self, sort: PasteSort, note: str) -> None:
        self.sort = sort
        self._people = [
            Person(p.name, list(p.known_as), p.one_line, p.from_work) for p in sort.people
        ]
        self.check_title.setText(self.title.text().strip() or sort.title)
        self.location.setText(sort.location)
        self.situation.setText(sort.situation)
        self.note.setText(note)
        self.note.setVisible(bool(note))
        self._fill_people(present=set(sort.present), player=sort.player)
        parts = self.sorting.parts if self.sorting else []
        self.table.setRowCount(len(parts))
        for row, (text, (place, who)) in enumerate(zip(parts, sort.places, strict=True)):
            item = QTableWidgetItem(shown(text))
            item.setToolTip(text)
            self.table.setItem(row, 1, item)
            combo = QComboBox()
            self.table.setCellWidget(row, 0, combo)
            self._fill_places(combo, _key(place, who))
        self.pages.setCurrentIndex(1)

    def _fill_people(self, *, present: set[str], player: str) -> None:
        self.people.clear()
        for person in self._people:
            item = QListWidgetItem(
                person.name + (f" ({person.from_work})" if person.from_work else "")
            )
            item.setData(Qt.UserRole, person.name)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if person.name in present else Qt.Unchecked)
            item.setToolTip(person.one_line)
            self.people.addItem(item)
        self.player.clear()
        self.player.addItem(NOBODY, "")
        for person in self._people:
            self.player.addItem(short(person.name), person.name)
        index = self.player.findData(player)
        self.player.setCurrentIndex(index if index >= 0 else 0)

    def _fill_places(self, combo: QComboBox, chosen: str) -> None:
        combo.clear()
        combo.addItem(PLACE_WORDS[WORLD], WORLD)
        for person in self._people:
            combo.addItem(f"{person.name}'s card", _key(CHARACTER, person.name))
        for place in (OPENING, INSTRUCTIONS, LEFT_OUT):
            combo.addItem(PLACE_WORDS[place], place)
        index = combo.findData(chosen)
        combo.setCurrentIndex(index if index >= 0 else 0)

    def _present(self) -> set[str]:
        return {
            self.people.item(row).data(Qt.UserRole)
            for row in range(self.people.count())
            if self.people.item(row).checkState() == Qt.Checked
        }

    def _add_person(self) -> None:
        name, ok = QInputDialog.getText(self, "Add a person", "Their name:")
        name = name.strip()
        if not ok or not name:
            return
        if any(person.name.casefold() == name.casefold() for person in self._people):
            return
        present, player = self._present(), self.player.currentData()
        chosen = [
            self.table.cellWidget(row, 0).currentData() for row in range(self.table.rowCount())
        ]
        self._people.append(Person(name=name))
        self._fill_people(present=present | {name}, player=player)
        for row, key in enumerate(chosen):
            self._fill_places(self.table.cellWidget(row, 0), key)

    def places(self) -> list[tuple[str, str]]:
        return [
            _place(self.table.cellWidget(row, 0).currentData())
            for row in range(self.table.rowCount())
        ]

    def checked_sort(self) -> PasteSort:
        """The sort as the second page has it now."""
        player = self.player.currentData() or ""
        present = [person.name for person in self._people if person.name in self._present()]
        return PasteSort(
            places=self.places(),
            people=list(self._people),
            player=player,
            title=self.check_title.text().strip(),
            location=self.location.text().strip(),
            situation=self.situation.text().strip(),
            present=present,
        )

    def _start(self) -> None:
        if self.sorting is None:
            return
        try:
            self.made = scenario_from_paste(self.sorting.parts, self.checked_sort())
        except ValueError as exc:
            self.note.setText(str(exc).capitalize() + ".")
            self.note.show()
            return
        self.accept()

    # --- leaving ------------------------------------------------------------

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt naming
        """Enter in a field never sorts or starts (a paid call, a new story):
        it presses only a push button that has the focus."""
        if not enter_only_on_buttons(self, event):
            super().keyPressEvent(event)

    def _as_typed(self) -> list[str]:
        return [self.paste.toPlainText(), self.title.text()]

    def reject(self) -> None:
        """Cancel, Stop or Esc: a sort under way is stopped first; a text
        pasted here is asked about before it is lost."""
        if self._worker is not None:
            self._worker.stop()
            self._show_progress("Stopping…")
            return
        if not may_discard(self, self._typed, self._as_typed()):
            return
        super().reject()

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt naming
        """The title bar's close, with a sort under way: the text pasted
        here asked about, as ever, then the sort stopped, and the dialog
        closes once its job has ended or been let go of."""
        if self._worker is not None:
            if not self._closing and not may_discard(self, self._typed, self._as_typed()):
                event.ignore()
                return
            self._closing = True
            if self._worker is None:  # it ended while the question stood
                super().reject()
                return
            self._worker.stop()
            stop_then_let_go(self, self._thread, self._worker, self._on_finished, self._let_go)
            event.ignore()
            return
        super().closeEvent(event)

    def _let_go(self) -> None:
        self._worker, self._thread = None, None
        super().reject()
