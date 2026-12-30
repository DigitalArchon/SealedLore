"""The main window's side of SillyTavern's character cards and lorebooks
(storage/tavern_cards.py, storage/tavern_lore.py): a new story from a card
(File → Import…), a card into the open story or out of it (the Cast page,
Story → Export), and lorebooks both ways (the Lore page, Story → Export);
each import from a file or by link (providers/card_links.py, fetched on a
counted thread while a progress dialog offers Stop). A mixin for
`MainWindow`."""

from __future__ import annotations

import threading
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QInputDialog,
    QMessageBox,
    QProgressDialog,
)

from sealedlore.gui import file_dialogs, user_files
from sealedlore.gui.image_codec import encoded
from sealedlore.gui.plain_text import list_in
from sealedlore.gui.ref_images import (
    clean_card,
    clean_expressions,
    clean_incoming,
    image_of,
    store_reference,
)
from sealedlore.gui.tavern_dialog import (
    BRING_LORE,
    CardImportDialog,
    LinkDialog,
    joining_lore,
    lore_brought,
    lore_left_out,
)
from sealedlore.models.character import Character
from sealedlore.models.lore import LoreEntry
from sealedlore.providers.card_links import (
    ASK_BYTES,
    Fetched,
    LinkError,
    LinkLarge,
    LinkStopped,
    fetch_link,
    read_link,
)
from sealedlore.storage.image_meta import picture_kind, strip_metadata
from sealedlore.storage.images import write_bytes_atomic
from sealedlore.storage.scenario import bundle_from_scenario
from sealedlore.storage.tavern_cards import (
    ICON_NAME,
    PORTRAIT_CAPTION,
    CardError,
    TavernCard,
    card_bytes,
    card_charx,
    card_data,
    changed_elsewhere,
    character_from_card,
    expression_refs,
    expressions_from_zip,
    keep_placeholders,
    lore_from_card,
    macro_filler,
    read_card,
    scenario_from_card,
    tavern_from_file,
)
from sealedlore.storage.tavern_lore import (
    LOREBOOK_SUFFIXES,
    LorebookError,
    LoreImport,
    ReadLorebook,
    lorebook_bytes,
    lorebook_of,
    open_lorebook,
)
from sealedlore.threads import BackgroundThread

CARD_FILTER = "Character cards (*.png *.json *.charx);;All files (*)"
LINK_FAILED = "Could not import from the link"


class _LinkFetch(QObject):
    """One link fetched on a counted thread (sealedlore.threads), its answer
    brought back to the GUI thread by signal (to the window's own methods, so
    queued there). Stopped, it ends at the next piece it reads, or at its
    timeout, and what it brought is closed unread."""

    fetched = Signal(object, object)  # this fetch, Fetched
    failed = Signal(object, str)  # this fetch, the reason in words
    large = Signal(object, object)  # this fetch, the size in bytes or None

    def __init__(self, link: str, parent: QObject, *, large_ok: bool = False) -> None:
        super().__init__(parent)
        self.link = link
        self.large_ok = large_ok
        self.stopped = threading.Event()

    def start(self) -> None:
        link, stopped, large_ok = self.link, self.stopped, self.large_ok

        def run() -> None:
            try:
                result = fetch_link(link, stop=stopped, large_ok=large_ok)
            except LinkStopped:
                return
            except LinkLarge as exc:
                self._say(self.large, exc.size)
                return
            except LinkError as exc:
                self._say(self.failed, str(exc))
                return
            except Exception as exc:  # noqa: BLE001 - the window must hear of it
                self._say(self.failed, f"Something went wrong: {exc}")
                return
            if stopped.is_set() or not self._say(self.fetched, result):
                result.close()

        BackgroundThread(target=run, name="card-link").start()

    def _say(self, signal, value) -> bool:
        try:
            signal.emit(self, value)
        except RuntimeError:  # the window has gone
            return False
        return True

    def stop(self) -> None:
        self.stopped.set()


class TavernWindow:
    def _init_tavern(self) -> None:
        self.cast_panel.card_import_requested.connect(lambda: self.import_card_to_cast())
        self.cast_panel.card_link_requested.connect(lambda: self.import_from_link("cast"))
        self.cast_panel.card_export_requested.connect(self.export_card)
        self.cast_panel.expressions_requested.connect(self.import_expressions)
        self.lore_panel.lorebook_import_requested.connect(lambda: self.import_lorebook())
        self.lore_panel.lorebook_link_requested.connect(lambda: self.import_from_link("lore"))
        self.lore_panel.lorebook_export_requested.connect(self.export_lorebook)
        self.lore_panel.from_lorebooks_requested.connect(self.lorebook_from_shelf)
        self.lore_panel.to_lorebooks_requested.connect(self.story_lore_to_lorebooks)
        self.lore_panel.people_requested.connect(lambda: self.find_people_in_story())
        self._link_fetch: _LinkFetch | None = None
        self._link_where = "story"
        # The link the last fetch was of: where a card read from it came from.
        self._link_source = ""
        self._link_progress: QProgressDialog | None = None

    def _say_left_out(self, title: str, lead: str, notes: list[str]) -> None:
        """What a card or a lorebook held that didn't come along, said once."""
        box = QMessageBox(
            QMessageBox.Information, title, lead, QMessageBox.Ok, self._dialog_parent()
        )
        box.setTextFormat(Qt.PlainText)
        list_in(box, notes)
        box.exec()

    def _read_card(
        self,
        path: Path,
        *,
        quietly: bool = False,
        data: bytes | None = None,
        waiting: user_files.Waiting | None = None,
    ) -> TavernCard | None:
        """The card at `path` (`data`: its bytes, read already), or None
        (said, unless `quietly`): read, and its pictures and clips cleaned of
        their hidden data, off the window's thread, under `waiting`'s dialog
        where it is one of several. Raises `user_files.Cancelled`."""
        try:
            return user_files.read_in(
                path,
                # (Quietly: for its lorebook alone.)
                lambda: read_card(path, data) if quietly else clean_card(read_card(path, data)),
                parent=self._dialog_parent(),
                waiting=waiting,
            )
        except CardError as exc:
            if not quietly:
                self._warn_plain("Could not read the card", str(exc))
            return None

    # --- a card into Your characters (File → Import…), a new story from one ------

    @user_files.stops_on_cancel
    def _import_card(self, path: Path, data: bytes | None = None) -> None:
        """A card read in is kept among the author's own characters
        (gui/window_collection.py), whose page then offers a story or more
        (the author, Nov 4 2026: a card used to become a story at once).
        `data`: its bytes, read already."""
        card = self._read_card(path, data=data)
        if card is not None:
            self._card_into_collection(card, path.name)

    def _story_from_card(self, card: TavernCard, kept: Character | None = None) -> None:
        """A new story from a card's own scenario; `kept`, the character it is
        from in Your characters, whom the story's character is linked to."""
        dialog = CardImportDialog(card, self._dialog_parent())
        accepted = dialog.exec() == QDialog.Accepted
        options = dialog.options()
        dialog.deleteLater()
        # Asked now, before the story is saved: asked as it opened, a Cancel
        # kept the memory-only chat or scene and left the new story behind.
        if not accepted or not self._leave_for_new():
            return
        imported = scenario_from_card(card, **options)
        if kept is not None and not options["world"]:
            self._link_scenario_character(
                imported.scenario, kept, user=options["player"], expressions=options["expressions"]
            )
        bundle = bundle_from_scenario(imported.scenario)
        # With what became of its pictures (made smaller, or left out).
        notes = [*imported.notes, *card.cleaned, *self._cleaned_of_hidden_data(bundle)]
        notes = list(dict.fromkeys(notes))
        ready = f"{card.name} is ready to set up{lore_brought(len(imported.scenario.lore))}."
        if notes:
            self._say_left_out(
                "A new story from a card",
                f"{ready} Not everything on the card came along:",
                notes,
            )
        elif imported.scenario.lore:
            self.statusBar().showMessage(ready, 12000)
        self._open_new_bundle(bundle, review=True)

    # --- a card into the open story, or out of it (the Cast page) --------------

    def _held(self) -> Character | None:
        session = self.session
        held_id = session.story.held_character_id if session is not None else None
        return next((c for c in session.cast if c.id == held_id), None) if held_id else None

    @user_files.stops_on_cancel
    def import_card_to_cast(self, path: Path | None = None) -> None:
        # A chat's too: its characters are kept for their pictures.
        session = self.session
        if session is None or self._busy:
            return
        if path is None:
            chosen, _ = file_dialogs.open_file_name(
                self._dialog_parent(), "Import a character card", str(Path.home()), CARD_FILTER
            )
            if not chosen:
                return
            path = Path(chosen)
        ok, data = self._fetched(path, "Could not read the card")
        if not ok:
            return
        card = self._read_card(path, data=data)
        if card is not None:
            self._card_into_story(card)

    def _card_into_story(self, card: TavernCard) -> None:
        """A card's character into the open story, the cast or the supporting
        characters, with its lorebook if wanted."""
        session = self.session
        if card.files and session.in_private:
            # Such a card is kept whole in Your characters as it joins, and
            # nothing of the characters changes in a scene (_link_refused).
            self._warn_plain(
                "Import a character card",
                f"{card.name}'s card has files a story doesn't hold (a background, pictures "
                "its greetings show), so it is kept whole in Your characters as it joins the "
                "story. That waits until the private scene ends; File → Import… keeps it in "
                "Your characters now.",
            )
            return
        chat = session.story.chat
        held = self._held()
        if chat:
            # A chat's people are for their pictures: its text as before.
            fill = macro_filler(card.name, held.name if held is not None else None)
        else:
            # {{user}} and {{char}} as written: the story fills them as each
            # request goes out, {{char}} as this character in their own text
            # and in their lorebook (engine/placeholders.py).
            fill = keep_placeholders
        character = character_from_card(card, fill)
        lore = lore_from_card(card, fill)
        for entry in lore.entries:
            entry.of_character = character.id
        if chat:
            # A chat's characters are for their pictures: no cast or
            # supporting characters, and no lore to give them.
            to_cast, with_lore = True, False
        else:
            where = self._ask_where_card_goes(character, len(lore.entries))
            if where is None:
                return
            to_cast, with_lore = where
        # The entries the author keeps for this story, unticked or changed
        # here alone (gui/lorebook_pick.py): the card keeps its lorebook.
        chosen_lore = []
        if with_lore and lore.entries:
            picked = self._choose_their_lore([(card.name, lore.entries)])
            if picked is None:
                return
            chosen_lore = picked[0]
        dropped = len(lore.entries) - len(chosen_lore) if not chat else 0
        if card.files:
            lore_notes = lore.said("Lorebook", self._lore_firing())
            self._card_kept_into_story(
                card, to_cast, chosen_lore, dropped, with_lore, lore_notes if chosen_lore else []
            )
            return
        notes = changed_elsewhere(card)
        if card.picture is not None:
            # Left out of what comes back if nothing could clean it, or it
            # has more pixels than are read: then it is no picture SealedLore
            # keeps (as it came, one past that limit was kept as it came).
            said: list[str] = []  # of this picture alone
            picture = clean_incoming({"card": card.picture}, said).get("card", b"")
            notes += dict.fromkeys([*card.cleaned, *said])
            suffix = picture_kind(picture)
            if suffix is not None:
                ref = store_reference(picture, suffix, session.pictures, PORTRAIT_CAPTION)
                # A SealedLore card's own labels for its portrait (a CHARX).
                look, expression, caption, framing = card.picture_labels.get(
                    ICON_NAME, ("", "", "", "")
                )
                ref.look, ref.expression, ref.framing = look, expression, framing
                ref.caption = caption or ref.caption
                character.reference_images.append(ref)
            elif not said:
                notes.append("Its picture is in a format SealedLore doesn't keep.")
        if card.expressions:
            refs, skipped = self._keep_expressions(card.expressions, card.picture_labels)
            character.reference_images += refs
            notes.append(
                f"{len(refs)} expression picture{'s' if len(refs) != 1 else ''} came with the "
                "card: the People page can show them with whichever fits (Show as)."
            )
            if skipped:
                notes.append(f"{skipped} more were in a format SealedLore doesn't keep.")
        notes += card.expression_notes
        if any(
            c.name.lower() == character.name.lower() for c in (*session.cast, *session.supporting)
        ):
            notes.append(f"The story already had a card named {character.name}: both are kept.")
        written = f"{character.full_description or ''} {character.voice_notes or ''}".lower()
        if held is None and "{{user}}" in written and not chat:
            notes.append(
                "Nobody is being played yet, so {{user}} stays as written on the card: "
                "replace it with your character's name."
            )
        if (card.greetings or card.text("scenario").strip()) and not chat:
            notes.append(
                "The card's scenario and greetings belong to a story of their own: "
                "File → Import… makes one from the card."
            )
        if chosen_lore:
            notes += lore.said("Lorebook", self._lore_firing())
        session.add_card(character, to_cast=to_cast, lore=chosen_lore)
        brought = lore_brought(len(chosen_lore), dropped=dropped)
        left_out = "" if chosen_lore else lore_left_out(dropped, chose=with_lore)
        session.forget_review_undo()
        self.refresh_panels()
        self._refresh_people()
        self._refresh_scene_panel()
        self._refresh_composer()
        self._reassemble_inspector()
        self.show_cast_page(character.id)
        where_words = (
            "this chat" if chat else "the cast" if to_cast else "the supporting characters"
        )
        lead = f"{character.name} joined {where_words}{brought}.{left_out}"
        if notes:
            self._say_left_out("Import a character card", lead, notes)
        else:
            self.statusBar().showMessage(lead, 8000)

    def _card_kept_into_story(
        self,
        card: TavernCard,
        to_cast: bool,
        lore: Sequence[LoreEntry],
        dropped: int,
        chose: bool,
        lore_notes: Sequence[str] = (),
    ) -> None:
        """A card with files a story doesn't hold (a background, pictures its
        greetings show, sounds): kept whole in Your characters, and its
        character into the story linked to it, as From Your characters… does,
        so nothing on the card is lost. `lore`, the entries of its lorebook
        the author chose; `dropped`, how many they left out (`chose`: by
        unticking them)."""
        if self._collection_unwritable():
            return
        chat = self.session.story.chat
        place = "chat" if chat else "story"
        kept, notes = self._kept_from_card(card, f"the {place} {self.session.story.title}")
        self._collection_session().cast.append(kept)
        self._save_collection()
        added = self._kept_into_story(kept, to_cast, lore, notes)
        notes += lore_notes
        brought = lore_brought(len(lore), dropped=dropped)
        left_out = "" if lore else lore_left_out(dropped, chose=chose)
        self._after_cards_added([added], to_cast)
        notes.insert(
            0,
            f"{kept.name} is kept in Your characters too, with everything on the card; this "
            f"{place}'s {added.name} is linked to it.",
        )
        where_words = (
            "this chat" if chat else "the cast" if to_cast else "the supporting characters"
        )
        self._say_left_out(
            "Import a character card",
            f"{added.name} joined {where_words}{brought}.{left_out}",
            notes,
        )

    def _ask_where_card_goes(self, character: Character, lore: int) -> tuple[bool, bool] | None:
        """(to the cast, with the card's lore), or None for Cancel. The
        lorebook stays out unless ticked, and the box says why
        (`joining_lore`): it is the character's own world's."""
        box = QMessageBox(self._dialog_parent())
        box.setWindowTitle("Import a character card")
        box.setText(f"Add {character.name} to this story?")
        box.setTextFormat(Qt.PlainText)
        where = (
            "A main character's whole card goes with every turn, and you can play them; "
            "a supporting character's card goes with the turns that name them, and the "
            "storyteller always writes them."
        )
        box.setInformativeText(where)
        cast = box.addButton("Add as a main character", QMessageBox.AcceptRole)
        supporting = box.addButton("Add as a supporting character", QMessageBox.AcceptRole)
        box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(cast)
        with_lore = None
        if lore:
            # The box as its parent: setCheckBox takes no ownership in PySide6.
            with_lore = QCheckBox(BRING_LORE, box)

            def say(bring: bool) -> None:
                words = joining_lore([character.name], lore, bring)
                box.setInformativeText(f"{where}\n\n{words}")

            with_lore.toggled.connect(say)
            say(False)
            box.setCheckBox(with_lore)
        box.exec()
        clicked = box.clickedButton()
        if clicked not in (cast, supporting):
            return None
        return clicked is cast, with_lore is not None and with_lore.isChecked()

    def _shown_cards(self) -> list[Character]:
        """The cards the Cast page shows: a plot-hidden one only with spoilers."""
        session = self.session
        if session is None:
            return []
        hidden = set() if self.config.show_plot_spoilers else session.hidden_ids()
        return [c for c in (*session.cast, *session.supporting) if c.id not in hidden]

    def _shown_lore(self, card_id: str | None = None) -> list[LoreEntry]:
        """The story's lore as it leaves it, in a lorebook file or on the card
        `card_id`: the entries the Lore page shows, {{char}} written out as
        whoever it means here (there it would mean whoever has the card, or
        the next story's), but for what came with that card: its own."""
        session = self.session
        if session is None:
            return []
        hidden = set() if self.config.show_plot_spoilers else session.hidden_ids()
        names = session.placeholder_names()
        return [
            entry if card_id and entry.of_character == card_id else names.whose_it_is(entry)
            for entry in session.bundle.lore
            if entry.id not in hidden
        ]

    def export_card(self, character_id: str | None = None) -> None:
        """A character as a SillyTavern card: a PNG with their portrait when
        they have one, else JSON. A chat's characters too."""
        session = self.session
        if session is None:
            return
        cards = self._shown_cards()
        if character_id is None:
            if not cards:
                self.statusBar().showMessage("The story has no characters to export.", 6000)
                return
            names = [c.name for c in cards]
            chosen, ok = QInputDialog.getItem(
                self._dialog_parent(),
                "Export a character card",
                "Which character:",
                names,
                0,
                False,
            )
            if not ok:
                return
            character_id = cards[names.index(chosen)].id
        character = next((c for c in cards if c.id == character_id), None)
        if character is None:
            return
        png = self._portrait_png(character)
        lore = self._shown_lore(character.id)
        with_lore = False
        if lore:
            answer = QMessageBox.question(
                self._dialog_parent(),
                "Export a character card",
                f"Put the story's {len(lore)} lore entries in the card too, as its lorebook?",
            )
            with_lore = answer == QMessageBox.Yes
        safe = "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in character.name)
        kinds = (
            "PNG card, with the portrait (*.png);;JSON card (*.json)"
            if png
            else "JSON card (*.json)"
        )
        count = len(character.reference_images)
        if png and count > 1:
            # Every picture, labelled: a PNG card holds one.
            kinds = f"CHARX card, with all {count} pictures (*.charx);;" + kinds
        path = user_files.where_to_save(
            self._dialog_parent(),
            "Export a character card",
            str(Path.home() / f"{safe.strip() or 'character'}{'.png' if png else '.json'}"),
            kinds,
            # A PNG card is its picture: none without one.
            endings=(".png", ".json", ".charx") if png else (".json", ".charx"),
            ending=lambda kind: (
                ".charx"
                if kind.startswith("CHARX")
                else ".png"
                if kind.startswith("PNG")
                else ".json"
            ),
        )
        if path is None:
            return
        if path.suffix.lower() == ".charx":
            self._export_charx(path, character, lore if with_lore else ())
            return
        first, third = card_data(
            character,
            story_title=session.story.title,
            lore=lore if with_lore else (),
            picture=png is not None and path.suffix.lower() == ".png",
        )
        try:
            # On a network share, off the window's thread (gui/user_files.py).
            user_files.write_bytes(
                path,
                card_bytes(path.suffix, first, third, png),
                parent=self._dialog_parent(),
                here=write_bytes_atomic,
            )
        except user_files.Cancelled:
            self.statusBar().showMessage("The card wasn't saved.", 6000)
            return
        except (OSError, CardError) as exc:
            self._warn_plain("Could not export the card", f"{path}: {exc}")
            return
        self.statusBar().showMessage(f"Saved {character.name}'s card to {path.name}.", 8000)

    def _export_charx(self, path: Path, character: Character, lore) -> None:
        """A character with every picture, labelled, as a CHARX."""
        session = self.session
        pictures = []
        for ref in character.reference_images:
            data = session.pictures.read(ref.file)
            if data:
                pictures.append((ref, data))
        _first, third = card_data(character, story_title=session.story.title, lore=lore)
        try:
            user_files.write_bytes(
                path,
                card_charx(third, pictures),
                parent=self._dialog_parent(),
                here=write_bytes_atomic,
            )
        except user_files.Cancelled:
            self.statusBar().showMessage("The card wasn't saved.", 6000)
            return
        except (OSError, CardError) as exc:
            self._warn_plain("Could not export the card", f"{path}: {exc}")
            return
        self.statusBar().showMessage(
            f"Saved {character.name}'s card, with {len(pictures)} pictures, to {path.name}.", 8000
        )

    def _portrait_png(self, character: Character) -> bytes | None:
        """The character's first picture as a PNG with nothing hidden in it,
        or None when they have none (or it can't be read)."""
        session = self.session
        if session is None or not character.reference_images:
            return None
        data = session.pictures.read(character.reference_images[0].file)
        if not data:
            return None
        image = image_of(data)
        if image.isNull():
            return None
        # Encoded afresh whatever it was, and stripped: Qt copies a file's
        # text into what it writes.
        return strip_metadata(encoded(image, "PNG"))

    # --- lorebooks (the Lore page) ------------------------------------------------

    @user_files.stops_on_cancel
    def import_lorebook(self, path: Path | None = None) -> None:
        """A SillyTavern lorebook (or a card's own, or one SillyTavern converts
        from NovelAI, Agnai or RisuAI) into the open story's lore."""
        session = self.session
        if session is None or self._busy or self.in_chat:
            return
        if path is None:
            chosen, _ = file_dialogs.open_file_name(
                self._dialog_parent(),
                "Import a lorebook",
                str(Path.home()),
                "Lorebooks and character cards (*.json *.lorebook *.png *.charx);;All files (*)",
            )
            if not chosen:
                return
            path = Path(chosen)
        ok, data = self._fetched(path, "Could not read the lorebook")
        if not ok:
            return
        imported: LoreImport | None = None
        problem = f"{path.name} has no lorebook in it."
        if path.suffix.lower() in LOREBOOK_SUFFIXES:
            try:
                # A lorebook of its own has no {{char}} to name: it stays. What
                # converting another app's lost is said with the rest.
                imported = self._open_lorebook(path, data).lore(
                    keep_placeholders, f"the lorebook {path.name}"
                )
            except LorebookError as exc:
                problem = str(exc)
        if imported is None:
            # A card's own lorebook will do as well.
            card = self._read_card(path, quietly=True, data=data)
            if card is not None and card.book is not None:
                # Its {{char}} is the card's character, who isn't in the
                # story: their name; {{user}} stays, filled as it is sent.
                imported = lore_from_card(card, macro_filler(card.name, None))
        if imported is None:
            self._warn_plain("Could not read the lorebook", problem)
            return
        self._lore_into_story(imported, path.name)

    def _lore_into_story(self, imported: LoreImport, source: str) -> None:
        """A lorebook's entries into the open story's lore; `source` names it."""
        session = self.session
        if not imported.entries:
            self._warn_plain("Import a lorebook", f"{source} has no entries with content.")
            return
        session.add_lore(imported.entries)
        session.forget_review_undo()
        self.embed_lore_now()
        self.refresh_panels()
        self._reassemble_inspector()
        self.right_tabs.setCurrentWidget(self.lore_panel)
        count = len(imported.entries)
        lead = f"Added {count} lore {'entry' if count == 1 else 'entries'} from {source}."
        notes = imported.said("Lorebook", self._lore_firing())
        if notes:
            self._say_left_out("Import a lorebook", lead, notes)
        else:
            self.statusBar().showMessage(lead, 8000)

    def export_lorebook(self) -> None:
        session = self.session
        if session is None or self.in_chat:
            return
        lore = self._shown_lore()
        if not lore:
            self.statusBar().showMessage("The story has no lore to export.", 6000)
            return
        safe = "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in session.story.title)
        path = user_files.where_to_save(
            self._dialog_parent(),
            "Export the lore as a lorebook",
            str(Path.home() / f"{safe.strip() or 'story'} lorebook.json"),
            "SillyTavern lorebooks (*.json)",
            endings=(".json",),
        )
        if path is None:
            return
        try:
            user_files.write_bytes(
                path, lorebook_bytes(lore), parent=self._dialog_parent(), here=write_bytes_atomic
            )
        except user_files.Cancelled:
            self.statusBar().showMessage("The lorebook wasn't saved.", 6000)
            return
        except OSError as exc:
            self._warn_plain("Could not export the lorebook", f"{path}: {exc}")
            return
        self.statusBar().showMessage(f"Saved {len(lore)} lore entries to {path.name}.", 8000)

    # --- by link (File → Import from a link…, the Cast and Lore pages) ----------

    def import_from_link(self, where: str = "story") -> None:
        """A card or a lorebook by link. `where`: "story" (File: a card is kept
        in Your characters, a lorebook goes into the open story), "collection"
        (Your characters' page), "cast" or "lore" (the pages' menus: into the
        open story)."""
        if self._link_fetch is not None:
            return
        if where != "collection" and self._busy:
            self._say_wait("Import from a link")
            return
        # A chat takes characters (for their pictures), never lore.
        if where == "lore" and (self.session is None or self.in_chat):
            return
        if where == "cast" and self.session is None:
            return
        title, lead = {
            "story": (
                "Import from a link",
                "A SillyTavern character card is kept in Your characters; a lorebook is kept "
                "in Lorebooks, starts a story, or joins the open story's lore. Paste the link "
                "to its page or its file:",
            ),
            "lorebooks": (
                "Import a lorebook from a link",
                "A lorebook, or a card's own, is kept in Lorebooks. Paste the link to its page "
                "or its file:",
            ),
            "collection": (
                "Import a card from a link",
                "The card's character is kept in Your characters. Paste the link to the "
                "card's page or its file:",
            ),
            "cast": (
                "Import a card from a link",
                "The card's character joins this story. Paste the link to the card's page "
                "or its file:",
            ),
            "lore": (
                "Import a lorebook from a link",
                "A lorebook, or a card's own, goes into this story's lore. Paste the link to "
                "its page or its file:",
            ),
        }[where]
        dialog = LinkDialog(title, lead, self._dialog_parent())
        accepted = dialog.exec() == QDialog.Accepted
        link = dialog.link()
        dialog.deleteLater()
        if accepted and link:
            self._fetch_link(link, where)

    def _fetch_link(self, link: str, where: str, *, large_ok: bool = False) -> None:
        try:
            host = read_link(link).host
        except LinkError as exc:
            self._warn_plain(LINK_FAILED, str(exc))
            return
        fetch = _LinkFetch(link, self, large_ok=large_ok)
        self._link_source = link
        fetch.fetched.connect(self._on_link_fetched)
        fetch.failed.connect(self._on_link_failed)
        fetch.large.connect(self._on_link_large)
        self._link_fetch, self._link_where = fetch, where
        dialog = QProgressDialog(f"Fetching from {host}…", "Stop", 0, 0, self._dialog_parent())
        dialog.setWindowTitle("SealedLore")
        dialog.setWindowModality(Qt.WindowModal)
        dialog.setMinimumDuration(0)
        dialog.setAutoClose(False)
        dialog.setAutoReset(False)
        dialog.setMinimumWidth(420)
        dialog.canceled.connect(self.stop_link_fetch)
        dialog.show()
        self._link_progress = dialog
        fetch.start()

    def stop_link_fetch(self) -> None:
        """Stop waiting for a link: what it brings later is closed unread."""
        fetch, self._link_fetch = self._link_fetch, None
        if fetch is not None:
            fetch.stop()
            fetch.deleteLater()
        dialog, self._link_progress = self._link_progress, None
        if dialog is not None:
            # hide(), not close(): a QProgressDialog's close emits canceled.
            dialog.canceled.disconnect(self.stop_link_fetch)
            dialog.hide()
            dialog.deleteLater()

    def _on_link_failed(self, fetch: _LinkFetch, reason: str) -> None:
        if fetch is not self._link_fetch:
            return
        self.stop_link_fetch()
        self._warn_plain(LINK_FAILED, reason)

    def _on_link_large(self, fetch: _LinkFetch, size: int | None) -> None:
        """A card's file over ASK_BYTES, nothing of it read yet: asked
        about, and fetched again only on a yes."""
        if fetch is not self._link_fetch:
            return
        link, where = fetch.link, self._link_where
        self.stop_link_fetch()
        if self._download_large_card(size):
            self._fetch_link(link, where, large_ok=True)

    def _download_large_card(self, size: int | None) -> bool:
        megabytes = f"{size / (1024 * 1024):.0f} MB" if size else None
        box = QMessageBox(self._dialog_parent())
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle("A large card")
        box.setText(
            f"This card's file is {megabytes}."
            if megabytes
            else f"This card's file is over {ASK_BYTES // (1024 * 1024)} MB."
        )
        box.setInformativeText(
            "A card is usually its text and a picture, a few megabytes at most: the rest "
            "is files for other apps, such as a set of expression pictures. Your characters "
            "keeps everything on the card, so the whole file is downloaded."
        )
        download = box.addButton(
            f"Download {megabytes}" if megabytes else "Download it", QMessageBox.AcceptRole
        )
        box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(QMessageBox.Cancel)
        box.exec()
        return box.clickedButton() is download

    def _on_link_fetched(self, fetch: _LinkFetch, result: Fetched) -> None:
        if fetch is not self._link_fetch:
            result.close()
            return
        where = self._link_where
        self.stop_link_fetch()
        try:
            found = self._read_fetched(result)
        except user_files.Cancelled:
            return
        except CardError as exc:
            self._warn_plain(LINK_FAILED, str(exc))
            return
        if self._busy and where not in ("collection", "lorebooks"):
            return
        if isinstance(found, TavernCard) and self._busy and where == "lorebooks":
            # A card from Lorebooks' own Import is for the open story's side
            # of the window: said, where it used to be dropped without a word.
            self._say_wait("Importing a card")
            return
        if isinstance(found, TavernCard):
            self._card_from_link(found, where)
        elif where == "lorebooks":
            self._lorebook_from_link(found, result.name, where=where)
        elif where == "collection":
            self._warn_plain(
                "A lorebook, not a character",
                "That link is a SillyTavern lorebook. A character's own lorebook is imported "
                "from a file on their Lorebook tab; a story's, from its Lore page.",
            )
        else:
            self._lorebook_from_link(found, result.name, where=where)

    def _read_fetched(self, result: Fetched) -> TavernCard | dict:
        """What came by a link, read and cleaned off the window's thread,
        which closes it: a Cancel leaves it to that. Raises CardError and
        `user_files.Cancelled`."""

        def read() -> TavernCard | dict:
            try:
                found = tavern_from_file(
                    result.file, result.name, result.picture, lorebook=result.lorebook
                )
                return clean_card(found) if isinstance(found, TavernCard) else found
            finally:
                result.close()

        return user_files.read_in(result.name, read, parent=self._dialog_parent())

    def _card_from_link(self, card: TavernCard, where: str) -> None:
        if where == "lorebooks":
            if card.book is None:
                self._warn_plain("Import a lorebook", f"{card.name}'s card has no lorebook in it.")
                return
            read = ReadLorebook(card.book)
            kept = self.keep_lorebook(read, f"{card.name}'s lorebook", self._link_source)
            if kept is not None:
                self.show_lorebooks(True, kept.id)
            return
        if where in ("story", "collection"):
            self._card_into_collection(card, self._link_source)
        elif self.session is None:
            return
        elif where == "cast":
            self._card_into_story(card)
        elif self.in_chat:
            return
        elif card.book is None:
            self._warn_plain("Import a lorebook", f"{card.name}'s card has no lorebook in it.")
        else:
            # Its {{char}} is the card's character, not in the story: their
            # name; {{user}} stays, filled as it is sent.
            fill = macro_filler(card.name, None)
            self._lore_into_story(lore_from_card(card, fill), f"{card.name}'s card")

    def _lorebook_from_link(self, book: Mapping[str, Any], name: str, *, where: str) -> None:
        """A lorebook by link: kept in Lorebooks (its page's Import);
        from the Lore page into the open story; from File, as the author says
        (`lorebook_arrived`)."""
        try:
            # Another app's is converted as SillyTavern converts it.
            read = lorebook_of(book, name)
        except LorebookError as exc:
            self._warn_plain(LINK_FAILED, str(exc))
            return
        stem = Path(name).stem or name
        if where == "lorebooks":
            book_kept = self.keep_lorebook(read, stem, self._link_source)
            if book_kept is not None:
                self.show_lorebooks(True, book_kept.id)
            return
        if where != "lore":
            self.lorebook_arrived(read, stem, self._link_source)
            return
        if self.session is None or self.in_chat:
            return
        # {{user}} and {{char}} as written: filled as each request goes out.
        imported = read.lore(keep_placeholders)
        title = book.get("name")
        self._lore_into_story(imported, title if isinstance(title, str) and title else name)

    # --- expression pictures (a card's own, or a SillyTavern pack) -------------------

    def _keep_expressions(self, expressions, labels=None) -> tuple[list, int]:
        """Expression pictures stored with the open story, labelled (by a
        SealedLore card's own `labels`, else by their names); how many
        weren't a format SealedLore keeps."""
        session = self.session
        cleaned = clean_incoming({str(i): data for i, (_name, data) in enumerate(expressions)})
        # One nothing could clean, or of more pixels than are read, is left
        # out of `cleaned`: it is no picture SealedLore keeps, and is counted
        # among those (as it came, one past that limit was kept as it came).
        named = [(name, cleaned.get(str(i), b"")) for i, (name, _data) in enumerate(expressions)]

        def keep(data: bytes, suffix: str, label: str):
            ref = store_reference(data, suffix, session.pictures)
            ref.expression = label
            return ref

        return expression_refs(named, keep, labels)

    def _open_lorebook(
        self, path: Path, data: bytes | None, waiting: user_files.Waiting | None = None
    ) -> ReadLorebook:
        """A lorebook's file, read off the window's thread, under `waiting`'s
        dialog where it is one of several. Raises LorebookError and
        `user_files.Cancelled`."""
        return user_files.read_in(
            path,
            lambda: open_lorebook(path, data),
            parent=self._dialog_parent(),
            waiting=waiting,
        )

    def _read_expressions(
        self, path: Path, data: bytes | None
    ) -> tuple[list[tuple[str, bytes]], list[str]]:
        """An expression pack's pictures and what to say of them, read and
        cleaned off the window's thread. Raises CardError and
        `user_files.Cancelled`."""

        def read() -> tuple[list[tuple[str, bytes]], list[str]]:
            found, notes = expressions_from_zip(path, data)
            said: list[str] = []
            return clean_expressions(found, said), [*notes, *said]

        return user_files.read_in(path, read, parent=self._dialog_parent())

    @user_files.stops_on_cancel
    def import_expressions(self, character_id: str) -> None:
        """A SillyTavern expression pack (a zip of pictures named by
        expression) added to a character's pictures, each labelled. A chat's
        characters too."""
        session = self.session
        if session is None or self._busy:
            return
        character = next(
            (c for c in (*session.cast, *session.supporting) if c.id == character_id), None
        )
        if character is None:
            self.statusBar().showMessage("Choose a character first.", 6000)
            return
        chosen, _ = file_dialogs.open_file_name(
            self._dialog_parent(),
            f"Expression pictures for {character.name}",
            str(Path.home()),
            "Expression packs (*.zip);;All files (*)",
        )
        if not chosen:
            return
        ok, data = self._fetched(chosen, "Could not read the expression pictures")
        if not ok:
            return
        try:
            expressions, notes = self._read_expressions(Path(chosen), data)
        except CardError as exc:
            self._warn_plain("Could not read the expression pictures", str(exc))
            return
        if not expressions:
            self._warn_plain(
                "No expression pictures",
                f"{Path(chosen).name} has no pictures SealedLore keeps (PNG, JPEG or WebP).",
            )
            return
        refs, skipped = self._keep_expressions(expressions)
        character.reference_images += refs
        if skipped:
            notes.append(f"{skipped} were in a format SealedLore doesn't keep.")
        session.forget_review_undo()
        session.save()
        self.refresh_panels()
        self._refresh_people()
        self.cast_panel.select_character(character.id)
        lead = (
            f"Added {len(refs)} expression picture{'s' if len(refs) != 1 else ''} to "
            f"{character.name}, labelled by their names."
        )
        if notes:
            self._say_left_out("Expression pictures", lead, notes)
        else:
            self.statusBar().showMessage(lead, 8000)
