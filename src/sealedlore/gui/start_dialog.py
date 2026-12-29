"""Start an unplayed story: choose who to play and who is there, then the opening runs."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGridLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from sealedlore.gui.fields import FormScroll
from sealedlore.gui.plain_text import literal, short
from sealedlore.gui.sizing import (
    MOST_OF_SCREEN,
    enter_only_on_buttons,
    may_discard,
    size_to_screen,
)
from sealedlore.gui.start_players import StartPlayers
from sealedlore.gui.start_presence import StartPresence
from sealedlore.models.character import Character
from sealedlore.models.lore import LoreEntry
from sealedlore.models.route import ModelRoute
from sealedlore.models.story import Story
from sealedlore.storage.template_pictures import Kept


def opening_note(story: Story) -> str:
    setup = story.setup
    if not setup.opening_text.strip():
        return "This story has no opening set, so you write the first turn."
    if setup.opening_mode == "as_written":
        return "The opening passage is used as written. No call is made."
    return "The model writes the opening from the setup's notes. Regenerate gives another."


SWAP_LEAD = (
    "Put one of your own characters in a part: the story follows them instead, with "
    "everything it has in store for the part. Once you press Start you can give each a "
    "backstory for this story. This is a trial: how well a story plays with someone it "
    "wasn't written for isn't known yet."
)
AS_WRITTEN = "as written"
BEGIN_AT_TIP = (
    "Where the story begins. The places you don't choose are left out of this story for good."
)


def _place_about(text: str, most: int = 320) -> str:
    """A place's description as the Start dialog shows it: its first paragraph."""
    paragraph = (text or "").strip().split("\n\n", 1)[0].replace("\n", " ").strip()
    return paragraph if len(paragraph) <= most else paragraph[: most - 1].rstrip() + "…"


# A part the player fills (a plot file's `swap: ask`) that nobody was put in:
# the authoring model makes someone up for it once Start is pressed.
LEFT_TO_STORY = "the story makes someone up"


def swap_label(card: Character, *, hidden_from_you: bool) -> str:
    """A part as the player is shown it: the name and the part; for someone
    the plot keeps hidden, only the part (their name is a spoiler)."""
    part = (card.part or "").strip()
    if hidden_from_you:
        return (
            f"Someone the story brings in later: {part}"
            if part
            else ("Someone the story brings in later")
        )
    return f"{card.name}: {part}" if part else card.name


def _count(n: int, one: str, many: str) -> str:
    """ "3 characters", "1 lore entry"; "" for none."""
    return f"{n} {one if n == 1 else many}" if n else ""


class StartDialog(QDialog):
    def __init__(
        self,
        story: Story,
        cast: Sequence[Character],
        parent: QWidget | None = None,
        *,
        without_pictures: tuple[Sequence[Character], Sequence[LoreEntry]] = ((), ()),
        kept: Kept | None = None,
        browse_models: Callable[..., str | None] | None = None,
        routes: tuple[Callable, Callable, Callable] | None = None,
        qualify: Callable[[str], str] | None = None,
        swappable: Sequence[tuple[Character, str]] = (),
        choose_swap: Callable[[Character, str, QWidget], Character | None] | None = None,
        start_places: Sequence[LoreEntry] = (),
    ) -> None:
        """`without_pictures`: the characters and lore entries the models may
        see that have no picture yet; when there are any, a picture of each
        is offered (a plot file or premise often brings none).
        `browse_models`: the window's model list, for Choose beside an own
        model (gui/start_players.py), and `routes` its route helpers (Choose
        with a route, the endpoint a model is on, a model's hosts)."""
        super().__init__(parent)
        self.setWindowTitle(f"Start — {story.title}")
        self.setMinimumWidth(460)
        size_to_screen(self, 0.4, 0.7)
        self._fitted = False
        self._choose_one_of = list(story.setup.choose_one_of)
        # The pins as Setup left them, for whoever isn't offered here (`pinned`).
        self._setup = story.setup
        self._offered = {character.id for character in cast}

        self.play_as = QComboBox()
        self.play_as.addItem("Nobody — I'll direct", None)
        # "Play one of these": only they can start; the rest are met in play.
        choices = story.setup.choose_one_of
        for character in cast:
            if character.id in choices if choices else character.is_player_available:
                self.play_as.addItem(short(character.name), character.id)
        index = self.play_as.findData(story.setup.suggested_character_id)
        self.play_as.setCurrentIndex(index if index >= 0 else min(1, self.play_as.count() - 1))

        form = QFormLayout()
        form.addRow("Play as", self.play_as)
        # Where the story begins, when it offers a choice (a plot file's
        # `location: one of …`): the others are left out of it for good.
        self.begin_at: QComboBox | None = None
        self.begin_about: QLabel | None = None
        if len(start_places) > 1:
            self.begin_at = QComboBox()
            for entry in start_places:
                self.begin_at.addItem(short(entry.title), entry.id)
            self.begin_at.setToolTip(BEGIN_AT_TIP)
            chosen = self.begin_at.findData(story.setup.start_place_id)
            self.begin_at.setCurrentIndex(max(chosen, 0))
            self.begin_about = QLabel()
            self.begin_about.setObjectName("hintLabel")
            self.begin_about.setWordWrap(True)
            self._about = {entry.id: _place_about(entry.content) for entry in start_places}
            self.begin_at.currentIndexChanged.connect(self._sync_begin)
            form.addRow("Begin at", self.begin_at)
            form.addRow("", self.begin_about)
            self._sync_begin()

        # All but the buttons on a page that scrolls: with a few rows for each
        # character the dialog was taller than the screen, and Start and
        # Cancel were below it.
        self._page = QWidget()
        layout = QVBoxLayout(self._page)
        if story.setup.description:
            description = QLabel(story.setup.description)
            description.setWordWrap(True)
            layout.addWidget(description)
        layout.addLayout(form)
        # Who the player may swap for one of their own (engine/swap.py): each
        # (card, how the part is named here), and the one chosen for it.
        self._swappable = list(swappable)
        # Parts the player fills that are still as the plot wrote them: one
        # filled in an earlier playthrough (a Restart keeps it) is played as
        # it is unless swapped again.
        filled = {record.original.id for record in story.swaps}
        self._left_to_story = [
            card.id
            for card, _label in self._swappable
            if card.player_fills and card.id not in filled
        ]
        self._choose_swap = choose_swap
        self._swaps: dict[str, Character] = {}
        # Whoever the player described here and kept nowhere else: this dialog
        # has the only copy until Start puts them in the story
        # (gui/window_swap.py adds them, and offers them again).
        self.described: list[Character] = []
        self._swap_rows: dict[str, tuple[QLabel, QPushButton, QPushButton]] = {}
        if self._swappable and choose_swap is not None:
            layout.addWidget(self._swap_section())
        # Who a model of their own plays (the trial), for every new story.
        self.players: StartPlayers | None = None
        if cast:
            self.players = StartPlayers(
                cast,
                browse_models,
                routes,
                round_order=story.defaults.round_order,
                qualify=qualify,
            )
            layout.addWidget(self.players)
            self.play_as.currentIndexChanged.connect(self._lock_players)
        # Here as well as in Setup: a new story's cast is often made after
        # its Setup, so this is the first place it can be chosen.
        self.presence: StartPresence | None = None
        if cast:
            layout.addWidget(QLabel("Who is there at the start"))
            self.presence = StartPresence(
                cast,
                story.setup.starting_scene.present_character_ids,
                story.setup.absent_at_start,
                scrolls=False,
            )
            layout.addWidget(self.presence)
            self.play_as.currentIndexChanged.connect(self._lock_rows)
            self._lock_rows()
        # A picture of each card (the author, Oct 15 2026): ticked here, the
        # pictures dialog then shows every prompt before anything is drawn,
        # and the opening runs while they are drawn.
        self.pictures: QCheckBox | None = None
        self._without = without_pictures
        people, lore = without_pictures
        if people or lore:
            self.pictures = QCheckBox()
            layout.addWidget(self.pictures)
            self.play_as.currentIndexChanged.connect(self._sync_pictures)
            if self.begin_at is not None:
                self.begin_at.currentIndexChanged.connect(self._sync_pictures)
            self._sync_pictures()
        # Pictures the author kept for this template (the cast board's Keep
        # for new stories…): the template as it is, or with them.
        self.kept: QCheckBox | None = None
        if kept is not None and kept.count:
            self.kept = QCheckBox(
                literal(
                    f"Add your {kept.count} pictures for {kept.template} "
                    f"(kept from “{kept.kept_from}”)"
                )
            )
            self.kept.setChecked(True)
            self.kept.setToolTip(
                f"The pictures, labels and sheets you kept for {kept.template}, on its characters "
                "by name. Untick for the pictures it comes with alone."
            )
            layout.addWidget(self.kept)
        note = QLabel(opening_note(story))
        note.setObjectName("hintLabel")
        note.setWordWrap(True)
        layout.addWidget(note)
        layout.addStretch(1)
        self._scroll = FormScroll(self._page)
        whole = QVBoxLayout(self)
        whole.addWidget(self._scroll, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        start = buttons.addButton("Start", QDialogButtonBox.AcceptRole)
        start.setDefault(True)
        self.start_button = start
        if self.players is not None:
            self.players.changed.connect(self._sync_start)
            self._lock_players()
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        whole.addWidget(buttons)
        # Enter starts the story from here on, but never from a field below.
        start.setFocus()

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt naming
        """Enter in a field never starts the story (a paid opening): in a
        character's own model, half typed, it did."""
        if not enter_only_on_buttons(self, event):
            super().keyPressEvent(event)

    def showEvent(self, event) -> None:  # noqa: N802 - Qt naming
        """Opened as tall as its page, as far as the screen goes."""
        if not self._fitted:
            self._fitted = True
            self.ensurePolished()
            self.layout().activate()
            view = self._scroll.viewport().size()
            more = self._page.heightForWidth(view.width()) - view.height()
            if more > 0 and (screen := self.screen()) is not None:
                most = int(screen.availableGeometry().height() * MOST_OF_SCREEN)
                self.resize(self.width(), max(self.height(), min(self.height() + more, most)))
        super().showEvent(event)

    def reject(self) -> None:
        if may_discard(self, [], self.described):
            super().reject()

    def accept(self) -> None:
        """Start, once nobody described here is left out unasked: a part put
        back as written, or set aside by who is played, drops them."""
        playing = {card.id for card in self._swaps.values()}
        left = [short(card.name) for card in self.described if card.id not in playing]
        if left:
            answer = QMessageBox.question(
                self,
                "Start without them?",
                f"You described {' and '.join(left)}, but no part is played by "
                f"{'them' if len(left) > 1 else left[0]}. Once the story starts, what you wrote "
                "is gone.",
                QMessageBox.Yes | QMessageBox.Cancel,
                QMessageBox.Cancel,
            )
            if answer != QMessageBox.Yes:
                return
        super().accept()

    def _sync_begin(self) -> None:
        if self.begin_at is not None and self.begin_about is not None:
            self.begin_about.setText(self._about.get(self.begin_at.currentData(), ""))

    def start_place(self) -> str | None:
        """The place chosen to begin at; None when the story offers none."""
        return self.begin_at.currentData() if self.begin_at is not None else None

    def _swap_section(self) -> QWidget:
        box = QWidget()
        # As tall as it needs, whatever the roster below takes.
        box.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        column = QVBoxLayout(box)
        column.setContentsMargins(0, 4, 0, 4)
        column.addWidget(QLabel("Play it with your own characters (a trial)"))
        lead = QLabel(SWAP_LEAD)
        lead.setObjectName("hintLabel")
        lead.setWordWrap(True)
        column.addWidget(lead)
        grid = QGridLayout()
        for row, (card, label) in enumerate(self._swappable):
            part = QLabel(short(label, 120))
            part.setToolTip(label)
            to_story = card.id in self._left_to_story
            who = QLabel(LEFT_TO_STORY if to_story else AS_WRITTEN)
            who.setObjectName("hintLabel")
            swap = QPushButton("Choose…" if to_story else "Swap…")
            swap.setToolTip(
                "One of your characters, a card, or someone you describe"
                if to_story
                else "Put one of your own characters in this part"
            )
            keep = QPushButton("Leave to the story" if to_story else "As written")
            keep.setToolTip(
                "The AI makes up someone to play the part when the story starts"
                if to_story
                else "Play the part as the story has it"
            )
            keep.setEnabled(False)
            swap.clicked.connect(lambda _c=False, card=card, label=label: self._swap(card, label))
            keep.clicked.connect(lambda _c=False, card=card: self._unswap(card))
            grid.addWidget(part, row, 0)
            grid.addWidget(who, row, 1)
            grid.addWidget(swap, row, 2)
            grid.addWidget(keep, row, 3)
            self._swap_rows[card.id] = (who, swap, keep)
        grid.setColumnStretch(0, 1)
        column.addLayout(grid)
        self.play_as.currentIndexChanged.connect(self._sync_swaps)
        self._sync_swaps()
        return box

    def _swap(self, card: Character, label: str) -> None:
        chosen = self._choose_swap(card, label, self) if self._choose_swap is not None else None
        if chosen is None:
            return
        self._swaps[card.id] = chosen
        self._sync_swaps()

    def _unswap(self, card: Character) -> None:
        self._swaps.pop(card.id, None)
        self._sync_swaps()

    def _sync_swaps(self) -> None:
        """Each row says who plays the part; whoever a "play one of these"
        sets aside can't be swapped (they never appear), and Play as names
        whoever plays the character it offers."""
        aside = set(self._aside())
        for card_id in list(self._swaps):
            if card_id in aside:
                del self._swaps[card_id]
        for card_id, (who, swap, keep) in self._swap_rows.items():
            chosen = self._swaps.get(card_id)
            fallback = LEFT_TO_STORY if card_id in self._left_to_story else AS_WRITTEN
            who.setText(f"→ {short(chosen.name)}" if chosen is not None else fallback)
            swap.setEnabled(card_id not in aside)
            keep.setEnabled(chosen is not None)
        names = {card.id: card.name for card, _label in self._swappable}
        for index in range(self.play_as.count()):
            card_id = self.play_as.itemData(index)
            if card_id in names:
                chosen = self._swaps.get(card_id)
                text = short(names[card_id])
                if chosen is not None:
                    text = f"{short(chosen.name)} (in {text}'s part)"
                self.play_as.setItemText(index, text)
        # The rows below name whoever plays each part.
        for card_id, name in names.items():
            chosen = self._swaps.get(card_id)
            shown = chosen.name if chosen is not None else name
            for rows in (getattr(self, "players", None), getattr(self, "presence", None)):
                if rows is not None:
                    rows.rename(card_id, shown)

    def left_to_story(self) -> list[str]:
        """The parts the player fills that nobody was put in (and that a
        "play one of these" didn't set aside): someone is made up for each."""
        aside = set(self._aside())
        return [
            card_id
            for card_id in self._left_to_story
            if card_id not in self._swaps and card_id not in aside
        ]

    def swaps(self) -> dict[str, Character]:
        """The story's card id → the character of Your characters chosen to
        play it."""
        return dict(self._swaps)

    def _lock_players(self) -> None:
        if self.players is not None:
            self.players.lock(self.play_as.currentData(), self._aside())

    def _aside(self) -> list[str]:
        """Picking one of a "play one of these" choice sets the others aside."""
        held = self.play_as.currentData()
        return [i for i in self._choose_one_of if i != held] if held in self._choose_one_of else []

    def _sync_start(self) -> None:
        """Start waits for a model for everyone ticked."""
        if self.players is not None and hasattr(self, "start_button"):
            self.start_button.setEnabled(not self.players.missing())

    def round_order(self) -> str | None:
        """When they answer, as chosen here; None with no cast to choose for."""
        return self.players.order() if self.players is not None else None

    def own_models(self) -> dict[str, tuple[str, ModelRoute | None] | None]:
        """Character id → the model now playing them and its route (None:
        taken away)."""
        return self.players.chosen() if self.players is not None else {}

    def _lock_rows(self) -> None:
        if self.presence is None:
            return
        self.presence.set_locked(self.play_as.currentData(), self._aside())

    def _sync_pictures(self) -> None:
        """The cards a picture is offered for, less whoever the choice of
        character sets aside: their portrait was drawn, paid for and lost."""
        if self.pictures is None:
            return
        held = self.play_as.currentData()
        aside = set(self._choose_one_of) - {held} if held in self._choose_one_of else set()
        people = [c for c in self._without[0] if c.id not in aside]
        start = self.start_place()
        lore = [
            entry
            for entry in self._without[1]
            if start is None or entry.id == start or entry.id not in self._setup.start_places
        ]
        counts = [
            _count(len(people), "character", "characters"),
            _count(len(lore), "lore entry", "lore entries"),
        ]
        counts = [count for count in counts if count]
        self.pictures.setText(
            f"Draw pictures for the cards that have none ({' and '.join(counts)})"
        )
        names = [c.name for c in people] + [e.title for e in lore]
        self.pictures.setToolTip(
            f"{', '.join(names)}: drawn from their cards by an image model. You see "
            "every prompt and the price before anything is drawn, and can untick any."
        )
        self.pictures.setVisible(bool(people or lore))

    def pictures_wanted(self) -> bool:
        return (
            self.pictures is not None and self.pictures.isChecked() and not self.pictures.isHidden()
        )

    def held_character_id(self) -> str | None:
        return self.play_as.currentData()

    def pinned(self) -> tuple[list[str], list[str]] | None:
        """(pinned present, pinned not present) at the start; None with no cast.
        Whom the plot hides isn't offered, so their pins stay as Setup left
        them: read from the rows alone, Start dropped them."""
        if self.presence is None:
            return None
        present, absent = self.presence.pinned()
        setup, offered = self._setup, self._offered
        present += [i for i in setup.starting_scene.present_character_ids if i not in offered]
        absent += [i for i in setup.absent_at_start if i not in offered]
        return present, absent

    def kept_wanted(self) -> bool:
        return self.kept is not None and self.kept.isChecked()
