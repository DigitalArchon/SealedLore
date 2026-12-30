"""Provider, generation and context settings.

Tabbed because the parts have different lifetimes: the provider and its key
live in the app config, generation parameters and the context budget belong to
the story, and the archival knobs sit across both.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable, Collection
from pathlib import Path
from typing import Any, NamedTuple
from urllib.parse import urlparse

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from sealedlore.engine.attestation_check import testable
from sealedlore.engine.image_variants import family_id, picture_support
from sealedlore.engine.model_profiles import PRIVATE, Profile, built_in_profiles, from_saved
from sealedlore.engine.model_profiles import renamed as renamed_profiles
from sealedlore.engine.portraits import portrait_size
from sealedlore.engine.reasoning import (
    LEVEL_LABELS,
    CallKind,
    default_note,
    reasoning_for,
    reasons_unasked,
)
from sealedlore.engine.reasoning import describe as describe_reasoning
from sealedlore.engine.routing import describe, routable, route_body
from sealedlore.engine.speed_test import Role, SpeedTarget, plan_targets
from sealedlore.gui.attest_check import AttestationButton
from sealedlore.gui.builtin_embeddings import BuiltinModelRow
from sealedlore.gui.fields import FormScroll
from sealedlore.gui.image_jobs import ImageCatalog
from sealedlore.gui.image_picker import pick_image_model
from sealedlore.gui.model_picker import (
    Browse,
    ModelCatalog,
    ModelField,
    pick_model,
    pick_model_and_route,
)
from sealedlore.gui.own_image_server import OwnImageServer, found_words, typed_words
from sealedlore.gui.phone_dialog import PHONE_KEEPS
from sealedlore.gui.plain_text import plain_tip
from sealedlore.gui.profile_row import ProfileRow
from sealedlore.gui.settings_pages import Fold, SettingsPages
from sealedlore.gui.sizing import entered, size_to_screen
from sealedlore.gui.speed_test import SpeedTestDialog
from sealedlore.gui.video_jobs import VideoCatalog
from sealedlore.gui.workers import run_detached
from sealedlore.models.config import (
    CHAT_API_LABELS,
    CHUTES_ANTHROPIC_URL,
    CHUTES_BASE_URL,
    DEFAULT_BASE_URL,
    DEFAULT_EMBEDDING_MODEL,
    DEFAULT_STORY_MODEL,
    ENDPOINT_SEPARATOR,
    KITANI_BASE_URL,
    KITANI_FREE_BUDGET,
    LOCAL_IMAGE_ADDRESSES,
    LOCAL_IMAGE_APIS,
    MEDIA_API_LABELS,
    RECOMMENDED_IMAGE_MODELS,
    RECOMMENDED_TEXT_MODELS,
    SEALED_APIS,
    SERVICE_LABELS,
    SERVICE_MODELS,
    TINFOIL_BASE_URL,
    Config,
    EmbeddingProviderConfig,
    KeyHolder,
    KeyMove,
    MediaEndpoint,
    ProviderConfig,
    _same_host,
    address_unread,
    chat_api,
    credentials,
    endpoint_service,
    in_the_clear,
    is_loopback_host,
    key_origin,
    key_problem,
    on_chutes,
    on_nanogpt,
    qualify,
    rebind_keys,
    recommended_model,
    recommended_models,
    recommended_reference,
    recommended_side_ids,
    recommended_story_model,
    require_https,
    sealed_service,
    shown,
    split_model,
    without_password,
)
from sealedlore.models.generation import (
    REASONING_LEVELS,
    GenerationParams,
    ReasoningConfig,
    ReasoningLevel,
)
from sealedlore.models.route import ModelRoute
from sealedlore.models.story import Story
from sealedlore.phone.torrc import find_tor
from sealedlore.providers import make_chat_provider
from sealedlore.providers.base import ChatProvider, ProviderError, stated_count
from sealedlore.providers.chutes_provider import chutes_context
from sealedlore.providers.context_probe import detect_context
from sealedlore.providers.endpoints import EndpointsProvider, listing_key
from sealedlore.providers.images import list_own_models, parse_image_models
from sealedlore.providers.local_images import LocalSettings, ModelAsTyped, where_drawn
from sealedlore.providers.local_servers import find_local_servers
from sealedlore.providers.local_servers import found_words as local_server_words
from sealedlore.providers.privacy import (
    PRIVACY_LEVELS,
    SERVICE_NAMES,
    Privacy,
    held,
    held_back,
    held_judge,
    move_refusal,
    not_built,
    privacy_at,
    privacy_for,
    privacy_of,
)
from sealedlore.providers.tinfoil_direct import tinfoil_context
from sealedlore.storage import keychain, repository
from sealedlore.storage.paths import config_file

UNSET = -1.0
UNSET_INT = -1
# A Save's problem is looked at again this long after the last change.
RECHECK_MS = 150


def _optional_double(value: float) -> float | None:
    return None if value < 0 else value


def _optional_int(value: int) -> int | None:
    return None if value < 0 else value


def _shown_value(field: QWidget) -> object:
    """What a number or text field shows, to tell whether it was changed."""
    return field.text() if isinstance(field, QLineEdit) else field.value()


# Settings → Private, under "Name the provider behind each TEE reply"
# (providers/tee.py `served_by`): what it does, and whom it tells.
TEE_UPSTREAMS_NOTE = (
    "Most TEE models are attested as RedPill's gateway, which passes each request on to "
    "the provider that runs the model. With this on, after a TEE reply checks out the "
    "app asks RedPill which provider that was (Phala, Fortanix, NEAR AI, 0G, Tinfoil…) "
    "and shows it beside the reply. This connects to api.redpill.ai directly, not "
    "through NanoGPT, so RedPill sees this computer's internet address and that one of "
    "its models was used around then. Only the session's id is sent, never your messages "
    "or your key. It is one small download a model an hour, and never for models Chutes "
    "serves, whose records are megabytes each. What it names is RedPill's word, matched "
    "to the receipt the attested gateway signed."
)

# Settings → Lore: how a lorebook too big to send whole is chosen from.
LORE_SELECTORS = (
    ("Model picks after each passage", "picker"),
    ("Jev before each turn", "jev"),
    ("Similarity and keywords", "similarity"),
)


# The services private scenes may go to (Settings → Private → Service), each
# with its own address and key: (value, label, its address).
PRIVATE_SERVICES = (
    ("nanogpt", "NanoGPT (private/ and TEE/ models)", DEFAULT_BASE_URL),
    ("tinfoil", "Tinfoil, end-to-end encrypted (preliminary)", TINFOIL_BASE_URL),
    ("chutes", "Chutes (preliminary; its -TEE models partly private)", CHUTES_BASE_URL),
    ("other", "Another server (a local one, say)", ""),
)
PRIVATE_MODEL_HINTS = {
    "nanogpt": "e.g. private/glm-5-3, or TEE/glm-5.3-flash",
    "tinfoil": "e.g. glm-5-3 (Choose lists Tinfoil's models)",
    "chutes": "e.g. Qwen/Qwen3.8-27B-TEE (Choose lists Chutes' models, each with its privacy)",
    "other": "e.g. llama3.1:8b",
}
# Said wherever Kitani is set up: its free tier takes 32,768 input tokens a
# request, which a story's default budget (60,000) passes as it grows.
KITANI_BUDGET_NOTE = (
    "Kitani's free tier takes at most 32,768 tokens a request: give each story a context "
    f"budget of {KITANI_FREE_BUDGET:,} or less (Settings → Context, with the story open)."
)
# Under the private model, for Chutes: which of its models are private.
CHUTES_PRIVATE_NOTE = (
    "On Chutes, a -TEE model is end-to-end encrypted to an attested Chutes instance "
    "(partial privacy: the program holding its key is Chutes' signed one, not measured). "
    "Any other Chutes model isn't private: Chutes reads its text, and a scene on it is kept "
    "only from the story's model. Preliminary: first run with an account in November 2026."
)


def private_service_of(endpoint: ProviderConfig | None) -> str:
    """Which of `PRIVATE_SERVICES` a saved private endpoint is."""
    if endpoint is None:
        return "nanogpt"
    if endpoint.sealed_service() == "tinfoil":
        return "tinfoil"
    if on_chutes(endpoint.base_url):
        return "chutes"
    return "nanogpt" if on_nanogpt(endpoint.base_url) else "other"


def _note_label() -> QLabel:
    label = QLabel()
    label.setObjectName("hintLabel")
    label.setWordWrap(True)
    label.setTextFormat(Qt.PlainText)
    # No taller than its text: a page with height to spare gave these notes
    # 75 pixels for a line, and an empty one left a gap under Endpoints'
    # buttons (Nov 22 2026).
    label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
    return label


def _heading(text: str) -> QLabel:
    """A heading in a page's form, in bold (rich on purpose: labels are
    plain text otherwise, gui/plain_text.py)."""
    label = QLabel(f"<b>{text}</b>")
    label.setTextFormat(Qt.RichText)
    return label


def _scrolled(page: QWidget) -> QScrollArea:
    """A tab page that scrolls when it is taller than the dialog."""
    return FormScroll(page)


class SentPlain(NamedTuple):
    """A key that goes over plain http to another machine (`keys_in_the_clear`)."""

    page: str  # the page its address and key are on
    whose: str  # whose key, as the question names it
    address: str
    key: str

    def already_among(self, others: list[SentPlain]) -> bool:
        """The same key, and the same password written into the address,
        go to the same host in `others` (scheme, name and port, as a key is
        shared out, `_same_host`): a new path on the same machine sends them
        nowhere new."""
        return any(
            other.key == self.key
            and credentials(other.address) == credentials(self.address)
            and _same_host(other.address, self.address)
            for other in others
        )

    @property
    def line(self) -> str:
        """Its line in the question: whose, where, and a password written
        into the address said, since the address is shown without it."""
        what = ""
        if credentials(self.address):
            also = "and " if self.key.strip() else ""
            what = f" ({also}the password in its address)"
        return f"•  {self.whose}: {shown(self.address)}{what}"


def keys_in_the_clear(config: Config) -> list[SentPlain]:
    """Every key `config` would send over plain http to another machine,
    confirmed for it or not: each chat endpoint's own, then the
    embeddings', pictures', video's and private scenes', a blank key filled
    as Config fills it (the chat endpoint's, on its own host only), so a key
    taken from the chat endpoint is counted where it goes. A key kept for
    the place it was saved for, its address now another's, goes nowhere
    (`ProviderConfig.sendable`)."""
    sent = endpoint_keys([p.sendable(as_confirmed=True) for p in config.providers])
    embeddings = config.embeddings(as_confirmed=True)
    if embeddings is not None:
        sent.append(SentPlain("Lore", "Embeddings (Lore)", embeddings.base_url, embeddings.api_key))
    for page, whose, media in (
        ("Images", "Pictures (Images)", config.images(as_confirmed=True)),
        ("Video", "Video", config.videos(as_confirmed=True)),
    ):
        if media is not None:
            sent.append(SentPlain(page, whose, media.base_url, media.api_key))
    private = config.private()
    if private is not None:
        private = private.sendable(as_confirmed=True)
        sent.append(SentPlain("Private", "Private scenes", private.base_url, private.api_key))
    return _plain(sent)


def confirmed_in_clear(config: Config, entry: SentPlain) -> bool:
    """`entry`'s key, and the password in its address, were confirmed for
    plain http to that machine (`key_in_clear_for`): by the holder that has
    that key for that host, a blank one taking the chat endpoint's."""
    place = key_origin(entry.address)
    return any(
        holder.api_key == entry.key
        and _same_host(address, entry.address)
        and credentials(address) == credentials(entry.address)
        and holder.key_in_clear_for == place
        for _slot, holder, address in config.key_holders()
    )


def endpoint_keys(providers: list[ProviderConfig]) -> list[SentPlain]:
    """The chat endpoints' keys that go over plain http to another machine."""
    return _plain(
        [
            SentPlain("Endpoints", f"{p.name} (Endpoints)", p.base_url.strip(), p.api_key)
            for p in providers
        ]
    )


def typed_keys(config: Config) -> list[tuple[str, str, str]]:
    """(page, whose, key) for every key `config` would send."""
    keys = [("Endpoints", p.name or "the new endpoint", p.api_key) for p in config.providers]
    if config.embedding_provider is not None:
        keys.append(("Lore", "embeddings", config.embedding_provider.api_key))
    keys.append(("Images", "pictures", config.image_endpoint.api_key))
    keys.append(("Video", "video", config.video_endpoint.api_key))
    if config.private_provider is not None:
        keys.append(("Private", "private scenes", config.private_provider.api_key))
    return keys


def _plain(sent: list[SentPlain]) -> list[SentPlain]:
    # A password written into the address goes with every request as Basic
    # credentials, in the clear over http, key or no key: it counts as one.
    return [
        entry
        for entry in sent
        if (entry.key.strip() or credentials(entry.address)) and in_the_clear(entry.address)
    ]


# Said by a question asked before Browse…, Test speed…, Test attestation or
# Detect sends a key as typed (`SettingsDialog._may_send`).
NOTHING_SENT = "No sends nothing."

# A key's keychain slot as a question names it (an endpoint by its own name).
_KEY_SLOTS_SAID = {
    "images": "Pictures (Images)",
    "videos": "Video",
    "embeddings": "Embeddings (Lore)",
    "private": "Private scenes",
}


def _key_said(slot: str) -> str:
    return _KEY_SLOTS_SAID.get(slot, slot.removeprefix("provider:"))


def _held_back_words(move: KeyMove) -> str:
    """A held-back key, as the Endpoints page says it (`_held_back_box`)."""
    host = move.now.split("://", 1)[-1]
    asked = " You said No to sending it there." if move.declined else ""
    return (
        f"The saved key for {_key_said(move.slot)} is for {move.saved_for}, not sent to "
        f"{move.now}.{asked} To use a key at {host}, enter it in that key's field, or ask again."
    )


# What each page is for, under its name.
PAGE_ABOUT = {
    "Endpoints": "Where your models are: each service's address, and your key for it.",
    "Models": "Which model does each job: the story itself, and the small calls around it.",
    "Generation": "How the story model writes: how much it reasons, and how long a reply may run.",
    "Context": "How much of the story the storyteller is sent each turn, and how older "
    "parts are summarised into chapters.",
    "Lore": "How lore entries are chosen for each turn.",
    "Images": "Pictures of the story, portraits of its characters, and pictures of its places.",
    "Video": "Short videos of the story. Off until video has a key of its own.",
    "Private": "Private scenes: played on a model of their own, and kept out of the story's model.",
    "Phone": "Playing shared stories from a phone's Tor Browser, through SealedLore's own tor.",
}

# Settings → Context → Recall earlier detail (engine/recall.py): what is
# recalled and where, as "Config.recall|Config.recall_in" (a combo's data is
# a string: PySide6 returns None from currentData() for a tuple).
RECALL_CHOICES = (
    ("Off", "off|questions"),
    ("Questions: merged chapters", "chapters|questions"),
    ("Questions: chapters and passages", "exchanges|questions"),
    ("Questions and turns: chapters and passages", "exchanges|everywhere"),
)


# How long Check the server waits for a server of one's own to answer.
OWN_CHECK_SECONDS = 10.0
# How long Detect, Check the server and Find a server wait for an answer
# before giving the button back (`_ask_server`): longer than any of their
# own timeouts, so none is cut short.
ASK_GIVE_UP_MS = 60_000


class SettingsProblem(ValueError):
    """What can't be saved, and the page it is on."""

    def __init__(self, page: str, words: str) -> None:
        super().__init__(words)
        self.page = page


class SettingsDialog(QDialog):
    # Save pressed and the settings written, the dialog staying open: the window
    # applies them at once, as it does when the dialog is accepted.
    saved = Signal()
    # A Save read the keys a locked keychain had held back (`_read_for_renames`):
    # the window puts them to use, whether or not it is saved in the end.
    keys_filled = Signal()

    def __init__(
        self,
        config: Config,
        story: Story | None,
        parent: QWidget | None = None,
        *,
        catalog: ModelCatalog | None = None,
        image_catalog: ImageCatalog | None = None,
        video_catalog: VideoCatalog | None = None,
        fetch_models: bool = False,
        root: Path | None = None,
        unlock: Callable[[], object] | None = None,
    ) -> None:
        """`fetch_models`: load the endpoint's model list on opening (the
        window, never a test), to know which models have a choice of host.
        `root`: the data folder, to say where config.json is. `unlock`: the
        window's Unlock, offered while a locked keychain holds the keys back
        (the window tells the dialog its answer: `keychain_answered`,
        `keys_read`)."""
        super().__init__(parent)
        self._root = root
        self._unlock = unlock
        self.config = config
        # The keys (and addresses' passwords) the keychain held back as the
        # dialog opened, and no field has shown since: each shows it blank (or
        # the address without it). Unlocked meanwhile, the key is read into the
        # config in use, and a Save that finds the field blank keeps it
        # (`_keep_read_meanwhile`): taken as emptied, it would have been
        # deleted. Once its field has shown it (`_show_read`), blank is the
        # author's doing.
        self._unread_at_open = self._held_back_slots()
        # Detect, Check the server and Find a server ask on a daemon thread
        # (`_ask_server`): the one asked last of each, and whether the dialog
        # has closed since, when what is answered is dropped.
        self._asking: dict[str, object] = {}
        self._gone = False
        # One under each key field: where that key will be kept.
        self._key_notes: list[QLabel] = []
        self.image_catalog = image_catalog
        self.video_catalog = video_catalog
        self._fetch_models = fetch_models
        self.setWindowTitle("Settings")
        # The page list beside a page as wide as the tabs had, and tall
        # enough for most pages without scrolling (they scroll, so the
        # dialog no longer grows to its tallest page).
        self.setMinimumWidth(860)
        size_to_screen(self, 0.55, 0.86, at_least=QSize(900, 680))
        # The keys set to go over plain http to another machine as Settings
        # opened: those confirmed for it are sent, the rest are held back
        # until confirmed (nothing is taken as confirmed: the author, Nov 14
        # 2026), listed on the Endpoints page with Confirm…. Save asks about
        # neither again (`_ask_before_plain`); Browse… and the tests, which
        # send a key at once, ask about one held back.
        self._plain_at_open: list[SentPlain] = []
        self._plain_confirmed: list[SentPlain] = []
        self._take_plain()
        # Those a Yes was given for while the dialog is open: Browse…, Test
        # speed…, Test attestation and Detect send the keys as typed, before
        # Save, so they ask too, and Save doesn't ask again (`_may_send`).
        self._plain_allowed: list[SentPlain] = []
        # The saved keys a Yes was given for, to go to an address edited to
        # another place (`_ask_moving_keys`), and those a No: (key, place). Not
        # by endpoint: given one's name and address after its Yes, another's
        # key went there on the strength of it.
        self._moves_answered: dict[tuple[str, str], bool] = {}
        self.story = story
        self._catalog = catalog
        # Browse… lists the models of the endpoint typed here, saved or not.
        self._browse: Browse | None = self._browse_models if catalog is not None else None

        # Every page scrolls: the Lore page was taller than the dialog, and
        # its last rows were drawn over. Every text model is on Models, by
        # what it does; the rest of each page is that feature's own options.
        # The pages are a list in groups, each headed by what it is for
        # (gui/settings_pages.py); eight tabs in a row said none of it.
        self.tabs = SettingsPages()
        pages = (
            ("Connection", (("Endpoints", self._endpoint_tab), ("Models", self._models_tab))),
            (
                "Writing",
                (
                    ("Generation", self._generation_tab),
                    # Always: most of it is app-wide, and it used to be
                    # reachable (and saved) only while a story was open.
                    ("Context", self._context_tab),
                    ("Lore", self._lore_tab),
                ),
            ),
            ("Pictures", (("Images", self._images_tab), ("Video", self._video_tab))),
            ("Privacy", (("Private", self._private_tab), ("Phone", self._phone_tab))),
        )
        for group, members in pages:
            self.tabs.add_group(group)
            for name, build in members:
                self.tabs.addTab(_scrolled(build()), name, PAGE_ABOUT[name])

        # Save keeps the dialog open (the author, Nov 15 2026: add an endpoint,
        # save, then choose its models), Save and Close is what Save did, and
        # Close asks before what wasn't saved is lost. Enter is still Save and
        # Close, the box's default.
        buttons = QDialogButtonBox()
        self.save_button = buttons.addButton("Save", QDialogButtonBox.ButtonRole.ApplyRole)
        self.save_close_button = buttons.addButton(
            "Save and Close", QDialogButtonBox.ButtonRole.AcceptRole
        )
        self.close_button = buttons.addButton(QDialogButtonBox.StandardButton.Close)
        self.save_button.setAutoDefault(False)
        self.save_close_button.setDefault(True)
        self.save_button.clicked.connect(self.save_and_stay)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(self.tabs)
        self.error = QLabel()
        self.error.setObjectName("errorLabel")
        self.error.setWordWrap(True)
        self.error.hide()
        layout.addWidget(self.error)
        layout.addWidget(buttons)
        # Everything as it stood once filled in (`_state`), to tell on Cancel
        # whether anything would be lost.
        self._opened: tuple | None = None
        # What each number and the stop sequences showed as the dialog was
        # filled in: one left as it was saves back what was there (`_kept`).
        self._shown = {
            field: _shown_value(field)
            for kind in (QSpinBox, QDoubleSpinBox)
            for field in self.findChildren(kind)
        }
        self._shown[self.stop] = _shown_value(self.stop)
        # A Save's problem is said until it is put right, then goes.
        self._recheck = QTimer(self)
        self._recheck.setSingleShot(True)
        self._recheck.setInterval(RECHECK_MS)
        self._recheck.timeout.connect(self._recheck_problem)
        for kind, signal in (
            (QLineEdit, "textChanged"),
            (QComboBox, "currentIndexChanged"),
            (QCheckBox, "toggled"),
        ):
            for field in self.findChildren(kind):
                getattr(field, signal).connect(self._problem_may_have_gone)

    def _held_back_slots(self) -> set[str]:
        """Where the keychain keeps each key, and each address's password, the
        settings in use list as there and couldn't read."""
        return {
            slot
            for slot, _holder in (
                *keychain.slots(self.config),
                *keychain.address_slots(self.config),
            )
            if slot in self.config.keychain_slots and not keychain.known(slot, self._root)
        }

    def _take_plain(self) -> None:
        """The keys the settings in use send, or hold back, over plain http."""
        self._plain_at_open = keys_in_the_clear(self.config)
        self._plain_confirmed = [
            entry for entry in self._plain_at_open if confirmed_in_clear(self.config, entry)
        ]

    def _kept(self, field: QWidget, value, saved):
        """`value`, read from `field`, or `saved` while the field shows what
        it showed when the dialog opened. A field can't show every value:
        a summary length of 37 words showed as the box's lowest, 50, and was
        saved as 50; a stop sequence "a,b" became two; 0.155 became 0.16. A
        Save that touched nothing rewrote them."""
        return (
            saved if field in self._shown and _shown_value(field) == self._shown[field] else value
        )

    def _problem_may_have_gone(self, *_args) -> None:
        if not self.error.isHidden():
            self._recheck.start()

    def _recheck_problem(self) -> None:
        """A Save's problem said once more, or put away once it is put right:
        it stayed after the field was fixed, until the next Save."""
        problem = self._problem(self._endpoints_as_typed(), self.embed_base_url.text().strip())
        if problem is None:
            self.error.hide()
            return
        page = getattr(problem, "page", "")
        self.error.setText(f"{page}: {problem}" if page else str(problem))

    def showEvent(self, event) -> None:  # noqa: N802 - Qt naming
        super().showEvent(event)
        if self._opened is None:
            QTimer.singleShot(0, self, self._remember_opened)

    def _remember_opened(self) -> None:
        if self._opened is None:
            self._opened = self._state()

    def _state(self) -> tuple:
        """Every field as it stands. The endpoint's fields show whichever
        endpoint is selected, so the working copies say what was typed into
        each, and the fields themselves are left out."""
        endpoints = [p.model_dump() for p in self._endpoints_as_typed()]
        shown = (self.provider_name, self.base_url, self.api_key, self.chat_api)
        # The profile combo follows the fields: what is kept is the list.
        row = getattr(self, "profiles", None)
        shown += (row.combo,) if row is not None else ()
        profiles = [p.model_dump() for p in row.saved] if row is not None else []
        return endpoints, self._default_index, entered(self, leaving_out=shown), profiles

    def reject(self) -> None:
        """Cancel, Esc or closing: what was typed or changed here is asked
        about first (an API key pasted, then Esc, was gone without a word)."""
        if self._opened is not None and self._state() != self._opened:
            answer = QMessageBox.question(
                self,
                "Discard your changes?",
                "Close Settings without saving what you changed?",
                QMessageBox.Discard | QMessageBox.Cancel,
                QMessageBox.Cancel,
            )
            if answer != QMessageBox.Discard:
                return
        super().reject()

    # --- tabs -------------------------------------------------------------

    def _browse_models(self, current: str) -> str | None:
        """Browse… for a text model: every endpoint's list, fetched with its
        key as typed, so a key that would go unencrypted is asked about first."""
        if self._catalog is None or not self._may_send(endpoint_keys(self._endpoints_as_typed())):
            return None
        return pick_model(
            self._catalog, self._model_source, current, self, privacy_of=self._field_privacy
        )

    def _model_source(self) -> tuple[ChatProvider, str, bool]:
        """Browse… lists every endpoint's models as the endpoints stand in
        the dialog, saved or not, each fetched with its own key, through
        the routing provider (providers/endpoints.py)."""
        endpoints = self._endpoints_as_typed()
        for settings in endpoints:
            if not settings.base_url.strip():
                raise ValueError(
                    f"Set the base URL of {settings.name or 'the new endpoint'} first."
                )
            require_https(settings.base_url.strip())
        config = Config(providers=endpoints, active_provider_name=self._default_endpoint().name)
        return EndpointsProvider(config), listing_key(config), True

    # --- endpoints -------------------------------------------------------------

    def _endpoints_as_typed(self) -> list[ProviderConfig]:
        """Every endpoint as it stands in the dialog: the selected one's
        fields written into its copy first."""
        self._store_endpoint_fields()
        return self._endpoints

    def _default_endpoint(self) -> ProviderConfig:
        return self._endpoints_as_typed()[self._default_index]

    def _resolve(self, ref: str) -> tuple[ProviderConfig | None, str]:
        """(the endpoint a model reference resolves to, as typed, or None
        when it names one the dialog hasn't; its bare id)."""
        name, bare = split_model(ref.strip())
        endpoints = self._endpoints_as_typed()
        if name is None:
            return endpoints[self._default_index], bare
        return next((p for p in endpoints if p.name == name), None), bare

    def _nanogpt_endpoint(self) -> ProviderConfig | None:
        """The NanoGPT endpoint the recommended models (NanoGPT's ids) are
        for: the default one when it is NanoGPT's, else the first that is."""
        endpoints = self._endpoints_as_typed()
        default = endpoints[self._default_index]
        ordered = [default, *(p for p in endpoints if p is not default)]
        return next((p for p in ordered if on_nanogpt(p.base_url)), None)

    def _qualify_recommended(self, model_id: str) -> str:
        """A recommended id as a field should hold it: named with the NanoGPT
        endpoint when that isn't the default (models/config.py)."""
        return recommended_reference(
            model_id, self._endpoints_as_typed(), self._default_endpoint().name
        )

    def _store_endpoint_fields(self) -> None:
        """The fields into the selected endpoint's copy. Unvalidated (a
        half-typed address): Save checks every endpoint."""
        if self._selected is None or self._loading_endpoint:
            return
        copy = self._endpoints[self._selected]
        self._endpoints[self._selected] = copy.model_copy(
            update={
                "name": self.provider_name.text().strip(),
                "base_url": self.base_url.text().strip(),
                "api_key": self.api_key.text(),
                "api": self.chat_api.currentData(),
            }
        )

    def _load_endpoint_fields(self) -> None:
        copy = self._endpoints[self._selected]
        self._loading_endpoint = True
        try:
            self.provider_name.setText(copy.name)
            self.base_url.setText(copy.base_url)
            self.api_key.setText(copy.api_key)
            self.chat_api.setCurrentIndex(max(0, self.chat_api.findData(copy.api)))
        finally:
            self._loading_endpoint = False
        self._sync_api_note()

    def _endpoint_row_text(self, index: int) -> str:
        copy = self._endpoints[index]
        host = urlparse(copy.base_url.strip()).hostname or "no address yet"
        text = f"{copy.name or '(unnamed)'} — {host}"
        return text + ("  (default)" if index == self._default_index else "")

    def _refresh_endpoint_rows(self) -> None:
        self._loading_rows = True
        try:
            self.endpoint_list.clear()
            for index in range(len(self._endpoints)):
                self.endpoint_list.addItem(self._endpoint_row_text(index))
            if self._selected is not None:
                self.endpoint_list.setCurrentRow(self._selected)
        finally:
            self._loading_rows = False
        self.remove_endpoint.setEnabled(len(self._endpoints) > 1)
        self.make_default.setEnabled(self._selected != self._default_index)
        self._sync_recommended_for()

    def _on_endpoint_row(self, row: int) -> None:
        if row < 0 or self._loading_rows:
            return
        self._store_endpoint_fields()
        self._selected = row
        self._load_endpoint_fields()
        self.make_default.setEnabled(self._selected != self._default_index)
        self._show_routes()

    def _endpoint_fields_changed(self, *_args) -> None:
        """A name or address typed: the list's row follows, and the model
        fields' routes (an address off NanoGPT has none)."""
        if self._selected is None or self._loading_endpoint:
            return
        self._store_endpoint_fields()
        self._carry_name()
        item = self.endpoint_list.item(self._selected)
        if item is not None:
            item.setText(self._endpoint_row_text(self._selected))
        self._show_routes()
        self._sync_recommended_for()

    def _carry_name(self) -> None:
        """A rename carries the Models page's references to the endpoint
        with it. "Anthropic::claude-haiku-4-5" was left naming Anthropic once
        it was renamed Claude, and saved so: that role resolved to no
        endpoint and couldn't send, and nothing said so. Carried once the
        new name is whole and no other endpoint's (a name half typed may be
        another's on the way); stories' own models aren't Settings' to
        change, so the open story's is named in the note instead."""
        index = self._selected
        if index is None:
            return
        old, new = self._named[index], self._endpoints[index].name
        others = {p.name for i, p in enumerate(self._endpoints) if i != index}
        if new == old or not new or new in others or ENDPOINT_SEPARATOR in new:
            return
        default = self._endpoints[self._default_index].name
        carried = []
        for label, field in self._model_fields():
            name, bare = split_model(field.text().strip())
            if name == old and bare:
                field.setText(qualify(new, bare, default))
                carried.append(label)
        if hasattr(self, "profiles"):
            self.profiles.renamed(lambda saved: renamed_profiles(saved, old, new))
        self._named[index] = new
        was = self._origins[index] or old
        if new == was:
            if carried:
                self.endpoints_note.setText(f"{', '.join(carried)} name {new} again.")
            return
        notes = [f"{', '.join(carried)} named {was}, and name {new} now."] if carried else []
        if self.story is not None and any(
            split_model(model)[0] == was for model in self.story.defaults.own_models().values()
        ):
            notes.append(
                f"This story's own model still names {was}: change it in Story → Setup… → "
                "Models, or it fails to send."
            )
        if notes:
            self.endpoints_note.setText(f"Renamed {was} to {new}. " + " ".join(notes))

    def _unique_endpoint_name(self, base: str) -> str:
        taken = {p.name for p in self._endpoints}
        if base not in taken:
            return base
        number = 2
        while f"{base} {number}" in taken:
            number += 1
        return f"{base} {number}"

    def _add_endpoint(self, preset: str = "") -> None:
        """A fresh endpoint, its address to be typed (https://api.anthropic.com
        for Anthropic's own API, with an Anthropic key), or Tinfoil's own API,
        Chutes' or Kitani's filled in (`preset` "tinfoil", "chutes", "kitani"),
        its key to be typed."""
        self._store_endpoint_fields()
        if preset == "kitani":
            name = self._unique_endpoint_name("Kitani")
            added = ProviderConfig(
                name=name, base_url=KITANI_BASE_URL, model=SERVICE_MODELS["kitani"]["model"]
            )
        elif preset == "tinfoil":
            name = self._unique_endpoint_name("Tinfoil")
            added = ProviderConfig(
                name=name,
                base_url=TINFOIL_BASE_URL,
                api="tinfoil",
                model=SERVICE_MODELS["tinfoil"]["model"],
            )
        elif preset == "chutes":
            # OpenAI-compatible at llm.chutes.ai; Speaks Anthropic moves it to
            # claude.chutes.ai, Chutes' proxy of that API (`_on_speaks`).
            name = self._unique_endpoint_name("Chutes")
            added = ProviderConfig(
                name=name,
                base_url=CHUTES_BASE_URL,
                api="openai",
                model=SERVICE_MODELS["chutes"]["model"],
            )
        else:
            name = self._unique_endpoint_name("New endpoint")
            added = ProviderConfig(name=name).model_copy(update={"base_url": ""})
        self._endpoints.append(added)
        self._origins.append(None)
        self._named.append(name)
        self._selected = len(self._endpoints) - 1
        self._load_endpoint_fields()
        self._refresh_endpoint_rows()
        what = "its key" if preset else "a name, its address and its key"
        self.endpoints_note.setText(
            f"Added {name}. Give it {what}; Choose on the Models page then lists its models "
            'beside the others\', and a model chosen from it names it ("Name::model").'
        )
        if preset == "kitani":
            self.endpoints_note.setText(
                f"Added {name}. Paste your Kitani key, then Make default to play on it, "
                f"choose {SERVICE_MODELS['kitani']['model']} (free) as the story model on the "
                "Models page, and Use recommended models fills in the rest. "
                f"{KITANI_BUDGET_NOTE}"
            )
            self.api_key.setFocus()
            return
        if preset:
            self.endpoints_note.setText(
                self.endpoints_note.text()
                + f" Once it is the default, choose {added.model} as the story model on the "
                "Models page, and Use recommended models fills in the rest of its private models."
            )
        self.provider_name.setFocus()
        self.provider_name.selectAll()

    def begin_with_kitani(self) -> None:
        """The first-run welcome's Set up Kitani: on a setup with nothing saved,
        Kitani in place of the NanoGPT endpoint a new setup starts with, and its
        free model as the story model, the key left to paste; on a saved one,
        Kitani added beside the others (`_add_endpoint`)."""
        for index in range(self.tabs.count()):
            if self.tabs.tabText(index) == "Endpoints":
                self.tabs.setCurrentIndex(index)
        fresh = (
            self._provider_at_open is None
            and len(self._endpoints) == 1
            and not self._endpoints[0].api_key.strip()
        )
        if not fresh:
            self._add_endpoint("kitani")
            return
        kitani = SERVICE_MODELS["kitani"]
        self._endpoints[0] = ProviderConfig(
            name="Kitani", base_url=KITANI_BASE_URL, model=kitani["model"]
        )
        self._named[0] = "Kitani"
        self._selected = self._default_index = 0
        self._load_endpoint_fields()
        self._refresh_endpoint_rows()
        self.model.setText(kitani["model"])
        for field, model in recommended_models(KITANI_BASE_URL).items():
            getattr(self, field).setText(model)
        self.endpoints_note.setText(
            "Kitani is set up as the endpoint, with its free models on the Models page "
            f"({kitani['model']} writes the story). Paste the API key from your Kitani "
            f"account, then Save. {KITANI_BUDGET_NOTE}"
        )
        self.api_key.setFocus()

    def _remove_endpoint(self) -> None:
        if self._selected is None or len(self._endpoints) < 2:
            self.endpoints_note.setText("Keep at least one endpoint: the default one.")
            return
        self._store_endpoint_fields()
        index = self._selected
        name = self._endpoints[index].name
        was_default = self._default_index == index
        successor = next(p.name for i, p in enumerate(self._endpoints) if i != index)
        if was_default:
            # A model named without an endpoint meant this one. Left bare, it
            # went quietly to the next default, which doesn't serve it
            # (z-ai/glm-5.3 saved on Anthropic): named, it means what it did,
            # as Make default keeps it, and is said below with the others.
            for _label, field in self._model_fields():
                endpoint, bare = split_model(field.text().strip())
                if endpoint is None and bare:
                    field.setText(qualify(name, bare, successor))
        naming = [
            label for label, field in self._model_fields() if split_model(field.text())[0] == name
        ]
        own = self.story.defaults.own_models().values() if self.story is not None else ()
        if any(split_model(model)[0] == name for model in own):
            naming.append("this story's own model")
        bare_own = was_default and any(model and split_model(model)[0] is None for model in own)
        del self._endpoints[index]
        del self._origins[index]
        del self._named[index]
        if was_default:
            self._default_index = 0
        elif self._default_index > index:
            self._default_index -= 1
        self._selected = min(index, len(self._endpoints) - 1)
        self._load_endpoint_fields()
        self._refresh_endpoint_rows()
        note = f"Removed {name}; its key goes from the keychain when you Save."
        if was_default:
            note += (
                f" {successor} is the default now: a model named without an endpoint goes there."
            )
        if naming:
            note += (
                f" {', '.join(naming)} still name {name}: they will fail to send until you "
                f"change them or add an endpoint called {name} again."
            )
        if bare_own:
            note += f" This story's own model, named without an endpoint, goes to {successor} now."
        self.endpoints_note.setText(note)

    def _model_fields(self) -> list[tuple[str, ModelField]]:
        """Every model field on the Models page, with its label."""
        if not hasattr(self, "_route_fields"):
            return []
        labels = {
            "story": "Story model",
            "summarisation": "Summarisation model",
            "authoring": "Authoring model",
            "scene": "Scene model",
            "plot": "Plot model",
            "lore": "Lore model",
            "image_prompt": "Image prompt writer",
            "record": "Public record model",
        }
        return [(labels.get(role, role), field) for role, field in self._route_fields.items()]

    def _make_default(self) -> None:
        """The selected endpoint becomes where a model named without an
        endpoint is sent. The model fields on the Models page are renamed
        to keep what they mean (a bare id now names the old default; one
        naming the new default goes bare); other stories' own models aren't."""
        if self._selected is None or self._selected == self._default_index:
            return
        self._store_endpoint_fields()
        old = self._endpoints[self._default_index].name
        new = self._endpoints[self._selected].name
        for _label, field in self._model_fields():
            text = field.text().strip()
            if not text:
                continue
            name, bare = split_model(text)
            field.setText(qualify(name or old, bare, new))
        self._default_index = self._selected
        self._refresh_endpoint_rows()
        self.endpoints_note.setText(
            f"{new} is the default: a model named without an endpoint goes there. The "
            f"models on the Models page keep their endpoints ({old} is named where it was "
            "meant); a story's own model named without one now means this endpoint."
        )

    def _check_endpoints(self, endpoints: list[ProviderConfig]) -> None:
        """Raises ValueError naming what is wrong: a blank or repeated name,
        an address that isn't https."""
        seen: set[str] = set()
        for settings in endpoints:
            if not settings.name:
                raise SettingsProblem("Endpoints", "Every endpoint needs a name.")
            if settings.name in seen:
                raise SettingsProblem(
                    "Endpoints", f"Two endpoints are called {settings.name!r}: rename one."
                )
            seen.add(settings.name)
            if ENDPOINT_SEPARATOR in settings.name:
                raise ValueError(f"An endpoint's name can't hold '{ENDPOINT_SEPARATOR}'.")
            try:
                require_https(settings.base_url.strip())
            except ValueError as exc:
                raise SettingsProblem("Endpoints", f"{settings.name}'s address {exc}") from exc

    def _read_for_renames(self, endpoints: list[ProviderConfig]) -> None:
        """A key is kept in the keychain under its endpoint's name
        (storage/keychain.py), so an endpoint saved under another needs what a
        locked keychain still holds back under both names: its own key (and
        the password in its address), which goes along, and what an endpoint
        taken out here left under the name it has now, which has to go, or it
        would come back as this one's. Read now, as Unlock reads them: every
        key into the settings in use, where the move to another address is
        found and asked about (`rebind_keys`), and shown in its field. Those
        that still can't be read refuse the rename (ValueError) rather than be
        lost."""
        renamed = [
            (origin, settings)
            for origin, settings in zip(self._origins, endpoints, strict=True)
            if origin != settings.name
        ]
        if not any(
            self._held_back_under(name, settings)
            for origin, settings in renamed
            for name in (origin, settings.name)
        ):
            return
        read, _note = repository.refill_keys(repository.copy_config(self.config), self._root)
        if repository.keep_refilled(self.config, read, self._root):
            self.keys_read()
            self.keys_filled.emit()
        for origin, settings in renamed:
            for slot in self._held_back_under(origin, settings):
                what, way = (
                    (f"The password in {origin!r}'s address", "type it into the address again")
                    if slot.startswith(keychain.ADDRESS)
                    else (f"The key for {origin!r}", "enter the key again")
                )
                raise SettingsProblem(
                    "Endpoints",
                    f"{what} is in {keychain.where()} and couldn't be read, so renaming it to "
                    f"{settings.name!r} would lose it: {way}, or keep the name.",
                )
            if self._held_back_under(settings.name, settings):
                raise SettingsProblem(
                    "Endpoints",
                    f"The key of the {settings.name!r} you took out is still in "
                    f"{keychain.where()}, which couldn't be read to take it out too: unlock it, "
                    "or give this endpoint another name.",
                )

    def _held_back_under(self, name: str | None, settings: ProviderConfig) -> list[str]:
        """What the keychain still holds back under the saved endpoint `name`
        that would go to `settings`, as typed: its key while that is blank, and
        its address's password while that is the address, less it. Not what the
        keychain has said it hasn't got."""
        saved = self.config.endpoint_named(name) if name is not None else None
        if saved is None:
            return []
        slots = [] if settings.api_key.strip() else [f"provider:{name}"]
        if settings.base_url.strip() == saved.base_url:
            slots.append(f"{keychain.ADDRESS}provider:{name}")
        held = self._held_back_slots()
        return [s for s in slots if s in held and not keychain.absent(s, self._root)]

    def _endpoint_tab(self) -> QWidget:
        """Where the story's calls go: every endpoint with its key, one the
        default (a model named without an endpoint goes there), and how
        calls are cached."""
        provider = self.config.active_provider()
        widget = QWidget()
        form = QFormLayout(widget)

        # Working copies: the list is written back on Save. `_origins` keeps
        # each one's saved name, for its key's keychain slot on a rename.
        self._endpoints = [p.model_copy(deep=True) for p in self.config.providers]
        self._origins: list[str | None] = [p.name for p in self.config.providers]
        if not self._endpoints:
            self._endpoints = [ProviderConfig(name="default", base_url=DEFAULT_BASE_URL)]
            self._origins = [None]
        # The name each one is named by on the Models page ("Name::model"): a
        # rename carries those references along (`_carry_name`).
        self._named: list[str] = [p.name for p in self._endpoints]
        self._default_index = next(
            (
                i
                for i, p in enumerate(self._endpoints)
                if provider is not None and p.name == provider.name
            ),
            0,
        )
        self._selected: int | None = self._default_index
        self._loading_endpoint = False
        self._loading_rows = False
        self._provider_at_open = provider.name if provider else None

        # One note, at the top: the page said what an endpoint is twice, here
        # and again under the keys (Nov 22 2026).
        intro = QLabel(
            "Any OpenAI-compatible endpoint, or Anthropic's own API, each with an address "
            'and a key of its own. A model chosen from one names it ("Anthropic::claude-'
            'opus-5-5"); a model named without an endpoint goes to the default one. Which '
            "models run where is on the Models page."
        )
        intro.setObjectName("hintLabel")
        intro.setWordWrap(True)
        form.addRow(intro)
        # The keys held back, in a holder of their own so a Save that stays
        # open (`save_and_stay`) can list them afresh.
        self._held_holder = QWidget()
        QVBoxLayout(self._held_holder).setContentsMargins(0, 0, 0, 0)
        form.addRow(self._held_holder)
        self._refresh_held_back()

        self.endpoint_list = QListWidget()
        self.endpoint_list.setObjectName("endpointList")
        self.endpoint_list.setMaximumHeight(96)
        self.endpoint_list.setToolTip(
            "The endpoints set up; the fields below are the selected one's."
        )
        self.endpoint_list.currentRowChanged.connect(self._on_endpoint_row)
        self.add_endpoint = QPushButton("Add")
        self.add_endpoint.setToolTip("Another endpoint, with its own address and key")
        self.add_endpoint.clicked.connect(lambda: self._add_endpoint())
        self.add_tinfoil = QPushButton("Add Tinfoil")
        self.add_tinfoil.setToolTip(
            "Tinfoil's own API, end-to-end encrypted (https://inference.tinfoil.sh/v1): "
            "its address filled in, your Tinfoil key to type"
        )
        self.add_tinfoil.clicked.connect(lambda: self._add_endpoint("tinfoil"))
        self.add_chutes = QPushButton("Add Chutes")
        self.add_chutes.setToolTip(
            "Chutes (https://llm.chutes.ai/v1): every model it lists, its address filled in, "
            "your Chutes key to type. Its -TEE models are always sent end-to-end encrypted "
            "(partial privacy, preliminary); its others aren't private."
        )
        self.add_chutes.clicked.connect(lambda: self._add_endpoint("chutes"))
        self.add_kitani = QPushButton("Add Kitani")
        self.add_kitani.setToolTip(
            f"Kitani ({KITANI_BASE_URL}): its address filled in, your Kitani key to type. "
            "A free tier with open models; not private: the computers that run its models "
            "can read what they are sent."
        )
        self.add_kitani.clicked.connect(lambda: self._add_endpoint("kitani"))
        self.remove_endpoint = QPushButton("Remove")
        self.remove_endpoint.setToolTip(
            "Take the selected endpoint out. Model fields that name it are left as they are."
        )
        self.remove_endpoint.clicked.connect(self._remove_endpoint)
        self.make_default = QPushButton("Make default")
        self.make_default.setToolTip(
            "A model named without an endpoint is sent to the default one. The fields on the "
            "Models page are renamed to keep what they mean."
        )
        self.make_default.clicked.connect(self._make_default)
        # Two rows: the four Adds and the two others on one row were wider
        # than the page (test_settings_keeps_each_roles_route).
        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        for button in (self.add_endpoint, self.add_tinfoil, self.add_chutes, self.add_kitani):
            buttons.addWidget(button)
        buttons.addStretch(1)
        changes = QHBoxLayout()
        changes.setContentsMargins(0, 0, 0, 0)
        changes.addWidget(self.remove_endpoint)
        changes.addWidget(self.make_default)
        changes.addStretch(1)
        self.endpoints_note = _note_label()
        form.addRow(self.endpoint_list)
        form.addRow(buttons)
        form.addRow(changes)
        form.addRow(self.endpoints_note)

        self.provider_name = QLineEdit()
        self.provider_name.setToolTip(
            'How the endpoint is named in a model\'s reference ("Name::model") and in the '
            "picker's Provider column."
        )
        self.base_url = QLineEdit()
        self.base_url.setPlaceholderText("https://api.anthropic.com")
        self.api_key = QLineEdit()
        self.api_key.setEchoMode(QLineEdit.Password)
        self.provider_name.textChanged.connect(self._endpoint_fields_changed)
        self.base_url.textChanged.connect(self._endpoint_fields_changed)
        self.api_key.textChanged.connect(self._endpoint_fields_changed)
        self.key_storage = QComboBox()
        self.key_storage.addItem("System keychain", "keychain")
        self.key_storage.addItem("config.json, in plain text", "file")
        self.key_storage.setCurrentIndex(max(0, self.key_storage.findData(self.config.key_storage)))
        self.key_storage.setToolTip(
            "Every API key on these pages: the system keychain when this computer has "
            "one, or SealedLore's config.json in plain text. Plain text is for the "
            "command line and test setups."
        )
        self.key_storage.currentIndexChanged.connect(self._sync_key_notes)
        # What the endpoint speaks: OpenAI's /chat/completions, or Anthropic's
        # own Messages API (providers/anthropic.py). From the address knows
        # Anthropic's host; anything else is OpenAI-compatible.
        self.chat_api = QComboBox()
        for value, label in CHAT_API_LABELS.items():
            self.chat_api.addItem(label, value)
        self.chat_api.setToolTip(
            "Which protocol the address speaks. From the address takes api.anthropic.com "
            "as Anthropic's own API and anything else as OpenAI-compatible."
        )
        self.api_note = _note_label()
        self.chat_api.currentIndexChanged.connect(self._on_speaks)
        self.chat_api.currentIndexChanged.connect(self._sync_api_note)
        self.chat_api.currentIndexChanged.connect(self._endpoint_fields_changed)
        self.base_url.textChanged.connect(self._sync_api_note)

        self.cache_mode = QComboBox()
        for words, value in (
            ("For Claude models (auto)", "auto"),
            ("For every model", "on"),
            ("Never", "off"),
        ):
            self.cache_mode.addItem(words, value)
        self.cache_mode.setCurrentIndex(
            max(0, self.cache_mode.findData(self.config.cache_control_mode))
        )
        self.cache_mode.setToolTip(
            "Whether the story's unchanging start is marked to be cached for the model, so "
            "each turn reads it from the cache instead of paying for it again"
        )
        self.cache_ttl = QComboBox()
        self.cache_ttl.addItem("1 hour", "1h")
        self.cache_ttl.addItem("5 minutes", "5m")
        self.cache_ttl.setCurrentIndex(max(0, self.cache_ttl.findData(self.config.cache_ttl)))
        self.cache_ttl.setToolTip(
            "How long a Claude model keeps the story's cached prompt between turns. A pause "
            "longer than this rewrites the whole prompt at full price. An hour costs a "
            "little more per turn and survives the pauses of real play."
        )

        form.addRow("Name", self.provider_name)
        form.addRow("Base URL", self.base_url)
        form.addRow("Speaks", self.chat_api)
        form.addRow("API key", self.api_key)
        form.addRow(self.api_note)
        # What follows is for every endpoint, not the one chosen above.
        every = QLabel("For every endpoint")
        every.setObjectName("peopleSection")
        form.addRow(every)
        form.addRow("Keep API keys in", self.key_storage)
        form.addRow(self._key_note())
        # A locked keychain held the saved keys back: Unlock asks for its
        # password, and they are read then (the window's `unlock_keychain`).
        self.unlock_note = _note_label()
        self.unlock_button = QPushButton("Unlock…")
        self.unlock_button.setAutoDefault(False)
        self.unlock_button.setToolTip(
            "Asks for the keychain's password where your desktop asks for it; the saved "
            "keys are read once it is given"
        )
        self.unlock_button.clicked.connect(self._unlock_pressed)
        unlock_row = QHBoxLayout()
        unlock_row.addWidget(self.unlock_note, 1)
        unlock_row.addWidget(self.unlock_button)
        form.addRow(unlock_row)
        held = self._unlock is not None and repository.keys_held_back(self.config, self._root)
        self.unlock_note.setText(
            f"{keychain.where(opening=True)} is locked, so the keys saved in it couldn't be "
            "read: Unlock asks for its password, and they are read then."
            if held
            else ""
        )
        self.unlock_note.setVisible(held)
        self.unlock_button.setVisible(held)
        caching = Fold(form, "Prompt caching (advanced)")
        caching.add_row("Prompt caching", self.cache_mode)
        caching.add_row("Cache lifetime", self.cache_ttl)
        caching_hint = QLabel(
            "For Claude models: the story's unchanging start is marked for Anthropic's cache "
            "on every endpoint, so each turn reads it from the cache instead of paying for it "
            "again. Other models cache on their own where their host does."
        )
        caching_hint.setObjectName("hintLabel")
        caching_hint.setWordWrap(True)
        caching.add_row(caching_hint)
        # The page's spare height goes below everything: given to the form's
        # rows, it opened gaps round the notes and the held-back keys' holder
        # (Nov 22 2026).
        filler = QWidget()
        filler.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        form.addRow(filler)
        self._load_endpoint_fields()
        self._refresh_endpoint_rows()
        return widget

    def _on_speaks(self, *_args) -> None:
        """Chutes speaks Anthropic's Messages API at claude.chutes.ai, its own
        proxy, and OpenAI's at llm.chutes.ai: Speaks moves the preset address
        between them (an address typed by hand stays). A key saved for the
        other is asked about at Save, as for any edited address."""
        if self._loading_endpoint:
            return
        url, api = self.base_url.text().strip(), self.chat_api.currentData()
        if api == "anthropic" and url == CHUTES_BASE_URL:
            self.base_url.setText(CHUTES_ANTHROPIC_URL)
        elif api in ("openai", "auto") and url == CHUTES_ANTHROPIC_URL:
            self.base_url.setText(CHUTES_BASE_URL)

    def _sync_api_note(self, *_args) -> None:
        """What the key is sent as, and what the choice of protocol means."""
        sealed = sealed_service(self.base_url.text(), self.chat_api.currentData())
        if not sealed and on_chutes(self.base_url.text()):
            speaks = chat_api(self.base_url.text(), self.chat_api.currentData())
            how = (
                "Anthropic's Messages API through Chutes' own proxy (claude.chutes.ai), the "
                "key as a Bearer token, as Chutes' proxy takes it"
                if speaks == "anthropic"
                else "OpenAI-compatible, the key as a Bearer token"
            )
            self.api_note.setText(
                f"Chutes (preliminary), {how}: every model it lists. Its -TEE models are always "
                "sent end-to-end encrypted to an attested Chutes instance whatever this "
                "speaks, each reply streamed and its pieces held to the numbers Chutes' closed "
                "library writes: partial privacy, since the program "
                "holding the key is Chutes' signed one, not measured. Its other models aren't "
                "private: Chutes reads their text. The key goes to this address, and for the "
                "-TEE models to https://api.chutes.ai, Chutes' own, nowhere else. " + PRIVACY_LEVELS
            )
        elif sealed:
            self.api_note.setText(
                not_built(privacy_at("", self.base_url.text(), sealed))
                or (
                    "Tinfoil's own API, end-to-end encrypted (preliminary, first run with an "
                    "account in November 2026): every message is sealed on this computer to "
                    "Tinfoil's attested "
                    "router enclave, over a connection pinned to its attested TLS key. The key "
                    "goes to this address only, as a Bearer token; the model list is read "
                    "without it. Pictures, videos and embeddings need endpoints of their own."
                )
            )
        elif chat_api(self.base_url.text(), self.chat_api.currentData()) == "anthropic":
            self.api_note.setText(
                "Anthropic's own Messages API: the key is sent as its x-api-key header. "
                "Models are Anthropic's own ids (claude-sonnet-4-6); every call is "
                "unpriced, since Anthropic lists no prices; thinking follows the reasoning "
                "levels under Generation; pictures, videos and embeddings need endpoints "
                "of their own."
            )
        else:
            self.api_note.setText(
                "An OpenAI-compatible endpoint: the key is sent as a Bearer token."
            )

    def _key_place(self) -> str:
        """Where a key typed here goes, as the choice stands."""
        path = config_file(self._root)
        if self.key_storage.currentData() == "file":
            return f"Saved in plain text in {path}."
        problem = keychain.problem()
        if problem is not None:
            # Only its first letter: capitalize() lowercased the rest, the
            # keychain's own words in it included.
            return f"{problem[:1].upper()}{problem[1:]}, so it is saved in plain text in {path}."
        if keychain.last_problem:
            return (
                f"Kept in {keychain.where()}, but {keychain.last_problem}, so for now it is in "
                f"plain text in {path}."
            )
        return f"Saved in {keychain.where()}, not in config.json."

    def _key_note(self) -> QLabel:
        label = _note_label()
        label.setText(self._key_place())
        self._key_notes.append(label)
        return label

    def _sync_key_notes(self) -> None:
        text = self._key_place()
        for label in self._key_notes:
            label.setText(text)

    def _unlock_pressed(self) -> None:
        """Unlock: the window asks the keychain, and nothing here waits for
        it (Close and Cancel stay the author's)."""
        self.unlock_button.setEnabled(False)
        self.unlock_note.setText(
            "Waiting for the keychain's password: enter it where your desktop asks for it."
        )
        if self._unlock is not None:
            self._unlock()

    def keychain_answered(self, unlocked: bool) -> None:
        """The window's word that the prompt was answered: unlocked (the keys
        follow, `keys_read`) or left locked (Unlock offered again)."""
        if unlocked:
            self.unlock_note.setText("The keychain is unlocked: reading the saved keys…")
            return
        self.unlock_button.setEnabled(True)
        self.unlock_note.setText(
            "The keychain stayed locked: its password wasn't given. Unlock asks again."
        )

    def keys_read(self) -> None:
        """The keys the keychain held back are in the config now (the window
        read them after Unlock): each key field still empty as it opened
        shows its key, and Save keeps them."""
        unchanged = self._opened is not None and self._state() == self._opened
        self._show_read()
        # What was confirmed for plain http, or is held back from it, could
        # not be told without the keys.
        self._take_plain()
        self._refresh_held_back()
        if unchanged:
            self._opened = self._state()  # nothing typed yet: Close asks about nothing
        self.unlock_button.hide()
        self.unlock_note.setText("The keychain is unlocked: the saved keys are read.")

    def _show_read(self) -> None:
        """Each key, and each address's password, the keychain held back and
        the settings in use have now, into its field where that is still as it
        opened. A field that has shown it is like any other from then on:
        emptied, the key is removed (it was kept, and said nothing)."""
        config = self.config
        endpoints = self._endpoints_as_typed()
        for index, (origin, copy) in enumerate(zip(self._origins, endpoints, strict=True)):
            saved = config.endpoint_named(origin) if origin is not None else None
            if saved is not None:
                read = self._read_of(f"provider:{origin}", saved, copy.api_key, copy.base_url)
                endpoints[index] = copy.model_copy(update=read)
        if self._selected is not None:
            self._load_endpoint_fields()
        private = config.private_provider
        if private_service_of(private) != self._private_shown:
            private = None  # the fields are another service's now
        for slot, key, address, saved in (
            ("embeddings", self.embed_api_key, self.embed_base_url, config.embedding_provider),
            ("images", self.image_key, self.image_url, config.image_endpoint),
            ("videos", self.video_key, self.video_url, config.video_endpoint),
            ("private", self.private_key, self.private_url, private),
        ):
            if saved is None:
                continue
            read = self._read_of(slot, saved, key.text(), address.text())
            for field, value in ((key, read.get("api_key")), (address, read.get("base_url"))):
                if value is not None:
                    field.setText(value)

    def _read_of(self, slot: str, saved: KeyHolder, key: str, address: str) -> dict[str, str]:
        """What `_show_read` puts in one endpoint's fields, which hold `key`
        and `address`: they are shown from here on."""
        read = {}
        if slot in self._unread_at_open and saved.api_key and not key.strip():
            read["api_key"] = saved.api_key
            self._unread_at_open.discard(slot)
        slot = f"{keychain.ADDRESS}{slot}"
        if slot in self._unread_at_open and self._less_its_password(saved.base_url, address):
            read["base_url"] = saved.base_url
            self._unread_at_open.discard(slot)
        return read

    @staticmethod
    def _less_its_password(saved: str, typed: str) -> bool:
        return saved != typed.strip() and without_password(saved) == typed.strip()

    def _keep_read_meanwhile(self, typed: Config, unread: Collection[str]) -> None:
        """A key (or an address's password) of the slots `unread`, held back by
        the keychain as the fields were read into `typed`, and given since: the
        one in use is kept. Taken as emptied, Save would have deleted it. By
        the name each endpoint was saved under, never by the one it has now:
        that may have been another's."""
        was = {
            f"provider:{settings.name}": f"provider:{origin}" if origin is not None else None
            for origin, settings in zip(self._origins, typed.providers, strict=True)
        }
        current = dict(keychain.slots(self.config))
        for slot, holder in keychain.slots(typed):
            saved = was.get(slot, slot)
            if saved in unread and not holder.api_key and saved in current:
                holder.api_key = current[saved].api_key
        addresses = dict(keychain.address_slots(self.config))
        for slot, holder in keychain.address_slots(typed):
            slot = slot.removeprefix(keychain.ADDRESS)
            saved = f"{keychain.ADDRESS}{was.get(slot, slot)}"
            if saved in unread and saved in addresses:
                address = addresses[saved].base_url
                if self._less_its_password(address, holder.base_url):
                    holder.base_url = address

    def _route_endpoint(self, model: str) -> str | None:
        """The address of the endpoint a model's reference resolves to, as
        typed, for the field's route; None for one the dialog hasn't."""
        endpoint, _bare = self._resolve(model)
        return (endpoint.base_url.strip() or None) if endpoint is not None else None

    def _field_privacy(self, model: str) -> Privacy:
        """How private a model reference is on the endpoint it resolves to,
        as typed (providers/privacy.py)."""
        endpoint, _bare = self._resolve(model)
        return privacy_for(model, endpoint)

    def _private_field_privacy(self, model: str) -> Privacy:
        """How private a model is on the private endpoint as typed."""
        return privacy_at(model, self.private_url.text().strip(), self._private_api())

    def _private_service(self) -> str:
        """The service chosen for private scenes (`PRIVATE_SERVICES`)."""
        combo = getattr(self, "private_service", None)
        return (combo.currentData() if combo is not None else None) or "nanogpt"

    def _private_api(self) -> str:
        """What the private endpoint speaks, by the service chosen: Tinfoil's
        own protocol, OpenAI's for Chutes (its -TEE models are sealed by their
        own client whatever it speaks), or what it spoke (never a sealed one
        it was moved off)."""
        if self._private_service() == "tinfoil":
            return "tinfoil"
        if self._private_service() == "chutes":
            return "openai"
        existing = self.config.private_provider
        api = existing.api if existing is not None else "auto"
        return "auto" if api in SEALED_APIS else api

    def _on_private_service(self, *_args) -> None:
        """Another service: its own address and key, kept apart from the one
        left (each is bound to its own address when saved: the standard)."""
        left = self._private_shown
        self._private_by_service[left] = (self.private_url.text(), self.private_key.text())
        chosen = self._private_service()
        default = next(url for value, _label, url in PRIVATE_SERVICES if value == chosen)
        url, key = self._private_by_service.get(chosen, (default, ""))
        self.private_url.setText(url)
        self.private_key.setText(key)
        self._private_shown = chosen
        self.private_model.setPlaceholderText(PRIVATE_MODEL_HINTS[chosen])
        self.private_model._show_privacy(self.private_model.text())
        self.private_attest.model_changed(self.private_model.text())
        self.private_service_note.setVisible(chosen == "chutes")

    def _routed_field(self, text: str, role: str = "") -> ModelField:
        """A role's model field, with its route beside it (NanoGPT only) and
        the models measured for it under Recommended."""
        browse = self._browse_route if self._catalog is not None else None
        return ModelField(
            text,
            self._browse,
            privacy_of=self._field_privacy,
            route_endpoint=self._route_endpoint,
            browse_route=browse,
            hosts_of=self._hosts_of,
            recommended=RECOMMENDED_TEXT_MODELS.get(role, ()),
            qualify_recommended=self._qualify_recommended,
            # The story model plays the storyteller, whose prompt SealedLore
            # words its own way for some models; no other role's is.
            role="storyteller" if role == "story" else (role or "side"),
        )

    def _hosts_of(self, model: str) -> tuple[str, ...] | None:
        """A model's hosts from the endpoint's list; None until it's loaded."""
        models = self._catalog.models if self._catalog is not None else None
        if not models:
            return None
        info = models.get(model)
        return info.hosts if info is not None else ()

    def _browse_route(self, current: str, route: ModelRoute | None):
        return pick_model_and_route(
            self._catalog,
            self._model_source,
            current,
            route,
            self._route_endpoint,
            self,
            privacy_of=self._field_privacy,
        )

    def _show_routes(self, *_args) -> None:
        for field in getattr(self, "_route_fields", {}).values():
            field._show_route()

    def _models_tab(self) -> QWidget:
        """Every text model the app calls, by what it does. They were spread
        over five tabs (Provider, Context, Lore, Images, Private)."""
        provider = self.config.active_provider()
        widget = QWidget()
        form = QFormLayout(widget)
        intro = QLabel(
            "Every model the app calls on this endpoint, by what it does. A blank one "
            "uses the model named in grey. The image model is under Images, and the "
            "private scene model under Private. On NanoGPT, Route… beside a model "
            "chooses which of its hosts serves it (billed pay-as-you-go)."
        )
        intro.setObjectName("hintLabel")
        intro.setWordWrap(True)
        form.addRow(intro)
        if self.story is not None and not self.story.chat and self.story.defaults.own_models():
            own = QLabel(
                "The open story has models of its own, which stay as they are: Story → Setup "
                "→ Models."
            )
            own.setObjectName("hintLabel")
            own.setWordWrap(True)
            form.addRow(own)

        # A new setup starts on Sonnet 4.6 rather than a blank field: one
        # thing fewer before the first story. On Tinfoil, Chutes or Kitani, that
        # service's own (NanoGPT's id would fail there).
        default = self._default_endpoint()
        self.model = self._routed_field(
            (provider.model if provider else "")
            or recommended_story_model(default.base_url, default.api),
            "story",
        )
        self.model.setPlaceholderText(DEFAULT_STORY_MODEL)
        self.model.setToolTip("The storyteller: writes every passage.")
        # A story goes with this unless it has a model of its own (Story →
        # Setup → Models); a chat has its own, and only a change made here
        # moves it. Compared with the field as it opened, so the default filled
        # into a blank field doesn't count as a change either.
        self._model_at_open = self.model.text().strip()
        form.addRow("Story model", self.model)

        self.summarization_model = self._routed_field(self.config.summarization_model or "")
        self.summarization_model.setPlaceholderText("same as the story's model")
        self.summarization_model.setToolTip(
            "Writes the chapters as the story is archived, and merges them."
        )
        form.addRow("Summarisation model", self.summarization_model)

        self.authoring_model = self._routed_field(self.config.authoring_model or "")
        self.authoring_model.setPlaceholderText("same as the story's model")
        self.authoring_model.setToolTip(
            "Drafts stories from a premise and reviews settings. Occasional calls the "
            "whole story rests on, so a stronger model (e.g. anthropic/claude-opus-5) "
            "can be worth it here."
        )
        form.addRow("Authoring model", self.authoring_model)

        self.keep_scene = QCheckBox("Keep the scene up to date after every passage")
        self.keep_scene.setChecked(self.config.scene_reads == "every_turn")
        self.keep_scene.setToolTip(
            "After each passage, a small model reads who came in, who left, where the "
            "scene moved and whether it is private, and the Scene page follows (with an "
            "Undo). One extra call per passage, on the scene model below, or on the "
            "story's summarisation model (then its story model) when that is blank. "
            "Off, the roster is kept by hand as before."
        )
        form.addRow(self.keep_scene)
        self.pick_looks = QCheckBox("Choose characters' looks after every passage")
        self.pick_looks.setChecked(self.config.look_picks == "every_turn")
        self.pick_looks.setToolTip(
            "After each passage, the scene model chooses which of their labelled pictures each "
            "character in it is shown with (the People page). Only for someone with more than "
            "one picture, so a story without looks makes no call."
        )
        form.addRow(self.pick_looks)
        # A new setup starts with the recommended models for the small calls
        # (models/config.py); one already saved keeps what it has, blanks too.
        fresh = recommended_models(default.base_url, default.api) if provider is None else {}
        self.scene_model = self._routed_field(
            self.config.scene_model or fresh.get("scene_model", ""), "scene_model"
        )
        self.scene_model.setPlaceholderText("same as the story's summarisation model")
        self.scene_model.setToolTip(
            "Reads the scene after every passage: about 2k tokens in and 150 out, on "
            "every turn, and in a story with a plot the plot's clock and facts beside "
            "it. It needs a model that reasons: fast ones that don't miss about half "
            "the arrivals and departures. Use recommended models fills in the one that "
            "measured best."
        )
        form.addRow("Scene model", self.scene_model)

        self.plot_reads = QCheckBox("Keep a plot's clock and facts after every passage")
        self.plot_reads.setChecked(self.config.plot_reads)
        self.plot_reads.setToolTip(
            "Only for stories with a plot. After each passage, the scene model reads how "
            "much story time passed and which of the plot's facts changed, and the Plot "
            "page follows (with an Undo). Off, they change only when you set them; an event "
            "the storyteller was told to begin still counts as begun when the passage "
            "brings in who it brings, and one never shown after six passages is taken as "
            "happened (or waits again), so no event is sent over and over."
        )
        form.addRow(self.plot_reads)
        self.plot_model = self._routed_field(
            self.config.plot_model or fresh.get("plot_model", ""), "plot_model"
        )
        self.plot_model.setPlaceholderText("same as the scene model")
        self.plot_model.setToolTip(
            "Decides when a plot's events happen: a small call before the passage "
            "starts, on the turns an event could begin, so a quick, steady model is "
            "right here. Use recommended models fills in the one that measured best."
        )
        form.addRow("Plot model", self.plot_model)

        self.lore_model = self._routed_field(self.config.lore_model, "lore_model")
        self.lore_model.setPlaceholderText("same as the scene model")
        self.lore_model.setToolTip(
            "Picks lore after each passage when a lorebook is too large to send whole and "
            'Lore → Large lorebooks is "Model picks". The default is a NanoGPT model id; '
            "on another endpoint pick one it lists (Choose), or leave it blank to use "
            "the scene model."
        )
        form.addRow("Lore model", self.lore_model)

        self.image_prompt_model = self._routed_field(self.config.image_prompt_model or "")
        self.image_prompt_model.setPlaceholderText("same as the story's model")
        self.image_prompt_model.setToolTip(
            "Writes the image prompt from the story. The story's own model rides its cached "
            "prompt, so it is cheap and has read everything."
        )
        form.addRow("Image prompt writer", self.image_prompt_model)

        self.record_model = self._routed_field(self.config.record_model or "", "record_model")
        self.record_model.setPlaceholderText("same as the scene model")
        self.record_model.setToolTip(
            "Keeps the public record for characters played by their own model (a trial): "
            "after each passage, what everyone where the story is set knows by now, so a "
            "character who was away knows what they would have heard. It reads one passage "
            "at a time, so a cheap model does well here."
        )
        self.public_record = QCheckBox("Keep a public record for characters on their own models")
        self.public_record.setChecked(self.config.public_record)
        self.public_record.setToolTip(
            "Only in a story with a character played by their own model (a trial): after each "
            "passage, what everyone where the story is set knows by now, so one who was away "
            "knows what they would have heard. Untick and they know only what they saw."
        )
        form.addRow(self.public_record)
        form.addRow("Public record model", self.record_model)

        self.recommended = QPushButton("Use recommended models")
        self.recommended.setToolTip(
            "Fill in the models that measured well for the small calls made on every turn "
            "(the scene, the plot, picking lore). Left blank they run on the story model, "
            "which costs far more. Nothing is saved until you press Save."
        )
        self.recommended.clicked.connect(self._fill_recommended)
        # Says whose recommendations the button fills in: the current default
        # endpoint's service (`_sync_recommended_for`, kept as endpoints change).
        self.recommended_for = QLabel()
        self.recommended_for.setObjectName("hintLabel")
        self.recommended_for.setWordWrap(True)
        self.recommended_note = QLabel()
        self.recommended_note.setObjectName("hintLabel")
        self.recommended_note.setWordWrap(True)
        self.recommended_note.hide()
        self.speed_test = QPushButton("Test speed…")
        self.speed_test.setToolTip(
            "Send each model chosen here (and the private model) one short request and "
            "show how long its first word takes and how fast the rest comes. A model used "
            "for several things is tested once. Uses the fields as they stand, saved or not."
        )
        self.speed_test.clicked.connect(self._test_speed)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.recommended)
        row.addWidget(self.speed_test)
        row.addStretch(1)
        form.addRow(self.recommended_for)
        form.addRow(row)
        form.addRow(self.recommended_note)
        self._sync_recommended_for()

        # Each role's route: which of NanoGPT's hosts serves its model.
        self._route_fields = {
            "story": self.model,
            "summarisation": self.summarization_model,
            "authoring": self.authoring_model,
            "scene": self.scene_model,
            "plot": self.plot_model,
            "lore": self.lore_model,
            "image_prompt": self.image_prompt_model,
            "record": self.record_model,
        }
        for role, field in self._route_fields.items():
            field.set_route(self.config.model_routes.get(role))
        self._profile_row(form)
        # A chat open: its own route is the Story field's, as its model is.
        self._route_at_open = self.model.effective_route()
        self.base_url.textChanged.connect(self._show_routes)
        # Which models have a choice of host is in the endpoint's list: the
        # one Browse… uses, fetched now on NanoGPT (kept an hour).
        self._watching_catalog = self._catalog is not None
        if self._catalog is not None:
            self._catalog.changed.connect(self._show_routes)
            if self._fetch_models and any(on_nanogpt(p.base_url) for p in self._endpoints):
                self._catalog.ensure(self._model_source)
        return widget

    # --- model profiles ---------------------------------------------------

    def _profile_row(self, form: QFormLayout) -> None:
        """Profiles over the fields (gui/profile_row.py): choosing one fills
        them, Save as… keeps them under a name; kept on Save."""

        def default() -> str | None:
            return self._default_endpoint().name

        self.profiles = ProfileRow(
            built_in=lambda: built_in_profiles(self._endpoints_as_typed(), default()),
            saved=self.config.model_profiles,
            fields=self._profile_fields,
            default=default,
            from_saved=lambda saved: from_saved(saved, default()),
        )
        self.profiles.chosen.connect(self._use_profile)
        self._filling_profile = False
        for field in self._route_fields.values():
            field.textChanged.connect(self._profile_fields_changed)
            field.routeChanged.connect(self._profile_fields_changed)
        self.base_url.textChanged.connect(self._profile_fields_changed)
        # Under the page's own words, over the fields it fills.
        form.insertRow(1, "Profile", self.profiles)

    def _profile_fields(self) -> tuple[dict[str, str], dict[str, ModelRoute | None]]:
        fields = self._route_fields
        return (
            {role: field.text().strip() for role, field in fields.items()},
            {role: field.effective_route() for role, field in fields.items()},
        )

    def _profile_fields_changed(self, *_args) -> None:
        if not self._filling_profile and hasattr(self, "profiles"):
            self.profiles.refresh()

    def _use_profile(self, profile: Profile) -> None:
        """A profile's models into the fields, as it holds them (a blank
        stays blank: the job goes to the one it falls back to)."""
        self._filling_profile = True
        try:
            for role, field in self._route_fields.items():
                field.setText(profile.models.get(role, ""))
                field.set_route(profile.routes.get(role))
        finally:
            self._filling_profile = False
        note = f"{profile.name}'s models are filled in. Save to keep them."
        if profile.name == PRIVATE and profile.built_in:
            note += " " + self._still_unencrypted()
        self.recommended_note.setText(note)
        self.recommended_note.show()

    def _still_unencrypted(self) -> str:
        """What leaves this computer unencrypted with every text model
        end-to-end encrypted, as the other pages stand."""
        still = []
        if self.embeddings_enabled.isChecked() and not self._embedded_here():
            still.append(
                "the lore sent for embeddings, while Lore → Retrieve lore semantically is on "
                "and Made by is an endpoint on another machine"
            )
        if self.lore_selector.currentData() == "jev":
            still.append("what Jev is shown to pick lore, while Lore → Large lorebooks uses it")
        api = self.image_api.currentData()
        url = self.image_url.text().strip() or LOCAL_IMAGE_ADDRESSES.get(api, "")
        drawn = where_drawn(api, url)
        if drawn == "on this computer":
            still.append("videos, whose endpoint is its own (pictures stay on this computer)")
        elif drawn:
            still.append("pictures, over your own network to their server; videos")
        else:
            still.append("pictures and videos, whose endpoints are their own")
        return "Still sent unencrypted: " + "; ".join(still) + "."

    def speed_targets(self) -> list[SpeedTarget]:
        """Every distinct model the fields name, as they stand, each on the
        endpoint its reference resolves to (as typed). Raises ValueError
        when an endpoint can't be used as typed."""
        endpoints = self._endpoints_as_typed()
        for settings in endpoints:
            if not settings.base_url.strip():
                raise ValueError(
                    f"Set the base URL of {settings.name or 'the new endpoint'} first."
                )
            require_https(settings.base_url.strip())

        def role(
            name: str, field: ModelField, fallback: str | None = None, kind: CallKind = "side"
        ) -> Role:
            # Each field's route, as its role sends it (engine/routing.py);
            # a reference naming an endpoint the dialog hasn't is left out.
            model = field.text().strip()
            endpoint, _bare = self._resolve(model) if model else (None, "")
            route = field.effective_route()
            return Role(
                name,
                field.text(),
                endpoint,
                fallback,
                route_body(route, model),
                describe(route),
                kind=kind,
            )

        roles = [role("Story", self.model, kind="story")]
        roles += self._story_roles()
        roles += [
            role("Summarisation", self.summarization_model, "Story"),
            role("Authoring", self.authoring_model, "Story"),
            role("Scene", self.scene_model, "Summarisation"),
            role("Plot", self.plot_model, "Scene"),
            role("Lore", self.lore_model, "Scene"),
            role("Image prompt writer", self.image_prompt_model, "Story"),
            role("Public record", self.record_model, "Scene"),
        ]
        private = self._private_test_settings()
        if private is not None and private.model.strip():
            roles.append(Role("Private", private.model, private, kind="story"))
        # The levels as they stand in the Generation tab, saved or not.
        return plan_targets(roles, reasoning_for=self._sent_to)

    def _story_roles(self) -> list[Role]:
        """The open story's own models, as its calls send them."""
        if self.story is None:
            return []
        defaults = self.story.defaults
        roles = []
        for role, own in defaults.own_models().items():
            if role == "story" and own == self.model.text().strip():
                continue
            route = (
                defaults.main_route
                if role == "story" and self.story.chat
                else defaults.model_routes.get(role)
            )
            endpoint, _bare = self._resolve(own)
            body = (
                route_body(route, own)
                if endpoint is not None and routable(endpoint.base_url, own)
                else {}
            )
            name = "This story" if role == "story" else f"This story: {role.replace('_', ' ')}"
            kind = "story" if role == "story" else "side"
            roles.append(Role(name, own, endpoint, None, body, describe(route), kind=kind))
        return roles

    def _test_speed(self) -> None:
        try:
            targets = self.speed_targets()
        except ValueError as exc:
            self.recommended_note.setText(str(exc))
            self.recommended_note.show()
            return
        if not self._may_send(self._keys_sent_by(targets)):
            return
        # Again, as the endpoints now stand: a key just confirmed for plain
        # http goes with the copies the test sends (`_may_send`).
        targets = self.speed_targets()
        dialog = SpeedTestDialog(targets, self, prices=self.config.model_prices)
        dialog.exec()
        dialog.deleteLater()

    def _keys_sent_by(self, targets: list[SpeedTarget]) -> list[SentPlain]:
        """The keys Test speed… would send unencrypted, named as Save names
        them: the endpoints its models are on, and the private one."""
        known = endpoint_keys(self._endpoints_as_typed()) + self._private_keys()
        sent = []
        for target in targets:
            settings = target.settings
            named = next(
                (
                    entry
                    for entry in known
                    if entry.key == settings.api_key
                    and _same_host(entry.address, settings.base_url)
                ),
                None,
            )
            sent.append(
                named
                or SentPlain("Models", settings.name, settings.base_url.strip(), settings.api_key)
            )
        return _plain(sent)

    def _recommending_endpoint(self) -> ProviderConfig | None:
        """The endpoint whose models Use recommended models fills in: the
        default one when its service is one we know the models of, else the
        NanoGPT endpoint, else the first endpoint of a known service."""
        endpoints = self._endpoints_as_typed()
        default = endpoints[self._default_index]
        if recommended_models(default.base_url, default.api):
            return default
        nano = self._nanogpt_endpoint()
        if nano is not None:
            return nano
        return next((p for p in endpoints if recommended_models(p.base_url, p.api)), None)

    def _sync_recommended_for(self) -> None:
        """The line over Use recommended models: whose recommendations it
        fills in, as the endpoints stand now."""
        if not hasattr(self, "recommended_for"):
            return  # the Models page isn't built yet
        default = self._default_endpoint()
        endpoint = self._recommending_endpoint()
        if endpoint is None:
            text = (
                f"Use recommended models has nothing for the default endpoint, {default.name}: "
                "its recommendations are for NanoGPT, Tinfoil, Chutes and Kitani. Choose a "
                "small, fast model for the scene and the plot with Choose."
            )
        else:
            service = SERVICE_LABELS[endpoint_service(endpoint.base_url, endpoint.api)]
            if endpoint.name == default.name:
                which = (
                    default.name
                    if default.name.casefold() == service.casefold()
                    else f"{default.name} ({service})"
                )
                text = (
                    "Use recommended models fills in the models recommended for the default "
                    f"endpoint, {which}."
                )
            else:
                text = (
                    f"The default endpoint, {default.name}, has no recommended models: Use "
                    f"recommended models fills in {service}'s, on {endpoint.name}."
                )
        self.recommended_for.setText(text)

    def _fill_recommended(self) -> None:
        """Put the recommended model in each field it has one for: the models
        of the default endpoint's service (models/config.py SERVICE_MODELS),
        else NanoGPT's, named with their endpoint when it isn't the default
        one; with no endpoint of a service we know, the author is told where
        to look."""
        endpoint = self._recommending_endpoint()
        found = recommended_models(endpoint.base_url, endpoint.api) if endpoint else {}
        nano = endpoint is not None and on_nanogpt(endpoint.base_url)
        default = self._default_endpoint().name
        filled = []
        for name, model in found.items():
            ref = (
                self._qualify_recommended(model) if nano else qualify(endpoint.name, model, default)
            )
            getattr(self, name).setText(ref)
            filled.append(ref)
        where = ""
        if endpoint is not None:
            service = SERVICE_LABELS[endpoint_service(endpoint.base_url, endpoint.api)]
            where = f"{service}'s recommended models"
            if endpoint.name.casefold() != service.casefold():
                where += f", for {endpoint.name}"
        self.recommended_note.setText(
            f"Filled in {where}: " + ", ".join(filled) + ". Save to keep them."
            if found
            else "The recommendations are for NanoGPT, Tinfoil, Chutes and Kitani. On these "
            "endpoints, choose a small, fast model for the scene and plot with Choose"
        )
        self.recommended_note.show()

    def _role_model(self, field: ModelField) -> str:
        """A role's model as typed. A recommended id left in the field of a
        new setup that isn't the default endpoint's own service's is a blank:
        the id would fail on every turn there."""
        text = field.text().strip()
        if self._provider_at_open is None:
            default = self._default_endpoint()
            here = set(recommended_models(default.base_url, default.api).values())
            if text in recommended_side_ids() and text not in here:
                return ""
        return text

    def _generation_tab(self) -> QWidget:
        """For every story: it was each story's own, and so could not be set
        with no story open (the author, Sept 30 2026)."""
        params = self.config.generation
        widget = QWidget()
        form = QFormLayout(widget)

        self.temperature = self._double_field(params.temperature, maximum=2.0)
        self.top_p = self._double_field(params.top_p, maximum=1.0)
        self.max_tokens = self._int_field(params.max_tokens, maximum=200_000)
        self.presence_penalty = self._double_field(params.presence_penalty, maximum=2.0)
        self.frequency_penalty = self._double_field(params.frequency_penalty, maximum=2.0)
        self.seed = self._int_field(params.seed, maximum=2_147_483_647)
        self.stop = QLineEdit(", ".join(params.stop))
        self.stop.setPlaceholderText("comma-separated")

        self.reasoning_story = self._level_combo(self.config.reasoning_story)
        self.reasoning_side = self._level_combo(self.config.reasoning_side)
        self.reasoning_story_note = _note_label()
        self.reasoning_side_note = _note_label()
        self.reasoning_caught = _note_label()
        self.reasoning_story.currentIndexChanged.connect(self._show_reasoning)
        self.reasoning_side.currentIndexChanged.connect(self._show_reasoning)
        self.model.textChanged.connect(self._show_reasoning)

        # How much the models reason first: it is what decides how long a
        # turn waits. The sampling numbers most people never touch.
        form.addRow("Story model reasoning", self.reasoning_story)
        form.addRow(self.reasoning_story_note)
        form.addRow("Other calls' reasoning", self.reasoning_side)
        form.addRow(self.reasoning_side_note)
        form.addRow(self.reasoning_caught)
        self.max_tokens.setToolTip(
            "The longest a reply may run, reasoning included. The passage's length is "
            "set by Length in the composer and the Style page, not this."
        )
        form.addRow("Max tokens", self.max_tokens)

        # How the storyteller is reminded to write, on every turn of every
        # story: both measured to help, both the author's to turn off.
        self.prose_reminders = QCheckBox("Keep the prose fresh")
        self.prose_reminders.setChecked(self.config.prose_reminders)
        self.prose_reminders.setToolTip(
            "Reminds the storyteller each turn to write plainly and let people speak and "
            "act, and when its recent passages keep leaning on the same turns of phrase "
            "(counted on this computer, no model asked), names them so the next passage "
            "does without."
        )
        form.addRow(self.prose_reminders)
        self.storyteller_moves = QCheckBox("Let the storyteller make the next move when I wait")
        self.storyteller_moves.setChecked(self.config.storyteller_moves)
        self.storyteller_moves.setToolTip(
            "When your turn only waits, watches or says next to nothing, or a Direction "
            "lets time pass, the storyteller is asked to have something happen and to end "
            "where your character can answer it, with a little more room in a story whose "
            "passages match your turn. Never in a story whose world is set to quiet."
        )
        form.addRow(self.storyteller_moves)

        sampling = Fold(form, "Sampling (advanced)")
        intro = QLabel("For the story model's passages and questions, in every story:")
        intro.setObjectName("hintLabel")
        intro.setWordWrap(True)
        sampling.add_row(intro)
        sampling.add_row("Temperature", self.temperature)
        sampling.add_row("Top p", self.top_p)
        sampling.add_row("Presence penalty", self.presence_penalty)
        sampling.add_row("Frequency penalty", self.frequency_penalty)
        sampling.add_row("Seed", self.seed)
        sampling.add_row("Stop sequences", self.stop)
        hint = QLabel(
            "At its lowest each value reads “unset”: it isn't sent, and the model's own "
            "default is used."
        )
        hint.setObjectName("hintLabel")
        hint.setWordWrap(True)
        sampling.add_row(hint)
        self._show_reasoning()
        return widget

    def _level_combo(self, level: str) -> QComboBox:
        combo = QComboBox()
        for value in REASONING_LEVELS:
            combo.addItem(LEVEL_LABELS[value], value)
        combo.setCurrentIndex(max(0, combo.findData(level)))
        combo.setToolTip(
            "As low as possible sends nothing to a model that reasons only when asked, "
            "and its lowest level to one that reasons anyway (NanoGPT says which models "
            "do; any other is noticed from its replies). The other levels map to the "
            "nearest one the model lists."
        )
        return combo

    def _reasoning_levels(self) -> dict[str, ReasoningLevel]:
        return {
            "story": self.reasoning_story.currentData(),
            "side": self.reasoning_side.currentData(),
        }

    def _sent_to(self, kind: CallKind, model: str) -> ReasoningConfig:
        """What the level as it stands would send `model`, from what the
        config knows of it (nothing is fetched here)."""
        facts = self.config.model_reasoning.get(model)
        return reasoning_for(
            self._reasoning_levels()[kind], model, facts, privacy=self._field_privacy(model)
        )

    def _show_reasoning(self) -> None:
        story_model = self.model.text().strip()
        if story_model:
            sent = describe_reasoning(self._sent_to("story", story_model))
            own = default_note(self.config.model_reasoning.get(story_model))
            self.reasoning_story_note.setText(f"Sends {story_model}: {sent}. {own}".rstrip())
        else:
            self.reasoning_story_note.setText("")
        self.reasoning_side_note.setText(
            "For the scene and plot reads, summaries, the review, drafts and the picture "
            "prompt writer."
        )
        # A copy: a background reply may add a model to it while this reads.
        caught = sorted(
            model
            for model, facts in dict(self.config.model_reasoning).items()
            if reasons_unasked(facts)
        )
        self.reasoning_caught.setText(
            "Caught reasoning without being asked, so asked for their lowest level: "
            + ", ".join(caught)
            + "."
            if caught
            else ""
        )
        self.reasoning_caught.setVisible(bool(caught))

    def _context_tab(self) -> QWidget:
        """Budget and archival (§5). Shown with or without a story: only the
        budget belongs to one."""
        widget = QWidget()
        form = QFormLayout(widget)

        self.budget = QSpinBox()
        self.budget.setRange(1_000, 1_000_000)
        self.budget.setSingleStep(1_000)
        # As the cast's room and the private budget beside it say theirs.
        self.budget.setGroupSeparatorShown(True)
        self.budget.setSuffix(" tokens")
        self.budget.setValue(
            self.story.defaults.context_token_budget if self.story is not None else 60_000
        )
        self.budget.setToolTip(
            "How many tokens the storyteller's whole prompt may use each turn: the rules, "
            "world, cast and chapter summaries as well as the recent story word for word. "
            "More keeps more of the story verbatim, at a higher cost per turn. Claude "
            "Sonnet's storytelling degrades past about 60,000."
        )
        self.budget.setEnabled(self.story is not None)

        # The cast's room: a share of the budget, or a fixed number of tokens.
        self.cast_limit = QComboBox()
        self.cast_limit.addItem("A share of the budget", "share")
        self.cast_limit.addItem("A fixed number of tokens", "tokens")
        self.cast_limit.setCurrentIndex(self.cast_limit.findData(self.config.cast_limit))
        self.cast_share = QSpinBox()
        self.cast_share.setRange(2, 60)
        self.cast_share.setSuffix("%")
        self.cast_share.setValue(round(self.config.cast_share * 100))
        self.cast_tokens = QSpinBox()
        self.cast_tokens.setRange(0, 500_000)
        self.cast_tokens.setSingleStep(1_000)
        self.cast_tokens.setGroupSeparatorShown(True)
        self.cast_tokens.setSuffix(" tokens")
        self.cast_tokens.setValue(self.config.cast_token_cap)
        for control in (self.cast_limit, self.cast_share, self.cast_tokens):
            control.setToolTip(
                "Every main cast card is sent on every turn. While their cards fit this "
                "room they go whole; past it, the largest are sent condensed, and the Cast "
                "board says which. A share grows and shrinks with each story's budget."
            )
        cast_room = QWidget()
        cast_row = QHBoxLayout(cast_room)
        cast_row.setContentsMargins(0, 0, 0, 0)
        cast_row.addWidget(self.cast_limit)
        cast_row.addWidget(self.cast_share)
        cast_row.addWidget(self.cast_tokens)
        cast_row.addStretch(1)
        self.cast_limit.currentIndexChanged.connect(self._show_cast_limit)
        self._show_cast_limit()

        self.auto_archive = QCheckBox("Archive automatically when the budget is reached")
        self.auto_archive.setChecked(self.config.auto_archive)
        self.auto_archive.setToolTip(
            "Chapters are written in the background as the story nears its budget, so no "
            "turn waits for them. Off, a banner offers to archive when the prompt is over "
            "budget, and the oldest turns are left out until you do."
        )

        self.story_ledger = QCheckBox("Keep a story ledger beside the chapters")
        self.story_ledger.setChecked(self.config.story_ledger)
        self.story_ledger.setToolTip(
            "A point-form record, updated with each chapter, of how people stand with each "
            "other, who knows what, open promises and where things stand. It keeps quiet "
            "facts that summaries lose, for about 1,200 more prompt tokens and one more "
            "call per chapter."
        )

        self.plot_chapter_days = QCheckBox("Head a plot story's chapters with their days")
        self.plot_chapter_days.setChecked(self.config.plot_chapter_days)
        self.plot_chapter_days.setToolTip(
            "In a story with a plot, each chapter summary is headed with the story days it "
            'covers, from the plot\'s clock ("Chapter 4 · days 12–15"), so the storyteller '
            "can tell how long ago things happened. Never in a story without a plot."
        )

        self.chunk_turns = QSpinBox()
        self.chunk_turns.setRange(2, 100)
        self.chunk_turns.setValue(self.config.archive_chunk_turns)

        self.archive_target = QSpinBox()
        self.archive_target.setRange(20, 95)
        self.archive_target.setSingleStep(5)
        self.archive_target.setSuffix("%")
        self.archive_target.setValue(round(self.config.archive_target_ratio * 100))
        self.archive_target.setToolTip(
            "Once archival starts it keeps taking whole chapters until the prompt is "
            "this share of the budget. Lower means fewer, larger archival runs and "
            "many more turns between them; higher means it stops sooner and returns "
            "to the budget within a few turns."
        )

        self.summary_words = QSpinBox()
        self.summary_words.setRange(50, 2_000)
        self.summary_words.setSingleStep(25)
        self.summary_words.setValue(self.config.summary_target_words)

        self.recall = QComboBox()
        for label, value in RECALL_CHOICES:
            self.recall.addItem(label, value)
        current = f"{self.config.recall}|{self.config.recall_in}"
        self.recall.setCurrentIndex(
            next(
                (i for i, (_, value) in enumerate(RECALL_CHOICES) if value == current),
                next(
                    i
                    for i, (_, value) in enumerate(RECALL_CHOICES)
                    if value.split("|")[0] == self.config.recall
                ),
            )
        )
        self.recall.setToolTip(
            "Merging condenses old chapters into a part, and detail goes. With recall, "
            "when you ask the storyteller a question (Speaking as → Question) the chapters a "
            "part stands for, or the archived passages themselves, come back into its prompt "
            "if they are about it: two at most, found by the words they share with your "
            "question and by your embeddings model. Passages are embedded the first time "
            "(about 25 seconds for a 250-exchange story), chapters in a few. In story turns "
            "too, recall brought old states back as if they were current in testing, and "
            "turns rarely needed it: use it there with care."
        )

        self.recall_carry = QSpinBox()
        self.recall_carry.setRange(0, 20)
        self.recall_carry.setSpecialValueText("Off")
        self.recall_carry.setSuffix(" turns")
        self.recall_carry.setValue(self.config.recall_carry_turns)
        self.recall_carry.setToolTip(
            "What a Question recalled stays in the storyteller's prompt for this many of "
            "your turns after it, on that branch, so the story keeps to what you were just "
            "told. Off: only the Question sees it."
        )

        scope = QLabel(
            "The context budget belongs to the open story; the rest applies to every story."
            if self.story is not None
            else "The context budget is set per story (open one); the rest applies to every story."
        )
        scope.setObjectName("hintLabel")
        scope.setWordWrap(True)
        form.addRow(scope)
        form.addRow("Context budget", self.budget)
        form.addRow("Cast cards may take", cast_room)
        form.addRow(self.auto_archive)
        chapters = Fold(form, "Chapters and recall (advanced)")
        chapters.add_row(self.story_ledger)
        chapters.add_row(self.plot_chapter_days)
        chapters.add_row("Turns per chapter", self.chunk_turns)
        chapters.add_row("Archive down to", self.archive_target)
        chapters.add_row("Summary length (words)", self.summary_words)
        chapters.add_row("Recall earlier detail", self.recall)
        chapters.add_row("Keep a Question's recall for", self.recall_carry)

        hint = QLabel(
            "When the story outgrows its budget, its oldest passages are summarised "
            "into chapters, several at a time, so it happens rarely rather than every "
            "turn; the latest passages always go as written. The model that writes the "
            "chapters is on the Models page."
        )
        hint.setObjectName("hintLabel")
        hint.setWordWrap(True)
        form.addRow(hint)
        return widget

    def _show_lore_limit(self) -> None:
        share = self.lore_limit.currentData() == "share"
        self.lore_share.setVisible(share)
        self.lore_cap.setVisible(not share)

    def _show_cast_limit(self) -> None:
        share = self.cast_limit.currentData() == "share"
        self.cast_share.setVisible(share)
        self.cast_tokens.setVisible(not share)

    def done(self, result: int) -> None:  # noqa: N802 - Qt naming
        # Nothing to wait for: the private tab's own catalog, a speed test and
        # the hosts fetch run on daemon threads, and what they bring back once
        # this dialog has gone is dropped (gui/workers.py). Closing waited up
        # to 35 seconds for each before.
        if self._watching_catalog:
            # The window's catalog outlives the dialog; once only (a second
            # disconnect warns).
            self._watching_catalog = False
            self._catalog.changed.disconnect(self._show_routes)
        # Whatever Detect, Check the server or Find a server still waits for
        # is dropped when it comes.
        self._gone = True
        super().done(result)

    def _ask_server(
        self,
        what: str,
        button: QPushButton,
        job: Callable[[], Any],
        answered: Callable[[Any, str | None], object],
    ) -> None:
        """`job()` asks a server, on a daemon thread nobody waits for
        (gui/workers.run_detached): asked on the GUI thread, it froze the
        dialog for as long as the server took (Check the server up to
        `OWN_CHECK_SECONDS`). `button` is off meanwhile; `answered(result,
        error)` runs here once it answers, unless the dialog has closed or
        the same was asked again since."""
        asking = object()
        self._asking[what] = asking
        button.setEnabled(False)

        def done(result: Any, error: str | None) -> None:
            if self._gone or self._asking.get(what) is not asking:
                return
            del self._asking[what]
            button.setEnabled(True)
            answered(result, error)

        def give_up() -> None:
            # Not answered in ASK_GIVE_UP_MS: the button is the author's
            # again, and what comes back after is dropped. It stayed off
            # until the server answered, if ever.
            done(None, f"no answer in {ASK_GIVE_UP_MS // 1000} seconds")

        run_detached(self, job, done, name=f"settings-{what}")
        QTimer.singleShot(ASK_GIVE_UP_MS, self, give_up)

    def _private_typed(self) -> tuple[str, str]:
        """The private endpoint's address and key as typed. A blank key is the
        default endpoint's, on its own host (Config.private)."""
        url = self.private_url.text().strip()
        default = self._default_endpoint()
        key = self.private_key.text() or (
            default.api_key if _same_host(url, default.base_url.strip()) else ""
        )
        return url, key

    def _private_keys(self) -> list[SentPlain]:
        """The private endpoint's key as typed, if it would go unencrypted."""
        url, key = self._private_typed()
        return _plain([SentPlain("Private", "Private scenes", url, key)])

    def _private_source(self) -> tuple[ChatProvider, str, bool]:
        url, key = self._private_typed()
        if not url:
            raise ValueError("Set the private endpoint's base URL first.")
        require_https(url)
        provider = make_chat_provider(
            ProviderConfig(
                name="private-browse",
                base_url=url,
                api_key=key,
                api=self._private_api(),
                key_in_clear_for=self._cleared(url, key),
            )
        )
        return provider, url, True

    def _private_test_settings(self) -> ProviderConfig | None:
        """The private endpoint and model as typed, for Test attestation."""
        try:
            provider, _url, _owned = self._private_source()
        except ValueError:
            return None
        provider.close()
        return provider.config.model_copy(update={"model": self.private_model.text().strip()})

    def _private_attest_settings(self) -> ProviderConfig | None:
        """Test attestation's endpoint and model, its key asked about first
        when it would go unencrypted. ValueError, said under the button: No."""
        settings = self._private_test_settings()
        if settings is not None and testable(settings.model, settings):
            if not self._may_send(self._private_keys()):
                raise ValueError("Not checked: its key would have gone unencrypted.")
            # As it now stands: a key just confirmed for plain http goes with it.
            settings = self._private_test_settings()
        return settings

    def _phone_tab(self) -> QWidget:
        """Phone access (gui/window_phone.py): only whether it starts with the
        app, and whether a phone connecting is said. Turning it on and off,
        pairing and the stories shared are File → Phone access and Phone devices…."""
        widget = QWidget()
        form = QFormLayout(widget)
        intro = QLabel(
            "Phone access lets a phone play the stories you share, from Tor Browser: "
            "SealedLore runs its own tor and gives this computer an onion address, so "
            "nothing has to be set up on your router and no port is opened. Turn it on for "
            "this run with File → Phone access; pair phones and choose the stories they may "
            "see in File → Phone devices…."
        )
        intro.setObjectName("hintLabel")
        intro.setWordWrap(True)
        form.addRow(intro)
        self.phone_on_launch = QCheckBox("Turn phone access on when SealedLore starts")
        self.phone_on_launch.setChecked(self.config.phone.start_on_launch)
        form.addRow(self.phone_on_launch)
        self.phone_notify = QCheckBox("Say when a phone connects")
        self.phone_notify.setChecked(self.config.phone.notify_connect)
        form.addRow(self.phone_notify)
        tor = find_tor()
        if tor is None:
            where = (
                "Phone access is for Linux for now."
                if sys.platform == "win32"
                else "No tor was found. The AppImage brings its own; running from source, "
                "install it (for example: sudo apt install tor). Only the program is used, "
                "never a tor service the system runs."
            )
        elif os.environ.get("SEALEDLORE_TOR") == str(tor):
            where = "The tor that comes with SealedLore."
        else:
            where = str(tor)
        tor_label = QLabel(where)
        tor_label.setWordWrap(True)
        tor_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        form.addRow("Tor:", tor_label)
        keeps = QLabel(PHONE_KEEPS)
        keeps.setObjectName("hintLabel")
        keeps.setWordWrap(True)
        form.addRow(keeps)
        return widget

    def _private_tab(self) -> QWidget:
        """The private model: where private scenes go, and nothing else does."""
        existing = self.config.private_provider
        widget = QWidget()
        form = QFormLayout(widget)
        # Who the private scenes go to: each service its own address and key.
        self.private_service = QComboBox()
        for value, label, _url in PRIVATE_SERVICES:
            self.private_service.addItem(label, value)
        shown_service = private_service_of(existing)
        self.private_service.setCurrentIndex(max(0, self.private_service.findData(shown_service)))
        self.private_service.setToolTip(
            "NanoGPT: its private/ models are end-to-end encrypted (highest privacy), its "
            "TEE/ models run in an enclave but their text passes NanoGPT's gateway (partial). "
            "Tinfoil: its own API, every model end-to-end encrypted, no relay in between "
            "(highest; preliminary). Chutes: its -TEE models sealed to one attested Chutes "
            "instance (partial; preliminary), its others not private. Another server: a "
            "local one, say, which keeps it on this machine. " + PRIVACY_LEVELS
        )
        intro = QLabel(
            "Private scenes (the Private button, under More beside Send) are played on this model "
            "alone: nothing from them reaches the story's model or any other, and only the "
            "summary you approve goes back into the story. A local server (Ollama "
            "http://localhost:11434/v1, LM Studio http://localhost:1234/v1, llama.cpp "
            "http://localhost:8080/v1) keeps it on this machine. On NanoGPT, a private/ "
            "model is end-to-end encrypted to an attested enclave; a TEE/ model runs in "
            "one, but its text still passes NanoGPT's gateway."
        )
        intro.setObjectName("hintLabel")
        intro.setWordWrap(True)
        form.addRow(intro)
        # NanoGPT's endpoint and, with the key blank, the main key: only the
        # model is left to choose. Nothing is saved until one is, so private
        # scenes stay off until the author has looked this over.
        self.private_url = QLineEdit(existing.base_url if existing else DEFAULT_BASE_URL)
        self.private_url.setPlaceholderText("http://localhost:11434/v1")
        self.private_key = QLineEdit(existing.api_key if existing else "")
        self._private_shown = shown_service
        self._private_by_service: dict[str, tuple[str, str]] = {}
        self.private_key.setEchoMode(QLineEdit.Password)
        self.private_key.setPlaceholderText(
            "blank: the main endpoint's key on the same host, else none"
        )
        # The Video page, built before this one, says when its key is this one too.
        self.private_key.textChanged.connect(self._sync_video_key_note)
        self._sync_video_key_note()
        self._private_catalog = ModelCatalog(self)

        def browse(current: str) -> str | None:
            if not self._may_send(self._private_keys()):
                return None
            return pick_model(
                self._private_catalog,
                self._private_source,
                current,
                self,
                privacy_of=self._private_field_privacy,
            )

        self.private_model = ModelField(
            existing.model if existing else "",
            browse,
            privacy_of=self._private_field_privacy,
            # It plays the storyteller in a private scene.
            role="storyteller",
        )
        self.private_model.setPlaceholderText(PRIVATE_MODEL_HINTS[shown_service])
        self.private_service_note = _note_label()
        self.private_service_note.setText(CHUTES_PRIVATE_NOTE)
        self.private_service_note.setVisible(shown_service == "chutes")
        self.private_budget = QSpinBox()
        self.private_budget.setRange(2_000, 1_000_000)
        self.private_budget.setSingleStep(1_000)
        self.private_budget.setValue(self.config.private_budget)
        self.private_budget.setSuffix(" tokens")
        self.detect_button = QPushButton("Detect")
        self.detect_button.setToolTip("Ask the server how much context the model is running with")
        self.detect_button.clicked.connect(self._detect_private_context)
        budget_row = QHBoxLayout()
        budget_row.addWidget(self.private_budget, 1)
        budget_row.addWidget(self.detect_button)
        self.detect_note = QLabel(
            "Ollama often runs a model with only 4-8k of context whatever it could take: "
            "raise it with OLLAMA_CONTEXT_LENGTH or a Modelfile's num_ctx."
        )
        self.detect_note.setObjectName("hintLabel")
        self.detect_note.setWordWrap(True)
        self.private_tee = QCheckBox("Check TEE models")
        self.private_tee.setToolTip(
            "What is checked: the enclave's Intel TDX quote, in its own signed bytes, binds "
            "its signing key to a fresh nonce of ours; the quote verifies up to Intel's "
            "root, isn't revoked and isn't a debug enclave, and Intel rates its platform; "
            "NVIDIA's signed verdict on the GPUs is for our nonce and passes; each reply's "
            "signature record recovers the attested key. Anything forged, revoked or for "
            "another nonce is refused and nothing is sent; what couldn't be checked is "
            "shown as partial. Not checked: which software the enclave runs, and, for a "
            "model RedPill serves, the machine that runs the model: what is attested is "
            "RedPill's gateway, which passes requests on, and that machine is the gateway's "
            "word. The text still passes NanoGPT's gateway. A private/ model is always "
            "attested, whatever this says: it is end-to-end encrypted to the attested "
            "enclave's key."
        )
        self.private_tee.setChecked(self.config.private_verify_tee)
        # Off by default, and said plainly (the author, Nov 11 2026): it is the
        # one call that goes to RedPill directly, not through NanoGPT.
        self.tee_upstreams = QCheckBox("Name the provider behind each TEE reply")
        self.tee_upstreams.setChecked(self.config.tee_name_upstreams)
        self.tee_upstreams_note = QLabel(TEE_UPSTREAMS_NOTE)
        self.tee_upstreams_note.setObjectName("hintLabel")
        self.tee_upstreams_note.setWordWrap(True)
        self.private_tee.toggled.connect(self.tee_upstreams.setEnabled)
        self.tee_upstreams.setEnabled(self.private_tee.isChecked())
        form.addRow("Service", self.private_service)
        form.addRow("Base URL", self.private_url)
        form.addRow("API key", self.private_key)
        form.addRow(self._key_note())
        form.addRow("Model", self.private_model)
        form.addRow(self.private_service_note)
        self.private_look_model = ModelField(
            self.config.private_look_model,
            browse,
            privacy_of=self._private_field_privacy,
            role="look",
        )
        self.private_look_model.setPlaceholderText("the scene's own model")
        self.private_look_model.setToolTip(
            "In a private scene, the model that chooses characters' looks after each passage, "
            "on the same private endpoint: a small one is quicker. Used only when the scene "
            "could move to it (an end-to-end encrypted scene to encrypted models); else the "
            "scene's own model chooses. A scene on a TEE/ model always chooses with its own "
            "model: it is the one whose enclave was attested and whose replies are checked."
        )
        # Before choosing it: does this model's enclave attest? (The author:
        # rather than start a scene and have it refused.)
        self.private_attest = AttestationButton(
            self._private_attest_settings, privacy_of=self._private_field_privacy
        )
        self.private_model.textChanged.connect(self.private_attest.model_changed)
        self.private_attest.model_changed(self.private_model.text())
        self.private_service.currentIndexChanged.connect(self._on_private_service)
        form.addRow("", self.private_attest)
        form.addRow("Model for looks", self.private_look_model)
        form.addRow("Context budget", budget_row)
        form.addRow("", self.detect_note)
        form.addRow(self.private_tee)
        form.addRow(self.tee_upstreams)
        form.addRow(self.tee_upstreams_note)
        # Its own line: as the checkbox's text it ran off the dialog.
        tee_note = QLabel(
            "For a NanoGPT TEE/ model: the enclave's attestation (Intel's and NVIDIA's "
            "signatures, for our nonce) when the scene begins, nothing sent if it's refused, "
            "and that each reply is signed by the attested key (the tooltip says what that "
            "does and doesn't prove). A private/ model is always attested."
        )
        tee_note.setObjectName("hintLabel")
        tee_note.setWordWrap(True)
        form.addRow(tee_note)
        return widget

    def _detect_private_context(self) -> None:
        url, model = self.private_url.text().strip(), self.private_model.text().strip()
        if not url or not model:
            self.detect_note.setText("Set the base URL and model first.")
            return
        try:
            require_https(url)
        except ValueError as exc:
            self.detect_note.setText(str(exc))
            return
        # The key as everything else here sends it: a blank one is the
        # default endpoint's on its own host, not the endpoint shown's.
        _url, key = self._private_typed()
        if problem := key_problem(key, "private scenes"):
            self.detect_note.setText(problem)
            return
        if not self._may_send(self._private_keys()):
            self.detect_note.setText("Not asked: its key would have gone unencrypted.")
            return
        self.detect_note.setText("Asking the server…")
        service, api = self._private_service(), self._private_api()

        def ask() -> tuple[Any, int | None]:
            try:
                if service == "tinfoil":
                    found = tinfoil_context(url, model)
                elif service == "chutes":
                    found = chutes_context(model)
                else:
                    found = detect_context(url, key, model, api=api)
                # A size is a whole number above zero, whoever stated it.
                return found, stated_count(getattr(found, "tokens", None))
            except Exception:
                # Nothing a server answers may leave the button off for good,
                # or the note saying "Asking…": it didn't say, in any way we
                # can use.
                return None, None

        self._ask_server(
            "detect",
            self.detect_button,
            ask,
            lambda answer, _error: self._context_detected(*(answer or (None, None))),
        )

    def _context_detected(self, found: Any, tokens: int | None) -> None:
        if found is None or not tokens:
            self.detect_note.setText(
                "The server didn't say. Set the budget by hand, a little under the model's context."
            )
            return
        # Leave room for the reply and a margin for counting differences.
        budget = max(2_000, int(tokens * 0.8) - 1_000)
        self.private_budget.setValue(min(budget, self.private_budget.maximum()))
        note = f"{tokens:,} tokens ({found.source}); budget set to {budget:,}."
        if not found.loaded:
            note += " That's the most it can take: check what it's loaded with."
        self.detect_note.setText(note)

    def _images_tab(self) -> QWidget:
        """Pictures: which model draws them, at what size, and who writes the prompt."""
        widget = QWidget()
        form = QFormLayout(widget)
        endpoint = self.config.image_endpoint
        self.image_url, self.image_key, self.image_api = self._media_fields(endpoint, pictures=True)
        form.addRow(_heading("Pictures of the story"))
        self._image_models = parse_image_models({"data": self.config.image_models})
        # Typed, or chosen with Browse… from a searchable table, as the text
        # models are (gui/image_picker.py).
        self.image_model = ModelField(
            family_id(self.config.image_model, self._image_models),
            self._browse_image_models if self.image_catalog is not None else None,
            pictures=self._picture_support,
        )
        self.image_model.setToolTip(
            "The model that draws. Seedream 5.0 Pro takes up to ten reference pictures "
            "and keeps characters and ships as drawn."
        )
        self.image_size = QComboBox()
        self.image_size.setEditable(True)
        self.image_model.textChanged.connect(self._fill_image_sizes)
        self._fill_image_sizes()
        self.image_size.setCurrentText(self.config.image_size)
        self.image_count = QSpinBox()
        self.image_count.setRange(1, 4)
        self.image_count.setValue(self.config.image_count)
        form.addRow("Image model", self.image_model)
        form.addRow("Size", self.image_size)
        form.addRow("Pictures per request", self.image_count)
        hint = QLabel(
            "Every prompt is shown to you, and can be changed, before anything is sent "
            "(its writer is on the Models page). The model list and prices come from the "
            "endpoint the first time you generate an image."
            if not self._image_models
            else "Every prompt is shown to you, and can be changed, before anything is sent "
            "(its writer is on the Models page)."
        )
        hint.setObjectName("hintLabel")
        hint.setWordWrap(True)
        form.addRow(hint)
        self._portrait_rows(form)
        self._place_rows(form)
        # Where pictures are drawn: the chat endpoint unless set. Most never
        # set it, so it is put away, open when it has been.
        where = Fold(form, "Picture endpoint (if not the chat endpoint's)")
        where.add_row("Address", self.image_url)
        where.add_row("API key", self.image_key)
        where.add_row(self._key_note())
        where.add_row("Service", self.image_api)
        # A server of the author's own (ComfyUI, AUTOMATIC1111 / Forge): its
        # own rows, shown while it is the service.
        self.own_server = OwnImageServer(endpoint, self._check_own_server)
        where.add_row(self.own_server)
        self._image_fold = where
        self.image_api.currentIndexChanged.connect(self._sync_own_server)
        where.button.toggled.connect(self._sync_own_server)
        where.set_open(
            bool(endpoint.base_url.strip() or endpoint.api_key) or endpoint.api in LOCAL_IMAGE_APIS
        )
        self._sync_own_server()
        return widget

    def _sync_own_server(self, *_args) -> None:
        """The picture endpoint's rows as its service wants them: a server of
        one's own starts where its program does and takes no chat key."""
        api = self.image_api.currentData()
        own = api in LOCAL_IMAGE_APIS
        self.image_url.setPlaceholderText(
            LOCAL_IMAGE_ADDRESSES[api] if own else "same as the chat endpoint"
        )
        self.image_key.setPlaceholderText(
            (
                "none, unless it asks for one (user:password for --api-auth)"
                if api == "a1111"
                else "none, unless something in front of it asks for one"
            )
            if own
            else "same as the chat key (same host only)"
        )
        self.own_server.set_service(api)
        # The fold shows its rows when it opens; this one only for its services.
        self._image_fold.form.setRowVisible(self.own_server, own and self._image_fold.is_open())

    def _check_own_server(self) -> None:
        """Check the server: ask it, as typed, for its models (`_ask_server`:
        a server that doesn't answer took the dialog with it until it timed
        out)."""
        api = self.image_api.currentData()
        url = self.image_url.text().strip() or LOCAL_IMAGE_ADDRESSES.get(api, "")
        key = self.image_key.text().strip()
        try:
            require_https(url)
            settings = LocalSettings(**self.own_server.values())
        except ValueError as exc:
            self.own_server.show_check(f"⚠ {exc}")
            return
        if problem := key_problem(key, "pictures"):
            self.own_server.show_check(f"⚠ {problem}")
            return
        # Asked about only where the key, or a password written into the
        # address, would cross the network in the clear: never for a server
        # on this computer, and for a password as for a key.
        sent = _plain([SentPlain("Images", "pictures", url, key)])
        if (key or sent) and not self._may_send(sent):
            self.own_server.show_check("Not asked: nothing was sent.")
            return
        self.own_server.show_check("Asking the server…")

        def ask() -> tuple[str, Any]:
            try:
                return "found", list_own_models(
                    url, api=api, api_key=key, local=settings, timeout_seconds=OWN_CHECK_SECONDS
                )
            except ModelAsTyped as typed:
                return "typed", typed
            except (ProviderError, ValueError) as exc:
                return "failed", str(exc)

        def answered(answer: tuple[str, Any] | None, error: str | None) -> None:
            kind, value = answer or ("failed", error)
            if kind == "typed":
                # Nothing wrong: it answered, and has no list for this
                # workflow's model. The fields keep what was typed.
                self.own_server.show_check(typed_words(api, value))
            elif kind == "failed":
                self.own_server.show_check(f"⚠ {value}")
            else:
                self._own_models_found(api, value)

        self._ask_server("own server", self.own_server.check_button, ask, answered)

    def _own_models_found(self, api: str, found: list) -> None:
        words = found_words(api, found)
        if found:
            self._image_models = found
            self._fill_image_sizes()
            ids = [model.id for model in found]
            changed = []
            for label, field in (
                ("Image model", self.image_model),
                ("Portrait model", self.portrait_model),
            ):
                if field.text().strip() not in ids:
                    field.setText(ids[0])
                    changed.append(label)
                field.show_pictures()
            if changed:
                words += (
                    f" {' and '.join(changed)} set to {ids[0]}: the models chosen "
                    "weren't this server's (choose others with Browse… once saved)."
                )
        self.own_server.show_check(words)

    def _portrait_rows(self, form: QFormLayout) -> None:
        """Portraits of the characters (Story → Draw portraits…, the Cast
        page, and the offer when a story starts)."""
        form.addRow(_heading("Portraits"))
        self.portrait_model = ModelField(
            family_id(self.config.portrait_model, self._image_models),
            self._browse_image_models if self.image_catalog is not None else None,
            pictures=self._picture_support,
            recommended=RECOMMENDED_IMAGE_MODELS["portrait_model"],
        )
        form.addRow("Portrait model", self.portrait_model)
        self.portrait_note = QLabel()
        self.portrait_note.setObjectName("hintLabel")
        self.portrait_note.setWordWrap(True)
        form.addRow(self.portrait_note)
        self.portrait_model.textChanged.connect(self._sync_portrait_note)
        self._sync_portrait_note()

    def _place_rows(self, form: QFormLayout) -> None:
        """Pictures of the places the story goes to (the author, Oct 24
        2026): kept on the place's lore entry, and behind the story's text
        while the story is there."""
        form.addRow(_heading("Places"))
        self.location_backgrounds = QCheckBox("Show the current place's picture behind the story")
        self.location_backgrounds.setChecked(self.config.location_backgrounds)
        self.location_backgrounds.setToolTip(
            "A picture of the place the scene is at (Picture of this place…, above the "
            "story, or a picture on the place's lore entry) stands behind the story's text "
            "while the story is there, in place of the story's own background. Off, the "
            "story's own background stays."
        )
        form.addRow("Place pictures", self.location_backgrounds)

    def _sync_portrait_note(self, *_args) -> None:
        model = self.portrait_model.text().strip()
        info = next((m for m in self._image_models if m.id == model), None)
        each = info.price(portrait_size(info)) if info else None
        price = f"${each:.3f} a portrait listed" if each is not None else "price not listed"
        known = recommended_model("portrait_model", model)
        self.portrait_note.setText(
            "A portrait of each character from their card, offered when a story starts and "
            "on the cast board; every prompt is shown to you first. "
            f"{model or 'No model'}: {price}." + (f" {known.note}" if known is not None else "")
        )

    def _media_fields(
        self, endpoint: MediaEndpoint, *, pictures: bool = False
    ) -> tuple[QLineEdit, QLineEdit, QComboBox]:
        """An address, a key and the service it speaks, for pictures or video
        (a server of one's own draws pictures alone)."""
        url = QLineEdit(endpoint.base_url)
        key = QLineEdit(endpoint.api_key)
        key.setEchoMode(QLineEdit.Password)
        api = QComboBox()
        for value, label in MEDIA_API_LABELS.items():
            if pictures or value not in LOCAL_IMAGE_APIS:
                api.addItem(label, value)
        api.setCurrentIndex(max(0, api.findData(endpoint.api)))
        api.setToolTip(
            "Which service the address is. From the address knows NanoGPT, OpenRouter "
            "and WaveSpeed; anything else is taken as OpenAI-compatible. WaveSpeed is "
            "preliminary: built from its documentation, not yet tried with an account."
            + (
                " ComfyUI and AUTOMATIC1111 / Forge draw on a server of your own."
                if pictures
                else ""
            )
        )
        return url, key, api

    def _video_tab(self) -> QWidget:
        """Video: its own endpoint and key, off until a key is entered."""
        widget = QWidget()
        form = QFormLayout(widget)
        warning = QLabel(
            "Video costs far more than pictures: tens of cents to over $10 for a few "
            "seconds, where a picture is a few cents. Every video shows its price and "
            "asks before anything is sent.\n\nUse an API key made for video alone, with a "
            "daily spending limit set on it in the service's dashboard (on NanoGPT, when "
            "you create or edit the key). That limit is the only one that holds whatever "
            "happens here."
        )
        warning.setObjectName("warningLabel")
        warning.setWordWrap(True)
        form.addRow(warning)
        endpoint = self.config.video_endpoint
        self.video_url, self.video_key, self.video_api = self._media_fields(endpoint)
        self.video_url.setPlaceholderText(DEFAULT_BASE_URL)
        self.video_key.setPlaceholderText("a key of its own; video is off until one is entered")
        # Browse… lists the endpoint's video models once a video key is saved.
        self.video_model = ModelField(
            self.config.video_model,
            self._browse_video_models if self.video_catalog is not None else None,
        )
        form.addRow("Address", self.video_url)
        form.addRow("API key", self.video_key)
        form.addRow(self._key_note())
        form.addRow("Service", self.video_api)
        form.addRow("Video model", self.video_model)
        self.video_key_note = QLabel()
        self.video_key_note.setObjectName("hintLabel")
        self.video_key_note.setWordWrap(True)
        form.addRow(self.video_key_note)
        for field in (self.video_key, self.api_key, self.image_key, self.embed_api_key):
            field.textChanged.connect(self._sync_video_key_note)
        self._sync_video_key_note()
        return widget

    def _browse_video_models(self, current: str) -> str | None:
        from sealedlore.gui.video_dialog import pick_video_model

        return pick_video_model(self.video_catalog, current, self)

    def _keys_but_videos(self) -> set[str]:
        """Every other key typed here: each chat endpoint's (not the default's
        alone), the pictures', the embeddings' and the private model's, as
        `Config.videos` compares them."""
        keys = {
            endpoint.api_key.strip()
            for index, endpoint in enumerate(self._endpoints)
            if index != self._selected
        }
        keys.add(self.api_key.text().strip())
        for name in ("image_key", "embed_api_key", "private_key"):
            field = getattr(self, name, None)  # the Private page is built after this one
            if field is not None:
                keys.add(field.text().strip())
        return keys - {""}

    def _sync_video_key_note(self, *_args) -> None:
        key = self.video_key.text().strip()
        if not key:
            self.video_key_note.setText(
                "Video is off: there is no video key. None is taken from the chat's, so "
                "video is never paid for by a key that wasn't meant for it."
            )
        elif key in self._keys_but_videos():
            self.video_key_note.setText(
                "⚠ This is the same key as another one here (a chat endpoint's, the pictures', "
                "the embeddings' or the private model's). That works, but its spending can't "
                "be capped for video alone, so every video will warn you again before it is "
                "sent."
            )
        else:
            self.video_key_note.setText("Video is on, with a key of its own.")

    def _browse_image_models(self, current: str) -> str | None:
        chosen = pick_image_model(self.image_catalog, current, self)
        # A Refresh may have brought new models (and their sizes).
        self._image_models = self.image_catalog.models
        for field in (
            self.image_model,
            self.portrait_model,
        ):
            field.show_pictures()
        return chosen

    def _picture_support(self, model: str) -> tuple[str, str]:
        """Beside an image model: whether it can be given a picture."""
        return picture_support(model, self._image_models)

    def _fill_image_sizes(self, *_args) -> None:
        wanted = self.image_model.text().strip()
        info = next((i for i in self._image_models if i.id == wanted), None)
        current = self.image_size.currentText()
        self.image_size.clear()
        for size in info.resolutions if info is not None else ():
            price = info.price(size)
            self.image_size.addItem(size)
            if price is not None:
                self.image_size.setItemData(
                    self.image_size.count() - 1,
                    plain_tip(f"${price:.3f} a picture"),
                    Qt.ToolTipRole,
                )
        if current:
            self.image_size.setCurrentText(current)

    def _lore_tab(self) -> QWidget:
        """The embeddings endpoint and retrieval knobs (§7)."""
        existing = self.config.embedding_provider
        widget = QWidget()
        form = QFormLayout(widget)

        self.embeddings_enabled = QCheckBox("Retrieve lore semantically")
        self.embeddings_enabled.setChecked(existing is not None)
        self.embeddings_enabled.toggled.connect(self._sync_lore_fields)

        self.embed_base_url = QLineEdit(existing.base_url if existing else "")
        self.embed_base_url.setPlaceholderText("same as the chat endpoint")
        self.embed_api_key = QLineEdit(existing.api_key if existing else "")
        self.embed_api_key.setEchoMode(QLineEdit.Password)
        self.embed_api_key.setPlaceholderText("same as the chat key (same host only)")
        self.embed_model = QLineEdit(existing.model if existing else DEFAULT_EMBEDDING_MODEL)
        self.embed_model.setPlaceholderText(DEFAULT_EMBEDDING_MODEL)
        self.embed_dimensions = QSpinBox()
        self.embed_dimensions.setRange(0, 8192)
        self.embed_dimensions.setSpecialValueText("model default")
        self.embed_dimensions.setValue(existing.dimensions if existing else 0)

        self.query_prefix = QLineEdit(existing.query_prefix if existing else "")
        self.query_prefix.setPlaceholderText("e.g. 'search_query: ' — bge-m3 needs none")
        self.document_prefix = QLineEdit(existing.document_prefix if existing else "")
        self.document_prefix.setPlaceholderText("e.g. 'search_document: '")

        self.retrieval_k = QSpinBox()
        self.retrieval_k.setRange(0, 50)
        self.retrieval_k.setValue(self.config.lore_retrieval_k)
        self.retrieval_k.setToolTip(
            "How many of the best matches for your turn are sent: entries ranked by how "
            "close they are in meaning to what you wrote, and by the words they share with "
            "it anywhere in their text. Entries your turn names by a keyword come as well, "
            "and so does whatever the lore model picked."
        )
        self.similarity = QDoubleSpinBox()
        self.similarity.setRange(0.0, 1.0)
        self.similarity.setSingleStep(0.05)
        self.similarity.setDecimals(2)
        self.similarity.setValue(self.config.lore_similarity_threshold)
        self.query_turns = QSpinBox()
        self.query_turns.setRange(0, 20)
        self.query_turns.setValue(self.config.lore_query_turns)
        # The room a turn has for its chosen lore: a share of the budget, or a
        # fixed number of tokens, as the cast's (Context).
        self.lore_limit = QComboBox()
        self.lore_limit.addItem("A share of the budget", "share")
        self.lore_limit.addItem("A fixed number of tokens", "tokens")
        self.lore_limit.setCurrentIndex(self.lore_limit.findData(self.config.lore_limit))
        self.lore_share = QSpinBox()
        self.lore_share.setRange(1, 50)
        self.lore_share.setSuffix("%")
        self.lore_share.setValue(round(self.config.lore_share * 100))
        self.lore_cap = QSpinBox()
        self.lore_cap.setRange(100, 100_000)
        self.lore_cap.setSingleStep(250)
        self.lore_cap.setGroupSeparatorShown(True)
        self.lore_cap.setSuffix(" tokens")
        self.lore_cap.setValue(self.config.lore_token_cap)
        for control in (self.lore_limit, self.lore_share, self.lore_cap):
            control.setToolTip(
                "The most the lore chosen for a turn may take. Entries go whole while they "
                "fit; one too long for what is left goes in part, the parts the turn is "
                "about, and the Lore page says so. A share grows and shrinks with each "
                "story's budget."
            )
        lore_room = QWidget()
        lore_row = QHBoxLayout(lore_room)
        lore_row.setContentsMargins(0, 0, 0, 0)
        lore_row.addWidget(self.lore_limit)
        lore_row.addWidget(self.lore_share)
        lore_row.addWidget(self.lore_cap)
        lore_row.addStretch(1)
        self.lore_limit.currentIndexChanged.connect(self._show_lore_limit)
        self._show_lore_limit()

        self.lore_selector = QComboBox()
        for label, value in LORE_SELECTORS:
            self.lore_selector.addItem(label, value)
        self.lore_selector.setCurrentIndex(
            max(0, self.lore_selector.findData(self.config.lore_selector))
        )
        self.lore_selector.setToolTip(
            "A lorebook up to a tenth of the context budget is sent whole every turn, "
            "cached, and none of this applies. Past that, entries are chosen per turn.\n\n"
            "Model picks: the lore model picks after each passage, in the background, and "
            "your turn adds any entry it names. No wait; one small call per passage.\n"
            "Jev: TypeSafe's Jev scores every entry just before your turn is sent, plus "
            "what your turn names. About 0.8s more per turn and ~$0.001 (NanoGPT only).\n"
            "Similarity and keywords: no extra calls. At 100 entries it left several times "
            "as many lore mistakes as either model.\n\n"
            "The lore model is on the Models page."
        )
        form.addRow("Large lorebooks", self.lore_selector)
        # What the story suggests for its lore and cards as it is archived
        # (Story → Suggestions from the story…).
        self.suggest_story = QCheckBox("Suggest lore and card changes from the story")
        self.suggest_story.setChecked(self.config.suggest_story_changes)
        self.suggest_story.setToolTip(
            "As the story is archived into chapters, the summarisation model reads each "
            "stretch for new lore entries, changes to entries and lasting changes to "
            "characters, and suggests them under Story → Suggestions from the story…. One "
            "call a stretch; nothing changes until you apply it."
        )
        form.addRow(self.suggest_story)
        form.addRow(self.embeddings_enabled)
        # Where the vectors are made: on this computer by the built-in model,
        # or by an endpoint (NanoGPT's bge-m3 by default, or a server of one's
        # own: Find a server on this computer).
        self.embed_where = QComboBox()
        self.embed_where.addItem("This computer (built in)", "builtin")
        self.embed_where.addItem("An embeddings endpoint", "endpoint")
        self.embed_where.setCurrentIndex(
            self.embed_where.findData("builtin" if existing and existing.builtin else "endpoint")
        )
        self.embed_where.setToolTip(
            "This computer: the built-in bge-m3, downloaded once, and nothing you write is "
            "sent anywhere to embed it. An endpoint: the address below (the chat "
            "endpoint's by default), or a server of your own."
        )
        form.addRow("Made by", self.embed_where)
        self.builtin_row = BuiltinModelRow(self._root)
        form.addRow(self.builtin_row)
        hint = QLabel(
            "Keyword matching always runs, and is all that runs when this is off or "
            "the endpoint fails. A small lorebook is sent whole and needs neither."
        )
        hint.setObjectName("hintLabel")
        hint.setWordWrap(True)
        form.addRow(hint)
        # The embeddings endpoint, opened when semantic retrieval is ticked.
        self.embeddings_fold = Fold(form, "Embeddings endpoint")
        self.find_server_button = QPushButton("Find a server on this computer")
        self.find_server_button.setToolTip(
            "Asks Ollama, LM Studio, llama.cpp, LocalAI, Text Embeddings Inference and "
            "vLLM at their usual ports for their models, and fills in the first that embeds."
        )
        self.find_server_button.clicked.connect(self._find_embeddings_server)
        self.find_server_note = QLabel()
        self.find_server_note.setObjectName("hintLabel")
        self.find_server_note.setWordWrap(True)
        self.embeddings_fold.add_row(self.find_server_button)
        self.embeddings_fold.add_row(self.find_server_note)
        self.embeddings_fold.add_row("Base URL", self.embed_base_url)
        self.embeddings_fold.add_row("API key", self.embed_api_key)
        self.embeddings_fold.add_row(self._key_note())
        self.embeddings_fold.add_row("Model", self.embed_model)
        self.embeddings_fold.add_row("Dimensions", self.embed_dimensions)
        self.embeddings_fold.add_row("Query prefix", self.query_prefix)
        self.embeddings_fold.add_row("Document prefix", self.document_prefix)
        prefixes = QLabel(
            "Prefixes are only for models that want the query and the document marked differently."
        )
        prefixes.setObjectName("hintLabel")
        prefixes.setWordWrap(True)
        self.embeddings_fold.add_row(prefixes)
        self.embeddings_fold.set_open(
            self.embeddings_enabled.isChecked() and self.embed_where.currentData() == "endpoint"
        )
        self.embeddings_enabled.toggled.connect(
            lambda on: (
                on
                and self.embed_where.currentData() == "endpoint"
                and self.embeddings_fold.set_open(True)
            )
        )
        self.embed_where.currentIndexChanged.connect(self._sync_lore_fields)
        tuning = Fold(form, "Retrieval (advanced)")
        tuning.add_row("Entries per turn", self.retrieval_k)
        tuning.add_row("Similarity threshold", self.similarity)
        tuning.add_row("Turns in the query", self.query_turns)
        tuning.add_row("Chosen lore may take", lore_room)

        self._lore_fields = [
            self.find_server_button,
            self.embed_base_url,
            self.embed_api_key,
            self.embed_model,
            self.embed_dimensions,
            self.query_prefix,
            self.document_prefix,
        ]
        self._sync_lore_fields()
        return widget

    def _sync_lore_fields(self, *_args) -> None:
        on = self.embeddings_enabled.isChecked()
        builtin = self.embed_where.currentData() == "builtin"
        for field in self._lore_fields:
            field.setEnabled(on and not builtin)
        self.embed_where.setEnabled(on)
        self.builtin_row.setVisible(on and builtin)
        # The endpoint's rows only for an endpoint: built in, they are put away.
        self.embeddings_fold.set_open(on and not builtin)

    def _embedded_here(self) -> bool:
        """Lore embedded on this computer as the Lore page stands: the
        built-in model, or a server at this computer's own address."""
        if self.embed_where.currentData() == "builtin":
            return True
        url = self.embed_base_url.text().strip()
        return bool(url) and is_loopback_host(urlparse(url).hostname or "")

    def _find_embeddings_server(self) -> None:
        """Find a server on this computer: the known ones asked for their
        models (nothing else sent), the first that embeds filled in."""
        self.find_server_note.setText("Asking…")
        self._ask_server(
            "servers", self.find_server_button, find_local_servers, self._servers_found
        )

    def _servers_found(self, servers: list | None, error: str | None) -> None:
        if servers is None:
            self.find_server_note.setText(f"⚠ {error}")
            return
        words = local_server_words(servers)
        chosen = next((s for s in servers if s.embedding_models), None)
        if chosen is not None:
            self.embed_base_url.setText(chosen.base_url)
            self.embed_model.setText(chosen.embedding_models[0])
            self.embed_api_key.clear()
            words += f" Filled in: {chosen.embedding_models[0]} on {chosen.name}."
        self.find_server_note.setText(words)

    def _double_field(self, value: float | None, *, maximum: float) -> QDoubleSpinBox:
        box = QDoubleSpinBox()
        box.setRange(UNSET, maximum)
        box.setSingleStep(0.05)
        box.setDecimals(2)
        box.setSpecialValueText("unset")
        box.setValue(UNSET if value is None else value)
        # A number's width, not the page's (they stretched across 650px).
        box.setMaximumWidth(140)
        return box

    def _int_field(self, value: int | None, *, maximum: int) -> QSpinBox:
        box = QSpinBox()
        box.setRange(UNSET_INT, maximum)
        box.setSpecialValueText("unset")
        box.setValue(UNSET_INT if value is None else value)
        box.setMaximumWidth(140)
        return box

    # --- saving -----------------------------------------------------------

    def _as_typed(self, endpoints: list[ProviderConfig], embed_url: str) -> Config:
        """Every endpoint as Save is about to write it, in a Config of their
        own: where each key would go is Config's to say (a blank one is
        filled from the chat endpoint by `images()` and the rest)."""
        return Config(
            providers=[p.model_copy(update={"base_url": p.base_url.strip()}) for p in endpoints],
            active_provider_name=endpoints[self._default_index].name,
            image_endpoint=MediaEndpoint(
                base_url=self.image_url.text().strip(),
                api_key=self.image_key.text().strip(),
                api=self.image_api.currentData(),
                **self._own_server_values(),
            ),
            video_endpoint=MediaEndpoint(
                base_url=self.video_url.text().strip() or DEFAULT_BASE_URL,
                api_key=self.video_key.text().strip(),
                api=self.video_api.currentData(),
            ),
            private_provider=self._private_as_typed(),
            embedding_provider=self._embeddings_as_typed(embed_url),
        )

    def _own_server_values(self) -> dict:
        """A server of one's own's fields, as Save would write them."""
        try:
            return self.own_server.values()
        except ValueError as exc:
            raise SettingsProblem("Images", str(exc)) from exc

    def _private_as_typed(self) -> ProviderConfig | None:
        private_url = self.private_url.text().strip()
        private_model = self.private_model.text().strip()
        if not (private_url and private_model):
            return None
        # Keep what the form doesn't show (timeout, extra_body); the URL was
        # checked before this is built.
        existing = self.config.private_provider or ProviderConfig(name="private")
        return existing.model_copy(
            update={
                "name": "private",
                "base_url": private_url,
                "api_key": self.private_key.text(),
                "model": private_model,
                "api": self._private_api(),
            }
        )

    def _embeddings_as_typed(self, embed_url: str) -> EmbeddingProviderConfig | None:
        if not self.embeddings_enabled.isChecked():
            return None
        return EmbeddingProviderConfig(
            builtin=self.embed_where.currentData() == "builtin",
            base_url=embed_url,
            api_key=self.embed_api_key.text(),
            model=self.embed_model.text().strip() or DEFAULT_EMBEDDING_MODEL,
            dimensions=self.embed_dimensions.value(),
            query_prefix=self.query_prefix.text(),
            document_prefix=self.document_prefix.text(),
        )

    def _may_send(self, sent: list[SentPlain]) -> bool:
        """Before Browse…, Test speed…, Test attestation or Detect sends a key
        as typed: a saved key whose address was edited to another place is
        asked about as Save asks (`_ask_moving_keys`), and one over plain
        http to another machine (`_ask_before_plain`), No first, and a Yes
        stands for Save too. False: No, and nothing is sent."""
        if not self._may_move_keys():
            return False
        new = self._not_asked(sent, held_too=True)
        if new and not self._ask_plain(new, NOTHING_SENT):
            return False
        # What is sent now is sent as the working copies stand: a Yes given
        # here is theirs (`key_in_clear_for`), or they would refuse it.
        for settings in self._endpoints:
            settings.key_in_clear_for = self._cleared(settings.base_url, settings.api_key)
        return True

    def _cleared(self, address: str, key: str) -> str:
        """The place `key` at `address` may go in the clear to (its
        `key_origin`), confirmed before or said Yes to here; else ""."""
        entry = SentPlain("", "", address.strip(), key)
        if entry.already_among(self._plain_confirmed + self._plain_allowed):
            return key_origin(address)
        return ""

    def _renamed(self) -> dict[str, str]:
        """Each endpoint renamed in the dialog: its name now → its saved name."""
        return {
            settings.name: origin
            for origin, settings in zip(self._origins, self._endpoints_as_typed(), strict=True)
            if origin is not None and origin != settings.name
        }

    def _may_move_keys(self) -> bool:
        """Before a key goes anywhere as typed: each saved key whose address
        now names another place is asked about (once a dialog), and where
        each endpoint's key is for is written into its working copy, so a
        Yes sends it there and a No sends it nowhere. False: No."""
        try:
            typed = self._as_typed(self._endpoints_as_typed(), self.embed_base_url.text().strip())
        except ValueError as exc:
            # Something in Settings can't be read as it stands (an address, a
            # workflow, Extra settings on any page), so nobody can say which
            # saved key would go where: nothing is sent until it is put right.
            # It used to send: with a slip in one field, a saved key went to
            # an address edited in another with no question asked.
            QMessageBox.warning(
                self,
                "Nothing was sent",
                f"{exc}\n\nPut that right first: before a key is sent anywhere, every "
                "address in Settings is checked against the place its key was saved for.",
            )
            return False
        moves = rebind_keys(self.config, typed, self._renamed())
        # Asked even about a place said No to at an earlier Save: this sends
        # the key now, and nothing else would say why nothing was sent.
        allowed = self._ask_moving_keys(moves, NOTHING_SENT, ask_declined=True)
        for settings, as_typed in zip(self._endpoints, typed.providers, strict=True):
            settings.key_saved_for = as_typed.key_saved_for
        return allowed

    def _ask_moving_keys(
        self, moves: list[KeyMove], after_no: str, *, ask_declined: bool = False
    ) -> bool:
        """A saved key whose address was edited to another place goes there
        only once the author says so: every such key at once, No the
        default, each answer kept for the dialog's life. A Yes moves them
        (`KeyMove.allow`); with No the keys stay for the place they were
        saved for, are sent nowhere else, and the No is remembered for that
        place (`KeyMove.decline`): a later Save doesn't ask again (asked at
        every Save, the question is soon answered Yes unread), unless
        `ask_declined` (Browse… and the tests send the key there now) or
        Ask again… on the Endpoints page. True unless No."""
        unasked = [
            move
            for move in moves
            if (move.holder.api_key, move.now) not in self._moves_answered
            and (ask_declined or not move.declined)
        ]
        if unasked:
            self._ask_about(unasked, after_no)
        for move in moves:
            answer = self._moves_answered.get((move.holder.api_key, move.now))
            if answer:
                move.allow()
            elif answer is False or move.declined:
                move.decline()
        return all(self._moves_answered.get((move.holder.api_key, move.now)) for move in moves)

    def _ask_about(self, unasked: list[KeyMove], after_no: str) -> bool:
        """The question about `unasked`, every key at once, No the default;
        the answer kept for each (`_moves_answered`). True on Yes."""
        one = len(unasked) == 1
        listed = "\n".join(
            f"•  {_key_said(move.slot)}: saved for {move.saved_for}, its address now {move.now}"
            for move in unasked
        )
        first = unasked[0].now.split("://", 1)[-1]
        opening = (
            "This key was saved for one place, and its address now names"
            if one
            else "These keys were saved for one place each, and their addresses now name"
        )
        it, they = ("it", "it was") if one else ("them", "they were")
        answer = QMessageBox.question(
            self,
            f"Use the saved key with {first}?" if one else "Use the saved keys there?",
            f"{opening} another:\n\n{listed}\n\nSend {it} there? Whoever runs that place "
            f"would have {it}. No keeps {it} for where {they} saved, sent nowhere else, and "
            "isn't asked again: the Endpoints page shows the key held back, with Ask again…, "
            f"and a key entered for the new address is used there. {after_no}",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        for move in unasked:
            self._moves_answered[(move.holder.api_key, move.now)] = answer == QMessageBox.Yes
        return answer == QMessageBox.Yes

    def _held_back(self) -> list[KeyMove]:
        """The saved keys held back from the place their address names, as
        Settings opened: each for where it was saved, and whether the author
        said No to the new place (`KeyMove.declined`). For saying so only:
        never allowed or declined on the saved config itself."""
        held: list[KeyMove] = []
        for slot, holder, address in self.config.key_holders():
            now = key_origin(address)
            if address_unread(address):
                continue  # nowhere to ask about (`_held_back_box`)
            if holder.api_key and holder.key_saved_for and now and now != holder.key_saved_for:
                declined = holder.key_declined_for == now
                held.append(KeyMove(slot, holder, holder.key_saved_for, now, declined))
        return held

    def _refresh_held_back(self) -> None:
        """The Keys held back box, built from the settings as they stand saved."""
        layout = self._held_holder.layout()
        while layout.count():
            item = layout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        held = self._held_back_box()
        if held is not None:
            layout.addWidget(held)
        self._held_holder.setVisible(held is not None)

    def _held_back_box(self) -> QWidget | None:
        """On the Endpoints page, each saved key held back from its address's
        new place: where it is for, where it isn't sent, and Ask again…, or a
        key typed into its field for the new address. And each address that
        couldn't be read, to enter again. None when there is none."""
        held = self._held_back()
        in_clear = self._held_in_clear()
        unread = [
            slot
            for slot, holder, _address in self.config.key_holders()
            if address_unread(holder.base_url)
        ]
        self.held_back_notes: list[QLabel] = []
        if not held and not in_clear and not unread:
            return None
        box = QWidget()
        box.setObjectName("heldBackKeys")
        rows = QVBoxLayout(box)
        rows.setContentsMargins(0, 0, 0, 0)
        heading = QLabel("Keys held back")
        heading.setObjectName("peopleSection")
        rows.addWidget(heading)
        for slot in unread:
            note = _note_label()
            note.setText(
                f"The address for {_key_said(slot)} couldn't be read from the settings, so its "
                "key is sent nowhere. Enter the address again: Save then asks whether the saved "
                "key may go there."
            )
            rows.addWidget(note)
            self.held_back_notes.append(note)
        for move in held:
            row = QHBoxLayout()
            note = _note_label()
            note.setText(_held_back_words(move))
            ask = QPushButton("Ask again…")
            ask.setToolTip(
                f"Asks whether to send the saved key to {move.now} from now on; Save keeps the "
                "answer."
            )
            ask.clicked.connect(lambda _checked=False, m=move, n=note: self._ask_again(m, n))
            row.addWidget(note, 1)
            row.addWidget(ask)
            rows.addLayout(row)
            self.held_back_notes.append(note)
        for entry in in_clear:
            row = QHBoxLayout()
            note = _note_label()
            what = "its key" if entry.key.strip() else "the password in its address"
            note.setText(
                f"{entry.whose}: {what} would go over plain http, unencrypted, to "
                f"{key_origin(entry.address)}, another machine on your network, so it isn't "
                "sent until you confirm it (or use the server's https:// address)."
            )
            confirm = QPushButton("Confirm…")
            confirm.setToolTip(
                "Asks whether to send it there unencrypted from now on (No is the default); "
                "Save keeps the answer."
            )
            confirm.clicked.connect(
                lambda _checked=False, e=entry, n=note: self._confirm_in_clear(e, n)
            )
            row.addWidget(note, 1)
            row.addWidget(confirm)
            rows.addLayout(row)
            self.held_back_notes.append(note)
        return box

    def _ask_again(self, move: KeyMove, note: QLabel) -> None:
        """Ask again… beside a held-back key: the question now, its answer
        kept for Save (which moves the key, or keeps it held back)."""
        self._moves_answered.pop((move.holder.api_key, move.now), None)
        if self._ask_about([move], "Save keeps your answer."):
            note.setText(
                f"The saved key for {_key_said(move.slot)} will be sent to {move.now} once you "
                "Save."
            )
        else:
            note.setText(_held_back_words(move))

    def _not_asked(self, sent: list[SentPlain], *, held_too: bool = False) -> list[SentPlain]:
        """Those of `sent` neither confirmed for plain http there nor said
        Yes to since Settings opened, and (unless `held_too`) not already set
        to go there as it opened: those are held back, listed with Confirm…,
        and Save doesn't ask about them again. Once each: pictures taking the
        chat endpoint's key send it where the chat endpoint does."""
        known = self._plain_confirmed + self._plain_allowed
        if not held_too:
            known = known + self._plain_at_open
        new: list[SentPlain] = []
        for entry in sent:
            if not entry.already_among(known + new):
                new.append(entry)
        return new

    def _held_in_clear(self) -> list[SentPlain]:
        """The keys set to go over plain http to another machine as Settings
        opened and not confirmed for it: held back, nothing sent. Each once:
        pictures taking the chat endpoint's key are held back with it."""
        held: list[SentPlain] = []
        for entry in self._plain_at_open:
            if entry not in self._plain_confirmed and not entry.already_among(held):
                held.append(entry)
        return held

    def _confirm_in_clear(self, entry: SentPlain, note: QLabel) -> None:
        """Confirm… beside a key held back from plain http: the question now,
        No the default; a Yes is kept for Save, which records it."""
        if self._ask_plain([entry], "Save keeps your answer."):
            note.setText(
                f"{entry.whose}: its key will be sent over plain http to "
                f"{key_origin(entry.address)} once you Save."
            )

    def _record_cleared(self, typed: Config) -> None:
        """Each key `typed` sends over plain http to another machine that a
        Yes was given for here, recorded as confirmed for that place."""
        for _slot, holder, address in typed.key_holders():
            if (holder.api_key or credentials(address)) and in_the_clear(address):
                entry = SentPlain("", "", address.strip(), holder.api_key)
                if entry.already_among(self._plain_allowed):
                    holder.key_in_clear_for = key_origin(address)

    def _ask_plain(self, new: list[SentPlain], after_no: str) -> bool:
        """The question, every key in `new` at once; True on Yes, which is
        kept (`_plain_allowed`). `after_no`: what No does."""
        one = len(new) == 1
        listed = "\n".join(sent.line for sent in new)
        answer = QMessageBox.question(
            self,
            "Send the key unencrypted?" if one else "Send the keys unencrypted?",
            f"{'This key goes' if one else 'These keys go'} over plain http, which isn't "
            f"encrypted, to another machine on your network:\n\n{listed}\n\n"
            f"Anyone on that network can read {'it' if one else 'them'} on the way, a café's "
            "or a hotel's Wi-Fi included. (A key sent to this computer itself, localhost or "
            "127.0.0.1, never leaves it.)\n\n"
            f"Send {'it' if one else 'them'} unencrypted? {after_no}",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return False
        self._plain_allowed += new
        return True

    def _ask_before_plain(self, typed: Config) -> None:
        """A key about to go over plain http to another machine, where anyone
        on the network can read it (a café's or a hotel's Wi-Fi too), is asked
        about first: every such key at once, and only where it wasn't going
        already when Settings opened. No, the default, raises on the first
        one's page, its endpoint shown, so the address or the key can be
        changed there."""
        new = self._not_asked(keys_in_the_clear(typed))
        if not new or self._ask_plain(new, "No goes back to change the address or the key."):
            return
        first = new[0]
        if first.page == "Endpoints":
            row = next(
                (
                    index
                    for index, settings in enumerate(self._endpoints)
                    if (settings.base_url.strip(), settings.api_key) == (first.address, first.key)
                ),
                None,
            )
            if row is not None:
                self.endpoint_list.setCurrentRow(row)
        if not first.key.strip():
            raise SettingsProblem(
                first.page,
                f"the password in the address {shown(first.address)} would go unencrypted. Use "
                "the server's https:// address, take the password out if it needs none, or Save "
                "again and choose Yes.",
            )
        raise SettingsProblem(
            first.page,
            f"the key for {shown(first.address)} would go unencrypted. Use the server's https:// "
            "address, leave its key blank if it needs none, or Save again and choose Yes.",
        )

    def _ask_before_unsealing_chat(self, typed: Config) -> None:
        """The open chat recorded end-to-end encrypted (or TEE) whose model,
        with the endpoints as typed, would go somewhere less private or to
        another service (an endpoint edited or removed): Save doesn't move
        it, and the chat sends nothing until it is put back. Asked first, No
        the default, which goes back to the Endpoints page."""
        story = self.story
        if story is None or not story.chat or story.chat_privacy is None:
            return
        kept = held(story.chat_privacy)
        model = story.defaults.main_model or ""
        if not kept.private or not model:
            return
        endpoint = typed.endpoint_for(model)
        reason = held_back(
            kept,
            privacy_of(model, typed),
            model,
            origin=story.chat_privacy.origin,
            now=endpoint.base_url if endpoint is not None else "",
            way_out="",
        )
        if reason is None:
            return
        name = SERVICE_NAMES.get(kept.service, kept.service)
        answer = QMessageBox.question(
            self,
            "The chat would send nothing",
            reason.replace("so nothing was sent.", "so nothing would be sent.")
            + f"\n\nSaving doesn't move the chat: it will send nothing until its endpoint is "
            f"set back to {name}'s address. Save anyway?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            raise SettingsProblem(
                "Endpoints",
                f"not saved: the open chat's endpoint would no longer be {name}'s. Set it back "
                "to its address, or Save again and choose Yes.",
            )

    def _check_addresses(self, endpoints: list[ProviderConfig], embed_url: str) -> None:
        """Raises ValueError naming a bad endpoint or address, and its page."""
        self._check_endpoints(endpoints)
        checks = [
            (
                "Lore",
                "The embeddings address",
                embed_url if self.embeddings_enabled.isChecked() else "",
            ),
            ("Images", "The picture endpoint's address", self.image_url.text().strip()),
            ("Video", "The video endpoint's address", self.video_url.text().strip()),
            ("Private", "The private model's address", self.private_url.text().strip()),
        ]
        for page, field, url in checks:
            if url:
                try:
                    require_https(url)
                except ValueError as exc:
                    raise SettingsProblem(page, f"{field} {exc}") from exc

    @staticmethod
    def _check_keys(typed: Config) -> None:
        """A key no header can carry (a line break, a zero-width space from
        a web page) is said here, where it is, and never shown."""
        for page, whose, key in typed_keys(typed):
            if problem := key_problem(key, whose):
                raise SettingsProblem(page, problem)

    def _problem(self, endpoints: list[ProviderConfig], embed_url: str) -> ValueError | None:
        """What Save would refuse now, asking nothing (`_recheck_problem`)."""
        try:
            self._check_addresses(endpoints, embed_url)
            self._check_keys(self._as_typed(endpoints, embed_url))
        except ValueError as exc:
            return exc
        return None

    def _save(self) -> None:
        """Save and Close (and Enter): written, then closed."""
        if self._write():
            self.accept()

    def save_and_stay(self) -> None:
        """Save: written, told to the window (`saved`), which applies it at once,
        and the dialog goes on as if just opened on what was saved: Close then
        asks about nothing saved, a key question answered isn't asked again,
        and the open story's model is compared with the saved one."""
        if not self._write():
            return
        self.saved.emit()
        self._as_opened()

    def _as_opened(self) -> None:
        """What the dialog remembers of how things stood as it opened, taken
        afresh from the settings just saved, and any key they hold that its
        field doesn't show (one read by the Save itself): left blank, the next
        Save took it for one the author had emptied, and deleted it."""
        config = self.config
        self._endpoints = [p.model_copy(deep=True) for p in config.providers] or self._endpoints
        self._origins = [p.name for p in config.providers] or self._origins
        self._named = [p.name for p in self._endpoints]
        self._load_endpoint_fields()
        self._show_read()
        self._unread_at_open = self._held_back_slots()
        if not self._unread_at_open:
            self.unlock_button.hide()
            self.unlock_note.hide()
        self._take_plain()
        self._plain_allowed = []
        self._moves_answered = {}
        self._model_at_open = self.model.text().strip()
        self._route_at_open = self.model.effective_route()
        self._shown = {field: _shown_value(field) for field in self._shown}
        self.error.hide()
        self._refresh_held_back()
        self._opened = self._state()

    def _write(self) -> bool:
        """Every field into the settings, once what they hold is checked and the
        questions about keys asked: True when written, False (the problem said
        on its page) when not. The author's own doing: a locked keychain is
        asked for its password here (keychain.users_own), once."""
        with keychain.users_own():
            return self._write_fields()

    def _write_fields(self) -> bool:
        endpoints = self._endpoints_as_typed()
        embed_url = self.embed_base_url.text().strip()
        try:
            self._check_addresses(endpoints, embed_url)
            self._read_for_renames(endpoints)
            embed_url = self.embed_base_url.text().strip()  # with its password, once read
            typed = self._as_typed(endpoints, embed_url)
            unread = frozenset(self._unread_at_open)
            self._keep_read_meanwhile(typed, unread)
            self._check_keys(typed)
            # Where each key is for, and a saved key's move to an edited
            # address asked about, before asking what goes unencrypted: a key
            # kept for its old place goes nowhere new.
            moves = rebind_keys(self.config, typed, self._renamed())
            self._ask_moving_keys(moves, "Save goes on either way.")
            self._ask_before_plain(typed)
            self._ask_before_unsealing_chat(typed)
            self._record_cleared(typed)
        except ValueError as exc:
            # Said where it is, and that page shown: a bad address on another
            # page used to leave the author looking at the one they were on.
            page = exc.page if isinstance(exc, SettingsProblem) else ""
            self.error.setText(f"{page}: {exc}" if page else str(exc))
            self.error.show()
            for index in range(self.tabs.count()):
                if page and self.tabs.tabText(index) == page:
                    self.tabs.setCurrentIndex(index)
            return False

        # All of it at once: a save another thread has begun takes the settings
        # as they were or as they are now, never one endpoint's key with
        # another's address.
        with repository.changing_config():
            # The keychain may have been unlocked while a question was up.
            self._keep_read_meanwhile(typed, unread)
            self._put_in_settings(typed)
        # What is the open story's own.
        kept, provider = self._kept, self.config.providers[self._default_index]
        if self.story is not None and self.story.chat:
            chosen = self.model.effective_route()
            if chosen != self._route_at_open:
                self.story.defaults.main_route = chosen
        if self.story is not None:
            defaults = self.story.defaults
            defaults.context_token_budget = kept(
                self.budget, self.budget.value(), defaults.context_token_budget
            )
            if self.story.chat and provider.model and provider.model != self._model_at_open:
                current = self.story.defaults.main_model or ""
                # Its own model judged as private as it was recorded: one Save
                # that also edits the endpoint under it must not approve the move.
                refusal = move_refusal(
                    current,
                    provider.model,
                    privacy=held_judge(
                        lambda m: privacy_of(m, self.config),
                        current,
                        held(self.story.chat_privacy),
                    ),
                )
                if refusal:
                    # A TEE or end-to-end encrypted chat never moves below its
                    # level of privacy (StorySession.check_chat_model); the
                    # endpoint's default still changes, for everything else.
                    QMessageBox.information(
                        self,
                        "Kept to its privacy",
                        f"This chat stays on {current}: {refusal} {provider.model} is the "
                        "default for other stories.",
                    )
                else:
                    self.story.defaults.main_model = provider.model
        # A key the keychain refused (or didn't answer for) earlier is asked
        # for once more by the save that follows, not by every save after it.
        keychain.try_again()
        return True

    def _put_in_settings(self, typed: Config) -> None:
        """Every field, and the endpoints as checked (`typed`), into the settings
        in use."""
        # The list as it stands replaces the saved one: a renamed endpoint is
        # the same entry under its new name (its key with it, `_read_for_renames`),
        # a removed one is gone, key and all (storage/repository.py drops its
        # keychain slot). Every copy was checked above; the fields it doesn't
        # show (timeout, extra_body) rode along in the copy.
        self.config.providers[:] = typed.providers
        provider = self.config.providers[self._default_index]
        self.config.key_storage = self.key_storage.currentData()
        provider.model = self.model.text().strip()
        self.config.active_provider_name = provider.name
        self.config.summarization_model = self.summarization_model.text().strip() or None
        self.config.authoring_model = self.authoring_model.text().strip() or None
        self.config.image_model = self.image_model.text().strip() or self.config.image_model
        self.config.image_size = self.image_size.currentText().strip() or self.config.image_size
        kept = self._kept  # a number left as it was saves what was there
        self.config.image_count = kept(
            self.image_count, self.image_count.value(), self.config.image_count
        )
        self.config.image_prompt_model = self.image_prompt_model.text().strip() or None
        self.config.location_backgrounds = self.location_backgrounds.isChecked()
        self.config.portrait_model = (
            self.portrait_model.text().strip() or self.config.portrait_model
        )
        images = typed.image_endpoint
        if images != self.config.image_endpoint:
            # Another endpoint's models: fetched afresh when next needed.
            self.config.image_models_fetched_at = None
        self.config.image_endpoint = images
        video = typed.video_endpoint
        if video != self.config.video_endpoint:
            self.config.video_models_fetched_at = None
        self.config.video_endpoint = video
        self.config.video_model = self.video_model.text().strip() or self.config.video_model
        # Each role's route, as it applies to the model in its field.
        for role, field in self._route_fields.items():
            route = field.effective_route()
            if route is None:
                self.config.model_routes.pop(role, None)
            else:
                self.config.model_routes[role] = route
        self.config.private_provider = typed.private_provider
        self.config.private_budget = kept(
            self.private_budget, self.private_budget.value(), self.config.private_budget
        )
        self.config.private_verify_tee = self.private_tee.isChecked()
        self.config.tee_name_upstreams = self.tee_upstreams.isChecked()
        self.config.phone.start_on_launch = self.phone_on_launch.isChecked()
        self.config.phone.notify_connect = self.phone_notify.isChecked()
        self.config.scene_reads = "every_turn" if self.keep_scene.isChecked() else "manual"
        self.config.look_picks = "every_turn" if self.pick_looks.isChecked() else "manual"
        self.config.private_look_model = self.private_look_model.text().strip()
        self.config.scene_model = self._role_model(self.scene_model) or None
        self.config.plot_reads = self.plot_reads.isChecked()
        self.config.plot_model = self._role_model(self.plot_model) or None
        self.config.cache_control_mode = self.cache_mode.currentData()  # type: ignore[assignment]
        self.config.cache_ttl = self.cache_ttl.currentData()

        self.config.embedding_provider = typed.embedding_provider
        config = self.config
        config.lore_retrieval_k = kept(
            self.retrieval_k, self.retrieval_k.value(), config.lore_retrieval_k
        )
        config.lore_similarity_threshold = kept(
            self.similarity, self.similarity.value(), config.lore_similarity_threshold
        )
        config.lore_query_turns = kept(
            self.query_turns, self.query_turns.value(), config.lore_query_turns
        )
        config.lore_limit = self.lore_limit.currentData()
        config.lore_share = kept(self.lore_share, self.lore_share.value() / 100, config.lore_share)
        config.lore_token_cap = kept(self.lore_cap, self.lore_cap.value(), config.lore_token_cap)
        self.config.lore_selector = self.lore_selector.currentData()
        self.config.suggest_story_changes = self.suggest_story.isChecked()
        self.config.lore_model = self._role_model(self.lore_model)
        self.config.record_model = self._role_model(self.record_model) or None
        self.config.public_record = self.public_record.isChecked()
        self.config.model_profiles = [p.model_copy(deep=True) for p in self.profiles.saved]

        saved = self.config.generation
        stop = [item.strip() for item in self.stop.text().split(",") if item.strip()]

        def number(field, read, was):
            return kept(field, read(field.value()), was)

        self.config.generation = GenerationParams(
            temperature=number(self.temperature, _optional_double, saved.temperature),
            top_p=number(self.top_p, _optional_double, saved.top_p),
            max_tokens=number(self.max_tokens, _optional_int, saved.max_tokens),
            presence_penalty=number(
                self.presence_penalty, _optional_double, saved.presence_penalty
            ),
            frequency_penalty=number(
                self.frequency_penalty, _optional_double, saved.frequency_penalty
            ),
            seed=number(self.seed, _optional_int, saved.seed),
            stop=kept(self.stop, stop, list(saved.stop)),
        )
        levels = self._reasoning_levels()
        self.config.reasoning_story = levels["story"]
        self.config.reasoning_side = levels["side"]
        self.config.prose_reminders = self.prose_reminders.isChecked()
        self.config.storyteller_moves = self.storyteller_moves.isChecked()
        self.config.auto_archive = self.auto_archive.isChecked()
        self.config.story_ledger = self.story_ledger.isChecked()
        self.config.plot_chapter_days = self.plot_chapter_days.isChecked()
        config.archive_chunk_turns = kept(
            self.chunk_turns, self.chunk_turns.value(), config.archive_chunk_turns
        )
        config.archive_target_ratio = kept(
            self.archive_target, self.archive_target.value() / 100, config.archive_target_ratio
        )
        self.config.cast_limit = self.cast_limit.currentData()
        config.cast_share = kept(self.cast_share, self.cast_share.value() / 100, config.cast_share)
        config.cast_token_cap = kept(
            self.cast_tokens, self.cast_tokens.value(), config.cast_token_cap
        )
        config.summary_target_words = kept(
            self.summary_words, self.summary_words.value(), config.summary_target_words
        )
        self.config.recall, self.config.recall_in = self.recall.currentData().split("|")
        config.recall_carry_turns = kept(
            self.recall_carry, self.recall_carry.value(), config.recall_carry_turns
        )
        # A key (or an address's password) the keychain said at the start it
        # hasn't got, saved here blank: the answer to "enter it again in
        # Settings" for one that needs none any more, so it is no longer said
        # at every start. One it couldn't be asked about stays looked for.
        keychain.let_go_of_gone(self.config, self._root)
