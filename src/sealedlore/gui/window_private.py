"""The main window's side of private scenes. A mixin for `MainWindow`.

Beginning one is one click (the Keep choice beside the button is already
made); only a story too long for the private model's budget asks anything,
and a TEE model's attestation is checked in the background. Ending one asks
the private model for a summary, which the author approves, edits, asks for
again, or discards the scene instead.
"""

from __future__ import annotations

import sys
from collections.abc import Callable

from PySide6.QtCore import Qt, QThread, QTimer
from PySide6.QtWidgets import QApplication, QCheckBox, QInputDialog, QMessageBox

from sealedlore.engine.session_plot import SessionNotice
from sealedlore.engine.session_private import NO_PLACE, UNRECORDED_PLACE
from sealedlore.gui.markdown_text import forget as forget_drawn_text
from sealedlore.gui.plain_text import literal, short
from sealedlore.gui.private_dialogs import FitDialog, PrivateSummaryDialog, chat_words
from sealedlore.gui.winprivacy import exclude_from_capture
from sealedlore.gui.worker import as_job
from sealedlore.gui.workers import run_detached
from sealedlore.models.config import ProviderConfig
from sealedlore.providers import make_chat_provider
from sealedlore.providers.base import ChatProvider, ProviderError
from sealedlore.providers.chutes_provider import (
    KEY_BINDING_UNCHECKED,
    ChutesE2EEProvider,
    NotOffered,
)
from sealedlore.providers.privacy import (
    CHUTES,
    NANOGPT_PRIVATE,
    SERVICE_NAMES,
    TINFOIL,
    Privacy,
    move_refusal,
    privacy_for,
)
from sealedlore.providers.private_mode import ModelRetired
from sealedlore.providers.sealed_ehbp import SealedEhbpProvider
from sealedlore.providers.tee import (
    GATEWAY_UNCHECKED,
    GPUS_LOOSE,
    MEASUREMENTS_LISTED,
    OWN_ENCLAVE_UNCHECKED,
    RECEIPT_KEYS_LOOSE,
    WORKLOAD_UNMEASURED,
    TeeClient,
    failure_words,
    what_was_attested,
)
from sealedlore.providers.tinfoil_v3 import MLKEM768_X25519, X25519
from sealedlore.threads import BackgroundThread

# Why the Lore page's Re-embed lorebook is off in a private scene, and what
# asking for it there says.
REEMBED_PAUSED = (
    "Paused during a private scene: embedding the lorebook again waits until the scene "
    "ends, as nothing but the scene's own model is called until then."
)
# How often an attestation's box, held back while another dialog is open, looks
# whether it still is (`_once_no_dialog_is_open`).
DIALOG_OPEN_POLL_MS = 250
# On the model button while a TEE/ model runs unchecked (Settings → Private).
UNCHECKED_TEE = "⚠ not checked (Check TEE models is off)"
# On the model button: the sealing Tinfoil's attested key takes
# (providers/tinfoil_v3.py), post-quantum or not.
SUITE_LABELS = {MLKEM768_X25519: " · post-quantum", X25519: " · X25519 only"}
# What a partial attestation's shortfalls mean (providers/tee.py), in the
# model button's tooltip: the button names them, this says what they cost.
SHORTFALL_TIPS = {
    OWN_ENCLAVE_UNCHECKED: (
        "The model's own enclave unchecked: what is attested is RedPill's TEE gateway, which "
        "passes each request on to the machine that runs the model. That machine isn't "
        "attested by this app: that it is a verified TEE is the gateway's word, in each "
        "reply's signed receipt. For an enclave attested itself, end to end, use a private/ "
        "model."
    ),
    GATEWAY_UNCHECKED: (
        "RedPill's gateway unchecked: NanoGPT gave no report of the gateway just now (a rate "
        "limit or an outage, not that the gateway doesn't serve this model), and the gateway "
        "answers some of this provider's models now and then: a reply it answers can't be "
        "checked. Attesting again may find it."
    ),
    RECEIPT_KEYS_LOOSE: (
        "Receipt keys not in the quote: NanoGPT had no gateway report for this model, so "
        "the hardware's quote binds the key that signs each reply's record, not the key "
        "of the gateway's receipts, and a receipt's word that the model was verified "
        "rests on NanoGPT's relay."
    ),
    "receipt keys expired": (
        "Receipt keys expired: the gateway's keyset names no time its keys hold until, so "
        "its receipts aren't read, and no reply reads as verified. (Keys past their time are "
        "refused.)"
    ),
    "no GPU evidence": (
        "No GPU evidence: none was offered, so no GPU was checked. For a model attested "
        "through RedPill's gateway, each reply's receipt carries the gateway's word that "
        "the model was verified."
    ),
    GPUS_LOOSE: (
        "GPUs not tied to the quote: NVIDIA vouches for these GPUs, for this check, but "
        "the attested machine's quote doesn't commit to their evidence, so they may be "
        "another machine's (the one running the model, say), passed on."
    ),
    "GPUs unverified": "GPUs unverified: NVIDIA's attestation service couldn't be reached.",
    "NVIDIA signature unchecked": (
        "NVIDIA signature unchecked: NVIDIA's keys couldn't be fetched to check its verdict."
    ),
    "Intel TCB unchecked": (
        "Intel TCB unchecked: Intel's revocation lists and ratings couldn't be fetched."
    ),
    # Chutes' own end-to-end encryption (providers/chutes_provider.py): always both.
    WORKLOAD_UNMEASURED: (
        "The workload holding the key unmeasured: the Chutes instance's VM image is measured, "
        "but the program inside it that makes, binds and uses the encryption key (Chutes' "
        "aegis library, a closed binary) is admitted by Chutes' signature, not measured. So "
        "Chutes, as the image's signer, could run one that gives the key away. Chutes' "
        "end-to-end encryption is never fully attested for this reason."
    ),
    MEASUREMENTS_LISTED: (
        "Measurements from Chutes' own list: the instance's MRTD and RTMRs are a set Chutes "
        "publishes, which Chutes says builds reproducibly from chutesai/sek8s; this app "
        "doesn't rebuild it, so that they are what that source builds is Chutes' word."
    ),
    # Test attestation without a key (`ChutesE2EEProvider.attest_public`).
    KEY_BINDING_UNCHECKED: (
        "The key binding unchecked: without a Chutes key, only Chutes' public evidence can be "
        "read, which doesn't name the key each instance would be sealed to; with the key, "
        "each request's instance is checked to bind its key before anything is sealed to it."
    ),
}
# What a private scene pauses, and how to get it back (the author: people
# weren't told, and found Settings and the stories list simply greyed out).
PAUSED_IN_PRIVATE = (
    "While a private scene is open, some of the app is paused so nothing from the scene "
    "can reach another model or be saved where it shouldn't:\n\n"
    "• Settings\n"
    "• switching to another story or branch, the settings review and Restart\n"
    "• the scene card, the plot, the clock and who you are playing\n"
    "• pictures for the cards, the story's and Your characters'\n\n"
    "To use them again, press End private scene beside the message box. The private "
    "model then writes a summary for you to approve, or you can end the scene without one."
)
# A chat has no scene card, plot or character to pause.
PAUSED_IN_PRIVATE_CHAT = (
    "While a private scene is open in the chat, some of the app is paused so nothing from "
    "it can reach another model or be saved where it shouldn't:\n\n"
    "• Settings\n"
    "• switching to another chat, story or branch\n"
    "• changing this chat's model\n\n"
    "To use them again, press End private scene beside the message box. The private "
    "model then writes a summary for you to approve, or you can end it without one."
)
if sys.platform == "win32":
    _CAPTURE = (
        "\n\nOn Windows the window is also kept out of screen capture while it is open: "
        "Recall, screenshots and screen recordings leave it out."
    )
    PAUSED_IN_PRIVATE += _CAPTURE.replace("while it is open", "while the scene is open")
    PAUSED_IN_PRIVATE_CHAT += _CAPTURE


class PrivateWindow:
    def _init_private(self) -> None:
        self.composer.private_requested.connect(self._on_private_requested)
        # The provider a private scene is sent to; tests set a factory.
        self.private_provider_factory = None
        self._pending_private_summary: str | None = None
        self._summarising = False
        # A private scene was open when the private look was last synced.
        self._scene_shown = False
        self._tee_thread: BackgroundThread | None = None
        # Every attestation still running, an older story's too. Nothing
        # waits for them: they are daemon threads (gui/workers.py).
        self._attesting: list[BackgroundThread] = []
        self._tee_state = ""
        # The private/ model nano-gpt no longer offers, found when it was
        # attested: sends then say so, not "enclave refused".
        self._retired_model: str | None = None
        # What `tee_block` said when its box last came up (`_once_no_dialog_is_open`).
        self._block_said: str | None = None
        # What nano-gpt offers instead (the list the retired check read), and
        # whether the scene's summary waits on the chosen model's attestation.
        self._offered_instead: list[str] = []
        self._summarise_after_attest = False
        self._capture_hidden = False
        # What was in the box to type in as the scene began (None: not known,
        # a scene resumed), to drop what was typed in it when it ends.
        self._draft_at_scene: tuple[str, str | None] | None = None
        self.composer.private_keep.setCurrentIndex(
            max(self.composer.private_keep.findData(self.config.private_keep), 0)
        )

    # --- state ---------------------------------------------------------------

    @property
    def in_private(self) -> bool:
        return self.session is not None and self.session.in_private

    def _private_settings(self) -> ProviderConfig | None:
        return self.config.private()

    def _say(self, text: str) -> str:
        """A message about a private scene, in a chat's words when the open
        story is a chat (private_dialogs.chat_words)."""
        return chat_words(text, self.in_chat)

    def _paused_text(self) -> str:
        return PAUSED_IN_PRIVATE_CHAT if self.in_chat else PAUSED_IN_PRIVATE

    def _make_private_provider(self, settings: ProviderConfig) -> ChatProvider:
        if self.private_provider_factory is not None:
            return self.private_provider_factory(settings)
        return make_chat_provider(settings)

    def _sealed_by(self) -> str:
        """Who seals the open scene's or chat's model: NanoGPT's Private Mode
        unless its endpoint says another service (providers/privacy.py)."""
        session = self.session
        if session is None:
            return SERVICE_NAMES[NANOGPT_PRIVATE]
        span = session.open_span
        privacy = session.privacy(span.model if span is not None else session.model)
        service = privacy.service if privacy.sealed else NANOGPT_PRIVATE
        return SERVICE_NAMES.get(service, service)

    def _wants_attestation(self, privacy: Privacy) -> bool:
        """An end-to-end encrypted model is always attested: its key is what
        everything is sealed to. A TEE/ model, when Settings asks for it."""
        return privacy.sealed or (privacy.private and self.config.private_verify_tee)

    def _attest_or_say_not(self, settings: ProviderConfig) -> None:
        """Attest a TEE model, or, with "Check TEE models" off in Settings,
        say so on the model button for as long as the scene or chat lasts:
        the switch is easy to turn off and forget, and a TEE model that isn't
        checked is just a model. `settings`: the endpoint its calls go to,
        with its model (providers/privacy.py judges it there)."""
        privacy = privacy_for(settings.model, settings)
        if self._wants_attestation(privacy):
            self._start_attestation(settings)
        elif privacy.private:
            self._tee_state = UNCHECKED_TEE
            self._refresh_model_button()
            self.statusBar().showMessage(
                f'{settings.model} is not being checked: "Check TEE models" is off under '
                "Settings → Private, so its enclave isn't attested and replies aren't "
                "checked for its signature.",
                15000,
            )

    def _sync_private_ui(self) -> None:
        span = self.session.open_span if self.session is not None else None
        self.composer.set_private_state(span is not None, span.keep if span else None)
        # A TEE chat keeps its look with no span open.
        self.composer.set_private_look(self._shows_private())
        # The session archives nothing while a scene is open.
        self.summaries_panel.set_paused(
            self._say("Archiving waits for the private scene to end.") if span else ""
        )
        self._refresh_model_button()
        self._sync_capture()
        was_open, self._scene_shown = self._scene_shown, span is not None
        if span is None:
            if was_open:
                # The scene's messages' drawings go with it: a memory-only
                # scene's words mustn't stay in the process after it, nor
                # its pictures as shown.
                forget_drawn_text()
                self.shown_pictures.forget()
            # Pictures for the cards approved while a scene was open waited
            # for it to end (window_board): now they can be drawn.
            self._start_waiting()

    def _shows_private(self) -> bool:
        """A private scene is open, or a TEE or end-to-end encrypted chat."""
        session = self.session
        return session is not None and (session.open_span is not None or session.tee_chat)

    def _sync_capture(self) -> None:
        """On Windows, keep the window out of screen capture (Recall,
        screenshots) while it shows something private (`winprivacy`)."""
        hidden = self._shows_private()
        if hidden != self._capture_hidden:
            exclude_from_capture(self, hidden)
            self._capture_hidden = hidden

    def _private_model_text(self) -> str | None:
        span = self.session.open_span if self.session is not None else None
        if span is None:
            if self.session is not None and self.session.tee_chat:
                # A TEE chat reads as a private scene does.
                where = "memory only" if self.session.memory_only else "kept on disk"
                model = self.config.bare_model(self.session.model).rsplit("/", 1)[-1]
                return f"🔒 {short(model)} · {where}{self._tee_badge()}"
            return None
        where = "memory only" if span.keep == "memory" else "kept on disk"
        return f"🔒 {short(span.model.rsplit('/', 1)[-1])} · {where}{self._tee_badge()}"

    def _tee_tip(self) -> str:
        """What the attestation in force fell short in, said plainly, for the
        model button's tooltip ("" when nothing did)."""
        session = self.session
        if session is None:
            return ""
        span = session.open_span
        attestation = span.attestation if span is not None else session.story.chat_attestation
        if attestation is not None and attestation.encrypted and attestation.service == TINFOIL:
            return "\n\n" + what_was_attested(attestation)
        if attestation is None or (attestation.encrypted and not attestation.shortfalls):
            return ""
        lines = [what_was_attested(attestation)] if attestation.attested else []
        lines += [
            SHORTFALL_TIPS.get(what)
            or (f"{what}: Intel rates the machine below up to date." if "TCB" in what else what)
            for what in attestation.shortfalls
        ]
        return "\n\n" + "\n".join(lines) if lines else ""

    def _tee_badge(self) -> str:
        if not self._tee_state:
            return ""
        span = self.session.open_span if self.session is not None else None
        model = span.model if span is not None else (self.session.model if self.session else "")
        sealed = self.session is not None and self.session.privacy(model).sealed
        prefix = "" if sealed else "TEE "
        return f"  ·  {prefix}{self._tee_state}"

    def _update_private_controls(self) -> None:
        private = self.in_private
        # Pictures stay: the private model writes their prompts, and the image
        # dialog warns that the picture itself is neither private nor unsaved.
        for action in (self.review_action, self.restart_action):
            action.setEnabled(action.isEnabled() and not private)
        # Settings stays clickable and says why it's paused (_settings_paused).
        # Switching story or branch would leave the scene behind half-open.
        self.stories.setEnabled(self.stories.isEnabled() and not private)
        self.branch_bar.setEnabled(self.session is not None and not self._busy and not private)
        if private and self.map_shown():
            self.show_map(False)
        for widget in (self.stories, self.branch_bar):
            widget.setToolTip(
                self._say(
                    "Paused during a private scene: end it with End private scene beside the "
                    "message box to switch."
                )
                if private
                else ""
            )
        # No scene tracking in a scene (the author's ruling): the scene card,
        # the plot and who is held are frozen until it ends. An edit would be
        # stamped on the last public passage, saved even in memory mode, and
        # shape every later prompt to the story's model.
        for widget in (self.scene_panel, self.plot_panel, self.clock_button, self.composer.held):
            widget.setEnabled(widget.isEnabled() and not private)
        # Nor is the embeddings endpoint called: Re-embed lorebook waits.
        self.lore_panel.set_reembed_paused(self._say(REEMBED_PAUSED) if private else "")

    def _refuse_outside_scene(self, node_id: str) -> bool:
        """During a scene only its own messages may be deleted or taken back:
        removing the passage it hangs from would leave it nowhere to return."""
        session = self.session
        if session is None or not session.in_private:
            return False
        if any(node.id == node_id for node in session.span_nodes(session.open_span)):
            return False
        self._warn_plain(
            self._say("Not during a private scene"),
            self._say(
                "End the private scene first: the messages before it are where it returns to."
            ),
        )
        return True

    # --- beginning -------------------------------------------------------------

    def _on_private_requested(self, begin: bool) -> None:
        if begin:
            self.begin_private()
        else:
            self.end_private()

    def _phones_may_have_scene(self) -> bool:
        """Asked before a private scene begins in a story that is on the
        phones and holds nothing private yet; False to not begin. Something
        private going on the phones was asked about only when a story that
        already held it was shared: shared first, a story's first private
        scene (a memory-only one too) went to every phone as it was written,
        unasked. No takes the story off the phones, and the scene begins."""
        session = self.session
        story_id = session.story.id
        if (
            not self.phone_shared(story_id)
            or session.memory_only  # asked about when it was shared
            # As was a story with a scene in it. By its scenes alone: a story
            # on private models was asked about for those when it was shared
            # (`_holds_private`), and its first scene is still its first.
            or any(span.status != "discarded" for span in session.story.private_spans)
        ):
            return True
        from sealedlore.gui.phone_dialog import PHONE_KEEPS

        answer = QMessageBox.question(
            self,
            self._say("A private scene, on your phones too?"),
            self._say(
                "This story is shared with your phones, so the private scene would be shown "
                "there as well."
            )
            + f"\n\n{PHONE_KEEPS}\n\n"
            + self._say(
                "Keep sharing the story with your phones? No takes it off them before the "
                "scene begins (it can be shared again afterwards)."
            ),
            QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
            # Enter on it shares nothing.
            QMessageBox.No,
        )
        if answer == QMessageBox.No:
            self.phone_share(story_id, False)
            self.statusBar().showMessage(
                self._say("The story is off your phones until you share it again."), 10000
            )
        return answer in (QMessageBox.Yes, QMessageBox.No)

    def begin_private(self) -> None:
        if self.session is None or self._busy or self.session.in_private:
            return
        settings = self._private_settings()
        if settings is None:
            QMessageBox.information(
                self,
                "No private model",
                "Set up a private model first: Settings → Private (a local server such as "
                "Ollama, or a NanoGPT model; TEE models are checked for you).",
            )
            return
        if not self._phones_may_have_scene():
            self._sync_private_ui()  # not begun: the button says so again
            return
        keep = self.composer.keep_choice()
        # A choice the author made, remembered; not one a memory chat made for them.
        if keep != self.config.private_keep and not self.composer.keep_fixed:
            self.config.private_keep = keep
            self._save_config()
        provider = self._make_private_provider(settings)
        # What was typed on the pages a moment ago is the story's, kept
        # before a scene that may never reach the disk.
        self._flush_edits()
        self.session.enter_private(
            keep=keep, provider=provider, model=settings.model, base_url=settings.base_url
        )
        self._draft_at_scene = self.composer.draft()
        self._tee_state = ""
        fit = self.session.private_fit(self._current_turn("(checking the fit)"))
        self.session.last_prompt = None
        self._sync_private_ui()
        self._update_controls()
        # Told as it begins: nothing else says so until the scene's first job.
        self._phone_scene_changed()
        if not fit.fits:
            dialog = FitDialog(fit, self.session.model, self, chat=self.in_chat)
            dialog.exec()
            choice = dialog.choice
            dialog.deleteLater()
            if choice == FitDialog.CANCEL:
                self.session.discard_private()
                self._sync_private_ui()
                self._update_controls()
                self._phone_scene_changed()
                return
            if choice == FitDialog.SUMMARISE:
                self._start_handoff()
        self.statusBar().showMessage(
            f"Private: your messages go to {settings.model} only, and the chat's own model "
            "sees none of them. End it with the same button."
            if self.in_chat
            else f"Private scene: turns go to {settings.model} only; the scene card and the "
            "plot are frozen until it ends. End it with the same button.",
            10000,
        )
        self._attest_or_say_not(settings)
        self._explain_private_pause()

    def _explain_private_pause(self) -> None:
        """Once, until the author says not to: what a scene pauses, and how to
        get it back."""
        if self.config.private_intro_seen:
            return
        box = QMessageBox(
            QMessageBox.Information,
            self._say("Private scene"),
            self._paused_text(),
            QMessageBox.Ok,
            self,
        )
        # Parented to the box: setCheckBox doesn't take ownership in PySide6,
        # and a checkbox Python frees under a live box crashes the app.
        again = QCheckBox("Don't show this again", box)
        box.setCheckBox(again)
        box.exec()
        seen = again.isChecked()
        box.deleteLater()
        if seen:
            self.config.private_intro_seen = True
            self._save_config()

    def _settings_paused(self) -> bool:
        """Settings during a scene: say why not, rather than grey it out unexplained."""
        if not self.in_private:
            return False
        QMessageBox.information(self, "Settings are paused", self._paused_text())
        return True

    def _start_handoff(self) -> None:
        session = self.session
        said = self._say

        def job():
            session.write_handoff()
            yield SessionNotice(said("The story so far is condensed for the private model."))

        self._start(
            job,
            streaming=False,
            busy_text=said(
                f"{session.model} is condensing the story so far for the private model…"
            ),
            provider=session.provider,
            job="Condensing the story",
        )

    def _start_attestation(self, settings: ProviderConfig) -> None:
        """Attest a TEE model in the background: the open private scene's, or,
        with no scene open, a TEE chat's (window_chat). An end-to-end
        encrypted model is attested by the provider that seals to it."""
        span = self.session.open_span
        span_id = span.id if span is not None else None
        result: list = []
        failure: list[str] = []
        retired: list[ModelRetired] = []
        tee: TeeClient | None = None
        self._tee_settings = settings
        self._retired_model = None
        if privacy_for(settings.model, settings).sealed:
            # The sealing provider attests before it sends anything itself.
            self.session.tee_block = None
            sealed = (
                self.session.private_provider if span is not None else self._sealed_chat_provider()
            )
            if not isinstance(sealed, (SealedEhbpProvider, ChutesE2EEProvider)):
                return  # a test's stand-in

            # On a client of its own, what it proves shared with the scene's: a
            # Stop pressed for a turn meanwhile isn't this check's, and was
            # said as an enclave that couldn't be attested.
            checking = sealed.detached()

            def attest():
                # Tinfoil's router is the enclave whatever the model, so a
                # model its service no longer offers would attest: ask its
                # list first. Chutes attests the model's own instances.
                try:
                    checking.check_offered(settings.model)
                    return checking.attest(settings.model)
                finally:
                    checking.close()
        else:
            # A key saved for another place than this address goes nowhere:
            # the attestation refuses, saying why (`ProviderConfig.sendable`).
            sent = settings.sendable()
            tee = TeeClient(sent.base_url, sent.api_key, settings.model)

            def attest():
                if sent.key_withheld:
                    raise ProviderError(sent.key_withheld)
                return tee.attest()

            # Nothing reaches the model until this comes back and holds.
            self.session.tee_block = f"{settings.model}'s enclave is still being attested"

        def job() -> None:
            try:
                result.append(attest())
            except (ModelRetired, NotOffered) as exc:
                retired.append(exc)
            except Exception as exc:  # shown, never fatal
                failure.append(failure_words(exc))

        # Its own story and thread go with the result: another TEE chat opened
        # meanwhile took A's attestation as its own, and a finishing thread
        # cleared the newer one's references (the mode audit, Oct 29 2026).
        session = self.session
        made: list = []
        # On a daemon thread nobody waits for (gui/workers.py): an
        # attestation can't be cancelled, and quitting waited up to 35
        # seconds for each one still running.
        thread = run_detached(
            self,
            job,
            lambda _result, _error: self._on_attested(
                span_id, tee, result, failure, retired, session=session, thread=made[0]
            ),
            name="tee-attest",
        )
        made.append(thread)
        self._tee_thread = thread
        self._attesting.append(thread)
        self._tee_state = "checking…"
        self._refresh_model_button()

    def _on_attested(
        self,
        span_id: str | None,
        tee: TeeClient | None,
        result: list,
        failure: list,
        retired: list | None = None,
        *,
        session=None,
        thread: BackgroundThread | None = None,
    ) -> None:
        if thread in self._attesting:
            self._attesting.remove(thread)
        if thread is not None and self._tee_thread is not thread:
            # Another has been asked for since, or none is needed: the chat was
            # moved to another model. This one's answer says nothing of that
            # model, and taken as its own it opened a refused enclave.
            if tee is not None:
                tee.close()
            return
        self._tee_thread = None
        if session is not None and self.session is not session:
            if tee is not None:
                tee.close()
            return  # for a story no longer open
        span = self.session.open_span if self.session is not None else None
        for_chat = span_id is None
        if (
            (self.session is None or not self.session.tee_chat)
            if for_chat
            else (span is None or span.id != span_id)
        ):
            if tee is not None:
                tee.close()
            return
        if retired:
            self._on_model_retired(retired[0].model, for_chat, retired[0].offered)
            return
        attestation = result[0] if result else None
        if attestation is not None:
            if for_chat:
                self.session.story.chat_attestation = attestation
                # Attested: the chat is recorded as private as it proved.
                self.session.settle_chat_privacy()
            else:
                span.attestation = attestation
            if tee is not None:
                # Checks each reply's signature; a provider that signs none
                # (Chutes) marks them "signature unavailable".
                self.session.private_tee = tee
            if self._busy:
                pass  # the job in flight saves it
            elif self._story_in_use():
                # A dialog's thread is writing a prompt from it: saved after.
                self._wait_for_story(self.session, "save")
            else:
                self.session.save()
        verified = attestation is not None and attestation.verified
        if tee is None:
            self._on_encryption_attested(attestation if verified else None, failure, for_chat)
            return
        if not verified:
            # Refused (providers/tee.TeeClient.attest): forged, revoked, for
            # another nonce, a debug enclave, or no attestation at all.
            reason = "; ".join(failure) or "the enclave's attestation didn't hold"
            self.session.tee_block = f"The attestation was refused: {reason}"
            self._tee_state = "⚠ refused"
            self._refresh_model_button()
            self._once_no_dialog_is_open(lambda: self._offer_reattest(reason, for_chat))
            return
        self.session.tee_block = None
        self._tee_state = self._attested_state(attestation)
        self._refresh_model_button()
        # What was attested, not only that something was: "Each reply is
        # checked" was said of a provider that signs none (Chutes).
        self.statusBar().showMessage(
            f"TEE {self._attested_state(attestation)}. "
            + (what_was_attested(attestation) or attestation.detail),
            15000,
        )

    def _once_no_dialog_is_open(self, offer: Callable[[], object]) -> None:
        """What an attestation found, offered (`offer`) once no other dialog
        is up. Its box can close the chat or end the scene: over Setup or
        Draw a picture… it closed the story they were open on, and saving them
        raised. Nothing is sent meanwhile (`tee_block`), and it is offered only
        while that is still why.

        A dialog just accepted is no longer up, but what opened it has yet to
        go on (Setup's Save): the loop it ran in still counts, above the
        application's own."""
        session, block = self.session, self.session.tee_block
        self._block_said = None

        def when_free() -> None:
            if self.session is not session or session.tee_block != block:
                return  # closed, moved to another model, or being checked again
            if block and self._block_said == block:
                return  # said since, by a message the author tried to send
            up = QApplication.activeModalWidget() is not None
            if up or QThread.currentThread().loopLevel() > 1:
                QTimer.singleShot(DIALOG_OPEN_POLL_MS, self, when_free)
                return
            offer()

        when_free()

    @staticmethod
    def _attested_state(attestation) -> str:
        """The model button's word for an attestation that held: what was
        attested (RedPill's gateway, or each instance), and what fell short."""
        shortfalls = ", ".join(attestation.shortfalls)
        what = "gateway attested" if attestation.attested == "gateway" else "attested"
        state = f"{what} (⚠ partial: {shortfalls})" if shortfalls else what
        if attestation.instances > 1:
            state += f", {attestation.instances} instances"
        return state

    def _take_reattestation(self) -> None:
        """After a job, or a dialog's: the session attests a TEE/ model again
        on its own before a request once its attestation is old (engine
        `_tee_guard`), and the model button says what that found, as after the
        first. A refusal is the job's failure to say; the next send offers Try
        again (`_tee_allows_send`)."""
        session = self.session
        found = session.take_reattestation() if session is not None else None
        if found is None:
            return
        kind, value = found
        # Timed out, or out of reach: not the enclave's refusal, and not said as one.
        failed = {"refused": "⚠ refused", "timed out": "⚠ timed out", "out of reach": "⚠ unchecked"}
        self._tee_state = failed.get(kind) or self._attested_state(value)
        self._refresh_model_button()

    def _say_tee_failures(self) -> None:
        """After a job, or a dialog's: a reply of the attested TEE/ model that
        failed its check where nothing shows a mark (a chapter, a condensed
        part, a picture's prompt) is said, once (engine `_watch_tee`)."""
        said = self.session.take_tee_notices() if self.session is not None else []
        if said:
            self.statusBar().showMessage(" ".join(dict.fromkeys(said)), 20000)

    def _offer_reattest(self, reason: str, for_chat: bool) -> None:
        """A refused enclave: nothing is sent to it. Try again, leave, or stay."""
        self._block_said = self.session.tee_block
        box = QMessageBox(
            QMessageBox.Warning,
            "Enclave refused",
            f"The {'model' if for_chat else 'private model'}'s enclave can't be trusted: "
            f"{reason}.\n\nNothing will be sent to it.",
            QMessageBox.NoButton,
            self,
        )
        again = box.addButton("Try again", QMessageBox.AcceptRole)
        leave = box.addButton(
            "Close the chat" if for_chat else "End the scene", QMessageBox.DestructiveRole
        )
        box.addButton("Keep it open", QMessageBox.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        box.deleteLater()
        if clicked is again and getattr(self, "_tee_settings", None) is not None:
            self._start_attestation(self._tee_settings)
        elif clicked is leave and not self._busy:
            if for_chat:
                # As File → Close story: a memory-only chat asks first, since
                # closing loses it (it used to go without the question here).
                self.close_story()
            else:
                self.end_private()

    def _tee_allows_send(self, *, ending: bool = False) -> bool:
        """Before anything is sent to a TEE/ model: wait out its attestation,
        and say so when it was refused (the session refuses regardless).
        `ending`: the scene's summary is what would be sent."""
        held = self.session.privacy_held() if self.session is not None else None
        if held:
            self._say_privacy_held(held, for_chat=self.session.open_span is None, ending=ending)
            return False
        block = self.session.tee_block if self.session is not None else None
        if not block:
            return True
        if self._tee_thread is not None or self.session.tee_attesting:
            self.statusBar().showMessage(
                "Waiting for the enclave's attestation: send again in a moment.", 6000
            )
            return False
        for_chat = self.session.open_span is None
        if self._retired_model:
            self._say_model_retired(self._retired_model, for_chat, ending=ending)
        else:
            self._offer_reattest(block, for_chat=for_chat)
        return False

    def _say_privacy_held(self, reason: str, *, for_chat: bool, ending: bool = False) -> None:
        """A chat or a scene recorded as more private than where its model
        would go now (`StorySession.privacy_held`): nothing goes, and the way
        out is said. A scene offers what a retired model's does: another model
        as private (Settings → Private's, when it is), or to end it. A scene
        as private where it would go now, but on another server than the one
        it began on, is asked about instead (`_ask_scene_moved`)."""
        self._tee_state = "⚠ held back"
        self._refresh_model_button()
        if for_chat:
            QMessageBox.warning(self, "Not sent: the chat's endpoint changed", reason)
            return
        session = self.session
        span = session.open_span
        places = session.scene_moved()
        if places is not None:
            self._ask_scene_moved(places, ending=ending)
            return
        written = bool(session.span_nodes(span))
        summarise = ending and written
        settings = self._private_settings()
        judge = session.scene_move_judge()
        offered = [settings.model] if settings is not None and settings.model else []
        choices = [
            model
            for model in offered
            if model != span.model and move_refusal(span.model, model, privacy=judge) is None
        ]
        box = QMessageBox(
            QMessageBox.Warning,
            self._say("Not sent: the private scene's endpoint changed"),
            self._say(reason),
            QMessageBox.NoButton,
            self,
        )
        another = (
            box.addButton(
                "Summarise with another model…" if summarise else "Use another model…",
                QMessageBox.AcceptRole,
            )
            if choices
            else None
        )
        leave = box.addButton(
            "End without a summary…" if written else self._say("End the scene"),
            QMessageBox.DestructiveRole,
        )
        box.setDefaultButton(box.addButton("Keep it open", QMessageBox.RejectRole))
        box.exec()
        clicked = box.clickedButton()
        box.deleteLater()
        if self._busy:
            return
        if another is not None and clicked is another:
            self._choose_scene_model(span.model, choices, summarise=summarise)
        elif clicked is leave:
            self._end_without_model()

    def _ask_scene_moved(self, places: tuple[str, str], *, ending: bool = False) -> None:
        """The open scene's messages would go to another server than the one
        it began on (`StorySession.scene_moved`: Settings → Private was
        changed while the story was closed in the scene): nothing goes there
        until the author says so, here. A scene begun on a server on this
        computer used to go, whole, wherever Settings → Private pointed when
        the story was next opened. Yes is recorded on the scene, so it is
        asked once; the other ways out send nothing: end the scene with no
        summary (its summary would be written there), or keep it open and
        set Settings → Private back. `ending`: the author was ending it."""
        session = self.session
        span = session.open_span
        began, now = places
        written = bool(session.span_nodes(span))
        summarise = ending and written
        settings = self._private_settings()
        there = now or NO_PLACE
        box = QMessageBox(
            QMessageBox.Warning,
            self._say("Not sent: the private scene's server changed"),
            self._say(
                f"This private scene began on {began or UNRECORDED_PLACE}. Settings → Private "
                f"now points at {there}, so nothing has been sent there.\n\n"
                f"Carry the scene on at {there}? "
                + (
                    "Its summary would be written there, from everything written in the scene."
                    if summarise
                    else "Everything written in it so far goes there with your next message."
                    if written
                    else "What you write in it from now on goes there."
                )
                + "\n\nTo go on with it where it began instead, keep it open, close the "
                "story, set Settings → Private back, and open the story again."
            ),
            QMessageBox.NoButton,
            self,
        )
        # The places are addresses from Settings and the story's file: never HTML.
        box.setTextFormat(Qt.PlainText)
        carry = (
            box.addButton("Carry it on there", QMessageBox.AcceptRole)
            if now and settings is not None
            else None
        )
        leave = box.addButton(
            "End without a summary…" if written else self._say("End the scene"),
            QMessageBox.DestructiveRole,
        )
        # Enter on a box that sends the scene somewhere new must not do it.
        box.setDefaultButton(box.addButton("Keep it open", QMessageBox.RejectRole))
        box.exec()
        clicked = box.clickedButton()
        box.deleteLater()
        if self._busy or self.session is not session or session.open_span is not span:
            return
        if clicked is leave:
            self._end_without_model()
            return
        if carry is None or clicked is not carry:
            return
        # The scene's own model, as when it is resumed: every request names it.
        settings = settings.model_copy(update={"model": span.model})
        session.carry_scene_on(self._make_private_provider(settings))
        self._tee_state = ""
        self._sync_private_ui()
        self.statusBar().showMessage(
            self._say(f"The private scene goes on at {there}, on {span.model}."), 10000
        )
        self._attest_or_say_not(settings)
        if summarise and not session.tee_block:
            self.end_private()  # the author was ending the scene

    def _on_model_retired(self, model: str, for_chat: bool, offered: list[str]) -> None:
        """nano-gpt has retired the private/ model: nothing can be sent to it
        (its preflight would refuse it), so say so and where to choose another."""
        self._retired_model = model
        self._offered_instead = list(offered)
        self._summarise_after_attest = False
        self.session.tee_block = f"{model} is no longer offered by {self._sealed_by()}"
        self._tee_state = "⚠ no longer offered"
        self._refresh_model_button()
        self._once_no_dialog_is_open(lambda: self._say_model_retired(model, for_chat))

    def _say_model_retired(self, model: str, for_chat: bool, *, ending: bool = False) -> None:
        self._block_said = self.session.tee_block
        if for_chat:
            QMessageBox.warning(
                self,
                "Model no longer available",
                f"{model} is no longer offered by {self._sealed_by()}, so nothing can "
                "be sent to it.\n\nChoose another end-to-end encrypted model with the model "
                "button below the message box.",
            )
            return
        session = self.session
        written = bool(session.span_nodes(session.open_span))
        summarise = ending and written
        choices = self._scene_model_choices(model)
        if not choices:
            then = "End the private scene" + (" without a summary" if written else "")
            by = self._sealed_by()
            offers = "NanoGPT offers" if by == SERVICE_NAMES[NANOGPT_PRIVATE] else f"{by} offers"
            text = (
                f"{then}; {offers} no other end-to-end encrypted model to carry it "
                "on. Choose another for new scenes under Settings → Private."
            )
        elif summarise:
            text = (
                "Choose another end-to-end encrypted model to write the scene's summary, "
                "or end it without one. New scenes use the model under Settings → Private."
            )
        else:
            text = (
                "Carry the scene on with another end-to-end encrypted model (it also writes "
                "the summary when the scene ends), or end it. New scenes use the model "
                "under Settings → Private."
            )
        box = QMessageBox(
            QMessageBox.Warning,
            "Model no longer available",
            self._say(
                f"{model} is no longer offered by {self._sealed_by()}, so nothing can be "
                f"sent to it.\n\n{text}"
            ),
            QMessageBox.NoButton,
            self,
        )
        another = (
            box.addButton(
                "Summarise with another model…" if summarise else "Use another model…",
                QMessageBox.AcceptRole,
            )
            if choices
            else None
        )
        leave = box.addButton(
            "End without a summary…" if written else self._say("End the scene"),
            QMessageBox.DestructiveRole,
        )
        box.addButton("Keep it open", QMessageBox.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        box.deleteLater()
        if self._busy:
            return
        if another is not None and clicked is another:
            self._choose_scene_model(model, choices, summarise=summarise)
        elif clicked is leave:
            self._end_without_model()

    def _scene_model_choices(self, retired: str) -> list[str]:
        """The models nano-gpt still offers that the open scene may move to:
        as private as its own (`move_refusal`), from the list the retired
        check read (public, no key; nothing more is fetched in a scene)."""
        span = self.session.open_span if self.session is not None else None
        if span is None:
            return []
        judge = self.session.scene_move_judge()
        return [
            model
            for model in self._offered_instead
            if model != retired and move_refusal(span.model, model, privacy=judge) is None
        ]

    def _choose_scene_model(self, retired: str, choices: list[str], *, summarise: bool) -> None:
        """Move the scene to a model the author picks, attest it, and, when
        the author was ending the scene, have it write the summary."""
        session = self.session
        model, ok = QInputDialog.getItem(
            self,
            "Another private model",
            self._say(
                f"Instead of {literal(retired)}, the private scene's messages go to:"
                + ("\n(it writes the scene's summary)" if summarise else "")
            ),
            choices,
            0,
            False,
        )
        if not ok or not model or self._busy or session is None or not session.in_private:
            return
        # The scene's own endpoint and key, not whatever Settings says now.
        base = getattr(session.private_provider, "config", None) or self._private_settings()
        if base is None:
            return
        settings = base.model_copy(update={"model": model})
        session.switch_private_model(provider=self._make_private_provider(settings), model=model)
        self._retired_model = None
        self._tee_state = ""
        self._summarise_after_attest = summarise
        self._sync_private_ui()
        self.statusBar().showMessage(
            self._say(
                f"The private scene is now on {model}"
                + (": its summary follows once it is attested." if summarise else ".")
            ),
            10000,
        )
        self._attest_or_say_not(settings)

    def _end_without_model(self) -> None:
        """End a scene whose model is gone: there's no one to write its
        summary, so a scene with messages ends without one (asked first)."""
        session = self.session
        if session is None or not session.in_private:
            return
        if session.span_nodes(session.open_span):
            self._confirm_discard_private()
            return
        session.discard_private()
        self._after_private_ended(self._say("The private scene ended; nothing was written in it."))

    def _on_encryption_attested(self, attestation, failure: list[str], for_chat: bool) -> None:
        """An end-to-end encrypted model's attestation: nothing is sealed to
        it until one succeeds, so a failure costs nothing but the next try."""
        summarise, self._summarise_after_attest = self._summarise_after_attest, False
        if attestation is not None:
            older = "  ⚠ older release" if attestation.latest_release else ""
            if attestation.service == CHUTES:
                self._tee_state = "🔐 E2EE · Chutes ⚠ partial"
                said = (
                    "Partial privacy. End-to-end encrypted through Chutes: "
                    f"{attestation.instances} attested instance(s); the workload holding the "
                    "key is Chutes' signed program, not measured. Chutes sees the account, "
                    "the model, timing, sizes and cost; the instance's operator, ciphertext."
                )
            elif attestation.service == TINFOIL:
                # Which sealing the key takes, on the button itself.
                suite = SUITE_LABELS.get(attestation.sealing, "")
                self._tee_state = f"🔐 E2EE · Tinfoil{suite}{older}"
                said = (
                    "Highest privacy. End-to-end encrypted through Tinfoil: "
                    f"{attestation.detail}. Tinfoil sees the account, the model, timing, "
                    "sizes and cost, never the text."
                )
            else:
                self._tee_state = f"end-to-end encrypted{older}"
                said = (
                    f"Highest privacy. End-to-end encrypted: {attestation.detail}. NanoGPT "
                    "relays ciphertext; it sees the account, the model, timing, sizes and "
                    "usage."
                )
            self._refresh_model_button()
            self.statusBar().showMessage(said, 15000)
            if summarise and not for_chat and not self._busy:
                # The author was ending the scene. Not under Draw a picture…,
                # say: what was typed there for the scene went to the story's
                # own model once the scene had ended below it.
                self._once_no_dialog_is_open(self.end_private)
            return
        self._tee_state = "⚠ not attested"
        self._refresh_model_button()
        detail = "; ".join(failure)
        QMessageBox.warning(
            self,
            "Enclave not attested",
            f"The {'model' if for_chat else 'private model'}'s enclave couldn't be attested"
            f"{': ' + detail if detail else ''}.\n\nNothing is sent to it until it is: each "
            "message tries again first, and says why if it still can't.",
        )

    # --- ending ----------------------------------------------------------------

    def end_private(self) -> None:
        session = self.session
        if session is None or self._busy or not session.in_private:
            return
        span = session.open_span
        if not session.span_nodes(span):
            session.discard_private()
            self._after_private_ended(
                self._say("The private scene ended; nothing was written in it.")
            )
            return
        if not self._tee_allows_send(ending=True):
            return  # the summary would go to a model not yet (or never) attested
        if session.private_provider is None:
            answer = QMessageBox.question(
                self,
                "No private model",
                self._say(
                    "There's no private model to write the summary (Settings → Private). "
                    "Discard the private scene instead? Nothing from it goes back into the "
                    "story."
                ),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer == QMessageBox.Yes:
                session.discard_private()
                self._after_private_ended(self._say("The private scene was discarded."))
            return
        self._pending_private_summary = None
        self._summarising = True

        @as_job
        def job():
            self._pending_private_summary = session.summarise_private()

        self._start(
            job,
            streaming=False,
            busy_text=self._say(
                f"{span.model} is summarising the private scene… (Stop to end it "
                "without a summary or keep playing)"
            ),
            job="Summary",
        )

    def _offer_private_summary(self) -> None:
        """After the summary job: the author approves, edits, retries or discards."""
        summary, self._pending_private_summary = self._pending_private_summary, None
        asked, self._summarising = self._summarising, False
        if self.session is None or not self.session.in_private:
            return
        if summary is None:
            if asked:
                # Stopped, or failed: never a dead end, and why it failed is
                # said in the box itself. It came after the box, and a Try
                # again started a job that cleared it unsaid.
                failed, self._failed = self._failed, None
                self._offer_no_summary(failed)
            return
        notes = {
            "failed": (
                "This summary doesn't match its record: not signed by the attested key, not "
                "the text that was signed, or its receipt doesn't hold."
            ),
            "signed": (
                "This summary's record was signed by the attested key, but its text "
                "couldn't be compared with the record."
            ),
            "unchecked": (
                "⚠ This summary isn't verified: no signed record of it could be read, or its "
                "record came with no receipt this app could check, or NanoGPT changed it and "
                "this app couldn't tell what was changed. So nothing shows that the attested "
                "enclave wrote it as it is for this scene."
            ),
        }
        dialog = PrivateSummaryDialog(
            summary,
            self,
            note=notes.get(self.session.open_span.summary_tee or ""),
            chat=self.in_chat,
        )
        exclude_from_capture(dialog, True)  # a window of its own
        dialog.exec()
        choice, text = dialog.choice, dialog.text()
        # Read, then freed: kept as the window's child, each held the scene's
        # summary (a memory-only scene's included) for as long as the window.
        dialog.deleteLater()
        session = self.session
        if choice == PrivateSummaryDialog.APPROVE:

            def drop_once_in() -> None:
                # The scene's draft goes with it once the summary is in: if
                # adding it failed, the scene is still open, and so is what
                # was typed in it.
                if self.session is session and not session.in_private:
                    self._drop_scene_draft()

            self._after_job = drop_once_in
            self._start(
                lambda: session.close_private(text),
                streaming=False,
                busy_text="Adding the summary to the chat…"
                if self.in_chat
                else "Adding the summary; the scene and the clock catch up from it…",
                provider=session.provider,
                job="Adding the summary",
            )
        elif choice == PrivateSummaryDialog.AGAIN:
            self.end_private()
        elif choice == PrivateSummaryDialog.DISCARD:
            self._confirm_discard_private()

    def _confirm_discard_private(self) -> None:
        session = self.session
        answer = QMessageBox.question(
            self,
            self._say("Discard the private scene"),
            self._say(
                "End the scene with nothing carried over? The story goes on from where it began."
            )
            + (
                " Its messages are kept on disk as a side branch no model is sent."
                if session.open_span.keep == "disk"
                else " Its messages are gone."
            ),
            QMessageBox.Yes | QMessageBox.No,
            # Enter on a box that loses the scene must not do it.
            QMessageBox.No,
        )
        if answer == QMessageBox.Yes:
            session.discard_private()
            self._after_private_ended(self._say("The private scene was discarded."))

    def _offer_no_summary(self, failed: str | None = None) -> None:
        """The summary was stopped or failed (`failed`: why). Before, nothing
        was said and the only way out was another summary: stop that too and
        the author was stuck in the scene until they quit the app."""
        choice = self._ask_no_summary(failed)
        if choice == "again":
            self.end_private()
        elif choice == "discard":
            self._confirm_discard_private()

    def _ask_no_summary(self, failed: str | None = None) -> str:
        """ "again", "discard" or "keep"."""
        box = QMessageBox(
            QMessageBox.Question,
            "No summary",
            self._say("The private scene wasn't summarised")
            + (f": {failed}" if failed else ".")
            + "\n\n"
            + self._say(
                "Ask again, end the scene without a summary (nothing from it goes back "
                "into the story), or keep playing."
            ),
            QMessageBox.NoButton,
            self,
        )
        # The reason can carry the endpoint's own words: never read as HTML.
        box.setTextFormat(Qt.PlainText)
        again = box.addButton("Try again", QMessageBox.AcceptRole)
        discard = box.addButton("End without a summary…", QMessageBox.DestructiveRole)
        box.addButton(self._say("Keep playing"), QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is again:
            return "again"
        return "discard" if box.clickedButton() is discard else "keep"

    def _drop_scene_draft(self) -> None:
        """What was typed in the box during the private scene just ended goes
        with it: kept, the next Send took it to the story's model, and from a
        memory-only scene a story opened again put it back (the leak rule). A
        draft from before the scene, left as it was, stays. So do the choices
        offered over the box: written by the scene's model from the scene,
        they stayed there after it, and a click and Send took its words to
        the story's model and, from a memory-only scene, to the disk."""
        self.composer.choices.clear()
        before, self._draft_at_scene = self._draft_at_scene, None
        if before is not None and self.composer.draft() == before:
            return
        self.composer.set_draft("", None)
        if self.session is not None:
            self._drafts.pop(self.session.story.id, None)

    def _after_private_ended(self, message: str) -> None:
        self._drop_scene_draft()
        self._tee_state = ""
        self._retired_model = None
        if self.session is not None:
            self.session.tee_block = None
        self._sync_private_ui()
        self.reload_transcript()
        self.refresh_summaries()
        self._refresh_scene_panel()
        self._refresh_composer()
        self._reassemble_inspector()
        self._update_controls()
        self.statusBar().showMessage(message, 8000)

    # --- opening and closing --------------------------------------------------------

    def _resume_private(self) -> None:
        """A story opened in the middle of a scene kept on disk."""
        session = self.session
        if session is None:
            return
        # Whatever the box holds for it was typed in the scene, or may have been.
        self._draft_at_scene = None
        # The story left's state isn't this scene's.
        self._tee_state = ""
        if session.private_notice:
            self.statusBar().showMessage(session.private_notice, 15000)
            session.private_notice = None
            session.save()
        span = session.open_span
        if span is None:
            self._sync_private_ui()
            return
        settings = self._private_settings()
        if settings is not None:
            # The scene's own model: every request names it (span.model), so it
            # is what must be attested and still offered, whatever Settings →
            # Private names for new scenes now.
            settings = settings.model_copy(update={"model": span.model})
            session.resume_private(self._make_private_provider(settings))
            held = session.privacy_held()
            if held:
                # Begun more private than Settings → Private is now: nothing goes.
                self._sync_private_ui()
                self._say_privacy_held(held, for_chat=False)
                return
            self._attest_or_say_not(settings)
        else:
            self.statusBar().showMessage(
                self._say(
                    "This story is in a private scene, but no private model is set up "
                    "(Settings → Private). End the scene to discard it."
                ),
                15000,
            )
        self._sync_private_ui()

    def _private_allows_close(self) -> bool:
        """Closing, or leaving the story (New, Import, Duplicate), in the
        middle of a memory-only scene loses it: ask. Yes discards the scene.
        A chat kept in memory only asks the same (window_chat). A message's
        edit still open is asked about first, whatever the story, and what
        couldn't be saved of it last (window_saves). Nothing is
        let go until every question is answered: a Cancel at the second
        question used to find the edit already gone."""
        if not self._private_may_close() or not self._may_leave_unsaved():
            return False
        self._discard_edits(leaving=True)
        self._discard_memory_scene()
        return True

    def _private_may_close(self) -> bool:
        """`_private_allows_close`'s questions, with nothing let go: closing the
        window during a job asks them before the job is stopped, and the
        scene is discarded only once the job is done (closeEvent)."""
        if not self._edit_allows_leave(discard=False, leaving=True):
            return False
        session = self.session
        if session is not None and session.memory_only:
            return self._chat_allows_close()
        if session is None or not session.in_private or session.open_span.keep != "memory":
            return True
        answer = QMessageBox.question(
            self,
            self._say("Private scene still open"),
            self._say(
                "This private scene is held in memory only: closing now loses it, and "
                "nothing from it goes back into the story.\n\nTo keep a summary, press "
                "Cancel and end the scene first. Close anyway?"
            ),
            QMessageBox.Yes | QMessageBox.Cancel,
            # Enter on a box that loses the scene must not do it.
            QMessageBox.Cancel,
        )
        return answer == QMessageBox.Yes

    def _discard_memory_scene(self) -> None:
        """A memory-only scene the author agreed to lose (`_private_may_close`),
        and what was typed in it."""
        session = self.session
        span = session.open_span if session is not None else None
        if span is not None and span.keep == "memory" and not session.memory_only:
            session.discard_private()
            self._drop_scene_draft()
