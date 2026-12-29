"""The main window's side of a simple chat (engine/chat.py). A mixin for `MainWindow`.

A chat uses the window with the storytelling taken out: the composer is a text
box and the Private button, the inspector shows People (the chat's
characters, for their pictures alone), Story so far, Media and Prompt, and
Setup is the system prompt. A part of it can be held in private
as a story's scene can (window_private). A chat on a TEE model is attested
when it opens, as a private scene is, and has a private scene's look; one
kept in memory only is never written anywhere and asks before it is closed.
"""

from __future__ import annotations

from PySide6.QtWidgets import QMessageBox

from sealedlore.engine.prompt import TurnRequest
from sealedlore.engine.session import StorySession
from sealedlore.gui.new_chat_dialog import NewChatDialog
from sealedlore.gui.saved_prompts import SavedPrompts
from sealedlore.models.node import CHAT_USER_ID
from sealedlore.models.story import Story
from sealedlore.providers.base import ChatProvider, ProviderError
from sealedlore.providers.privacy import move_note, move_refusal
from sealedlore.storage.repository import StoryBundle

MEMORY_TITLE = "(in memory only)"


class ChatWindow:
    # --- state ---------------------------------------------------------------

    @property
    def in_chat(self) -> bool:
        return self.session is not None and self.session.story.chat

    @property
    def memory_chat(self) -> bool:
        return self.session is not None and self.session.memory_only

    # --- starting one ------------------------------------------------------------

    def saved_prompts(self) -> SavedPrompts:
        """The system prompts the author keeps for chats (gui/saved_prompts.py)."""
        return SavedPrompts(self.config, self._save_config)

    def new_chat(self) -> None:
        if self._busy:
            return
        provider = self.config.active_provider()
        dialog = NewChatDialog(
            model=provider.model if provider is not None else "",
            browse=self._browse_models,
            parent=self,
            endpoint=None if self.use_mock else provider,
            config=None if self.use_mock else self.config,
            browse_route=self._browse_models_and_route,
            hosts_of=self._hosts_of,
            saved=self.saved_prompts(),
        )
        accepted = dialog.exec() == NewChatDialog.Accepted
        story = Story(
            title=dialog.title.text().strip(),
            mode="chat",
            chat_prompt=dialog.prompt.toPlainText().strip(),
            chat_tail=dialog.tail.toPlainText().strip(),
            chat_keep=dialog.keep_choice(),
        )
        story.defaults.main_model = dialog.model.text().strip()
        # The chat's own route: on the chat, never in the settings (a chat
        # kept in memory teaches them nothing).
        story.defaults.main_route = dialog.route()
        # Read, then freed: kept as the window's child, each held its prompt.
        dialog.deleteLater()
        # Asked once the chat is wanted, not before: a Cancel of the dialog had
        # already cost a memory-only scene or chat.
        if not accepted or not self._leave_for_new():
            return
        bundle = StoryBundle(story=story)
        if story.chat_keep == "memory":
            self.open_memory_chat(bundle)
            return
        if not self._save_new(bundle):
            return
        self.stories.refresh(selected_id=story.id)
        self.open_story(story.id)

    def open_memory_chat(
        self,
        bundle: StoryBundle,
        *,
        files: dict[str, bytes] | None = None,
        log: list[dict] | None = None,
    ) -> None:
        """A chat that is never written: its session is made here, from the
        bundle in memory, where every other story is loaded from disk.
        `files` and `log`: its pictures and log, from a backup."""
        # As `open_story`: what was typed in the story left is kept, and
        # nothing of the window's full pages stays over the chat.
        self._flush_edits()
        self.show_collection(False)
        self.show_lorebooks(False)
        self.show_cast_board(False)
        self.show_map(False)
        if self.session is not None:
            self.session.close(wait_seconds=0)
        self.session = StorySession(
            bundle,
            self.config,
            self._current_provider(),
            root=self.root,
            estimator=self.estimator,
            # What a chat's turns teach the token estimate goes in the config
            # file; an incognito chat leaves nothing, that included.
            learn_corrections=False,
        )
        if files or log:
            self.session.restore_memory(files or {}, log or [])
        self._after_open()

    # --- the window in a chat ----------------------------------------------------

    def _chat_turn(self, text: str) -> TurnRequest:
        return TurnRequest(speaker_id=CHAT_USER_ID, user_text=text)

    def _sync_chat_ui(self) -> None:
        """Show what a chat has and nothing else; restore it all for a story."""
        chat = self.in_chat
        self.composer.set_chat_mode(chat)
        self.view_toggle.set_chat(chat)
        # The View menu's copy of the toggle says the same as the toggle.
        self.storyteller_view_action.setText(
            "What the &model sees" if chat else "What the storyteller s&ees"
        )
        self.find_action.setText("&Find in chat…" if chat else "&Find in story…")
        # A chat's summaries are parts, as its cards say.
        self.chapter_markdown_action.setText(
            "Current &part as Markdown…" if chat else "Current &chapter as Markdown…"
        )
        # A chat has no lore to give SillyTavern; its characters (kept for
        # their pictures) can go out as cards.
        self.lorebook_export_action.setVisible(not chat)
        # Nor dice, nor faces over passages or a stage: shown, they did nothing.
        for action in (self.dice_rolls_action, self.stage_action, self.passage_faces_action):
            action.setVisible(not chat)
        self.close_story_action.setText("&Close chat" if chat else "&Close story")
        # Restart makes "Title (new chat)" of a chat (restart_story).
        self.restart_action.setText(
            "&Restart as a new chat…" if chat else "&Restart as new playthrough…"
        )
        self.restart_action.setStatusTip(
            "A new chat from this one's setup: the same system prompt and characters, from "
            "the start"
            if chat
            else "A new story from this one's setup: the same world, cast, lore and plot, "
            "from the start"
        )
        # Story so far and the branch bar speak of a chat's parts and lines.
        self.summaries_panel.set_chat_mode(chat)
        self.branch_bar.set_chat(chat)
        # People stays: a chat's characters are there for their pictures
        # (the author, Nov 7 2026), the rest is a story's.
        for page in (
            self.scene_panel,
            self.lore_panel,
            self.style_panel,
        ):
            self.right_tabs.setTabVisible(self.right_tabs.indexOf(page), not chat)
        if chat and self.right_tabs.currentWidget() in (
            self.scene_panel,
            self.lore_panel,
            self.style_panel,
        ):
            self.right_tabs.setCurrentWidget(self.summaries_panel)
        # The cast board in a chat: pictures alone, nothing a story keeps.
        self.cast_panel.set_chat_mode(chat)
        self.cast_page.set_chat_mode(chat)
        tee = self.session is not None and self.session.tee_chat
        # A chat on a TEE model is private throughout: no part to set apart.
        # One kept in memory only keeps its private scenes in memory too.
        self.composer.fix_private_keep("memory" if chat and self.memory_chat else None)
        self.composer.set_private_offered(not tee)
        self.composer.set_private_look(self._shows_private())
        self._sync_capture()
        if self.session is not None:
            self.setWindowTitle(self._window_title())

    def _window_title(self) -> str:
        """The window's title for the open story: a chat kept in memory only
        says so after its name, wherever the title is written (Setup used to
        drop the suffix for the rest of the session)."""
        title = self.session.story.title if self.session is not None else ""
        suffix = f"  {MEMORY_TITLE}" if self.memory_chat else ""
        return f"SealedLore — {title}{suffix}"

    def _chat_allows_close(self) -> bool:
        """Leaving a chat kept in memory only loses it: ask first."""
        if not self.memory_chat:
            return True
        drawing = len(self.image_jobs.pending(self.session.story.id))
        lost = (
            f" The {drawing} picture{'s' if drawing != 1 else ''} still being drawn "
            f"{'are' if drawing != 1 else 'is'} lost with it."
            if drawing
            else ""
        )
        making = self._video_counts(self.session.story.id)
        if making:
            lost += (
                f" {making} video{'s' if making != 1 else ''} still being made, already paid "
                f"for, {'are' if making != 1 else 'is'} lost too: nothing on disk says where "
                "to fetch them."
            )
        answer = QMessageBox.question(
            self,
            "Chat kept in memory only",
            "This chat is kept in memory only: closing it loses it, and nothing of it was "
            f"ever written to disk.{lost}\n\nTo keep it, export a backup first (Story → "
            "Export → Story backup…); to keep only its pictures and videos, Media → Save all….\n\n"
            "Close it anyway?",
            QMessageBox.Yes | QMessageBox.Cancel,
            # Enter on a box that loses the chat must not do it.
            QMessageBox.Cancel,
        )
        return answer == QMessageBox.Yes

    def _chat_model_allowed(self, model: str) -> bool:
        """A TEE or end-to-end encrypted chat moves only to a model at its own
        level of privacy or higher; says why otherwise."""
        try:
            self.session.check_chat_model(model)
        except ValueError as exc:
            QMessageBox.information(self, "Kept to its privacy", str(exc))
            return False
        return True

    def _chat_model_limits(self) -> dict:
        """For the model picker: a TEE chat lists only the models it may move
        to (the author: its list showed every model), and says why."""
        if self.session is None or not self.session.tee_chat:
            return {}
        session = self.session
        current = session.model
        judge = session.chat_move_judge()
        # Its own level or higher, on any service (providers/privacy.py).
        note = move_note(judge(current))
        return {
            "allowed": lambda model: move_refusal(current, model, privacy=judge) is None,
            "allowed_note": note,
        }

    def _attest_chat(self) -> None:
        """A TEE chat is attested each time it opens, and after its model
        changes, as a private scene is when it begins."""
        if self.session is None or not self.session.tee_chat:
            return
        held = self.session.privacy_held()
        if held:
            # Its endpoint no longer keeps the privacy it was made with: nothing goes.
            self._say_privacy_held(held, for_chat=True)
            return
        if self.use_mock:
            return
        # The endpoint the chat's model names, sent the bare id (models/config.py).
        settings = self.config.endpoint_for(self.session.model)
        if settings is None:
            return
        self._attest_or_say_not(
            settings.model_copy(update={"model": self.config.bare_model(self.session.model)})
        )

    def _chat_model_changed(self, before: str = "") -> None:
        """A TEE chat's new model is attested before anything else is sent:
        the old enclave's key signs nothing the new one writes. A move to
        another service is noted in the chat (`note_model_move`)."""
        if self.session is None:
            return
        if before and self.session.note_model_move(before, self.session.model):
            self.reload_transcript()
        # Moved on purpose, and checked first: the chat is recorded where it is,
        # on disk too. The callers saved before this, and another story opened
        # before the new model was attested left the new model beside the old
        # one's record: the chat came back refusing everything.
        self.session.adopt_chat_privacy()
        # The last model's: the button's tooltip went on saying it of this one.
        self.session.story.chat_attestation = None
        self.session.save()
        old, self.session.private_tee = self.session.private_tee, None
        if old is not None:
            old.close()
        self.session.tee_block = None  # the new model's own attestation decides
        self._tee_thread = None  # and never the old one's, should it still be out
        self._retired_model = None
        self._tee_state = ""
        self._sync_chat_ui()
        self._attest_chat()

    def _sealed_chat_provider(self) -> ChatProvider | None:
        """An end-to-end encrypted chat's client: the one the session's
        routing provider sends its model to, sealed to its attested enclave
        (providers/endpoints.py makes an end-to-end encrypted model's endpoint
        its sealing client). None for any other chat or a story."""
        if (
            self.session is None
            or not self.session.story.chat
            or not self.session.privacy(self.session.model).sealed
            or self.use_mock
        ):
            return None
        provider = self._current_provider()
        provider_for = getattr(provider, "provider_for", None)
        if not callable(provider_for):
            return provider  # a test's stand-in
        try:
            return provider_for(self.session.model)
        except ProviderError:
            return None  # an endpoint the model names that isn't set up

    def _toggle_keep_full(self, node_id: str, keep: bool) -> None:
        if self.session is None or self._busy:
            return
        self.session.set_keep_full(node_id, keep)
        place = self.transcript.place_of(node_id)
        self.reload_transcript()
        self.transcript.keep_place(place)
        self.refresh_summaries()
        self._reassemble_inspector()
