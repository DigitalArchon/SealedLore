"""The window's side of swapping a story's character for one of the player's
own at the start (engine/swap.py, gui/start_dialog.py, gui/swap_chooser.py):
the parts offered, the chooser, a card brought in on the spot from a file or
a link (kept in Your characters, as an import keeps one), and the swaps made
once Start is pressed."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEventLoop, QObject, Qt, Slot
from PySide6.QtWidgets import QDialog, QProgressDialog, QWidget

from sealedlore.engine.swap import swappable
from sealedlore.gui import file_dialogs
from sealedlore.gui.modal_job import run_with_progress
from sealedlore.gui.start_dialog import swap_label
from sealedlore.gui.swap_chooser import SwapChooser
from sealedlore.gui.swap_review_dialog import SwapReviewDialog
from sealedlore.gui.tavern_dialog import LinkDialog
from sealedlore.gui.window_tavern import CARD_FILTER, LINK_FAILED, _LinkFetch
from sealedlore.gui.worker import as_job
from sealedlore.models.character import Character
from sealedlore.models.swap import Swap
from sealedlore.providers.base import ProviderError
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
        chooser = SwapChooser(
            card.part or label if card.plot_hidden else card.name,
            self._kept(),
            parent,
            from_file=self._card_file_now if writable else None,
            from_link=self._card_link_now if writable else None,
        )
        try:
            accepted = chooser.exec() == QDialog.Accepted
            return chooser.chosen() if accepted else None
        finally:
            chooser.deleteLater()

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
            copy = self._story_copy_of(card)
            try:
                made.append(self.session.swap_in(original_id, copy))
            except (KeyError, ValueError) as exc:
                notes.append(f"{card.name} couldn't take the part: {exc}")
        if swaps:
            self._on_cast_changed()
            self.refresh_panels()
        return made, notes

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

    def _check_swaps(self, made: list[Swap]) -> None:
        """What may not fit each swapped part, before the story starts: the
        authoring model's findings, the player's choice of them made. A check
        stopped or failed never keeps the story from starting: it starts as
        swapped, said so."""
        if not made:
            return
        session = self.session
        result: dict[str, object] = {}

        @as_job
        def job():
            reviews, failed = [], []
            for record in made:
                try:
                    reviews.append((self._swap_heading(record), session.review_swap(record)))
                except (ProviderError, ValueError) as exc:
                    failed.append(f"{record.original.name}'s part: {exc}")
            result["reviews"], result["failed"] = reviews, failed

        run_with_progress(
            self,
            session,
            f"{session.authoring_model} is checking what may not fit…",
            job,
            result,
            title="Your characters in their parts",
        )
        for usage in session.unreported_usage:
            self.status_strip.add_cost(usage)
        session.unreported_usage.clear()
        self._refresh_story_cost()
        if "error" in result or result.get("stopped") or result.get("let_go"):
            why = result.get("error") or "it was stopped"
            self.statusBar().showMessage(
                f"The check of your characters in their parts didn't finish ({why}): the story "
                "starts with them as they are.",
                15000,
            )
            return
        failed = result.get("failed") or []
        if failed:
            self._warn_plain(
                "Not every part was checked",
                "These parts start with your characters as they are:\n" + "\n".join(failed),
            )
        reviews = result.get("reviews") or []
        if not any(review.findings for _heading, review in reviews):
            if reviews:
                self.statusBar().showMessage(
                    "Nothing about your characters seems to clash with their parts.", 10000
                )
            return
        dialog = SwapReviewDialog(reviews, self)
        try:
            dialog.exec()
            taken = dialog.taken()
        finally:
            dialog.deleteLater()
        notes = []
        for review, findings in taken:
            notes += session.fix_swap(review, findings)
        if taken:
            self._on_cast_changed()
            self.refresh_panels()
        if notes:
            self._warn_plain("Not every change was made", "\n".join(notes))
