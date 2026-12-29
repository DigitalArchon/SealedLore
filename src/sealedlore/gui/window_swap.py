"""The window's side of swapping a story's character for one of the player's
own at the start (engine/swap.py, gui/start_dialog.py, gui/swap_chooser.py):
the parts offered, the chooser, a card brought in on the spot from a file or
a link (kept in Your characters, as an import keeps one), the swaps made once
Start is pressed, and each one's backstory (gui/swap_backstory_dialog.py)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEventLoop, QObject, Qt, Slot
from PySide6.QtWidgets import QDialog, QProgressDialog, QWidget

from sealedlore.engine.card_link import kept_from_story
from sealedlore.engine.part_make_up import reviewed_card
from sealedlore.engine.swap import has_placeholders_for, swappable
from sealedlore.gui import file_dialogs
from sealedlore.gui.describe_character import DescribeCharacterDialog
from sealedlore.gui.made_up_dialog import MadeUp, MadeUpDialog
from sealedlore.gui.modal_job import run_with_progress
from sealedlore.gui.start_dialog import swap_label
from sealedlore.gui.swap_backstory_dialog import Part, SwapBackstoryDialog
from sealedlore.gui.swap_chooser import SwapChooser
from sealedlore.gui.tavern_dialog import LinkDialog
from sealedlore.gui.window_tavern import CARD_FILTER, LINK_FAILED, _LinkFetch
from sealedlore.gui.worker import as_job
from sealedlore.models.character import Character
from sealedlore.models.swap import Swap
from sealedlore.providers.card_links import Fetched, LinkError, read_link
from sealedlore.storage.tavern_cards import CardError, TavernCard, tavern_from_file


class _LinkWait(QObject):
    """What a link brought, heard on the GUI thread (a QObject's slots are
    called there, the fetch's signals being emitted from its own thread)."""

    def __init__(self, loop: QEventLoop) -> None:
        super().__init__()
        self.loop = loop
        self.result: Fetched | None = None
        self.failure = ""
        self.large: tuple[bool, int | None] = (False, None)

    @Slot(object, object)
    def fetched(self, _fetch, result) -> None:
        self.result = result
        self.loop.quit()

    @Slot(object, str)
    def failed(self, _fetch, reason: str) -> None:
        self.failure = reason
        self.loop.quit()

    @Slot(object, object)
    def too_large(self, _fetch, size) -> None:
        self.large = (True, size)
        self.loop.quit()


TITLE_DRAFT = "A backstory for your character"
TITLE_MAKE_UP = "Someone for the part"


class SwapWindow:
    def _swappable_for_start(self) -> list[tuple[Character, str]]:
        """Each part the player may swap, as the Start dialog names it: one
        the plot keeps hidden by its part alone, unless spoilers are shown."""
        spoilers = self.config.show_plot_spoilers
        return [
            (card, swap_label(card, hidden_from_you=card.plot_hidden and not spoilers))
            for card, _supporting in swappable(self.session.bundle)
        ]

    def _choose_swap(self, card: Character, label: str, parent: QWidget) -> Character | None:
        """The chooser for one part; the character of Your characters chosen."""
        writable = not self._collection_problem
        self._collection_session()
        # Whoever was described while this Start is open and kept nowhere
        # else: the dialog holds them, to choose again (gui/start_dialog.py).
        described = getattr(parent, "described", [])

        def describe(over: QWidget) -> Character | None:
            part = card.part or label if card.plot_hidden else card.name
            character = self._describe_now(part, card.gender, over)
            if character is not None and character.collection is None:
                described.append(character)
            return character

        chooser = SwapChooser(
            card.part or label if card.plot_hidden else card.name,
            [*self._kept(), *described],
            parent,
            from_file=self._card_file_now if writable else None,
            from_link=self._card_link_now if writable else None,
            describe=describe,
            gender=card.gender,
            asks_gender=has_placeholders_for(self.session.bundle, card),
        )
        try:
            accepted = chooser.exec() == QDialog.Accepted
            chosen = chooser.chosen() if accepted else None
            gender = chooser.chosen_gender()
        finally:
            chooser.deleteLater()
        if chosen is None or gender is None:
            return chosen
        # Theirs for this story only: their card in Your characters is as it was.
        return chosen.model_copy(update={"gender": gender}, deep=True)

    def _describe_now(self, part: str, gender: str | None, parent: QWidget) -> Character | None:
        """A character the player describes to play a part: this story's
        alone, or kept in Your characters too when they tick it (then the
        story's is a linked copy, as for any of Your characters)."""
        dialog = DescribeCharacterDialog(part, parent, gender=gender)
        try:
            if dialog.exec() != QDialog.Accepted:
                return None
            card, keep = dialog.character(), dialog.keep()
        finally:
            dialog.deleteLater()
        if not keep:
            return card
        if self._collection_unwritable():
            self.statusBar().showMessage(
                f"{card.name} plays the part in this story, but couldn't be kept in Your "
                "characters.",
                12000,
            )
            return card
        kept = kept_from_story(card, "described at a story's start")
        cast = self._collection_session().cast
        cast.append(kept)
        if not self._save_collection(
            undone=f"{card.name} plays the part in this story all the same."
        ):
            cast.remove(kept)
            return card
        self.statusBar().showMessage(f"{kept.name} is kept in Your characters.", 12000)
        return kept

    def _keep_brought(self, card: TavernCard, came_from: str) -> Character | None:
        """A card brought in at the start, kept in Your characters (said
        what it left out in the status bar), the page left as it is."""
        if self._collection_unwritable():
            return None
        character, notes = self._kept_from_card(card, came_from)
        self._collection_session().cast.append(character)
        self._save_collection()
        message = f"{character.name} is kept in Your characters."
        if notes:
            message += " " + " ".join(notes[:2])
        self.statusBar().showMessage(message, 12000)
        return character

    def _card_file_now(self, parent: QWidget) -> Character | None:
        chosen, _ = file_dialogs.open_file_name(
            parent, "Import a character card", str(Path.home()), CARD_FILTER
        )
        if not chosen:
            return None
        path = Path(chosen)
        ok, data = self._fetched(path, "Could not read the card")
        if not ok:
            return None
        card = self._read_card(path, data=data)
        return self._keep_brought(card, path.name) if card is not None else None

    def _card_link_now(self, parent: QWidget) -> Character | None:
        """A card by link, fetched while the chooser waits (Stop ends the
        wait at once; what comes later is closed unread)."""
        dialog = LinkDialog(
            "A card from a link",
            "The card's character is kept in Your characters and can play the part. Paste the "
            "link to the card's page or its file:",
            parent,
        )
        accepted = dialog.exec() == QDialog.Accepted
        link = dialog.link()
        dialog.deleteLater()
        if not accepted or not link:
            return None
        large_ok = False
        while True:
            found = self._fetch_now(link, parent, large_ok=large_ok)
            if found is None:
                return None
            result, large = found
            if large is not None:
                if large_ok or not self._download_large_card(large[1]):
                    return None
                large_ok = True
                continue
            try:
                card = tavern_from_file(result.file, result.name, result.picture)
            except CardError as exc:
                self._warn_plain(LINK_FAILED, str(exc))
                return None
            finally:
                result.close()
            if not isinstance(card, TavernCard):
                self._warn_plain(
                    "A lorebook, not a character",
                    "That link is a SillyTavern lorebook, not a character's card.",
                )
                return None
            return self._keep_brought(card, link)

    def _fetch_now(
        self, link: str, parent: QWidget, *, large_ok: bool
    ) -> tuple[Fetched | None, tuple[bool, int | None] | None] | None:
        """(what came, None) or (None, (True, size)) for a card too large to
        fetch unasked; None when it failed (said) or was stopped."""
        try:
            host = read_link(link).host
        except LinkError as exc:
            self._warn_plain(LINK_FAILED, str(exc))
            return None
        loop = QEventLoop()
        wait = _LinkWait(loop)
        fetch = _LinkFetch(link, wait, large_ok=large_ok)
        fetch.fetched.connect(wait.fetched)
        fetch.failed.connect(wait.failed)
        fetch.large.connect(wait.too_large)
        progress = QProgressDialog(f"Fetching from {host}…", "Stop", 0, 0, parent)
        progress.setWindowTitle("SealedLore")
        progress.setWindowModality(Qt.WindowModal)
        progress.setMinimumDuration(0)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        progress.canceled.connect(loop.quit)
        progress.show()
        fetch.start()
        loop.exec()
        stopped = wait.result is None and not wait.failure and not wait.large[0]
        fetch.stop()
        progress.canceled.disconnect(loop.quit)
        progress.hide()
        progress.deleteLater()
        if stopped:
            return None
        if wait.failure:
            self._warn_plain(LINK_FAILED, wait.failure)
            return None
        if wait.large[0]:
            return None, wait.large
        return wait.result, None

    def _apply_swaps(self, swaps: dict[str, Character]) -> tuple[list[Swap], list[str]]:
        """Each part chosen at the start played by the character chosen: a
        linked copy of them, their pictures in, in the part's place. The
        swaps made, and what couldn't be done, in words."""
        made, notes = [], []
        for original_id, card in swaps.items():
            # One of Your characters goes in as a linked copy; one described
            # for this story alone is the story's own already.
            copy = (
                self._story_copy_of(card)
                if card.collection is not None
                else card.model_copy(deep=True)
            )
            try:
                made.append(self.session.swap_in(original_id, copy))
            except (KeyError, ValueError) as exc:
                notes.append(f"{card.name} couldn't take the part: {exc}")
        if swaps:
            self._on_cast_changed()
            self.refresh_panels()
        return made, notes

    def _make_up_parts(self, part_ids: list[str], held: str | None) -> list[str]:
        """Someone made up by the authoring model for each part the player
        fills and left to the story, the part they play first (a partner is
        made up for them); then shown to the player to change or make up
        again (gui/made_up_dialog.py), a part the plot hides only with
        spoilers; then each swapped in. What couldn't be made up, in words;
        a Stop leaves the rest as written."""
        session = self.session
        notes: list[str] = []
        made: dict[str, Character] = {}
        names_when_written: dict[str, dict[str, str]] = {}
        headings: dict[str, str] = {}
        for part_id in sorted(part_ids, key=lambda part_id: part_id != held):
            card = next((c for c in (*session.cast, *session.supporting) if c.id == part_id), None)
            if card is None:
                continue
            headings[part_id] = self._part_heading(card)
            outcome = self._make_up_one(part_id, held, made)
            if outcome is None:
                notes.append(f"Stopped: {headings[part_id]} is played as the story wrote the part.")
                break
            if isinstance(outcome, str):
                notes.append(
                    f"Nobody was made up for {headings[part_id]} ({outcome}): the part is "
                    "played as the story wrote it."
                )
                continue
            made[part_id] = outcome
            names_when_written[part_id] = {i: card.name for i, card in made.items()}
        spoilers = self.config.show_plot_spoilers
        shown = [
            MadeUp(part_id, headings[part_id], card)
            for part_id, card in made.items()
            if spoilers or not self._part_hidden(part_id)
        ]
        if shown:
            # Another for one part is made up for the others as the boxes
            # hold them now (the player's own character as they changed it).
            visible_ids = {entry.part_id for entry in shown}
            reserved = [(card.id, card.name) for card in (*session.cast, *session.supporting)]
            reserved.extend((i, card.name) for i, card in made.items() if i not in visible_ids)

            def reviewed() -> dict[str, Character]:
                current = {**made, **dialog.characters()}
                return {
                    i: reviewed_card(made[i], card, names_when_written[i], current)
                    for i, card in current.items()
                }

            def remake(part_id: str) -> Character | None:
                current = reviewed()
                card = self._make_up_again(part_id, held, current)
                if card is not None:
                    made[part_id] = current[part_id] = card
                    names_when_written[part_id] = {i: c.name for i, c in current.items()}
                return card

            dialog = MadeUpDialog(shown, remake, self, reserved=reserved)
            self._backstory_dialog = dialog
            try:
                dialog.exec()
                made.update(reviewed())
            finally:
                self._backstory_dialog = None
                dialog.deleteLater()
        for part_id, character in made.items():
            try:
                session.swap_in(part_id, character)
            except (KeyError, ValueError) as exc:
                notes.append(f"{character.name} couldn't take the part: {exc}")
        if part_ids:
            self._on_cast_changed()
            self.refresh_panels()
        self._refresh_story_cost()
        return notes

    def _part_heading(self, card: Character) -> str:
        """A part as the player may be told it: one the plot hides by its part."""
        if card.plot_hidden and not self.config.show_plot_spoilers:
            return card.part or "a part"
        return card.name

    def _part_hidden(self, part_id: str) -> bool:
        session = self.session
        card = next((c for c in (*session.cast, *session.supporting) if c.id == part_id), None)
        return card is not None and card.plot_hidden

    def _make_up_one(
        self, part_id: str, held: str | None, made: dict[str, Character]
    ) -> Character | str | None:
        """Someone for one part, with a progress dialog and Stop: the
        character, why there is none (the error's words), or None when
        stopped. Whom the
        player plays, made up already, is given as they now stand."""
        session = self.session
        player = None
        if held is not None and held != part_id and held in made:
            player = made[held].model_copy(update={"id": held})
        card = next((c for c in (*session.cast, *session.supporting) if c.id == part_id), None)
        heading = self._part_heading(card) if card is not None else "a part"
        result: dict[str, object] = {}

        @as_job
        def job():
            result["made"] = session.make_up_part(part_id, held, player=player, drafts=made)

        run_with_progress(
            self._dialog_parent(),
            session,
            f"{session.authoring_model} is making up someone to play {heading}…",
            job,
            result,
            title=TITLE_MAKE_UP,
        )
        for usage in session.unreported_usage:
            self.status_strip.add_cost(usage)
        session.unreported_usage.clear()
        self._refresh_story_cost()
        if result.get("stopped") or result.get("let_go"):
            return None
        character = result.get("made")
        if not isinstance(character, Character):
            return str(result.get("error") or "no reply")
        return character

    def _make_up_again(
        self, part_id: str, held: str | None, made: dict[str, Character]
    ) -> Character | None:
        """Make up another, from the review: said why when it failed (the
        one made up before stays in the box)."""
        outcome = self._make_up_one(part_id, held, made)
        if isinstance(outcome, str):
            self._warn_plain("Nobody else was made up", f"{outcome}. The one made up before stays.")
            return None
        return outcome

    def _swap_heading(self, record: Swap) -> str:
        """Who is in which part, as the player may be told it: a part the plot
        keeps hidden by its part alone."""
        session = self.session
        card = next(
            (c for c in (*session.cast, *session.supporting) if c.id == record.original.id), None
        )
        name = card.name if card is not None else "Your character"
        original = record.original
        if original.plot_hidden and not self.config.show_plot_spoilers:
            return f"{name}, in the part of someone the story brings in later" + (
                f" ({original.part})" if original.part else ""
            )
        return f"{name}, in {original.name}'s part"

    def _write_backstories(self, made: list[Swap]) -> None:
        """How each of the player's characters came to be in their part,
        before anything is written of them: typed, or drafted by the
        authoring model and edited, added to their card in this story. Left
        blank, or Start without them, the story starts as it is."""
        if not made:
            return
        session = self.session
        spoilers = self.config.show_plot_spoilers
        parts = []
        for record in made:
            card = next(
                (c for c in (*session.cast, *session.supporting) if c.id == record.original.id),
                None,
            )
            if card is not None:
                parts.append(
                    Part(
                        heading=self._swap_heading(record),
                        character_id=card.id,
                        name=card.name,
                        hidden=record.original.plot_hidden and not spoilers,
                    )
                )
        if not parts:
            return
        records = {record.original.id: record for record in made}
        dialog = SwapBackstoryDialog(
            parts, lambda character_id: self._draft_backstory(records[character_id]), self
        )
        self._backstory_dialog = dialog
        try:
            dialog.exec()
            backstories = dialog.backstories()
        finally:
            self._backstory_dialog = None
            dialog.deleteLater()
        given = [cid for cid, text in backstories.items() if session.give_backstory(cid, text)]
        if given:
            self._on_cast_changed()
            self.refresh_panels()

    def _draft_backstory(self, record: Swap) -> str | None:
        """The authoring model's draft for one part, with a progress dialog
        and Stop; None when stopped or failed (said why)."""
        session = self.session
        result: dict[str, object] = {}

        @as_job
        def job():
            result["draft"] = session.write_swap_backstory(record)

        run_with_progress(
            self._dialog_parent(),
            session,
            f"{session.authoring_model} is writing a backstory…",
            job,
            result,
            title=TITLE_DRAFT,
        )
        for usage in session.unreported_usage:
            self.status_strip.add_cost(usage)
        session.unreported_usage.clear()
        self._refresh_story_cost()
        if result.get("stopped") or result.get("let_go"):
            return None
        if "error" in result:
            self._warn_plain(
                "No backstory was written", f"{result['error']} Write one yourself, or try again."
            )
            return None
        return result.get("draft") or None
