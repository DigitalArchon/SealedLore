"""The main window's side of what can't be saved. A mixin for `MainWindow`.

**A full disk, or one that can only be read.** The window saves the story and
the settings after nearly everything it does, from some seventy places, and a
save that failed used to end whatever had called it: a turn that hadn't been
answered was gone from the story and never reached the composer, the controls
stayed off, a quit skipped everything after the first save, and a key typed
into a card was lost without a word. So a save here never raises. What
couldn't be written stays in memory as it is, a banner over everything says
what and why for as long as it is so, and it is tried again every
`RETRY_SECONDS` and with every save meanwhile. A box is shown only for what
the author asked to have saved there and then (Settings' Save, a new story).

- The story, and Your characters: `StorySession.save` tells `on_saving`,
  which may be on a job's thread, and `unsaved` holds why (engine/session.py).
- The settings: `_save_config`, the one way the window saves them. Never
  waited for behind another thread's save of them for longer than
  `SAVE_WAIT_SECONDS`: a job stuck in one would hold its own Stop.
- Lorebooks: they stay among the changed ones until written (window_lorebooks).
- Pictures and videos that have come back, or been accepted, and are paid for:
  what files them waits, and is done again (`_write_later`).
- A new story is written whole or not at all, and asked about when it can't
  be: `_save_new`.

Leaving a story, and quitting, try once more and ask before anything that
isn't on the disk goes (`_may_leave_unsaved`, `_may_quit_unsaved`).

**Settings that couldn't be opened at the start** (`repository.config_unread`:
another account's file, held by another program, a disk reporting an error)
are left as they are and never saved over by the app on its own. The window
runs on the defaults meanwhile, which looks like a first start, so the banner
says what happened until the author closes it. Settings and the prompt editor
ask before their Save puts the author's changes in the old file's place, and
that is renamed, never written over.
"""

from __future__ import annotations

import traceback
from collections.abc import Callable
from typing import TypeVar

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QMessageBox

from sealedlore.gui.banners import SavingBanner
from sealedlore.storage.atomic import is_the_disks, save_problem
from sealedlore.storage.formats import unread_config_words
from sealedlore.storage.paths import config_file, has_folder
from sealedlore.storage.repository import (
    StoryBundle,
    config_unread,
    save_config,
    save_new_story,
    save_over_unread,
)

STORY, CHARACTERS, LOREBOOKS = "story", "characters", "lorebooks"
PICTURES, SETTINGS = "pictures", "settings"
# In the order they are named.
_NAMES = {
    STORY: "this story",
    CHARACTERS: "your characters",
    LOREBOOKS: "your lorebooks",
    PICTURES: "a picture or video just made",
    SETTINGS: "your settings",
}

RETRY_SECONDS = 20
# How long the window waits for a save of the settings another thread has begun
# (`save_config`'s wait: held across the keychain and the disk), and how long
# as it closes. Past that they are tried again, by themselves, a moment later.
SAVE_WAIT_SECONDS = 1.0
CLOSE_SAVE_WAIT_SECONDS = 2.0
BUSY_RETRY_SECONDS = 2
_BUSY = "an earlier save of them hasn't finished"

T = TypeVar("T")


class _Told(QObject):
    """What a session's save came to, brought to the window's thread from
    whichever thread saved."""

    told = Signal(object, str, object)


class SavesWindow:
    """Mixed into MainWindow."""

    def _init_saves(self) -> None:
        """Called from `_build_ui`; the banner is shown once the window has
        been built round it."""
        # What isn't on the disk as it stands here, and why.
        self._unsaved: dict[str, str] = {}
        # The session whose unsaved changes the author has just said may go
        # (`_may_leave_unsaved`), until it fails to save again.
        self._let_go_unsaved = None
        # What files a picture or video, by which it is (`_write_later`).
        self._unwritten: dict[str, Callable[[], object]] = {}
        self._unread_closed = False
        self.saving_banner = SavingBanner()
        self.saving_banner.retry_requested.connect(self._save_again)
        self.saving_banner.dismissed.connect(self._close_unread_note)
        self._saves_told = _Told(self)
        self._saves_told.told.connect(self._on_saving)
        self._saves_retry = QTimer(self)
        self._saves_retry.setInterval(RETRY_SECONDS * 1000)
        self._saves_retry.timeout.connect(self._try_saving)
        self._settings_soon = QTimer(self)
        self._settings_soon.setSingleShot(True)
        self._settings_soon.setInterval(BUSY_RETRY_SECONDS * 1000)
        self._settings_soon.timeout.connect(self._try_settings)

    def _sync_saving_banner(self) -> None:
        banner = self.saving_banner
        unread = None if self._unread_closed else config_unread(self.root)
        if self._unsaved:
            banner.say(
                f"{self._whats_unsaved()} What has changed since is kept only while SealedLore "
                f"stays open. It tries again every {RETRY_SECONDS} seconds, and this note goes "
                "once everything is saved.",
                retry=True,
            )
        elif unread is not None:
            banner.say(unread_config_words(config_file(self.root), unread), retry=False)
        else:
            banner.hide()

    def _whats_unsaved(self) -> str:
        """What can't be saved and why, as a sentence: "SealedLore can't save
        this story and your settings: the disk is full."."""
        names = _NAMES | ({STORY: "this chat"} if self.in_chat else {})
        failed = [what for what in names if what in self._unsaved]
        said = [names[what] for what in failed]
        listed = said[0] if len(said) == 1 else f"{', '.join(said[:-1])} and {said[-1]}"
        return f"SealedLore can't save {listed}: {self._unsaved[failed[0]]}."

    def _close_unread_note(self) -> None:
        self._unread_closed = True
        self._sync_saving_banner()

    # --- what couldn't be saved ------------------------------------------------------------

    def _note_unsaved(self, what: str, exc: BaseException) -> bool:
        """`what` couldn't be written: said for as long as it is so, and tried
        again. Whether this is the first word of it."""
        new = what not in self._unsaved
        self._unsaved[what] = save_problem(exc).rstrip(".")
        if what == STORY:
            self._let_go_unsaved = None
        if not self._saves_retry.isActive():
            self._saves_retry.start()
        self._sync_saving_banner()
        return new

    def _saved_again(self, what: str, *, left: bool = False) -> None:
        """`what` is on the disk as it stands here (or, `left`, nothing of it
        is kept here any more)."""
        if self._unsaved.pop(what, None) is None:
            return
        if not self._unsaved:
            self._saves_retry.stop()
            if not left:
                self.statusBar().showMessage("Everything is saved again.", 8000)
        self._sync_saving_banner()

    def _watch_saving(self, session, what: str, exc: Exception | None) -> None:
        """`StorySession.on_saving`, on whichever thread saved."""
        self._saves_told.told.emit(session, what, exc)

    def _on_saving(self, session, what: str, exc: Exception | None) -> None:
        if what == SETTINGS:
            if exc is not None:
                self._note_unsaved(SETTINGS, exc)
        elif session is self.session:
            self._sync_unsaved_story()
        elif session is self._collection:
            if session.unsaved is not None:
                self._note_unsaved(CHARACTERS, session.unsaved)
            else:
                self._saved_again(CHARACTERS)

    def _sync_unsaved_story(self) -> None:
        """The open story's state as its session has it: after a save, and as
        a story is opened or left (one left with changes unsaved was asked
        about)."""
        session = self.session
        if session is not None and session.unsaved is not None:
            self._note_unsaved(STORY, session.unsaved)
        else:
            self._saved_again(STORY, left=session is None)

    def _save_config(self, *, wait: float | None = None) -> bool:
        """The settings, saved; whether they were. The one way the window
        does it: a failure is said and tried again (above). `wait`: for
        another thread's save of them, SAVE_WAIT_SECONDS unless given."""
        wait = SAVE_WAIT_SECONDS if wait is None else wait
        try:
            saved = save_config(self.config, root=self.root, wait=wait)
        except (OSError, ValueError, RecursionError) as exc:
            self._note_unsaved(SETTINGS, exc)
            return False
        if saved:
            self._saved_again(SETTINGS)
        else:
            if SETTINGS not in self._unsaved:
                self._note_unsaved(SETTINGS, TimeoutError(_BUSY))
            self._settings_soon.start()
        return saved

    def _try_settings(self) -> None:
        """The settings, tried again without waiting for anyone."""
        if SETTINGS in self._unsaved:
            self._save_config(wait=0)

    def _try_saving(self) -> None:
        """What isn't on the disk, tried again. A story a thread is working
        on is left to it: the job saves as it goes."""
        if STORY in self._unsaved and self.session is not None and not self._story_in_use():
            self.session.save()
        if CHARACTERS in self._unsaved and not self._story_in_use(self._collection):
            self._save_collection(quiet=True)
        if LOREBOOKS in self._unsaved:
            self._flush_lorebooks()
        self._write_waiting()
        self._try_settings()

    def _write_later(self, key: str, write: Callable[[], object], exc: Exception) -> None:
        """What files a picture or video (`key`) couldn't: it is done again
        until it is written, in place of an earlier one still waiting for the
        same (a video accepted, then finished)."""
        self._unwritten[key] = write
        self._note_unsaved(PICTURES, exc)

    def _written(self, key: str) -> None:
        """Filed after all: nothing older of it is written over it."""
        if self._unwritten.pop(key, None) is not None and not self._unwritten:
            self._saved_again(PICTURES)

    def _write_waiting(self) -> None:
        """Each tried once: one that still can't be puts itself back."""
        session = self.session
        if (
            self._unwritten
            and session is not None
            and not session.memory_only
            and not has_folder(session.story.id, self.root)
            and not self._story_in_use()
        ):
            session.save()  # its folder was taken away while it was open
        waiting, self._unwritten = self._unwritten, {}
        for write in waiting.values():
            self._go_on_past(write)
        if not self._unwritten:
            self._saved_again(PICTURES)

    def _save_again(self) -> None:
        """The banner's Try again now."""
        self._try_saving()
        if self._unsaved:
            self.statusBar().showMessage(f"Still not saved. {self._whats_unsaved()}", 6000)

    def _say_not_saved(self, title: str, what: str, exc: BaseException | None = None) -> None:
        """A box for what the author asked to have saved there and then."""
        why = save_problem(exc) if exc is not None else next(iter(self._unsaved.values()), "")
        self._warn_plain(
            title,
            f"{what} couldn't be saved: {why.rstrip('.')}. The changes are kept while "
            f"SealedLore stays open, and it tries again every {RETRY_SECONDS} seconds.",
        )

    # --- a new story -------------------------------------------------------------------------

    def _written_or_given_up(self, write: Callable[[], T]) -> T | None:
        """`write`, which makes a new story on the disk whole or not at all,
        tried again for as long as the author says so while it can't be
        written; None once they give it up. A draft paid for, or a file just
        read, was gone with the first failure."""
        while True:
            try:
                return write()
            except OSError as exc:
                why = save_problem(exc).rstrip(".")
                answer = QMessageBox.question(
                    self._dialog_parent(),
                    "The new story can't be saved",
                    f"The new story can't be saved: {why}.\n\nPut that right and press Retry, "
                    "or Discard the new story: nothing of it is kept.",
                    QMessageBox.Retry | QMessageBox.Discard,
                    QMessageBox.Retry,
                )
                if answer != QMessageBox.Retry:
                    return None

    def _save_new(self, bundle: StoryBundle, also: Callable[[], None] | None = None) -> bool:
        """A new story's first save, with whatever else belongs in its folder
        (`also`); whether it is there."""

        def write() -> bool:
            save_new_story(bundle, root=self.root, also=also)
            return True

        return bool(self._written_or_given_up(write))

    # --- leaving what isn't saved ------------------------------------------------------------

    def _may_leave_unsaved(self) -> bool:
        """Before the open story is left: what couldn't be saved of it is
        tried once more, then asked about, once however many steps the leaving
        takes (a new story is made, then opened)."""
        # What was typed on the pages a moment ago is part of it.
        self._flush_edits()
        session = self.session
        if session is None or self._let_go_unsaved is session:
            return True
        while session.unsaved is not None and not session.save():
            why = save_problem(session.unsaved).rstrip(".")
            kind = "chat" if self.in_chat else "story"
            answer = QMessageBox.question(
                self._dialog_parent(),
                f"This {kind} isn't saved",
                f"What has changed in this {kind} lately can't be saved: {why}. Left now, the "
                f"{kind} is as it was when it was last saved.\n\nPut that right and press "
                "Retry, or Discard what isn't saved.",
                QMessageBox.Retry | QMessageBox.Discard | QMessageBox.Cancel,
                QMessageBox.Cancel,
            )
            if answer == QMessageBox.Discard:
                self._let_go_unsaved = session
                return True
            if answer != QMessageBox.Retry:
                return False
        return True

    def _unsaved_allows_close(self) -> bool:
        """`_may_quit_unsaved`; a fault of its own never keeps the window open."""
        return self._go_on_past(self._may_quit_unsaved) is not False

    def _may_quit_unsaved(self) -> bool:
        """Before the window closes, its job done: everything saved, or the
        author says to close without it."""
        # What was typed on the pages a moment ago is part of it.
        self._flush_edits()
        while True:
            if self.session is not None:
                self.session.save()
            if CHARACTERS in self._unsaved:
                self._save_collection(quiet=True)
            else:
                self._flush_collection()
            self._flush_lorebooks()
            self._write_waiting()
            self._save_config(wait=CLOSE_SAVE_WAIT_SECONDS)
            self._sync_unsaved_story()
            if not self._unsaved:
                return True
            answer = QMessageBox.question(
                self,
                "Not everything is saved",
                f"{self._whats_unsaved()} Closed now, what has changed since the last save is "
                "lost.\n\nPut that right and press Retry, or Discard what isn't saved and "
                "close.",
                QMessageBox.Retry | QMessageBox.Discard | QMessageBox.Cancel,
                QMessageBox.Cancel,
            )
            if answer == QMessageBox.Discard:
                return True
            if answer != QMessageBox.Retry:
                return False

    def _go_on_past(self, step: Callable[[], T]) -> T | None:
        """`step`, and whatever follows it whatever it raises: the end of a job,
        which must give the controls back, and a quit, whose every step must
        run (and an exception that leaves a Qt method written in Python ends
        the process on Python 3.11). What it raised is printed, as an
        exception nobody catches is."""
        try:
            return step()
        except Exception:  # noqa: BLE001 - printed, and what follows runs
            traceback.print_exc()
            return None

    def tell_unwritten(self, exc: BaseException) -> None:
        """Something else the author did that writes a file (a picture put on
        a card, a style's own picture) ended in `exc` with nobody to catch it
        (gui/app.py): why, if it is the disk's doing. It used to be nothing
        at all, but for a line in a terminal."""
        if isinstance(exc, OSError) and is_the_disks(exc):
            self.statusBar().showMessage(f"That couldn't be saved: {save_problem(exc)}.", 15000)

    # --- settings that couldn't be opened ------------------------------------------------------

    def _may_replace_settings(self, why: str) -> bool:
        """The author's own Save while the settings on disk are ones that
        couldn't be opened: replaced only if they say so, and kept beside the
        new ones."""
        answer = QMessageBox.question(
            self,
            "Replace the settings that couldn't be opened?",
            f"Your settings couldn't be opened when SealedLore started ({why}), so these are "
            "the defaults with your changes. Saved, they take the old ones' place, and the old "
            "file is kept beside them, renamed. Your changes apply either way until you quit."
            "\n\nReplace them?",
            QMessageBox.Save | QMessageBox.Cancel,
            QMessageBox.Cancel,
        )
        if answer != QMessageBox.Save:
            return False
        try:
            aside = save_over_unread(self.root)
        except OSError as exc:
            self._warn_plain(
                "Settings not saved",
                f"The old settings couldn't be moved out of the way ({save_problem(exc)}), so "
                "nothing was saved. Your changes apply until you quit.",
            )
            return False
        self._sync_saving_banner()
        if aside is not None:
            self.statusBar().showMessage(f"The old settings are kept as {aside}.", 20000)
        return True
