"""Choosing a model from the endpoint's own list, instead of copying ids from a website.

`ModelCatalog` fetches the list off the GUI thread and keeps it for an hour per
set of endpoints. `ModelPickerDialog` shows it searchable and sortable, every
endpoint's models together with a Provider column saying which (the author:
NanoGPT and Anthropic both serve Opus 5.5, and with a key for each the choice
must be theirs); what it stores is the model's reference, which names its
endpoint when that isn't the default ("Anthropic::claude-opus-5-5",
models/config.py). `ModelField` is a text box with a Choose button, used
wherever a chat model is chosen, with the endpoint's name beside it for a
model off the default endpoint. Typing an id by hand still works — other
endpoints, local servers, a model the list leaves out.
"""

from __future__ import annotations

import inspect
import weakref
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from PySide6.QtCore import QObject, QSize, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from sealedlore.engine.catalog import ModelInfo, chat_models, matches, short_count
from sealedlore.engine.model_tuning import bare, is_tuned
from sealedlore.engine.model_tuning import summary as tuning_summary
from sealedlore.engine.routing import describe, routable, route_body
from sealedlore.gui.fields import line_edit, set_field_text
from sealedlore.gui.plain_text import literal, plain_tip, short
from sealedlore.gui.route_dialog import RouteDialog
from sealedlore.gui.sizing import adjustable_columns, size_to_screen
from sealedlore.gui.workers import Fetching, run_detached
from sealedlore.models.config import (
    RECOMMENDED_TEXT_MODELS,
    ProviderConfig,
    RecommendedModel,
    chat_api,
    split_model,
)
from sealedlore.models.route import ModelRoute
from sealedlore.providers.base import ChatProvider, stated_count
from sealedlore.providers.privacy import (
    CHUTES,
    NANOGPT_TEE,
    PRIVACY_LEVELS,
    TINFOIL,
    Privacy,
    privacy_at,
)
from sealedlore.providers.private_catalog import encrypted_counterpart

CATALOG_MAX_AGE = timedelta(hours=1)

# A provider to fetch with, the endpoints it talks to (the cache key), and
# whether it was made just for this fetch (and so is closed after); or a
# ValueError saying why there's none (no endpoint set, not https…).
ProviderSource = Callable[[], tuple[ChatProvider, str, bool]]
# Opens the picker for a field's current text; the chosen reference, or None.
Browse = Callable[[str], "str | None"]
# Browse… for a field that takes a route: (current model, its route) → the
# model and route chosen, or None if cancelled.
BrowseRoute = Callable[[str, "ModelRoute | None"], "tuple[str, ModelRoute | None] | None"]
# The base URL of the endpoint a model's reference resolves to, as it
# stands, for the model's route; None when it has no endpoint (and so no
# route). Routes are NanoGPT's: `routable` reads the address.
RouteEndpoint = Callable[[str], "str | None"]
# A recommended model's id (NanoGPT's) as the field should hold it: named
# with the NanoGPT endpoint when that isn't the default one.
Qualify = Callable[[str], str]
# How private a model reference is on the endpoint it names
# (providers/privacy.py), from whoever holds the endpoints; without one, a
# field or picker judges by the route's address, else by the id alone.
PrivacyOf = Callable[[str], Privacy]

SHORT_ROUTES = {
    "latency": "⚡ Fastest start",
    "speed": "⚡ Fastest",
    "price": "⚡ Cheapest",
}


def route_label(route: ModelRoute | None) -> tuple[str, str]:
    """A route button's text and tooltip: "Route…" for the subscription's
    routing, else the route in short."""
    if route is None:
        return (
            "Route…",
            "Subscription routing: NanoGPT chooses the host. Click to choose the fastest, "
            "the cheapest or one host instead (billed pay-as-you-go).",
        )
    text = f"⚡ {route.host}" if route.priority == "host" else SHORT_ROUTES[route.priority]
    return (
        text,
        f"Route: {describe(route)}. Billed pay-as-you-go, even on the subscription. "
        "Click to change it.",
    )


# The model's id first, as the author knows it, its endpoint beside it
# (every endpoint's models are listed together), then the rest.
COLUMNS = (
    "Model",
    "Provider",
    "Name",
    # What SealedLore recommends it for and tunes it for (`advice`).
    "SealedLore",
    "Privacy",
    "Context",
    "In $/M",
    "Out $/M",
    "Reasoning",
    "Hosts",
)
_COL = {name: index for index, name in enumerate(COLUMNS)}
_NUMERIC = tuple(_COL[name] for name in ("Context", "In $/M", "Out $/M", "Reasoning", "Hosts"))


COULDNT_LOAD = "Couldn't load the model list"


class ModelCatalog(QObject):
    """The endpoints' chat models, fetched on a worker thread and cached."""

    changed = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.models: dict[str, ModelInfo] | None = None
        self.error: str | None = None
        # An endpoint whose listing couldn't be fetched while the others'
        # could, by name: said under the list, never an error.
        self.notes: dict[str, str] = {}
        self._endpoint: str | None = None
        self._fetched_at: datetime | None = None
        # The fetch under way: on a daemon thread nobody waits for
        # (gui/workers.run_detached), so closing never waits on it; what it
        # brings back after this catalog is gone is dropped.
        self._fetching: object | None = None

    @property
    def loading(self) -> bool:
        fetching = self._fetching
        return fetching is not None and not getattr(fetching, "given_up", False)

    def ensure(self, source: ProviderSource, *, force: bool = False) -> None:
        """Fetch unless a fresh list for the same endpoint is already here,
        or on its way."""
        try:
            provider, endpoint, owned = source()
        except ValueError as exc:
            self._fetching = None  # what is on its way is another endpoint's
            self.models, self.error = None, str(exc)
            self.changed.emit()
            return

        def let_go() -> None:
            close = getattr(provider, "close", None)
            if owned and close is not None:
                close()  # one made from unsaved Settings fields

        same = endpoint == self._endpoint
        fresh = (
            self.error is None
            and self._fetched_at is not None
            and datetime.now(UTC) - self._fetched_at < CATALOG_MAX_AGE
        )
        if same and (self.loading or (not force and self.models is not None and fresh)):
            let_go()
            return
        if not same:
            # Never another address's models as this one's: with this one's
            # server off, or its key wrong, they were listed to choose from.
            self.models, self.notes = None, {}
        self._endpoint = endpoint
        self.error = None

        def job() -> tuple[dict[str, dict], dict[str, str]]:
            try:
                listing = provider.fetch_model_prices()
                # The routing provider lists what it could and names the
                # endpoint it couldn't (providers/endpoints.py).
                return listing, dict(getattr(provider, "listing_problems", None) or {})
            finally:
                let_go()

        fetching = Fetching()
        self._fetching = fetching

        def done(found: tuple[dict[str, dict], dict[str, str]] | None, error: str | None) -> None:
            if self._fetching is not fetching:
                return
            self._fetching = None
            if fetching.given_up:
                self.changed.emit()  # given up on: what it brings is dropped
                return
            if error is not None:
                self.error = error
            listing, notes = found or ({}, {})
            self._on_finished(listing, notes)

        run_detached(self, job, done, name="model-catalog")
        self.changed.emit()

    def _on_finished(self, listing: dict[str, dict], notes: dict[str, str] | None = None) -> None:
        self.notes = dict(notes or {})
        if self.error is None:
            models = chat_models(listing)
            if models:
                self.models = models
                self._fetched_at = datetime.now(UTC)
            else:
                self.models = None
                self.error = "The endpoint didn't list any models."
        self.changed.emit()


class _Row(QTreeWidgetItem):
    """Sorts numeric columns by number, not by their text."""

    def __lt__(self, other: QTreeWidgetItem) -> bool:
        column = self.treeWidget().sortColumn() if self.treeWidget() else 0
        mine, theirs = self.data(column, Qt.UserRole), other.data(column, Qt.UserRole)
        if mine is not None or theirs is not None:
            # Unknowns sort last whichever way.
            return (mine is None, mine or 0) < (theirs is None, theirs or 0)
        return self.text(column).lower() < other.text(column).lower()


def _price(value: float | None) -> str:
    return "" if value is None else f"{value:g}"


# The uses a model may be recommended for, as the list names them.
ADVICE_ROLES = {
    "story": "story",
    "character": "character",
    "scene_model": "scene",
    "plot_model": "plot",
    "lore_model": "lore",
    "record_model": "record",
}
# Prompt adjustments' uses, as the list names them.
TUNED_ROLES = {"storyteller": "storyteller", "character": "character"}


def advice(model_id: str) -> tuple[str, str]:
    """What SealedLore says of a model, short for the list and whole for its
    tooltip: the uses it is recommended for (Settings → Models' Choose
    lists, with their tags) and those it words its prompts for
    (engine/model_tuning.py). ("", "") for most models."""
    if not model_id.strip():
        return "", ""
    marks, lines = [], []
    for role, words in ADVICE_ROLES.items():
        choice = recommended_for(model_id, RECOMMENDED_TEXT_MODELS.get(role, ()))
        if choice is None:
            continue
        tag = f" ({choice.tag})" if choice.tag else ""
        marks.append(f"★ {words}{tag}")
        lines.append(f"Recommended for the {words} model{tag}: {choice.note}")
    tuned = [words for role, words in TUNED_ROLES.items() if is_tuned(model_id, role)]
    if tuned:
        marks.append("tuned prompts")
        lines.append(
            "SealedLore words its prompt its own way for this model as the "
            + " and as ".join(tuned)
            + " (Help → Models SealedLore recommends and adjusts for…)."
        )
    return " · ".join(marks), "\n\n".join(lines)


def _hosts(info: ModelInfo, privacy: Privacy) -> str:
    """How many of NanoGPT's hosts serve the model: "—" for a TEE or
    encrypted model, whose enclave is its host, and blank when none are listed."""
    if privacy.private:
        return "—"
    return str(len(info.hosts)) if info.hosts else ""


def _hosts_tip(info: ModelInfo, privacy: Privacy) -> str:
    if privacy.private:
        return "Runs in its attested enclave: no choice of host."
    if len(info.hosts) < 2:
        return "One host: no choice of route." if info.hosts else "No hosts listed."
    return (
        f"{len(info.hosts)} hosts, so a route can be chosen for it (fastest, cheapest, "
        "or one host): " + ", ".join(info.hosts)
    )


class ModelPickerDialog(QDialog):
    def __init__(
        self,
        catalog: ModelCatalog,
        source: ProviderSource,
        *,
        current: str = "",
        parent: QWidget | None = None,
        allowed: Callable[[str], bool] | None = None,
        allowed_note: str = "",
        route_endpoint: RouteEndpoint | None = None,
        route: ModelRoute | None = None,
        privacy_of: PrivacyOf | None = None,
    ) -> None:
        """`route_endpoint`: a model's endpoint's base URL, when the model is
        chosen for a field that takes a route (Settings → Models); its
        current `route`. `privacy_of`: how private each model is where it is
        listed (the Privacy column and the Hosts one)."""
        super().__init__(parent)
        self.setWindowTitle("Choose a model")
        self.route_endpoint = route_endpoint
        self.privacy_of = privacy_of
        self.chosen_route = route
        # Only the models this choice may move to (a TEE chat's), and why.
        self.allowed = allowed
        self.allowed_note = allowed_note
        size_to_screen(self, 0.68, 0.78, at_least=QSize(1120, 600))
        self.catalog = catalog
        self.source = source
        self.current = current.strip()

        self.search = QLineEdit()
        self.search.setPlaceholderText(
            "Search — e.g. “sonnet 4.6”, “opus”, “llama 70b”, or an endpoint's name"
        )
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)

        self.table = QTreeWidget()
        self.table.setObjectName("modelTable")
        self.table.setColumnCount(len(COLUMNS))
        self.table.setHeaderLabels(list(COLUMNS))
        self.table.setRootIsDecorated(False)
        self.table.setUniformRowHeights(True)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(0, Qt.AscendingOrder)
        # Ids are what matter and run long ("anthropic/claude-sonnet-4.6:thinking"):
        # every column as wide as it needs and draggable (gui/sizing.py),
        # the rest of the width to the name.
        adjustable_columns(self.table, stretch=_COL["Name"], widest=420)
        self.table.itemDoubleClicked.connect(lambda *_: self._accept())
        self.table.currentItemChanged.connect(self._sync_buttons)

        self.privacy_note = QLabel()
        self.privacy_note.setObjectName("hintLabel")
        self.privacy_note.setWordWrap(True)
        self.privacy_note.hide()
        # A TEE model with an end-to-end encrypted twin: choose that instead.
        # The author: clicking a TEE row whose Privacy column named the
        # private/ version picked the TEE one, and the private rows sort far
        # from their twins.
        self.twin_button = QPushButton()
        self.twin_button.hide()
        self.twin_button.clicked.connect(self._choose_twin)
        # A model with several hosts: which serves it (gui/route_dialog.py).
        self.route_button = QPushButton("Choose a route…")
        self.route_button.setToolTip(
            "This model has several hosts on NanoGPT: choose the fastest, the cheapest, "
            "or one of them (billed pay-as-you-go)"
        )
        self.route_button.clicked.connect(self._choose_route)
        self.route_button.setVisible(route_endpoint is not None)
        self.route_button.setEnabled(False)
        self._twin: str | None = None
        # The endpoint whose listing failed, under the list (ModelCatalog.notes).
        self.listing_note = QLabel()
        self.listing_note.setObjectName("hintLabel")
        self.listing_note.setWordWrap(True)
        self.listing_note.hide()
        # Test the chosen TEE/ or private/ model's enclave before using it.
        from sealedlore.gui.attest_check import AttestationButton

        self.attest = AttestationButton(self._attest_settings, privacy_of=self._judge)
        self.status = QLabel()
        self.status.setObjectName("hintLabel")
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)

        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.clicked.connect(lambda: self.catalog.ensure(self.source, force=True))
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText("Use this model")
        self.buttons.addButton(self.refresh_button, QDialogButtonBox.ResetRole)
        self.buttons.accepted.connect(self._accept)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(self.search)
        layout.addWidget(self.table, 1)
        layout.addWidget(self.listing_note)
        layout.addWidget(self.privacy_note)
        layout.addWidget(self.twin_button, 0, Qt.AlignLeft)
        layout.addWidget(self.route_button, 0, Qt.AlignLeft)
        layout.addWidget(self.attest)
        layout.addWidget(self.status)
        layout.addWidget(self.buttons)

        self.catalog.changed.connect(self._populate)
        self._populate()
        self.catalog.ensure(self.source)
        self.search.setFocus()

    def done(self, result: int) -> None:
        # The catalog outlives the dialog; don't leave it calling a dead one.
        try:
            self.catalog.changed.disconnect(self._populate)
        except (RuntimeError, TypeError):
            pass
        super().done(result)

    def _populate(self) -> None:
        self.table.setSortingEnabled(False)
        self.table.clear()
        models = self.catalog.models
        if self.catalog.loading:
            self.status.setText("Loading the endpoint's models…")
        elif self.catalog.error:
            self.status.setText(f"{COULDNT_LOAD}: {self.catalog.error}")
        self.refresh_button.setEnabled(not self.catalog.loading)
        if models:
            for info in models.values():
                self.table.addTopLevelItem(self._row(info))
        notes = self.catalog.notes
        self.listing_note.setText(
            "Not listed: " + "; ".join(f"{name} ({why})" for name, why in notes.items())
            if notes
            else ""
        )
        self.listing_note.setVisible(bool(notes))
        self.table.setSortingEnabled(True)
        self._filter()
        self._select_current()

    def _row(self, info: ModelInfo) -> QTreeWidgetItem:
        kind = self._judge(info.id)
        privacy, note = self._privacy(info.id)
        # A number that is no count is not stated, wherever it came from: Qt
        # keeps a number in 64 bits, and one larger (a listing's "no limit" of
        # twenty digits) raised here, so that the list couldn't be made at all.
        context = stated_count(info.context_length) or None
        writes = stated_count(info.max_output_tokens) or None
        row = _Row(
            [
                split_model(info.id)[1],
                info.endpoint,
                info.name,
                advice(info.id)[0],
                privacy,
                short_count(context),
                _price(info.prompt_price),
                _price(info.completion_price),
                "✓" if info.reasoning else "",
                _hosts(info, kind),
            ]
        )
        # The reference, endpoint and all, is what choosing a row stores.
        row.setData(0, Qt.UserRole + 1, info.id)
        row.setData(_COL["Context"], Qt.UserRole, context)
        row.setData(_COL["In $/M"], Qt.UserRole, info.prompt_price)
        row.setData(_COL["Out $/M"], Qt.UserRole, info.completion_price)
        if _hosts(info, kind) not in ("", "—"):
            row.setData(_COL["Hosts"], Qt.UserRole, len(info.hosts))
        for column in _NUMERIC:
            row.setTextAlignment(column, Qt.AlignRight | Qt.AlignVCenter)
        tip = info.description or info.name or info.id
        if writes:
            tip += f"\n\nWrites up to {writes:,} tokens per reply."
        for column in range(len(COLUMNS)):
            row.setToolTip(column, note if column == _COL["Privacy"] and note else tip)
        if advice(info.id)[1]:
            row.setToolTip(_COL["SealedLore"], advice(info.id)[1])
        row.setToolTip(_COL["Hosts"], _hosts_tip(info, kind))
        if info.endpoint:
            row.setToolTip(
                _COL["Provider"],
                f"Listed by the endpoint {info.endpoint} (Settings → Endpoints): chosen "
                "here, the model is sent there with that endpoint's key.",
            )
        return row

    def _matches(self, info: ModelInfo, query: str) -> bool:
        """The usual search (engine/catalog.matches), and the privacy words:
        "tee", "private", "encrypted" and "e2ee" find both kinds, so a model's
        TEE and encrypted versions come up together."""
        label, _note = self._privacy(info.id)
        if label.startswith(("🔐", "TEE ·")):
            words = "tee private encrypted e2ee end-to-end"
        else:
            words = "tee" if label else ""
        # "recommended" or "tuned" find what SealedLore says of a model.
        said = advice(info.id)[0].replace("★", "recommended")
        haystack = f"{info.id} {info.name} {info.owner} {info.endpoint} {words} {said}".lower()
        return matches(info, query) or all(word in haystack for word in query.lower().split())

    def _judge(self, model_id: str) -> Privacy:
        """How private a listed model is where it is listed."""
        if self.privacy_of is not None:
            return self.privacy_of(model_id)
        return privacy_at(model_id, self._endpoint_url(model_id) or "")

    def _twin_of(self, model_id: str) -> str | None:
        """A NanoGPT TEE model's end-to-end encrypted twin among the listed."""
        if self._judge(model_id).service != NANOGPT_TEE:
            return None
        return encrypted_counterpart(model_id, (self.catalog.models or {}).keys())

    def _privacy(self, model_id: str) -> tuple[str, str]:
        """The Privacy column and its note, the note led by the model's level:
        end-to-end encrypted, TEE, or nothing (one of Chutes' ordinary models:
        nothing, its note saying Chutes reads it). A TEE model with an
        encrypted twin says so (the author: users should see which offer full
        Private Mode, not just TEE)."""
        privacy = self._judge(model_id)
        label, note = privacy.label()
        if label.startswith("🔐"):
            # Short: the Name column needs the room. Another service than
            # NanoGPT's Private Mode says which.
            by = {TINFOIL: " (Tinfoil)", CHUTES: " (Chutes, partial)"}.get(privacy.service, "")
            label = "🔐 Encrypted" + by
        twin = self._twin_of(model_id)
        if twin:
            label = "TEE · 🔐 version"
            note += f" {twin} is the same model, end-to-end encrypted."
        return label, note

    def _filter(self) -> None:
        models = self.catalog.models or {}
        query = self.search.text()
        shown = 0
        for index in range(self.table.topLevelItemCount()):
            row = self.table.topLevelItem(index)
            model_id = row.data(0, Qt.UserRole + 1)
            info = models.get(model_id)
            hidden = (
                info is None
                or (self.allowed is not None and not self.allowed(model_id))
                or not self._matches(info, query)
            )
            row.setHidden(hidden)
            shown += not hidden
        if models and not self.catalog.loading:
            total = len(models)
            text = f"{total} models" if shown == total else f"{shown} of {total} models"
            if self.allowed_note:
                text += f" ({self.allowed_note})"
            if self.catalog.error:
                # The list from before still stands, but isn't this answer.
                why = self.catalog.error.rstrip(" .")
                text = f"{COULDNT_LOAD}: {why}. Listed before: {text}."
            self.status.setText(text)
        current = self.table.currentItem()
        if current is None or current.isHidden():
            first = next(
                (
                    self.table.topLevelItem(i)
                    for i in range(self.table.topLevelItemCount())
                    if not self.table.topLevelItem(i).isHidden()
                ),
                None,
            )
            self.table.setCurrentItem(first)
        self._sync_buttons()

    def _select_current(self) -> None:
        if not self.current:
            return
        for index in range(self.table.topLevelItemCount()):
            row = self.table.topLevelItem(index)
            if row.data(0, Qt.UserRole + 1) == self.current and not row.isHidden():
                self.table.setCurrentItem(row)
                self.table.scrollToItem(row, QAbstractItemView.PositionAtCenter)
                return

    def _sync_buttons(self, *_args) -> None:
        chosen = self.selected_model()
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(chosen is not None)
        # What the chosen model keeps private, its level first, under the list;
        # the three levels after it. On Chutes, an ordinary model's says so too.
        note = self._privacy(chosen)[1] if chosen else ""
        self.privacy_note.setText(f"{note}\n\n{PRIVACY_LEVELS}" if note else "")
        self.privacy_note.setVisible(bool(note))
        twin = self._twin_of(chosen) if chosen else None
        if twin and self.allowed is not None and not self.allowed(twin):
            twin = None
        self._twin = twin
        offer = f"🔐 Use the end-to-end encrypted version: {short(twin)}" if twin else ""
        self.twin_button.setText(literal(offer))
        self.twin_button.setVisible(bool(twin))
        self.attest.model_changed(chosen or "")
        self.route_button.setEnabled(self._routable_row())

    def selected_model(self) -> str | None:
        row = self.table.currentItem()
        return row.data(0, Qt.UserRole + 1) if row is not None and not row.isHidden() else None

    def _attest_settings(self) -> ProviderConfig | None:
        """The endpoint the chosen model is reached through, with its bare
        id, for Test attestation: the routing provider resolves a reference
        (providers/endpoints.py); a single endpoint's client is that endpoint."""
        chosen = self.selected_model()
        try:
            provider, _endpoint, owned = self.source()
        except ValueError:
            return None
        endpoint_for = getattr(provider, "endpoint_for", None)
        config = endpoint_for(chosen or "") if callable(endpoint_for) else None
        if config is None:
            config = getattr(provider, "config", None)
        if owned:
            close = getattr(provider, "close", None)
            if close is not None:
                close()
        if not chosen or not isinstance(config, ProviderConfig):
            return None
        return config.model_copy(update={"model": split_model(chosen)[1]})

    def _choose_twin(self) -> None:
        """Select the encrypted twin and take it."""
        if not self._twin:
            return
        for index in range(self.table.topLevelItemCount()):
            row = self.table.topLevelItem(index)
            if row.data(0, Qt.UserRole + 1) == self._twin:
                if row.isHidden():
                    self.search.clear()  # the search hid it: show it
                self.table.setCurrentItem(row)
                self._accept()
                return

    def _endpoint_url(self, model: str) -> str | None:
        """The base URL of the endpoint `model` resolves to, for its route."""
        return self.route_endpoint(model) if self.route_endpoint is not None else None

    def _routable_row(self) -> bool:
        chosen = self.selected_model()
        info = (self.catalog.models or {}).get(chosen or "")
        if info is None:
            return False
        url = self._endpoint_url(info.id)
        return url is not None and routable(url, info.id) and len(info.hosts) >= 2

    def _choose_route(self) -> None:
        chosen = self.selected_model()
        url = self._endpoint_url(chosen) if chosen else None
        if not chosen or url is None:
            return
        # NanoGPT's hosts are listed by the bare id.
        dialog = RouteDialog(url, split_model(chosen)[1], self.chosen_route, self)
        if dialog.exec() == QDialog.Accepted:
            self.chosen_route = dialog.route()
        dialog.deleteLater()

    def _accept(self) -> None:
        if self.selected_model() is not None:
            self.accept()


def recommended_for(model: str, choices: tuple[RecommendedModel, ...]) -> RecommendedModel | None:
    """The recommendation `model` is, however it is reached: on NanoGPT
    ("anthropic/claude-opus-5.5") or its maker's own API
    ("Anthropic::claude-opus-5-5") alike."""
    if not model.strip():
        return None
    name = bare(model)
    return next((choice for choice in choices if bare(choice.id) == name), None)


def choose_menu(
    parent: QWidget,
    choices: tuple[RecommendedModel, ...],
    choose: Callable[[str], None],
    browse: Callable[[], None] | None,
    role: str | None = None,
) -> QMenu | None:
    """ "Choose ▾": every model the endpoints offer (Browse all models…),
    then the models recommended for a role, each with its note under its
    name; choosing one puts it in the field (`choose` is given the id as
    listed: NanoGPT's). None with nothing recommended: the button opens the
    list itself. One button where there were Recommended and Browse…, so
    every row of Settings → Models ends alike (the author, Nov 2026)."""
    if not choices:
        return None
    menu = QMenu(parent)
    menu.setToolTipsVisible(True)
    if browse is not None:
        every = menu.addAction(BROWSE_ALL)
        every.setToolTip("Every model your endpoints offer, with prices and what each can do")
        every.triggered.connect(lambda _checked=False: browse())
        menu.addSeparator()
    caption = QLabel("Recommended for this")
    caption.setObjectName("menuCaption")
    heading = QWidgetAction(menu)
    heading.setDefaultWidget(caption)
    menu.addAction(heading)
    for index, choice in enumerate(choices):
        label = choice.label + (f" ({choice.tag})" if choice.tag else "")
        if is_tuned(choice.id, role):
            label += f"  {TUNED_PROMPTS_LABEL}"
        action = menu.addAction(label)
        action.setToolTip(choice.note)
        action.setStatusTip(choice.note)
        action.triggered.connect(lambda _checked=False, model=choice.id: choose(model))
        # The note itself, readable without hovering, wrapped under it: a
        # menu entry never wraps (one held a note across the whole screen).
        words = QLabel(choice.note)
        words.setObjectName("hintLabel")
        words.setWordWrap(True)
        words.setFixedWidth(NOTE_WIDTH)
        words.setContentsMargins(24, 0, 12, 4)
        note = QWidgetAction(menu)
        note.setDefaultWidget(words)
        note.setEnabled(False)
        menu.addAction(note)
        if index < len(choices) - 1:
            menu.addSeparator()
    return menu


# The model fields' one button, and its menu's first entry.
CHOOSE_LABEL = "Choose"
# Beside a model field when SealedLore adjusts its prompt or requests for it.
TUNED_LABEL = "· tuned"
# Beside a model whose prompt SealedLore words its own way for this use.
TUNED_PROMPTS_LABEL = "· tuned prompts"
# Beside a model recommended for this use: its tag ("default", "premium").
RECOMMENDED_MARK = "★ {tag}"
# The mark for a recommendation with no tag of its own: one of the models
# measured good for the use, not its first choice ("recommended", "default").
ALSO_GOOD = "also good"
BROWSE_ALL = "Browse all models…"


# A Recommended note's width in its menu.
NOTE_WIDTH = 460


class ModelField(QWidget):
    """A model id: typed, or chosen from the endpoint's list with Choose."""

    textChanged = Signal(str)
    # The route was chosen or taken away (Route… or Choose with a route).
    routeChanged = Signal()

    def __init__(
        self,
        text: str = "",
        browse: Browse | None = None,
        *,
        route_endpoint: RouteEndpoint | None = None,
        browse_route: BrowseRoute | None = None,
        hosts_of: Callable[[str], tuple[str, ...] | None] | None = None,
        recommended: tuple[RecommendedModel, ...] = (),
        qualify_recommended: Qualify | None = None,
        pictures: Callable[[str], tuple[str, str]] | None = None,
        privacy_of: PrivacyOf | None = None,
        role: str | None = None,
    ) -> None:
        """`role`: what the model is chosen for ("storyteller", "character",
        "chat", a Settings role's name…), so "· tuned" names only what
        SealedLore adjusts for it there (engine/model_tuning.py); None, every
        use. `route_endpoint` (held weakly) gives the field a route: NanoGPT's
        host for its model, chosen from the label beside it; `browse_route`
        is then Browse…, and returns the route with the model. `hosts_of`
        (held weakly): a model's hosts from the endpoints' list, None while
        unknown; a model with fewer than two has no route. `recommended`:
        offered under Recommended beside the field, each with its note;
        `qualify_recommended` (held weakly) names the NanoGPT endpoint on a
        chosen id when that endpoint isn't the default. `pictures` (held
        weakly): for an image model, a few words beside it on whether it can
        be given a picture, and the whole of it for the tooltip
        (engine/image_variants.py `picture_support`). `privacy_of` (held
        weakly): how private the model is on its endpoint, beside it; without
        it, judged by the route's address, else by the id alone."""
        super().__init__()
        self.route: ModelRoute | None = None
        self.role = role
        self._recommended = tuple(recommended)
        self._route_endpoint = _weak(route_endpoint) if route_endpoint else None
        self._hosts_of = _weak(hosts_of) if hosts_of else None
        self._browse_route = _weak(browse_route) if browse_route else None
        self._qualify = _weak(qualify_recommended) if qualify_recommended else None
        self._pictures = _weak(pictures) if pictures else None
        self._privacy_of = _weak(privacy_of) if privacy_of else None
        self.edit = line_edit(text)
        self.edit.textChanged.connect(self.textChanged)
        self._browse = browse
        can_browse = browse is not None or browse_route is not None
        self.button = QToolButton()
        menu = choose_menu(
            self,
            recommended,
            self._choose_recommended,
            self._open if can_browse else None,
            role=role,
        )
        if menu is None:
            self.button.setText(f"{CHOOSE_LABEL}…")
            self.button.setToolTip("Choose from the models your endpoints offer")
            self.button.clicked.connect(self._open)
        else:
            # The chevron says it's a menu (style.qss), so no "…" or "▾".
            self.button.setText(CHOOSE_LABEL)
            self.button.setToolTip(
                "Every model your endpoints offer, or one recommended for this, with "
                "what each is good at"
            )
            self.button.setPopupMode(QToolButton.InstantPopup)
            self.button.setMenu(menu)
        self.button.setVisible(can_browse or menu is not None)
        # Says, beside the field, which endpoint the model is on when that
        # isn't the default one ("Anthropic::claude-opus-5-5" → "Anthropic").
        self.endpoint_label = QLabel()
        self.endpoint_label.setObjectName("hintLabel")
        # Says, beside the field, whether the model is end-to-end encrypted or
        # only TEE; the tooltip says what each protects.
        self.privacy = QLabel()
        self.privacy.setObjectName("hintLabel")
        # Says, beside the field, when SealedLore adjusts its prompt or requests
        # for this model (engine/model_tuning.py); the tooltip says how.
        self.tuned = QLabel(TUNED_LABEL)
        self.tuned.setObjectName("hintLabel")
        self.tuned.hide()
        # Says, beside the field, when the model is one recommended for this
        # use (the list under Choose); the tooltip is why.
        self.recommended_mark = QLabel()
        self.recommended_mark.setObjectName("hintLabel")
        self.recommended_mark.hide()
        # An image model: whether it can be given a picture (the author, Oct
        # 18 2026: "the UI should show if it supports adding an image or not").
        self.picture_note = QLabel()
        self.picture_note.setObjectName("hintLabel")
        self.picture_note.hide()
        # Which of NanoGPT's hosts serves the model: short here, whole in
        # the tooltip; a click opens the route dialog.
        self.route_button = QToolButton()
        self.route_button.setObjectName("routeButton")
        self.route_button.clicked.connect(self._edit_route)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(self.edit, 1)
        layout.addWidget(self.endpoint_label)
        layout.addWidget(self.privacy)
        layout.addWidget(self.recommended_mark)
        layout.addWidget(self.tuned)
        layout.addWidget(self.picture_note)
        layout.addWidget(self.route_button)
        layout.addWidget(self.button)
        self.edit.textChanged.connect(self._show_privacy)
        self.edit.textChanged.connect(self._show_tuning)
        self.edit.textChanged.connect(lambda _text: self.show_pictures())
        self.edit.textChanged.connect(self._show_endpoint)
        self.edit.textChanged.connect(lambda _text: self._show_route())
        self._show_privacy(text)
        self._show_tuning(text)
        self._show_endpoint(text)
        self.show_pictures()
        self._show_route()

    def _choose_recommended(self, model: str) -> None:
        qualify = self._qualify() if self._qualify is not None else None
        self.setText(qualify(model) if qualify is not None else model)

    def _show_endpoint(self, text: str) -> None:
        name, _model = split_model(text.strip())
        self.endpoint_label.setText(f"· {name}" if name else "")
        self.endpoint_label.setToolTip(
            f"On the endpoint {name} (Settings → Endpoints), with its key. A model named "
            "without an endpoint is sent to the default one."
            if name
            else ""
        )
        self.endpoint_label.setVisible(bool(name))

    def text(self) -> str:
        return self.edit.text()

    def setText(self, text: str) -> None:  # noqa: N802 - Qt naming
        set_field_text(self.edit, text)

    def setPlaceholderText(self, text: str) -> None:  # noqa: N802 - Qt naming
        self.edit.setPlaceholderText(text)

    def placeholderText(self) -> str:  # noqa: N802 - Qt naming
        return self.edit.placeholderText()

    def setReadOnly(self, read_only: bool) -> None:  # noqa: N802 - Qt naming
        self.edit.setReadOnly(read_only)
        self.button.setEnabled(not read_only)

    def setToolTip(self, text: str) -> None:  # noqa: N802 - Qt naming
        self.edit.setToolTip(text)

    def model_privacy(self, text: str | None = None) -> Privacy:
        """How private the model in the field (or `text`) is on its endpoint."""
        model = (self.edit.text() if text is None else text).strip()
        judge = self._privacy_of() if self._privacy_of is not None else None
        if judge is not None:
            return judge(model)
        getter = self._route_endpoint() if self._route_endpoint is not None else None
        base_url = getter(model) if getter is not None else None
        return privacy_at(model, base_url or "")

    def _anthropic_api(self, model: str) -> bool | None:
        """Whether the model's endpoint speaks Anthropic's own API, when the
        field knows its endpoint."""
        getter = self._route_endpoint() if self._route_endpoint is not None else None
        base_url = getter(model) if getter is not None else None
        return chat_api(base_url) == "anthropic" if base_url else None

    def _show_tuning(self, text: str) -> None:
        model = text.strip()
        api = self._anthropic_api(model) if model else None
        words = tuning_summary(model, anthropic_api=api, role=self.role) if model else ""
        self.tuned.setText(TUNED_PROMPTS_LABEL if is_tuned(model, self.role) else TUNED_LABEL)
        self.tuned.setToolTip(plain_tip(words))
        self.tuned.setVisible(bool(words))
        choice = recommended_for(model, self._recommended)
        if choice is None:
            self.recommended_mark.hide()
            return
        self.recommended_mark.setText(RECOMMENDED_MARK.format(tag=choice.tag or ALSO_GOOD))
        self.recommended_mark.setToolTip(
            plain_tip(f"Recommended for this: {choice.label}. {choice.note}")
        )
        self.recommended_mark.show()

    def _show_privacy(self, text: str) -> None:
        privacy = self.model_privacy(text)
        label, note = privacy.label()
        # Short beside the field; the whole label and note in the tooltip.
        if label.startswith("🔐"):
            label = "🔐 E2EE" + {TINFOIL: " · Tinfoil", CHUTES: " · Chutes ⚠ partial"}.get(
                privacy.service, ""
            )
        self.privacy.setText(label)
        # Its level's words lead the note; the three levels follow it.
        self.privacy.setToolTip(f"{note}\n\n{PRIVACY_LEVELS}" if note else "")
        self.privacy.setVisible(bool(label))

    def show_pictures(self) -> None:
        """Whether the model can be given a picture, beside it (again once
        the listing is in)."""
        pictures = self._pictures() if self._pictures is not None else None
        if pictures is None:
            return
        short, whole = pictures(self.edit.text().strip())
        self.picture_note.setText(f"· {short}" if short else "")
        self.picture_note.setToolTip(whole)
        self.picture_note.setVisible(bool(short))

    def _open(self) -> None:
        current = self.edit.text().strip() or self.edit.placeholderText()
        browse_route = self._browse_route() if self._browse_route is not None else None
        if browse_route is not None:
            chosen = browse_route(current, self.route)
            if chosen:
                self.edit.setText(chosen[0])
                self.set_route(chosen[1])
            return
        if self._browse is None:
            return
        picked = self._browse(current)
        if picked:
            self.edit.setText(picked)

    # --- the route --------------------------------------------------------

    def _endpoint(self) -> str | None:
        """The base URL of the endpoint the model in the field resolves to."""
        getter = self._route_endpoint() if self._route_endpoint is not None else None
        return getter(self.edit.text().strip()) if getter is not None else None

    def set_route(self, route: ModelRoute | None) -> None:
        self.route = route if route is not None and route.paid else None
        self._show_route()
        self.routeChanged.emit()

    def _can_route(self) -> bool:
        """A model in the field (a blank one takes its fallback's route),
        on NanoGPT, not in an enclave, and not known to have one host."""
        endpoint = self._endpoint()
        model = self.edit.text().strip()
        if endpoint is None or not model or not routable(endpoint, model):
            return False
        hosts_of = self._hosts_of() if self._hosts_of is not None else None
        hosts = hosts_of(model) if hosts_of is not None else None
        return hosts is None or len(hosts) >= 2

    def effective_route(self) -> ModelRoute | None:
        """The route as it applies to the model now in the field: none for a
        model with no choice of host, and a host chosen for another model is
        the subscription's routing."""
        if not self._can_route():
            return None
        return self.route if route_body(self.route, self.edit.text().strip()) else None

    def _show_route(self) -> None:
        shown = self._can_route()
        self.route_button.setVisible(shown)
        if not shown:
            return
        text, tip = route_label(self.effective_route())
        self.route_button.setText(literal(text))
        self.route_button.setToolTip(tip)

    def _edit_route(self) -> None:
        endpoint = self._endpoint()
        model = self.edit.text().strip()
        if endpoint is None or not model:
            return
        # NanoGPT's hosts are listed by the bare id.
        dialog = RouteDialog(endpoint, split_model(model)[1], self.effective_route(), self)
        if dialog.exec() == QDialog.Accepted:
            self.set_route(dialog.route())
        dialog.deleteLater()


def pick_model(
    catalog: ModelCatalog,
    source: ProviderSource,
    current: str,
    parent: QWidget | None,
    *,
    allowed: Callable[[str], bool] | None = None,
    allowed_note: str = "",
    privacy_of: PrivacyOf | None = None,
) -> str | None:
    """Open the picker; the chosen model id, or None if cancelled.

    A picker closed is deleted, not left hidden under the window. A double-click
    on a row closes it on the press, and where the release never comes (the
    window has gone: Wayland), Qt keeps sending the mouse to the widget that was
    pressed: moving over the story brought up the hidden rows' tooltips until
    the next click (the author, Oct 31 2026), and it held every row for good."""
    dialog = ModelPickerDialog(
        catalog,
        source,
        current=current,
        parent=parent,
        allowed=allowed,
        allowed_note=allowed_note,
        privacy_of=privacy_of,
    )
    try:
        return dialog.selected_model() if dialog.exec() == QDialog.Accepted else None
    finally:
        dialog.deleteLater()


def pick_model_and_route(
    catalog: ModelCatalog,
    source: ProviderSource,
    current: str,
    route: ModelRoute | None,
    endpoint: RouteEndpoint | None,
    parent: QWidget | None,
    *,
    privacy_of: PrivacyOf | None = None,
) -> tuple[str, ModelRoute | None] | None:
    """The picker for a field that takes a route: the model chosen and its
    route (Choose a route…, or the one it had), or None if cancelled.
    `endpoint`: a model's endpoint's base URL, for its route."""
    dialog = ModelPickerDialog(
        catalog,
        source,
        current=current,
        parent=parent,
        route_endpoint=endpoint,
        route=route,
        privacy_of=privacy_of,
    )
    try:
        if dialog.exec() != QDialog.Accepted:
            return None
        chosen = dialog.selected_model()
        return (chosen, dialog.chosen_route) if chosen else None
    finally:
        dialog.deleteLater()


def _weak(method):
    """A bound method held weakly: a field holding its own dialog's method
    makes a cycle, and collecting such cycles crashed PySide (attest_check)."""
    return weakref.WeakMethod(method) if inspect.ismethod(method) else lambda: method
