"""The main window's side of the cast: cards written for a published world's
people (Fill with lore characters…), and the cast board's panel lent to the new story
guide. A mixin for `MainWindow`."""

from __future__ import annotations

from PySide6.QtCore import QFile, QTimer
from PySide6.QtWidgets import QMessageBox, QWidget

from sealedlore.engine.session import SessionNotice
from sealedlore.gui.cast_room import cast_room
from sealedlore.gui.lore_cast_dialog import LoreCastDialog
from sealedlore.models.character import Character
from sealedlore.storage.paths import story_dir
from sealedlore.storage.repository import StoryBundle, save_story_bundle
from sealedlore.storage.repository import delete_story as remove_story

# Cards are condensed this long after the cast last changed, and a job out
# is looked for this often.
CONDENSE_AFTER_EDIT_MS = 3_000
CONDENSE_POLL_MS = 1_000


class CastWindow:
    def _init_cast(self) -> None:
        """Called from `_build_ui` once the cast panel is made. The panel
        stands on the cast board's page (gui/story_cast_page.py, made with
        the board), which lends it to the guide and Setup."""
        # (story id) -> the world and names last asked for, offered again.
        self._lore_cast_asked: dict[str, tuple[str, str]] = {}
        # The new story guide, and Setup, while open: dialogs stand over them.
        self._guide: QWidget | None = None
        self._setup_dialog: QWidget | None = None
        self.cast_panel.lore_fill_requested.connect(self.fill_lore_cast)
        # Cards condensed when the cast is over its room (engine/session_cast.py):
        # started a moment after the last edit to the cast, so typing a
        # description doesn't send a card it is still changing, and taken
        # in whenever nothing else is writing the story.
        self.cast_panel.condense_requested.connect(self._condense_requested)
        self.cast_panel.keep_condensed = self._keep_condensed_card
        self.cast_panel.cast_room_requested.connect(lambda: self.open_settings("Context"))
        self._condense_soon = QTimer(self)
        self._condense_soon.setSingleShot(True)
        self._condense_soon.setInterval(CONDENSE_AFTER_EDIT_MS)
        self._condense_soon.timeout.connect(self._condense_if_needed)
        self._condense_timer = QTimer(self)
        self._condense_timer.setInterval(CONDENSE_POLL_MS)
        self._condense_timer.timeout.connect(self._poll_condensing)

    def show_cast_page(self, card_id: str | None = None) -> None:
        """A character's card on the cast board (`card_id`, else the one the
        list has chosen): where the Cast page used to be."""
        current = self.cast_panel.current
        self.show_cast_board(True, card_id or (current.id if current else None), card=True)

    # --- the cast's room in the prompt (engine/cast_fit.py) -------------------

    def _refresh_cast_room(self) -> None:
        """The Cast page's line about how the cards fit, and each card's
        condensed text: after anything that changes the cast, its room or
        what has been condensed. The first time a story's cast goes over its
        room, the status bar says so too: the Cast page may not be showing."""
        room = cast_room(self.session)
        self.cast_panel.set_room(room)
        if room is None:
            return
        story_id = self.session.story.id
        said = self.__dict__.setdefault("_cast_over_said", set())
        if not room.fit.over:
            said.discard(story_id)
        elif story_id not in said and not self.session.bundle.notices:
            # Never over what loading the story had to say (a backup used).
            said.add(story_id)
            self.statusBar().showMessage(
                f"The cast's cards are over their room in the prompt (about "
                f"{room.fit.whole_tokens:,} of {room.fit.cap:,} tokens): the largest are "
                "sent condensed. The cast board says which.",
                15000,
            )

    def _cast_changed_soon(self) -> None:
        self._refresh_cast_room()
        self._condense_soon.start()

    def _condense_if_needed(self) -> None:
        """Have the cards waiting condensed, while nothing else runs. While
        a dialog's thread works on the story, once it is done with it: the
        edit that asked for this won't come again."""
        session = self.session
        if session is None or self._busy or session.in_private or session.story.chat:
            return
        if self._story_in_use(session):
            self._wait_for_story(session, "condense")
            return
        if session.start_condensing():
            self._condense_timer.start()
        self._refresh_cast_room()

    def _keep_condensed_card(self, character: Character, text: str) -> None:
        """The author's own condensed text typed on a card: the session keeps
        it, and a failure to write one ends with it (`set_condensed`). The
        panel shows only the open story's cards."""
        if self.session is not None:
            self.session.set_condensed(character, text)

    def _condense_requested(self, character_id: str) -> None:
        """The Cast page's Condense / Write it again ("" for every card
        waiting): the author asked, so a card that failed is tried again."""
        session = self.session
        if session is None:
            return
        if self._busy:
            self.statusBar().showMessage(
                "Cards can be condensed once the story's current job is done.", 6000
            )
            return
        if session.in_private:
            self.statusBar().showMessage(
                "Cards aren't condensed during a private scene: nothing else is called.", 6000
            )
            return
        if session.condensing_ids():
            self.statusBar().showMessage("Cards are being condensed already.", 6000)
            return
        wanted = None
        if character_id:
            # A supporting card's button too: looking in the cast alone, it
            # did nothing.
            everyone = [*session.cast, *session.supporting]
            wanted = [c for c in everyone if c.id == character_id]
        else:
            waiting = set(session.cast_fit().waiting)
            private = session.private_cast_fit()
            if private is not None:
                waiting |= set(private.waiting)
            wanted = [c for c in session.cast if c.id in waiting]
        if wanted and session.start_condensing(wanted):
            self._condense_timer.start()
            self.statusBar().showMessage(
                "Condensing in the background: keep playing; the cards go in when written.",
                8000,
            )
        self._refresh_cast_room()

    def _poll_condensing(self) -> None:
        """Put condensed cards in, once nothing else is writing the story. A
        turn started meanwhile takes them in itself, before its prompt; a
        dialog's thread working on the story holds them back until done."""
        session = self.session
        if session is None or not session.condensing_ids():
            self._condense_timer.stop()
            if session is not None:
                self._refresh_cast_room()
            return
        if self._story_in_use(session) or not session.condensing_ready():
            return
        notices = session.adopt_condensed()
        self._condense_timer.stop()
        for usage in session.unreported_usage:
            self.status_strip.add_cost(usage)
        session.unreported_usage.clear()
        self._refresh_story_cost()
        self._refresh_cast_room()
        self._reassemble_inspector()
        if notices:
            self.statusBar().showMessage(" ".join(notices), 12000)

    def _after_cast_job(self) -> None:
        """After a job: the turn may have taken cards in, or started some."""
        session = self.session
        if session is not None and session.condensing_ids():
            self._condense_timer.start()
        self._refresh_cast_room()

    # --- the new story guide (gui/new_story_guide.py) -------------------------

    def guide_make_story(self, bundle: StoryBundle) -> bool:
        """The guide's story, saved and opened behind it. A memory-only scene
        or chat is asked about first, now that there is a story to open, and
        on a No nothing is saved (`_leave_for_new`): saved first, a No as it
        opened left a story nobody had opened, and a chat kept in memory only
        was asked about twice."""
        if not self._leave_for_new():
            return False
        save_story_bundle(bundle, root=self.root)
        self.stories.refresh(selected_id=bundle.story.id)
        self.open_story(bundle.story.id)
        return self.session is not None and self.session.story.id == bundle.story.id

    def guide_story_changed(self, *, reopen: bool = False) -> None:
        session = self.session
        if session is None:
            return
        session.save()
        if reopen:
            self.open_story(session.story.id)
        else:
            self.refresh_panels()
        self.stories.refresh(selected_id=session.story.id)

    def guide_discard_story(self) -> None:
        """The guide's story, to the trash: Cancel, and Discard it."""
        session = self.session
        if session is None:
            return
        story_id = session.story.id
        self._close_story()
        folder = story_dir(story_id, self.root)
        trashed = QFile.moveToTrash(str(folder))
        if isinstance(trashed, tuple):  # PySide6 returns (ok, path in trash)
            trashed = trashed[0]
        if not trashed:
            # Nothing played and nothing written but the guide's: no second
            # question, as deleting a played story asks.
            try:
                remove_story(story_id, root=self.root)
            except OSError:
                pass
        self.stories.refresh()

    def guide_busy(self) -> bool:
        return self._busy

    # --- the guide borrows the cast board's list and card -------------------------

    def lend_cast_panel(self) -> QWidget:
        """The cast board's list and card, taken out to stand in a dialog (the
        guide's Characters step, Setup's Characters tab), without the
        pictures' sheet; give it back with `return_cast_panel`."""
        return self.cast_page.detach()

    def return_cast_panel(self) -> None:
        self.cast_panel.finish_rename()
        if self.cast_page.lent():
            self.cast_page.attach()

    # --- Fill with lore characters --------------------------------------------

    def fill_lore_cast(self) -> None:
        session = self.session
        if session is None:
            return
        if self._busy:
            self.statusBar().showMessage(
                "Cards can be written once the story's current job is done.", 6000
            )
            return
        if session.in_private:
            self.statusBar().showMessage("Not in a private scene.", 5000)
            return
        if self.config.active_provider() is None and not self.use_mock:
            QMessageBox.information(
                self,
                "No endpoint set up",
                "Set up an endpoint and a model in Settings first.",
            )
            return
        lore, wanted = self._lore_cast_asked.get(session.story.id, ("", ""))
        dialog = LoreCastDialog(
            self._dialog_parent(), model=session.authoring_model, lore=lore, wanted=wanted
        )
        try:
            if not dialog.exec():
                return
            lore, wanted = dialog.values()
        finally:
            dialog.deleteLater()
        if self.session is not session or not lore:
            return
        self._lore_cast_asked[session.story.id] = (lore, wanted)
        session.provider = self._current_provider()
        made: dict[str, object] = {}

        def job():
            result = session.fill_lore_cast(lore, wanted)
            made["result"] = result
            yield SessionNotice(f"{result.added} cards for {lore}.")

        def after() -> None:
            result = made.get("result")
            if result is None or self.session is not session:
                return
            self.refresh_panels()
            self._refresh_people()
            first = (*result.cast, *result.supporting)[:1]
            if first:
                self.cast_panel.select_character(first[0].id)
            self._say_lore_cast(lore, result)

        self._after_job = after
        self._start(
            job,
            streaming=False,
            busy_text=f"Writing cards for the people of {lore}…",
            job="Lore characters",
        )

    def make_card(self, name: str, to_cast: bool = False) -> None:
        """A card for someone the story names with none (the People page's
        Make a card ▾), written from the story by the scan for new
        characters (else the name alone), then opened on the cast board."""
        session = self.session
        if session is None or not name.strip():
            return
        if self._busy:
            self.statusBar().showMessage(
                "A card can be made once the story's current job is done.", 6000
            )
            return
        if session.in_private:
            self.statusBar().showMessage("Not in a private scene.", 5000)
            return
        if self.config.active_provider() is not None or self.use_mock:
            session.provider = self._current_provider()
        made: dict[str, object] = {}

        def job():
            card, filled = session.card_for(name, to_cast=to_cast)
            made["card"], made["filled"] = card, filled
            yield SessionNotice(f"A card for {card.name}.")

        def after() -> None:
            card = made.get("card")
            if card is None or self.session is not session:
                return
            self.refresh_panels()
            self._refresh_people()
            self._open_profile(card.id)
            words = (
                f"A card for {card.name}, written from the story: check it, and draw a portrait."
                if made.get("filled")
                else f"A card for {card.name}: the story says little of them yet, so fill it in."
            )
            self.statusBar().showMessage(words, 10000)

        self._after_job = after
        self._start(
            job,
            streaming=False,
            busy_text=f"Writing a card for {name} from what the story says of them…",
            job="Card",
        )

    def _dialog_parent(self) -> QWidget:
        """A dialog opened from the guide or Setup (the Cast page lent to
        them), or from the backstories at Start, stands over it."""
        for host in (
            getattr(self, "_backstory_dialog", None),
            getattr(self, "_follow_up_dialog", None),
            getattr(self, "_setup_dialog", None),
            getattr(self, "_guide", None),
        ):
            if host is not None and host.isVisible():
                return host
        return self

    def _say_lore_cast(self, lore: str, result) -> None:
        if not result.added:
            words = f"No new cards for {lore}: everyone it wrote is on file already."
        else:
            words = (
                f"{result.added} new card{'s' if result.added != 1 else ''} for {lore}: "
                f"{len(result.cast)} in the cast, {len(result.supporting)} supporting. "
                "Marked ✦: look them over."
            )
        if result.skipped:
            words += f" Already on file: {', '.join(result.skipped)}."
        self.statusBar().showMessage(words, 15000)
        notes = [result.notes] if result.notes else []
        notes += result.warnings
        if notes:
            box = QMessageBox(self._dialog_parent())
            box.setWindowTitle("Lore characters")
            box.setText(words)
            box.setInformativeText("\n\n".join(notes))
            box.exec()
