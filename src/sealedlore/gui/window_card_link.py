"""The window's side of a story's characters and the author's own
(engine/card_link.py): characters put into the open story from Your
characters (the Cast page, so also the guide's and Setup's Characters step,
and Your characters' page), the Cast page's line about a character's card,
and what the author does with what changed (gui/card_changes.py). A mixin for
`MainWindow`.

Pictures are compared by their bytes, each file hashed once (a picture's file
never changes under its name). Writing to Your characters goes through their
own session (gui/window_collection.py), the one writer of their folder.
"""

from __future__ import annotations

import base64
import hashlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QDialog, QInputDialog, QMessageBox

from sealedlore.engine import card_link
from sealedlore.engine.card_link import changes, picture_mark
from sealedlore.gui.card_changes import KEEP, SAVE, TAKE, VERSION, CardChangesDialog
from sealedlore.gui.collection_picker import CollectionPicker
from sealedlore.gui.lorebook_pick import LorebookPickDialog
from sealedlore.gui.plain_text import literal
from sealedlore.gui.save_characters import SaveCharactersDialog
from sealedlore.gui.tavern_dialog import lore_brought, lore_left_out
from sealedlore.ids import new_id
from sealedlore.models.character import Character
from sealedlore.models.collection import PictureMark
from sealedlore.models.image import ImageRef
from sealedlore.models.lore import LoreEntry
from sealedlore.models.scenario import Scenario
from sealedlore.storage import collection
from sealedlore.storage.image_meta import picture_kind
from sealedlore.storage.images import REFS_DIR
from sealedlore.storage.paths import COLLECTION_ID
from sealedlore.storage.picture_store import PictureStore
from sealedlore.storage.tavern_lore import LoreImport, lore_from_book, their_lorebook

# A character's own line, for one only in the story: saved at once. The
# Cast page's Save to Your characters… (gui/save_characters.py) chooses any.
KEEP_LABEL = "Save them to Your characters"
KEEP_TIP = (
    "A copy of them, with their pictures, kept in Your characters to join any story, "
    "linked to this story's: what either side changes later can go to the other"
)
ONLY_HERE = "Only in this story, not in Your characters."
CHANGES_LABEL = "Changes…"
CARD_LABEL = "Their card…"
# The Cast page's line, again a moment after the last edit (it reads pictures).
LINK_DELAY_MS = 500


def copy_picture(ref: ImageRef, source: PictureStore, target: PictureStore) -> ImageRef | None:
    """A picture's file copied from one store to another under a new name,
    its labels and how it was drawn with it; None when it can't be read."""
    data = source.read(ref.file)
    suffix = picture_kind(data) if data else None
    if data is None or suffix is None:
        return None
    copy = ref.model_copy()
    copy.id = new_id()
    copy.file = f"{REFS_DIR}/{copy.id}{suffix}"
    # The drawing it was taken from is the other folder's.
    copy.drawn_as = ""
    target.write(copy.file, data)
    return copy


def _as_they_are(kept: Character, *others: Character) -> Callable[[PictureStore], None]:
    """`kept` and `others` as they are now, put back by what this returns when
    a change of them can't be kept, the pictures copied for `kept` taken out
    of the store given."""
    before = [(card, card.model_copy(deep=True)) for card in (kept, *others)]

    def put_back(store: PictureStore) -> None:
        copied = {ref.file for ref in kept.reference_images}
        for now, was in before:
            for name in type(now).model_fields:
                setattr(now, name, getattr(was, name))
        for file in copied - {ref.file for ref in kept.reference_images}:
            store.remove(file)

    return put_back


@dataclass
class Sides:
    """A linked character's pictures and their card's, by their bytes."""

    story_marks: list[PictureMark]
    story_refs: dict[str, ImageRef]
    card_marks: list[PictureMark]
    card_refs: dict[str, ImageRef]
    # A side with a picture whose file can't be read.
    story_unknown: bool = False
    card_unknown: bool = False

    def changes(self, character: Character, card: Character) -> list:
        return changes(
            character,
            card,
            self.story_marks,
            self.card_marks,
            story_unknown=self.story_unknown,
            card_unknown=self.card_unknown,
        )

    def in_step(self, character: Character, card: Character) -> None:
        card_link.in_step(
            character,
            card,
            self.story_marks,
            self.card_marks,
            story_unknown=self.story_unknown,
            card_unknown=self.card_unknown,
        )


class CardLinkWindow:
    def _init_card_link(self) -> None:
        panel = self.cast_panel
        panel.collection_add_requested.connect(self.add_from_collection)
        panel.collection_save_requested.connect(
            lambda card_id: self.save_to_collection([card_id] if card_id else [])
        )
        panel.link_requested.connect(self._card_link_action)
        panel.current_changed.connect(lambda _card_id: self._sync_card_link())
        self._link_timer = QTimer(self)
        self._link_timer.setSingleShot(True)
        self._link_timer.setInterval(LINK_DELAY_MS)
        self._link_timer.timeout.connect(self._sync_card_link)
        # A choice made and a key typed (`edited`, saved a moment after) alike.
        panel.changed.connect(self._link_timer.start)
        panel.edited.connect(self._link_timer.start)
        panel.pictures.changed.connect(self._link_timer.start)
        # (store's owner, file) → the sha256 of its bytes.
        self._shas: dict[tuple[str, str], str] = {}

    # --- pictures by their bytes ------------------------------------------------------------

    def _marks(
        self, refs: list[ImageRef], store: PictureStore, owner: str
    ) -> tuple[list[PictureMark], dict[str, ImageRef], bool]:
        """Each picture's mark, in order, the pictures by sha256, and whether
        any picture's file couldn't be read (which is then never said to
        have been taken off: engine/card_link.py)."""
        marks: list[PictureMark] = []
        by_sha: dict[str, ImageRef] = {}
        unknown = False
        for ref in refs:
            sha = self._shas.get((owner, ref.file))
            if sha is None:
                data = store.read(ref.file)
                if not data:
                    unknown = True
                    continue
                sha = hashlib.sha256(data).hexdigest()
                self._shas[(owner, ref.file)] = sha
            mark = PictureMark(
                sha256=sha,
                look=ref.look,
                expression=ref.expression,
                caption=ref.caption,
                framing=ref.framing,
            )
            if sha not in by_sha:
                marks.append(mark)
                by_sha[sha] = ref
        return marks, by_sha, unknown

    def _sides(self, character: Character, card: Character) -> Sides:
        session = self.session
        story = self._marks(character.reference_images, session.pictures, session.story.id)
        theirs = self._marks(card.reference_images, self._collection_store(), COLLECTION_ID)
        return Sides(*story[:2], *theirs[:2], story[2], theirs[2])

    # --- putting them into the story ------------------------------------------------------

    def _link_refused(self) -> bool:
        session = self.session
        if session is None:
            return True
        if self._busy:
            self.statusBar().showMessage(
                "Characters can be changed once the story's current job is done.", 6000
            )
            return True
        if session.in_private:
            # A memory-only scene's changes must never reach the disk.
            self.statusBar().showMessage("Not in a private scene.", 6000)
            return True
        return False

    def add_from_collection(self, ticked: Sequence[str] = (), *, show: bool = True) -> None:
        """Characters from Your characters into the open story (the Cast
        page's From Your characters…; `ticked`, those chosen on Your
        characters' page, ticked to begin with). `show`: the cast board on
        the first of them afterwards (not for a story being made)."""
        if self._link_refused():
            return
        chat = self.session.story.chat
        picker = CollectionPicker(
            self._kept(),
            self._collection_pictures,
            title="From Your characters",
            lead=(
                "Who joins this chat? Each comes with their pictures, for drawing and for "
                "pictures you ask for: nothing about them is sent to the chat's model."
                if chat
                else "Who joins this story? Each comes with their pictures, and what the "
                "story changes of them can go back to their card."
            ),
            action="Add to the chat" if chat else "Add to the story",
            # A chat has no cast or supporting characters, and no lore.
            placing=not chat,
            ticked=ticked,
            parent=self._dialog_parent(),
        )
        accepted = picker.exec() == QDialog.Accepted
        chosen, (to_cast, with_lore) = picker.chosen(), picker.options()
        if chat:
            to_cast, with_lore = True, False
        picker.deleteLater()
        chosen = self._not_twice(chosen) if accepted else []
        if not chosen:
            return
        notes: list[str] = []
        bringing = self._lore_to_bring(chosen, with_lore, notes)
        if bringing is None:
            return
        lore_of, total = bringing
        added = [
            self._kept_into_story(card, to_cast, lore_of.get(card.id, ()), notes) for card in chosen
        ]
        brought = sum(len(entries) for entries in lore_of.values())
        self._after_cards_added(
            added,
            to_cast,
            notes,
            brought,
            left_out=0 if chat else total - brought,
            chose=with_lore,
            show=show,
        )

    def _not_twice(self, cards: list[Character]) -> list[Character]:
        """`cards`, less any the story already has from the same card unless the
        author wants them again (they used to come in twice without a word)."""
        session = self.session
        linked = {
            character.linked.card_id
            for character in (*session.cast, *session.supporting)
            if character.linked is not None
        }
        again = [card for card in cards if card.id in linked]
        if not again:
            return cards
        names = ", ".join(card.name for card in again)
        answer = QMessageBox.question(
            self._dialog_parent(),
            "Already in this story",
            f"This story already has {names} from the same card. Add them again as well?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer == QMessageBox.Yes:
            return cards
        return [card for card in cards if card.id not in linked]

    def _kept_into_story(
        self,
        card: Character,
        to_cast: bool,
        lore: Sequence[LoreEntry] = (),
        notes: list[str] | None = None,
    ) -> Character:
        """One of the author's characters as the open story's: a linked copy,
        their pictures copied in, and `lore`, the entries of their own
        lorebook the author chose to bring (`_lore_to_bring`)."""
        session = self.session
        copy = self._story_copy_of(card)
        for entry in lore:
            # Their lorebook's {{char}} is them (engine/placeholders.py).
            entry.of_character = copy.id
        session.add_card(copy, to_cast=to_cast, lore=list(lore))
        return copy

    def _story_copy_of(self, card: Character) -> Character:
        """One of the author's characters as the open story's own: a linked
        copy, their pictures copied in and marked as the card's."""
        session = self.session
        copy = card_link.story_copy(card, self._kept(), self._story_user())
        source = self._collection_store()
        marks = []
        for ref in card.reference_images:
            new = copy_picture(ref, source, session.pictures)
            if new is not None:
                copy.reference_images.append(new)
                data = session.pictures.read(new.file) or b""
                marks.append(picture_mark(ref, data))
        copy.linked.pictures = marks
        return copy

    def _their_lore(self, card: Character) -> LoreImport | None:
        """A character's own lorebook as the open story's lore would take it:
        new entries, the story's own copies, so nothing done to them reaches
        their card. None when they have none."""
        book = card.tavern.character_book if card.tavern else None
        if not book:
            return None
        # {{char}} and {{user}} as written: filled as each request goes out.
        return lore_from_book(book, lambda text: text, their_lorebook(card.name))

    def _lore_to_bring(
        self, cards: Sequence[Character], with_lore: bool, notes: list[str]
    ) -> tuple[dict[str, list[LoreEntry]], int] | None:
        """For each of `cards` (by id) the lorebook entries joining the story
        with them, and how many their lorebooks hold in all; None when the
        author cancels. Without `with_lore`, none. With it, the author first
        unticks or changes entries for this story alone (`_choose_their_lore`);
        what the conversion couldn't keep goes to `notes`."""
        books = [(card, self._their_lore(card)) for card in cards]
        books = [(card, made) for card, made in books if made is not None and made.entries]
        total = sum(len(made.entries) for _card, made in books)
        if not with_lore or not books:
            return {}, total
        picked = self._choose_their_lore([(card.name, made.entries) for card, made in books])
        if picked is None:
            return None
        lore_of = {}
        for (card, made), entries in zip(books, picked, strict=True):
            if entries:
                lore_of[card.id] = entries
                notes += made.said(f"{card.name}'s lorebook", self._lore_firing())
        return lore_of, total

    def _choose_their_lore(
        self, groups: list[tuple[str, list[LoreEntry]]]
    ) -> list[list[LoreEntry]] | None:
        """The lorebooks about to join a story, for the author to untick
        what doesn't belong and change what they like, in this story alone
        (gui/lorebook_pick.py); the entries chosen, a list a group, or None
        for Cancel."""
        dialog = LorebookPickDialog(groups, self._dialog_parent())
        accepted = dialog.exec() == QDialog.Accepted
        picked = dialog.chosen()
        dialog.deleteLater()
        return picked if accepted else None

    def _link_scenario_character(
        self, scenario: Scenario, card: Character, *, user: str, expressions: bool
    ) -> None:
        """The character a story from their card's own scenario is made with,
        as Add to the story makes them (the card's fields as `given`, linked,
        their pictures copied in), in place of the one the scenario read from
        the card's file, under its id. Unlinked, Keep in Your characters…
        made a second card of them. Pictures the dialog left behind count as
        kept here (the author's call, Nov 5 2026): in step at the start, so
        Changes… says nothing of them until something else changes."""
        made = next((c for c in scenario.cast if c.id != scenario.suggested_character_id), None)
        if made is None:
            return
        copy = card_link.story_copy(card, self._kept(), user or None)
        copy.id = made.id
        copy.is_player_available, copy.author_only = made.is_player_available, made.author_only
        source = self._collection_store()
        brought = card.reference_images if expressions else card.reference_images[:1]
        card_marks, story_marks = [], []
        for ref in card.reference_images:
            data = source.read(ref.file)
            suffix = picture_kind(data) if data else None
            if data is None or suffix is None:
                continue
            mark = picture_mark(ref, data)
            card_marks.append(mark)
            if ref in brought:
                ref_id = new_id()
                new = ref.model_copy(update={"id": ref_id, "file": f"{REFS_DIR}/{ref_id}{suffix}"})
                new.drawn_as = ""
                scenario.reference_files[new.file] = base64.b64encode(data).decode("ascii")
                copy.reference_images.append(new)
                story_marks.append(mark)
        copy.linked.pictures = card_marks
        copy.linked.kept_here = card_link.fingerprint(
            card_link.changes(copy, card, story_marks, card_marks)
        )
        # The pictures the scenario read for them give way to these, but for
        # any the opening shows (a greeting's expression picture).
        shown = {picture.file for picture in scenario.opening_pictures}
        for ref in made.reference_images:
            if ref.file not in shown:
                scenario.reference_files.pop(ref.file, None)
        scenario.cast[scenario.cast.index(made)] = copy

    def _story_user(self) -> str | None:
        """Whom a card's `{{user}}` becomes in the open story: the character
        played, else the one the story suggests (the guide and Setup come
        before anyone is played), else nobody yet: then it is written out
        when the story begins (`name_kept_users`)."""
        held = self._held()
        if held is not None:
            return held.name
        session = self.session
        suggested = session.story.setup.suggested_character_id if session else None
        card = session.card(suggested) if suggested else None
        return card.name if isinstance(card, Character) else None

    def name_kept_users(self) -> None:
        """The story's characters from Your characters put in before anyone
        was played: `{{user}}` written out as whom the author plays now."""
        session, held = self.session, self._held()
        if session is None or held is None:
            return
        # Copies made before placeholders were kept had the names written in;
        # theirs is written out now as it always was. Lore keeps {{user}} as
        # written: it is filled as each request goes out, and keywords are
        # matched with the names in (engine/placeholders.py).
        named = [
            character
            for character in (*session.cast, *session.supporting)
            if card_link.name_the_user(character, held.name)
        ]
        if named:
            session.save()

    def _after_cards_added(
        self,
        added: list[Character],
        to_cast: bool,
        notes: list[str] | None = None,
        lore: int = 0,
        *,
        left_out: int = 0,
        chose: bool = False,
        show: bool = True,
    ) -> None:
        """Said once they are in: where they went, `lore`, how many lore
        entries their lorebooks brought, and `left_out`, how many stayed out:
        by the author's choice (`chose`, they unticked them), else because a
        story that exists keeps its own world."""
        session = self.session
        session.forget_review_undo()
        self.refresh_panels()
        self._refresh_people()
        self._refresh_scene_panel()
        self._refresh_composer()
        self._reassemble_inspector()
        if not show:
            pass
        elif not self.collection_shown():
            self.show_cast_page(added[0].id)
        else:
            self.cast_panel.select_character(added[0].id)
        names = ", ".join(character.name for character in added)
        where = "the cast" if to_cast else "the supporting characters"
        several = sum(bool(c.tavern and c.tavern.book_entries) for c in added) > 1
        where += lore_brought(lore, several=several, dropped=left_out)
        stayed_out = "" if lore else lore_left_out(left_out, several=several, chose=chose)
        later = (
            " Their card's {{user}} becomes the name of whoever you play when the story begins."
            if any(c.linked is not None and not c.linked.user for c in added)
            else ""
        )
        said = f"{names} joined {where}.{stayed_out}{later}"
        if notes:
            self._say_left_out("Into the story", said, notes)
        else:
            self.statusBar().showMessage(said, 12000)

    def _add_shown_to_story(self, card_id: str) -> None:
        """Your characters' page: the character shown into the open story."""
        card = self._kept_card(card_id)
        if card is None or self._link_refused() or not self._not_twice([card]):
            return
        where = self._ask_where_card_goes(card, card.tavern.book_entries if card.tavern else 0)
        if where is None:
            return
        to_cast, with_lore = where
        notes: list[str] = []
        bringing = self._lore_to_bring([card], with_lore, notes)
        if bringing is None:
            return
        lore_of, total = bringing
        added = self._kept_into_story(card, to_cast, lore_of.get(card.id, ()), notes)
        brought = len(lore_of.get(card.id, ()))
        self._after_cards_added(
            [added], to_cast, notes, brought, left_out=total - brought, chose=with_lore
        )

    # --- the Cast page's line ----------------------------------------------------------------

    def _sync_card_link(self) -> None:
        panel = self.cast_panel
        character = panel.current
        if character is None or self.session is None or self.in_chat:
            panel.set_link("", "")
            return
        link = character.linked
        if link is None:
            panel.set_link(ONLY_HERE, KEEP_LABEL, KEEP_TIP)
            return
        card = self._kept_card(link.card_id)
        if card is None:
            panel.set_link(
                "Their card is no longer in Your characters (or came from another computer).",
                KEEP_LABEL,
                KEEP_TIP,
            )
            return
        found = self._sides(character, card).changes(character, card)
        which = collection.version_name(card, self._kept()).lower()
        words = f"From Your characters: {card.name} ({which})."
        line = card_link.summary(found, link)
        panel.set_link(
            f"{words} {line}" if line else f"{words} In step with their card.",
            CHANGES_LABEL if found else CARD_LABEL,
        )

    def _card_link_action(self, character_id: str) -> None:
        session = self.session
        character = session.card(character_id) if session is not None else None
        if not isinstance(character, Character) or self._link_refused():
            return
        # What the button offered may be out of date: the line is worked out
        # again and acted on, but a card deleted meanwhile is never made
        # again by a click that meant to open it.
        offered = self.cast_panel.link_button.text()
        self._sync_card_link()
        now = self.cast_panel.link_button.text()
        if now == KEEP_LABEL and offered != KEEP_LABEL:
            self.statusBar().showMessage(
                "Their card is no longer in Your characters: see the line above.", 8000
            )
            return
        link = character.linked
        card = self._kept_card(link.card_id) if link is not None else None
        if card is None:
            self.keep_in_collection(character)
            return
        if now == CARD_LABEL:
            if self._dialog_parent() is not self:
                # The Cast page lent to Setup or the guide: the page would
                # open behind the dialog.
                self.statusBar().showMessage(
                    "Their card is in File → Your characters…, once this is closed.", 8000
                )
                return
            self.show_collection(True, card.id)
            return
        self._review_card_changes(character, card)

    # --- what changed ------------------------------------------------------------------------

    def _review_card_changes(self, character: Character, card: Character) -> None:
        session = self.session
        sides = self._sides(character, card)
        sides.in_step(character, card)
        found = sides.changes(character, card)
        story_marks, story_refs = sides.story_marks, sides.story_refs
        card_refs = sides.card_refs
        sources = [(story_refs, session.pictures), (card_refs, self._collection_store())]

        def where(sha: str, side: str) -> tuple[PictureStore, str] | None:
            """A picture seen from `side` ("story" or "card"): in whichever
            side has it (the dialog reads it)."""
            for refs, store in sources if side == "story" else sources[::-1]:
                ref = refs.get(sha)
                if ref is not None:
                    return store, ref.file
            return None

        which = collection.version_name(card, self._kept()).lower()
        dialog = CardChangesDialog(
            character.name, f"their card ({which})", found, where, self._dialog_parent()
        )
        accepted = dialog.exec() == QDialog.Accepted
        choice, chosen = dialog.choice, dialog.chosen()
        dialog.deleteLater()
        if not accepted:
            return
        collection_store = self._collection_store()
        if choice == SAVE and chosen:
            put_back = _as_they_are(card, character)
            try:
                card_link.save_to_card(
                    character,
                    card,
                    chosen,
                    story_refs=story_refs,
                    card_refs=card_refs,
                    copy=lambda ref: copy_picture(ref, session.pictures, collection_store),
                )
                collection.touch(card)
                saved = self._save_collection(undone=f"{card.name}'s card is as it was.")
            except OSError:  # a picture with no room to be copied to: said by the window
                put_back(collection_store)
                raise
            if saved:
                session.save()
            else:
                # Linked all the same, the story said the card had its words:
                # at the next start the card's old ones were offered as new.
                put_back(collection_store)
            # Both sides changed: the story's character too, when a summary it
            # never touched follows the description saved (`_follow_derived`).
            self.refresh_panels()
            self.cast_panel.select_character(character.id)
            if self.collection_shown():
                self.collection_page.card_changed(card.id)
            if saved:
                self.statusBar().showMessage(f"Saved to {card.name}'s card.", 8000)
        elif choice == VERSION:
            self._version_from_story(character, card, story_marks)
        elif choice == KEEP:
            character.linked.kept_here = card_link.fingerprint(found)
            session.save()
        elif choice == TAKE and chosen:
            old_name = character.name
            put_back = _as_they_are(character)
            try:
                card_link.take_from_card(
                    character,
                    card,
                    chosen,
                    story_refs=story_refs,
                    card_refs=card_refs,
                    copy=lambda ref: copy_picture(ref, collection_store, session.pictures),
                )
            except OSError:
                put_back(session.pictures)
                raise
            # A name taken in keeps their place on the rosters, as a rename
            # on the Cast page does.
            session.rename_on_rosters(character, old_name)
            session.forget_review_undo()
            session.save()
            self.refresh_panels()
            self._refresh_people()
            self._reassemble_inspector()
            self.cast_panel.select_character(character.id)
            self.statusBar().showMessage(
                f"{character.name} took their card's changes into this story.", 8000
            )
        self._refresh_collection()
        self._sync_card_link()

    def _forget_copies(self, cards: Sequence[Character], store: PictureStore) -> None:
        """The files copied into Your characters for `cards`, which couldn't
        be kept. Never one a card there names: a version not all copied yet
        still names the files of the card it is a version of."""
        named = {file for card in self._kept() for file in collection.files_of(card)}
        for card in cards:
            for file in collection.files_of(card):
                if file not in named:
                    store.remove(file)

    def _version_from_story(
        self, character: Character, card: Character, story_marks: list[PictureMark]
    ) -> None:
        session = self.session
        kept = self._kept()
        main = collection.main_of(card, kept)
        name, ok = QInputDialog.getText(
            self._dialog_parent(),
            "Save as a new version",
            literal(
                f"{character.name} as this story has them becomes a new version of {main.name}'s "
                "card, kept beside it. What is this version called?"
            ),
            text=session.story.title,
        )
        if not ok or not name.strip():
            return
        version = card_link.version_from_story(character, card, kept, name=name.strip())
        version.collection.came_from = f"the story {session.story.title}"
        store = self._collection_store()
        try:
            collection.copy_files(version, store)
            for ref in character.reference_images:
                new = copy_picture(ref, session.pictures, store)
                if new is not None:
                    version.reference_images.append(new)
        except OSError:
            self._forget_copies([version], store)
            raise
        cast = self._collection_session().cast
        cast.append(version)
        if not self._save_collection(undone="No new version was made."):
            cast.remove(version)
            self._forget_copies([version], store)
            return
        card_link.relink(character, version, story_marks, main_id=main.id)
        session.save()
        self.statusBar().showMessage(
            f"A new version of {main.name}: {name.strip()}. This story's {character.name} is "
            "that version now.",
            10000,
        )

    def keep_in_collection(self, character: Character) -> None:
        """One of the story's characters kept among the author's own, and
        linked to the card made (their line's Save them to Your characters)."""
        if self.session is None or self._link_refused() or self._collection_unwritable():
            return
        self._save_characters([character])

    def save_to_collection(self, ticked: Sequence[str] = ()) -> list[Character]:
        """Save to Your characters… (the Cast page's, the board's, and Your
        characters' Import → Characters from the open story…): any of the
        story's characters as the Cast page shows them, or all of them, kept
        among the author's own; `ticked`, ticked to begin with. The cards
        made."""
        if self._link_refused() or self._collection_unwritable():
            return []
        session = self.session
        # As the Cast page shows them: one the plot hasn't brought in only
        # with spoilers on (nothing here reaches a model, but the list would
        # name them).
        hidden = set() if self.config.show_plot_spoilers else session.hidden_ids()
        cast = [c for c in session.cast if c.id not in hidden]
        supporting = [c for c in session.supporting if c.id not in hidden]
        already = {
            c.id
            for c in (*cast, *supporting)
            if c.linked is not None and self._kept_card(c.linked.card_id) is not None
        }
        dialog = SaveCharactersDialog(
            [*cast, *supporting],
            lambda: session.pictures,
            supporting={c.id for c in supporting},
            already=already,
            ticked=ticked,
            parent=self._dialog_parent(),
        )
        accepted = dialog.exec() == QDialog.Accepted
        chosen = dialog.chosen()
        dialog.deleteLater()
        return self._save_characters(chosen) if accepted and chosen else []

    def _save_characters(self, characters: Sequence[Character]) -> list[Character]:
        """The story's `characters` kept among the author's own, each a whole
        copy with their pictures, and linked to the card made; the cards.
        Linked only once Your characters were kept on disk: a story linked
        to a card never kept would say they were."""
        session = self.session
        store = self._collection_store()
        kept_session = self._collection_session()
        came_from = f"the story {session.story.title}"
        names = {c.name.casefold() for c in self._kept()}
        made: list[Character] = []
        clashes: list[str] = []
        for character in characters:
            kept = card_link.kept_from_story(character, came_from)
            made.append(kept)
            try:
                for ref in character.reference_images:
                    new = copy_picture(ref, session.pictures, store)
                    if new is not None:
                        kept.reference_images.append(new)
            except OSError:
                # None of them yet among the author's own, so those before
                # this one aren't left there, linked to nobody.
                self._forget_copies(made, store)
                raise
            if kept.name.casefold() in names:
                clashes.append(kept.name)
            names.add(kept.name.casefold())
        kept_session.cast.extend(made)
        if not self._save_collection(undone="Nobody was added to them."):
            for kept in made:
                kept_session.cast.remove(kept)
            self._forget_copies(made, store)
            return []
        for character, kept in zip(characters, made, strict=True):
            story_marks, _refs, _unknown = self._marks(
                character.reference_images, session.pictures, session.story.id
            )
            card_link.relink(character, kept, story_marks, main_id=kept.id)
        session.save()
        self._sync_card_link()
        # Listed at once, if the page is showing (Setup's Characters tab).
        self._refresh_collection()
        if len(made) == 1:
            words = f"{made[0].name} is saved to Your characters, and linked to this story's."
        else:
            words = (
                f"Saved to Your characters: {', '.join(c.name for c in made)}. Each is linked "
                "to this story's."
            )
        if clashes:
            which = "a character" if len(clashes) == 1 else "characters"
            words += (
                f" You already had {which} named {', '.join(clashes)}: the new ones are kept "
                "beside them."
            )
        self.statusBar().showMessage(words, 12000)
        return made
