"""The main window's side of what can't be saved. A mixin for `MainWindow`.

**Settings that couldn't be opened at the start** (`repository.config_unread`:
another account's file, held by another program, a disk reporting an error)
are left as they are and never saved over by the app on its own. The window
runs on the defaults meanwhile, which looks like a first start, so a banner
over everything says what happened until the author closes it. Settings and the
prompt editor ask before their Save puts the author's changes in the old
file's place, and that is renamed, never written over.
"""

from __future__ import annotations

from PySide6.QtWidgets import QMessageBox

from sealedlore.gui.banners import SavingBanner
from sealedlore.storage.atomic import save_problem
from sealedlore.storage.formats import unread_config_words
from sealedlore.storage.paths import config_file
from sealedlore.storage.repository import config_unread, save_over_unread


class SavesWindow:
    """Mixed into MainWindow."""

    def _init_saves(self) -> None:
        """Called from `_build_ui`; the banner is shown once the window has
        been built round it."""
        self._unread_closed = False
        self.saving_banner = SavingBanner()
        self.saving_banner.dismissed.connect(self._close_unread_note)

    def _sync_saving_banner(self) -> None:
        why = None if self._unread_closed else config_unread(self.root)
        self.saving_banner.setVisible(why is not None)
        if why is not None:
            self.saving_banner.message.setText(unread_config_words(config_file(self.root), why))

    def _close_unread_note(self) -> None:
        self._unread_closed = True
        self._sync_saving_banner()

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
