"""The main window.

Holds the docks together and owns the turn lifecycle. Anything with real logic
lives elsewhere: the composer, the cast and scene panels, the inspector, and
the engine behind them. Per-turn overrides (length, outcome mode, dice skill
and difficulty) live in the composer's second row, per §10.
"""

from __future__ import annotations

import html
import os
import re
import sys
import traceback
from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from PySide6 import __version__ as pyside_version
from PySide6.QtCore import QEvent, QFile, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QSplitter,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from sealedlore import __version__
from sealedlore.engine.archival import chapter_number, chapter_numbers, stale_summaries, turns_in
from sealedlore.engine.authoring import describe, placeholders_view, stale_voicing_notes
from sealedlore.engine.branches import next_branch_name, unique_branch_name
from sealedlore.engine.chronicle import format_clock
from sealedlore.engine.export import markdown_user_name, render_markdown
from sealedlore.engine.model_tuning import sent_differently
from sealedlore.engine.model_tuning import summary as tuning_summary
from sealedlore.engine.plot_draft import PlotWishes
from sealedlore.engine.plot_md import (
    PLOT_FILE_MOST,
    PLOT_SUFFIX,
    ParsedPlotFile,
    parse_plot_markdown,
)
from sealedlore.engine.prompt import TurnRequest, as_shown
from sealedlore.engine.prompt_edits import texts_in_force
from sealedlore.engine.reasoning import config_params, config_reasoning
from sealedlore.engine.routing import (
    HostPrice,
    config_role_model,
    config_route,
    routable,
    route_body,
)
from sealedlore.engine.routing import describe as describe_route
from sealedlore.engine.scene_update import SceneProposal
from sealedlore.engine.session import (
    SessionNotice,
    StorySession,
    TurnShape,
)
from sealedlore.engine.tokens import TokenEstimator, warm_up
from sealedlore.engine.usage import usage_fields, usage_report
from sealedlore.gui import (
    crop_dialog,
    file_dialogs,
    plain_text,
    start_page,
    text_size,
    user_files,
    user_launch,
)
from sealedlore.gui.bad_hosts import bad_hosts
from sealedlore.gui.banners import HeldAwayBanner, OverBudgetBanner, StalenessBanner
from sealedlore.gui.branch_bar import BranchBar, opening_words
from sealedlore.gui.busy_lock import BusyLock
from sealedlore.gui.call_log_view import CallLogDialog
from sealedlore.gui.cast_panel import CastPanel
from sealedlore.gui.composer import DEFAULT_SUFFIX, RETAKE_KEYS, RETAKE_TIPS, Composer
from sealedlore.gui.fields import PageStack, install_wheel_guard
from sealedlore.gui.generate_dialog import GenerateDialog
from sealedlore.gui.guides import WRITING_LABEL, WRITING_TIP, open_guide
from sealedlore.gui.inspector import ContextInspector
from sealedlore.gui.lore_panel import LorePanel
from sealedlore.gui.markdown_text import forget as forget_drawn_text
from sealedlore.gui.modal_job import JobProgress
from sealedlore.gui.model_hosts import hosts_catalog
from sealedlore.gui.model_picker import (
    ModelCatalog,
    pick_model,
    pick_model_and_route,
    recommended_for,
    route_label,
)
from sealedlore.gui.model_trouble import (
    TROUBLE_ROLE_NAMES,
    ModelTroubleDialog,
    TroubleContext,
    TroubleRole,
)
from sealedlore.gui.model_tuning_dialog import show_model_tuning
from sealedlore.gui.new_story_guide import NewStoryGuide
from sealedlore.gui.paste_start_dialog import PasteStartDialog
from sealedlore.gui.people_page import PeoplePage, chat_view, people_view
from sealedlore.gui.phone_status import PhoneStatusButton
from sealedlore.gui.plain_text import list_in, literal, plain_tip, short
from sealedlore.gui.plot_dialog import WRITE_LABEL
from sealedlore.gui.plot_editor import PlotEditorWindow
from sealedlore.gui.plot_panel import ClockDialog, PlotPanel
from sealedlore.gui.prompt_editor import PromptEditorDialog
from sealedlore.gui.ref_images import clean_incoming, load_plot_pictures
from sealedlore.gui.review_dialog import ReviewRequestDialog, ReviewResultDialog
from sealedlore.gui.route_dialog import RouteDialog
from sealedlore.gui.scene_panel import ScenePanel
from sealedlore.gui.session_line import SessionLine
from sealedlore.gui.settings_dialog import SettingsDialog
from sealedlore.gui.setup_dialog import ModelChoices, SetupDialog
from sealedlore.gui.speed_test import speed_tests
from sealedlore.gui.stage import Stage
from sealedlore.gui.start_dialog import StartDialog
from sealedlore.gui.start_page import NewDialog, StartChooser
from sealedlore.gui.start_players import apply_chosen
from sealedlore.gui.status import NoticeStatusBar, StatusStrip, WaitCounter
from sealedlore.gui.stories import StoryListPanel
from sealedlore.gui.story_map import StoryMap
from sealedlore.gui.style_from_picture import describe_style
from sealedlore.gui.style_panel import StylePanel
from sealedlore.gui.summaries_panel import SummariesPanel
from sealedlore.gui.tab_rows import TabRows
from sealedlore.gui.tavern_dialog import LINK_IMPORT_LABEL
from sealedlore.gui.transcript import (
    EMPTY_EDIT,
    ChapterCard,
    MessageWidget,
    TranscriptView,
    ViewToggle,
    kind_for,
    may_branch,
    may_retake,
    speaker_label_for,
)
from sealedlore.gui.usage_dialog import UsageDialog
from sealedlore.gui.welcome import setup_missing, welcome_html
from sealedlore.gui.window_always_on import AlwaysOnWindow
from sealedlore.gui.window_answers import AnswersWindow
from sealedlore.gui.window_board import CastBoardWindow
from sealedlore.gui.window_card_link import CardLinkWindow
from sealedlore.gui.window_card_start import CardStartWindow
from sealedlore.gui.window_cast import CastWindow
from sealedlore.gui.window_chat import ChatWindow
from sealedlore.gui.window_collection import CollectionWindow
from sealedlore.gui.window_edits import CAST, LORE, SCENE, STYLE, EditsWindow
from sealedlore.gui.window_find import FindWindow
from sealedlore.gui.window_followup import FollowUpWindow
from sealedlore.gui.window_images import ImagesWindow
from sealedlore.gui.window_layout import LayoutWindow, SideDock, StoriesDock
from sealedlore.gui.window_looks import LooksWindow
from sealedlore.gui.window_lorebooks import LorebooksWindow
from sealedlore.gui.window_phone import PhoneWindow
from sealedlore.gui.window_plot import PlotWindow
from sealedlore.gui.window_private import REEMBED_PAUSED, PrivateWindow
from sealedlore.gui.window_retakes import RetakesWindow
from sealedlore.gui.window_saves import CLOSE_SAVE_WAIT_SECONDS, SavesWindow
from sealedlore.gui.window_story_suggestions import (
    ACTION_TIP as SUGGESTIONS_TIP,
)
from sealedlore.gui.window_story_suggestions import (
    ACTION_WORDS as SUGGESTIONS_WORDS,
)
from sealedlore.gui.window_story_suggestions import StorySuggestionsWindow
from sealedlore.gui.window_swap import SwapWindow
from sealedlore.gui.window_tavern import TavernWindow
from sealedlore.gui.window_tavern_firing import TavernFiringWindow
from sealedlore.gui.window_text import TextSizeWindow
from sealedlore.gui.window_videos import VideosWindow
from sealedlore.gui.worker import GenerationWorker
from sealedlore.gui.workers import (
    LET_GO_MS,
    WorkerThread,
    lending,
    lent,
    let_go,
    post,
    run_detached,
)
from sealedlore.gui.wrap_row import WrapRow
from sealedlore.ids import utc_now_iso
from sealedlore.models.authoring import SettingsChange, SettingsReview
from sealedlore.models.character import Character
from sealedlore.models.config import (
    KITANI_FREE_BUDGET,
    RECOMMENDED_TEXT_MODELS,
    Config,
    ProviderConfig,
    key_origin,
    model_label,
    on_nanogpt,
    recommended_reference,
    split_model,
)
from sealedlore.models.node import DIRECTOR_SPEAKER_ID, Node
from sealedlore.models.prompt_edit import PROMPT_SET_FORMAT
from sealedlore.models.route import ROUTE_ROLES, ModelRoute
from sealedlore.models.scene import SceneState
from sealedlore.models.story import Story
from sealedlore.models.summary import Summary
from sealedlore.providers import make_session_provider
from sealedlore.providers.base import ChatProvider, ProviderError, UnconfiguredProvider
from sealedlore.providers.embeddings import EmbeddingBackend
from sealedlore.providers.endpoints import listing_key
from sealedlore.providers.local_embeddings import make_embeddings
from sealedlore.providers.mock import MockChatProvider
from sealedlore.providers.model_hosts import Host
from sealedlore.providers.privacy import PRIVACY_LEVELS, Privacy, level_line, privacy_of
from sealedlore.providers.streaming import FINAL_REFUSALS
from sealedlore.storage import disk, keychain
from sealedlore.storage.archive import (
    ARCHIVE_FORMAT,
    ARCHIVE_SUFFIX,
    ArchiveError,
    file_format,
    format_of,
    read_archive,
    restore_archive,
    write_archive,
)
from sealedlore.storage.atomic import save_problem, utf8
from sealedlore.storage.collection_backup import BACKUP_SUFFIX, is_backup
from sealedlore.storage.formats import NewerStory
from sealedlore.storage.images import is_video_file, reference_files, without_videos
from sealedlore.storage.paths import data_home, hidden_by_store_python, samples_dir, story_dir
from sealedlore.storage.prompt_sets import PROMPT_SET_SUFFIX
from sealedlore.storage.repository import (
    StoryBundle,
    config_newer,
    config_unread,
    copy_config,
    copy_story,
    iter_api_log,
    keep_refilled,
    keys_held_back,
    load_config_or_recover,
    load_story_bundle,
    read_api_log,
    read_api_log_since,
    refill_keys,
    save_over_newer,
)
from sealedlore.storage.repository import delete_story as remove_story
from sealedlore.storage.scenario import (
    SCENARIO_FORMAT,
    SCENARIO_SUFFIX,
    ScenarioError,
    bundle_from_scenario,
    forget_pictures,
    fresh_playthrough,
    read_scenario,
    scenario_bytes,
    scenario_from_bundle,
    write_scenario,
)
from sealedlore.storage.tavern_cards import tavern_kind
from sealedlore.storage.tavern_lore import is_converted_lorebook, their_lorebook
from sealedlore.storage.template_pictures import apply_kept, read_kept, template_of
from sealedlore.tree import path_to

# The panel beside the story: its title with no story open, and what each
# of its pages shows, after the page's name (`_sync_dock_title`).
NO_STORY_TITLE = "Open a story to see its pages here"
# After a Stop that hasn't ended its job (`_still_stopping`).
STILL_STOPPING = (
    "Still stopping: something this waits for doesn't answer. You can close SealedLore meanwhile."
)
# Over the page of a story that stands on no message though it has some: the
# first message of a branch from the story's very start, taken back.
TAKEN_BACK_FIRST = (
    "The first message of this branch is back in the box below, with its settings. Send it "
    "to begin the branch again; the story's other messages are on its other branches, in "
    "the branch list above."
)
# The Inspector's pages are never narrower than this at 100% text: wider
# than any of them once laid out (gui/tab_rows.py `set_floor`).
INSPECTOR_PAGES_FLOOR = 420
PAGE_ABOUT = {
    "People": "Who is in the story, by their faces",
    "Scene": "Who is here, where and when, as the story has it",
    "Plot": "The story's clock, facts and events",
    "Lore": "What the storyteller knows of the world, entry by entry",
    "Style": "How the passages read",
    "Story so far": "The chapter summaries that stand in for older passages",
    "Media": "Every picture and video the story has made",
    "Prompt": "Exactly what the storyteller was sent last",
}

# How long after the window shows the tokenizer's warm-up starts: past the
# first paint, well before anyone has chosen a story.
WARM_UP_DELAY_MS = 300


def _breakable(path: Path) -> str:
    """A long Windows path that a label can wrap: a zero-width space after
    each separator (a label wraps only where it may break a line)."""
    return str(path).replace("\\", "\\\u200b")


def _what_it_is(path: Path, raw: bytes | None) -> str:
    """What a file chosen in File → Import… is, by its name and its first
    words or, where those don't say, by what it holds: "plot", "characters"
    (a backup of Your characters), "lorebook", "card", "backup" (a story's),
    "prompts" or "scenario" (that, or none of them)."""
    suffix = path.suffix.lower()
    if suffix == PLOT_SUFFIX:
        return "plot"
    if suffix == ".zip" and is_backup(path, raw):
        return "characters"
    # A picture or a zip is never one of SealedLore's own JSON files.
    kind = None
    if suffix not in (".png", ".charx", ".zip"):
        kind = file_format(path) if raw is None else format_of(raw)
    if kind is None and is_converted_lorebook(path, raw):
        # NovelAI's (a .lorebook, or a picture), Agnai's or RisuAI's, which
        # SillyTavern converts. Asked before a card: a picture would be
        # taken for one, and an Agnai book with a description reads as an
        # old one.
        return "lorebook"
    if suffix in (".png", ".charx"):
        return "card"
    ours = {ARCHIVE_FORMAT: "backup", PROMPT_SET_FORMAT: "prompts", SCENARIO_FORMAT: "scenario"}
    if kind in ours:
        return ours[kind]
    return tavern_kind(path, raw) or "scenario"


def store_python_warning(home: Path, hidden: Path) -> str:
    return (
        "SealedLore is running on the Microsoft Store's Python. Windows keeps what that "
        "Python saves under AppData inside its own package, so your stories and settings "
        f"are not in\n\n"
        f"{_breakable(home)}\n\nbut in\n\n{_breakable(hidden)}\n\n"
        "Uninstalling or resetting that Python deletes them.\n\n"
        "To keep them safe: install Python from python.org (the README's winget line "
        "installs that one), copy the second folder (Open that folder shows it) into "
        f"{home.parent}, then in the SealedLore folder delete .venv and make it again with "
        "py -3.12 -m venv .venv and .venv\\Scripts\\python -m pip install -e . "
        "(the manual's Windows section, Step 2)."
    )


def _how_it_starts(story: Story) -> dict:
    """What Setup changes about how a playthrough begins (not the description)."""
    return story.setup.model_dump(exclude={"description"})


@dataclass(frozen=True)
class _Sent:
    """A turn or Question as it left the composer (or a phone), kept while
    its job runs: one whose passage never comes goes back where it was
    typed (`_return_unanswered`)."""

    text: str
    ooc: str | None
    origin: str
    # The leaf before the job: a user node past it, standing alone when the
    # job ends, is this turn with no passage.
    leaf_before: str | None
    question: bool = False


# A chat's kept messages past this share of the budget are pointed out.
KEPT_WARNING_SHARE = 0.2


# How often the window looks for a finished background rebuild.
REBUILD_POLL_MS = 700
# Regenerate on a message no author turn led to (an opening written as given).
NOT_A_TAKE = (
    "This opening was written as given, not by the storyteller, so there is nothing to "
    "regenerate. Change it under Story → Setup, or write on from it."
)
# The centre column's margin at each side, clear of the docks.
CENTRE_MARGIN = 10
# Help → User manual: the manual isn't bundled, so its copy in the public
# repository, as it stood for this version (`manual_url`): master's describes
# features a release doesn't have yet from the first commit after it.
MANUAL_AT = "https://github.com/DigitalArchon/SealedLore/blob/{ref}/docs/manual.md"


def manual_url(version: str) -> str:
    """The manual at this version's tag (`v3.6.0`), or master's for a version
    that names no release (a source checkout with no installed metadata)."""
    if re.fullmatch(r"\d+(\.\d+)*((a|b|rc)\d+)?", version):
        return MANUAL_AT.format(ref=f"v{version}")
    return MANUAL_AT.format(ref="master")


MANUAL_URL = manual_url(__version__)


def _standard_keys(action: QAction, key: QKeySequence.StandardKey, *also: str) -> None:
    """A standard shortcut. On Linux as it always was (the platform's first
    key); on Windows every key the platform binds, and `also` (the manual's
    Ctrl+W and Ctrl+Q: Qt's Quit has no key there, and its Close is Ctrl+F4
    first)."""
    if sys.platform != "win32":
        action.setShortcut(key)
        return
    keys = list(QKeySequence.keyBindings(key))
    for extra in also:
        if QKeySequence(extra) not in keys:
            keys.append(QKeySequence(extra))
    action.setShortcuts(keys)


# The Story menu's Regenerate and Continue, in a story's words and a chat's
# (as the ⋯ menu has "this passage" and "this reply").
RETAKE_WORDS = {
    False: ("Re&generate the latest passage", "Co&ntinue the latest passage"),
    True: ("Re&generate the latest reply", "Co&ntinue the latest reply"),
}


class _KeyedAction(QAction):
    """A menu entry that knows whether its key set it off or the menu did
    (`by_key`): Regenerate's and Continue's keys, typed in a message's
    editor, are the editor's, while the entries themselves do what they say
    wherever the keyboard is."""

    def __init__(self, text: str, parent: QWidget) -> None:
        super().__init__(text, parent)
        self.by_key = False

    def event(self, event) -> bool:
        if event.type() != QEvent.Shortcut:
            return super().event(event)
        self.by_key = True
        try:
            return super().event(event)
        finally:
            self.by_key = False


WRITE_PLOT_TIP = (
    "The model writes this story's plot, from the story alone or from what you describe; "
    "you choose whether to read it"
)
FOLLOW_UP_TIP = (
    "Before the story begins: say what you'd like different, and the model changes just "
    "that; each change can be undone"
)
FOLLOW_UP_PLOT_TIP = (
    "Say what you'd like different in the plot; it is written again with that change, kept "
    "hidden, and can be undone"
)
EDIT_PLOT_TIP = (
    "This story in the plot editor, everything filled in: change anything, its plot above "
    "all. Saving there makes a new story; this one stays as it is"
)


# How many of a review's changes that couldn't be applied are listed in the box
# that says so.
PROBLEMS_SHOWN = 20


class MainWindow(
    FollowUpWindow,
    PlotWindow,
    CastWindow,
    CastBoardWindow,
    CollectionWindow,
    LorebooksWindow,
    CardLinkWindow,
    CardStartWindow,
    TavernWindow,
    LooksWindow,
    ChatWindow,
    FindWindow,
    ImagesWindow,
    VideosWindow,
    PhoneWindow,
    PrivateWindow,
    RetakesWindow,
    AnswersWindow,
    TextSizeWindow,
    LayoutWindow,
    StorySuggestionsWindow,
    TavernFiringWindow,
    AlwaysOnWindow,
    EditsWindow,
    SavesWindow,
    SwapWindow,
    QMainWindow,
):
    # (origin, text): a turn queued from somewhere other than the composer
    # (a phone) and stopped before it went; the composer's own goes back
    # into the composer instead.
    queued_turn_returned = Signal(str, str)
    # Phone access went on or off, or tor moved a step (gui/window_phone.py).
    phone_access_changed = Signal()
    # It has closed, for good: the app ends (gui/app.py).
    closed = Signal()

    def __init__(self, *, root: Path | None = None, use_mock: bool = False) -> None:
        super().__init__()
        self.setWindowTitle("SealedLore")
        self.resize(1280, 860)
        # The wheel scrolls pages, not the combo under the pointer (fields.py);
        # and labels and tooltips show their text as text (plain_text.py).
        install_wheel_guard(QApplication.instance())
        plain_text.install()

        self.root = root
        self.use_mock = use_mock
        # A settings file that can't be read must not keep the app from
        # starting: it is set aside and the author is told (below).
        self.config, config_notice = load_config_or_recover(root=root)
        # Hosts marked bad (Help → Model trouble) live in the config.
        bad_hosts().attach(self.config, self._save_config)
        # A picture cropped anywhere offers the shapes this config's models draw.
        crop_dialog.use_config(self, lambda window: window.config)
        self.session: StorySession | None = None
        self._provider: ChatProvider | None = None
        self._embeddings: EmbeddingBackend | None = None
        self.estimator = TokenEstimator(factors=self.config.token_correction_factors)

        self._thread: QThread | None = None
        self._worker: GenerationWorker | None = None
        self._busy = False
        self._plot_editor: PlotEditorWindow | None = None
        # Closing mid-generation waits for the worker's thread to finish.
        self._close_when_idle = False
        # The questions closing asks are up: a turn waiting to go waits for
        # their answer (`_run_queued`).
        self._asked_to_close = False
        # "Close and lose it" was answered for the turn that waits, in the
        # close being asked about; and choices that came due behind a
        # question of closing (`_close_called_off`).
        self._lose_agreed = False
        self._choices_held = False
        # A job's failure is being said (its box is up): `_after_said`.
        self._saying_failure = False
        # The job couldn't take the closing window's Stop in time and was let
        # go of (`_let_go_of_job`).
        self._job_let_go = False
        # The passage is in and only background reads remain (PassageDone):
        # the composer is open, and a turn sent now waits in `_queued`.
        self._background = False
        self._queued: Callable[[], None] | None = None
        self._queued_text: tuple[str, str | None] | None = None
        # Where the queued turn came from: "desktop" (the composer) or a
        # phone (`window_phone.phone_origin`).
        self._queued_origin = "desktop"
        # The turn or Question the running job is answering (`_start(sent=)`).
        self._sent: _Sent | None = None
        # A rebuild of the transcript that waits for an open editor to close.
        self._reload_deferred = False
        # What the running job is called in a failure ("Review"), and the
        # failure itself, kept until the job has let go of the story.
        self._job_name = "Generation"
        self._failed: str | None = None
        # Whether a phone asked for the running job: its failure opens no
        # dialog here (`_say_failed`).
        self._asked_by_phone = False
        # What the plot holds back from the Cast and Lore tabs, as last shown.
        self._shown_hidden: set[str] = set()
        # The progress dialog of a background job (see _start's busy_text).
        self._busy_dialog: JobProgress | None = None
        # The endpoint's model list, for every Browse… and the model button.
        self.catalog = ModelCatalog(self)
        self._asking = False
        self._asides_before = 0
        self._result_before: object | None = None
        # A competence suggestion waiting for the author, set by the worker job.
        self._pending_tiers: tuple[str, dict] | None = None
        self._pending_review: SettingsReview | None = None
        # What was last asked of a review, and of a plot, by story: offered
        # again until a call with it has answered.
        self._review_typed: dict[str, str] = {}
        self._plot_typed: dict[str, PlotWishes] = {}
        # The complaint and model of the review in flight, for its findings.
        self._review_request: tuple[str, str] = ("", "")
        self._pending_scene: SceneProposal | None = None
        # Archival and summary rebuilds ride the same worker as generation but
        # produce no transcript message and no generation result.
        self._streaming_job = True
        # Each story's unsent draft, and the story the composer's draft is for
        # (`_keep_draft`).
        self._drafts: dict[str, tuple[str, str | None]] = {}
        self._draft_of: str | None = None
        self._staleness_dismissed = False
        # (leaf, held) where the author chose to leave the held character
        # off the roster: the banner stays away until either changes.
        self._held_away_left: tuple[str | None, str] | None = None
        self._counted_summaries: set[tuple[str, str]] = set()
        # A rebuild the author asked for runs in the background; this looks
        # for it to finish and puts it in whenever nothing else is running.
        self._rebuild_timer = QTimer(self)
        self._rebuild_timer.setInterval(REBUILD_POLL_MS)
        self._rebuild_timer.timeout.connect(self._poll_rebuild)
        # What found its story lent to a thread (gui/workers.py) and waits for
        # it back: (story id, what), run by `_story_returned`.
        self._waiting_on_story: set[tuple[str, str]] = set()
        lending().returned.connect(self._story_returned)

        # The transcript shows the story as written, or as the storyteller is sent it.
        self._storyteller_view = False
        # A message to scroll to once the job is done (an older passage
        # retaken in place: the story after it stays, and so should the eye).
        self._focus_after_job: str | None = None
        # The API log as read so far (story id, byte offset, entries): the log
        # is append-only, and parsing all of it after every turn grew with it.
        # Of each entry, only what the cost is worked out from (usage_fields).
        self._log_cache: tuple[str | None, int, list[dict]] = (None, 0, [])

        self._build_ui()
        self._build_actions()
        # Whether the tokenizer's warm-up has been started (showEvent).
        self._tokenizer_warming = False
        self.stories.refresh()
        # The same no-story state closing a story leaves: the transcript says
        # how to begin, and no Plot page stands for a plot there isn't.
        self._refresh_plot_panel()
        self.reload_transcript()
        self._update_controls()
        # The Settings dialog while it is open (Unlock's answer goes to it too),
        # and whether the keys Unlock let through are being read.
        self._settings_dialog: SettingsDialog | None = None
        self._refilling = False
        if keys_held_back(self.config, root):
            # The start's note offers Unlock beside it, and it stays there
            # until the keys are read: a note alone said "restart".
            self.unlock_button.show()
        # What the status bar would say of settings that couldn't be opened
        # stays over the window instead.
        self._sync_saving_banner()
        if config_notice and config_unread(root) is None:
            self.statusBar().showMessage(config_notice, 30000)

    # --- construction ------------------------------------------------------

    def _build_ui(self) -> None:
        self.transcript = TranscriptView()
        self.transcript.regenerate_requested.connect(self._regenerate_node)
        self.transcript.answer_edit_requested.connect(self._edit_answer)
        self.transcript.answer_regenerate_requested.connect(self._regenerate_answer)
        self.transcript.answers_show_requested.connect(lambda: self.answers_action.setChecked(True))
        self.transcript.answers_hide_requested.connect(
            lambda: self.answers_action.setChecked(False)
        )
        self.transcript.regenerate_note_requested.connect(self._regenerate_with_note)
        self.transcript.revise_requested.connect(self._change_passage)
        self.transcript.continue_requested.connect(self._continue_node)
        self.transcript.take_back_requested.connect(self._take_back)
        self.transcript.review_mark_requested.connect(self._toggle_review_mark)
        self.transcript.edit_committed.connect(self._edit_node)
        self.transcript.edit_closed.connect(self._on_edit_closed)
        self.transcript.delete_requested.connect(self._delete_node)
        self.transcript.keep_full_requested.connect(self._toggle_keep_full)
        self.transcript.delete_aside_requested.connect(self._delete_aside)
        self.transcript.reroll_requested.connect(self.reroll)
        self.transcript.rewrite_committed.connect(self._rewrite_from)
        self.transcript.default_branch_name = self._default_branch_name
        self.transcript.variant_requested.connect(self._switch_variant)

        self.over_budget = OverBudgetBanner()
        self.over_budget.archive_requested.connect(self.archive_to_target)
        self.over_budget.automatic_requested.connect(self._archive_automatically)
        self.staleness = StalenessBanner()
        self.staleness.rebuild_requested.connect(self._rebuild_stale)
        self.staleness.dismissed.connect(self._dismiss_staleness)
        self.held_away = HeldAwayBanner()
        self.held_away.put_back_requested.connect(self._put_held_back)
        self.held_away.dismissed.connect(self._leave_held_away)

        self.composer = Composer()
        self.composer.send_requested.connect(self.send_turn)
        self.composer.stop_requested.connect(self.stop_generation)
        self.composer.regenerate_requested.connect(self.regenerate)
        self.composer.continue_requested.connect(self.continue_passage)
        self.composer.suggest_requested.connect(self.suggest_turn)
        self.composer.choice_chosen.connect(self._take_choice)
        self.composer.held_character_changed.connect(self._on_held_changed)
        self.composer.set_more(self.config.composer_more)
        self.composer.more_toggled.connect(self._keep_composer_more)

        centre_layout = QVBoxLayout()
        # Clear of the docks' edges: at 0 the session line, the captions and
        # the composer sat on the separators.
        centre_layout.setContentsMargins(CENTRE_MARGIN, 8, CENTRE_MARGIN, 10)
        centre_layout.setSpacing(10)
        # First, and over a page that takes the whole window too.
        self._init_saves()
        centre_layout.addWidget(self.saving_banner)
        # How the open story or chat is set up, always in view (read-only).
        self.session_line = SessionLine()
        centre_layout.addWidget(self.session_line)
        centre_layout.addWidget(self.staleness)
        centre_layout.addWidget(self.held_away)
        centre_layout.addWidget(self.over_budget)
        self.view_toggle = ViewToggle()
        self.view_toggle.changed.connect(self.set_storyteller_view)
        # Which branch is being read, always in view (the left dock's list of
        # forks meant nothing to the author: most were takes).
        self.branch_bar = BranchBar()
        self.branch_bar.switch_requested.connect(self._switch_branch)
        self.branch_bar.rename_requested.connect(self._rename_branch)
        self.branch_bar.delete_requested.connect(self._delete_branch)
        # Wraps under a large text size rather than widening the window.
        self._build_find()
        self._build_place_button()
        self._build_stories_button()
        self.top_row = WrapRow(spacing=6, group_spacing=12)
        self.top_row.add_group([self.stories_button, self.view_toggle])
        self.top_row.add_group([self.find_button, self.place_button])
        self.top_row.add_group([self.branch_bar], right=True, whole=True)
        # A layout of the centre's own, not in a widget: wrapped in one, it
        # missed the branch bar's height changing and drew its buttons
        # clipped. The start page puts its widgets away (`_show_start`).
        centre_layout.addLayout(self.top_row)
        centre_layout.addWidget(self.find_bar)
        # The branch map shares the transcript's place (Branches, on the branch
        # bar).
        self.story_map = StoryMap()
        self.story_map.back_requested.connect(lambda: self.show_map(False))
        self.story_map.select_requested.connect(self._select_from_map)
        self.story_map.open_requested.connect(self._open_from_map)
        # A message picked on the map, to scroll to when the story is back.
        self._map_focus: str | None = None
        self.story_map.rename_requested.connect(self._rename_branch)
        self.story_map.delete_requested.connect(self._delete_branch)
        self.branch_bar.map_toggled.connect(self.show_map)
        self.centre_stack = PageStack()
        self.centre_stack.addWidget(self.transcript)
        self.centre_stack.addWidget(self.story_map)
        # With no story open: every way to begin, each said (gui/start_page.py).
        self.start_page = StartChooser()
        self.start_page.chosen.connect(self._start_choice)
        self.centre_stack.addWidget(self.start_page)
        # The story above, the composer below, a divider between them the
        # author drags to make the box they type in taller or shorter; the
        # composer keeps its height as the window changes (and is kept for
        # next time, `Config.window.composer_height`).
        self.story_split = QSplitter(Qt.Vertical)
        self.story_split.setObjectName("storySplit")
        self.story_split.setChildrenCollapsible(False)
        self.story_split.setHandleWidth(10)
        # The stage (View → Characters above the box you type in, window_looks.py)
        # under the story, in the same pane: it goes with the story, not the box.
        self.story_area = QWidget()
        area = QVBoxLayout(self.story_area)
        area.setContentsMargins(0, 0, 0, 0)
        area.setSpacing(4)
        area.addWidget(self.centre_stack, 1)
        self.stage = Stage(self.story_area)
        self.stage.hide()
        area.addWidget(self.stage)
        self.story_split.addWidget(self.story_area)
        self.story_split.addWidget(self.composer)
        self.story_split.setStretchFactor(0, 1)
        self.story_split.setStretchFactor(1, 0)
        self.story_split.splitterMoved.connect(self._composer_resized)
        self._composer_dragged = False
        centre_layout.addWidget(self.story_split, 1)

        centre = QWidget()
        centre.setObjectName("centre")
        centre.setLayout(centre_layout)
        self.setCentralWidget(centre)

        self.stories = StoryListPanel(root=self.root)
        self.stories.use_config(lambda: self.config)
        self.stories.set_sort(self.config.stories_sort)
        self.stories.story_activated.connect(self.open_story)
        self.stories.found_story_activated.connect(self._open_found_story)
        self.stories.sort_changed.connect(self._keep_stories_sort)
        self.stories.new_story_requested.connect(self.new_from_chooser)
        self.stories.duplicate_settings_requested.connect(self.duplicate_story_settings)
        self.stories.duplicate_story_requested.connect(self.duplicate_entire_story)
        self.stories.delete_requested.connect(self.delete_story)
        self.stories.open_folder_requested.connect(self._open_story_folder)
        self.stories.share_requested.connect(self._share_from_list)
        left = StoriesDock("Stories", self)
        left.setObjectName("storiesDock")
        left.setWidget(self.stories)
        left.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self.addDockWidget(Qt.LeftDockWidgetArea, left)

        self.cast_panel = CastPanel(self._story_pictures)
        self.cast_panel.changed.connect(self._on_cast_changed)
        self.cast_panel.renamed.connect(self._on_character_renamed)
        self.cast_panel.remove_requested.connect(self._remove_character)
        self.cast_panel.lore_from = self._lore_from_their_book
        # A main character's own model (the trial): Choose lists the endpoints' models.
        self.cast_panel.own_prompt_requested.connect(self._show_character_prompt)
        self.cast_panel.played_by.set_browse(
            self._browse_models,
            browse_route=self._browse_models_and_route,
            route_endpoint=self._route_endpoint_of,
            hosts_of=self._hosts_of,
            qualify=self._qualify_recommended,
        )
        self.cast_panel.promote_requested.connect(self._promote_character)
        self.cast_panel.demote_requested.connect(self._demote_character)
        self.cast_panel.accept_requested.connect(self._accept_suggestion)
        self.cast_panel.dismiss_requested.connect(self._dismiss_suggestion)
        self.cast_panel.scan_requested.connect(self.scan_for_characters)
        self.cast_panel.infer_requested.connect(self.infer_competence)
        self.cast_panel.picture_requested.connect(self._on_card_picture)
        self.scene_panel = ScenePanel()
        self.scene_panel.changed.connect(self._on_scene_changed)
        self.scene_panel.update_requested.connect(self.update_scene_from_story)
        self.scene_panel.undo_requested.connect(self._undo_scene_update)
        self.plot_panel = PlotPanel()
        self.plot_panel.clock_edit_requested.connect(self.set_story_clock)
        self.plot_panel.fact_changed.connect(self._on_fact_changed)
        self.plot_panel.undo_requested.connect(self._undo_chronicle_update)
        self.plot_panel.spoilers_toggled.connect(self._on_spoilers_toggled)
        self.plot_panel.event_marked.connect(self._on_event_marked)
        self.plot_panel.bring_in_requested.connect(self._on_bring_in)
        self.lore_panel = LorePanel(self._story_pictures)
        self.lore_panel.changed.connect(self._on_lore_changed)
        self.lore_panel.reembed_requested.connect(self.reembed_lore)
        self.lore_panel.picture_requested.connect(self._on_card_picture)
        self.lore_panel.firing_changed.connect(self._on_firing_changed)
        self.lore_panel.tavern_settings_requested.connect(self._open_tavern_settings)
        self.lore_panel.always_on_requested.connect(self.open_always_on)
        self.lore_panel.condense_requested.connect(self.condense_lore_entry)
        self.lore_panel.keep_condensed = self._keep_condensed_lore
        self.style_panel = StylePanel()
        self.style_panel.changed.connect(self._on_style_changed)
        self.summaries_panel = SummariesPanel()
        self.summaries_panel.archive_requested.connect(self.archive_now)
        self.summaries_panel.rebuild_requested.connect(self._rebuild_summary)
        self.summaries_panel.keep_toggled.connect(self._keep_as_written)
        self.summaries_panel.chapter_chosen.connect(self._scroll_to_node)
        self.summaries_panel.edit_committed.connect(self._save_summary)
        self.inspector = ContextInspector()
        # Who is in the story, by their faces: the page a story opens on
        # (gui/people_page.py).
        self.people_page = PeoplePage(self._story_pictures)
        self._people_dirty = True
        self._wire_people()
        # The pages a job locks read-only rather than greys out.
        self._busy_locks = [
            # The cast board, the panel's Pictures tab, looks after itself.
            BusyLock(self.cast_panel, skip=lambda: (self.cast_board,)),
            *(
                BusyLock(page)
                for page in (
                    self.scene_panel,
                    self.plot_panel,
                    self.lore_panel,
                    self.style_panel,
                    self.summaries_panel,
                )
            ),
        ]
        self._init_cast()
        self._init_tavern()
        self._init_looks()
        self._init_images()
        self._init_board()
        self._init_collection()
        self._init_lorebooks()
        self._init_always_on()
        self._init_edits()
        self._init_card_link()
        self._init_phone()
        self._init_videos()
        self._init_private()

        # People first, and the page a story opens on; the cards and
        # pictures are on the cast board, in the whole window (People's Cast
        # board…; the Cast page went, Nov 7 2026).
        self.right_tabs = TabRows()
        self.right_tabs.addTab(self.people_page, "People")
        self.right_tabs.addTab(self.scene_panel, "Scene")
        self.right_tabs.addTab(self.plot_panel, "Plot")
        self.right_tabs.addTab(self.lore_panel, "Lore")
        self.right_tabs.addTab(self.style_panel, "Style")
        self.right_tabs.addTab(self.summaries_panel, "Story so far")
        self.right_tabs.addTab(self.images_panel, "Media")
        self.right_tabs.addTab(self.inspector, "Prompt")
        # For checking the model's work, not for play: shown from View →
        # Prompt page (Oct 18 2026; nine pages were too many to read past).
        self.right_tabs.setTabVisible(
            self.right_tabs.indexOf(self.inspector), self.config.prompt_page
        )
        self.right_tabs.set_empty(self._no_story_page())
        # As wide as the widest page once laid out, at the text size chosen.
        self.right_tabs.set_floor(lambda: round(INSPECTOR_PAGES_FLOOR * text_size.scale()))
        # Titled with the page it shows and what that page is for
        # (`_sync_dock_title`): "Inspector" said nothing to a new player.
        right = SideDock(NO_STORY_TITLE, self)
        right.setObjectName("inspectorDock")
        right.setWidget(self.right_tabs)
        right.setAllowedAreas(Qt.RightDockWidgetArea | Qt.LeftDockWidgetArea)
        self.addDockWidget(Qt.RightDockWidgetArea, right)
        self.resizeDocks([left, right], [240, 420], Qt.Horizontal)
        self._init_layout(left, right)
        # View takes `stories_list_action`; the pages built on first show.
        self.right_tabs.currentChanged.connect(self._on_page_changed)
        self.stories_list_action = self.stories_dock.toggleViewAction()
        self.stories_list_action.setText("&Stories list")
        self.stories_list_action.setStatusTip("Show or hide the list of stories")
        self._init_stories_list()

        self.status_strip = StatusStrip()
        bar = NoticeStatusBar()
        self.setStatusBar(bar)
        bar.route_status_tips(self)
        # A long read after a passage counts up there (worker.waiting).
        self._waits = WaitCounter(bar)
        # The storyteller's model, one click from another (see choose_story_model).
        self.model_button = QToolButton()
        self.model_button.setObjectName("modelButton")
        self.model_button.setAutoRaise(True)
        self.model_button.clicked.connect(self.choose_story_model)
        bar.add_left(self.model_button)
        # Which host serves it, beside it (see choose_story_route).
        self.route_button = QToolButton()
        self.route_button.setObjectName("modelButton")
        self.route_button.setAutoRaise(True)
        self.route_button.clicked.connect(self.choose_story_route)
        self.route_button.hide()
        bar.add_left(self.route_button)
        # The plot's clock, for stories with one: one click from a correction.
        self.clock_button = QToolButton()
        self.clock_button.setObjectName("clockButton")
        self.clock_button.setAutoRaise(True)
        self.clock_button.setToolTip("Story time. Click to correct it.")
        self.clock_button.clicked.connect(self.set_story_clock)
        self.clock_button.hide()
        bar.add_left(self.clock_button)
        bar.add_left(self.status_strip.budget_label)
        bar.add_left(self.status_strip.bar, 1)
        bar.end_left()
        # Unlock, while a locked keychain holds the saved keys back: beside the
        # start's note, which says so, and after it (`unlock_keychain`).
        self.unlock_button = QToolButton()
        self.unlock_button.setObjectName("unlockButton")
        self.unlock_button.setText("Unlock keychain…")
        self.unlock_button.setToolTip(
            "The keychain is locked, so the API keys kept in it couldn't be read. Click to "
            "have your desktop ask for its password: the keys are read once it is given."
        )
        self.unlock_button.clicked.connect(self.unlock_keychain)
        self.unlock_button.hide()
        bar.addPermanentWidget(self.unlock_button)
        # First of the permanent widgets, so a notice never hides it.
        self.phone_status = PhoneStatusButton()
        self.phone_status.clicked.connect(self.open_phone_devices)
        bar.addPermanentWidget(self.phone_status)
        bar.addPermanentWidget(self.status_strip.lore_label)
        bar.addPermanentWidget(self.status_strip.archive_label)
        bar.addPermanentWidget(self.status_strip.cache_label)
        bar.addPermanentWidget(self.status_strip.cost_label)
        self.status_strip.cost_label.clicked.connect(self._usage_from_status)
        bar.addPermanentWidget(self.status_strip.pictures_label)
        bar.addPermanentWidget(self.status_strip.route_label)

    def _build_actions(self) -> None:
        file_menu = self.menuBar().addMenu("&File")
        # One New… for every way to begin, each said in a sentence (the
        # author, Oct 18 2026: New story, from a premise, simple chat, from a
        # sample and Import, five items side by side, said nothing of which
        # was which). The start page shows the same choices.
        new_action = QAction("&New…", self)
        _standard_keys(new_action, QKeySequence.New)
        new_action.setStatusTip(
            "Start a story (from an idea, from scratch or a sample), a simple chat, "
            "or import a file"
        )
        new_action.triggered.connect(self.new_from_chooser)
        file_menu.addAction(new_action)
        # One import for every kind of file (see _import_path): there were two
        # that each took either file, and a tester reasonably concluded that
        # the one they hadn't used had lost their story.
        import_action = QAction("&Import…", self)
        _standard_keys(import_action, QKeySequence.Open)
        import_action.setStatusTip(
            "A new story from a scenario, a story backup or a plot file (.md); a SillyTavern "
            "card into Your characters; a lorebook into Lorebooks or a new story; a prompt set"
        )
        import_action.triggered.connect(self.import_file)
        file_menu.addAction(import_action)
        # A source, not another kind of file: a card or a lorebook on Chub,
        # RisuRealm or anywhere a file can be linked to.
        link_action = QAction(LINK_IMPORT_LABEL, self)
        link_action.setStatusTip(
            "A SillyTavern card on Chub, RisuRealm or anywhere a card's file is linked, into "
            "Your characters; a lorebook into Lorebooks, a new story or the open story"
        )
        link_action.triggered.connect(lambda _checked=False: self.import_from_link())
        file_menu.addAction(link_action)
        # The author's own characters, kept for any story or chat
        # (gui/window_collection.py).
        self._collection_menu_action(file_menu)
        # Lorebooks kept for any story (gui/window_lorebooks.py).
        self._lorebooks_menu_action(file_menu)
        # Leaving a story used to take opening another or making a new one.
        # Shown only while one is open (`_update_controls`).
        self.close_story_action = QAction("&Close story", self)
        _standard_keys(self.close_story_action, QKeySequence.Close, "Ctrl+W")
        self.close_story_action.setStatusTip("Back to the start page")
        self.close_story_action.triggered.connect(self.close_story)
        file_menu.addAction(self.close_story_action)
        file_menu.addSeparator()
        editor_action = QAction("Plot file &editor…", self)
        editor_action.setStatusTip(
            "Write a plot file — world, cast, places, facts and events — with the format kept right"
        )
        editor_action.triggered.connect(self.open_plot_editor)
        file_menu.addAction(editor_action)
        # A story saves itself as it goes; Ctrl+S still saves at once, but
        # a Save in the menu said there was something to lose without it.
        save_action = QAction("Save", self)
        _standard_keys(save_action, QKeySequence.Save)
        save_action.triggered.connect(self.save_story)
        self.addAction(save_action)

        file_menu.addSeparator()
        self.settings_action = QAction("Se&ttings…", self)
        # Explicit: QKeySequence.Preferences is empty on GNOME.
        self.settings_action.setShortcut(QKeySequence("Ctrl+,"))
        self.settings_action.setStatusTip(
            "Your endpoints and models, and how SealedLore writes, archives, finds lore, "
            "draws and keeps things private, for every story"
        )
        self.settings_action.triggered.connect(self.open_settings)
        file_menu.addAction(self.settings_action)
        self.prompts_action = QAction("&Prompts (advanced)…", self)
        self.prompts_action.setStatusTip(
            "See and change every instruction SealedLore sends to its models"
        )
        self.prompts_action.triggered.connect(lambda: self.open_prompt_editor())
        file_menu.addAction(self.prompts_action)

        file_menu.addSeparator()
        # Phone access (gui/window_phone.py): on or off for this run; whether
        # it starts with the app is Settings → Phone.
        self.phone_action = QAction("P&hone access", self)
        self.phone_action.setCheckable(True)
        self.phone_action.setStatusTip(
            "Play shared stories from a phone's Tor Browser, through SealedLore's own tor"
        )
        self.phone_action.toggled.connect(self.set_phone_access)
        file_menu.addAction(self.phone_action)
        self.phone_devices_action = QAction("Phone de&vices…", self)
        self.phone_devices_action.setStatusTip(
            "Pair a phone, choose the stories it may see, revoke a phone"
        )
        self.phone_devices_action.triggered.connect(self.open_phone_devices)
        file_menu.addAction(self.phone_devices_action)

        file_menu.addSeparator()
        quit_action = QAction("&Quit", self)
        quit_action.setStatusTip(
            "Close SealedLore (anything kept in memory only is asked about first)"
        )
        _standard_keys(quit_action, QKeySequence.Quit, "Ctrl+Q")
        quit_action.triggered.connect(self.close)
        file_menu.addAction(quit_action)

        story_menu = self.menuBar().addMenu("S&tory")
        # Only while a story or chat is open (`_update_controls`): with none,
        # it was a menu of greyed items.
        self.story_menu = story_menu
        self.setup_action = QAction("Set&up…", self)
        self.setup_action.triggered.connect(self.open_setup)
        story_menu.addAction(self.setup_action)
        self.start_action = QAction("&Start story…", self)
        self.start_action.triggered.connect(self.start_story)
        story_menu.addAction(self.start_action)
        self.restart_action = QAction("&Restart as new playthrough…", self)
        self.restart_action.setStatusTip(
            "A new story from this one's setup: the same world, cast, lore and plot, from the start"
        )
        self.restart_action.triggered.connect(lambda: self.restart_story(review=True))
        story_menu.addAction(self.restart_action)
        self._retake_actions(story_menu)
        # Pictures before the rarer things: they are what play reaches for. In a
        # submenu of their own (Nov 22 2026): the Story menu had twenty items.
        story_menu.addSeparator()
        self.pictures_menu = story_menu.addMenu("&Pictures and video")
        self._image_actions(self.pictures_menu)
        self.pictures_menu.addSeparator()
        self._video_menu_actions(self.pictures_menu)

        story_menu.addSeparator()
        # The author (Nov 6 2026): "I like the world, but I'd prefer the
        # characters were more badass" after a story is made, with undo.
        self.follow_up_action = QAction("&Change the story with the model…", self)
        self.follow_up_action.setStatusTip(FOLLOW_UP_TIP)
        self.follow_up_action.triggered.connect(lambda: self.change_story_with_model())
        story_menu.addAction(self.follow_up_action)
        # "Review settings…" didn't say who reviews or what for.
        self.review_action = QAction("Re&view settings with the model…", self)
        self.review_action.setStatusTip(
            "Say what isn't working; the model proposes changes to the settings"
        )
        self.review_action.triggered.connect(self.review_settings)
        story_menu.addAction(self.review_action)
        # What the story suggests for its lore and cards (gui/window_story_suggestions.py).
        self.story_suggestions_action = QAction(SUGGESTIONS_WORDS, self)
        self.story_suggestions_action.setStatusTip(SUGGESTIONS_TIP)
        self.story_suggestions_action.triggered.connect(self.show_story_suggestions)
        story_menu.addAction(self.story_suggestions_action)
        self.last_review_action = QAction("&Last review…", self)
        self.last_review_action.setStatusTip(
            "The last review's proposals, findings and what was applied"
        )
        self.last_review_action.triggered.connect(self.show_last_review)
        story_menu.addAction(self.last_review_action)
        self.undo_review_action = QAction("Un&do review changes", self)
        self.undo_review_action.setStatusTip(
            "Put the settings back as they were before the last review was applied"
        )
        self.undo_review_action.triggered.connect(self.undo_review)
        story_menu.addAction(self.undo_review_action)

        story_menu.addSeparator()
        # The plot's four in a submenu (Nov 22 2026), hidden in a chat.
        self.plot_menu = story_menu.addMenu("Pl&ot")
        # The author (Nov 2026): a plot without writing one by hand.
        self.write_plot_action = QAction(WRITE_LABEL, self)
        self.write_plot_action.setStatusTip(WRITE_PLOT_TIP)
        self.write_plot_action.triggered.connect(self.write_plot)
        self.plot_menu.addAction(self.write_plot_action)
        self.follow_up_plot_action = QAction("C&hange the plot with the model…", self)
        self.follow_up_plot_action.setStatusTip(FOLLOW_UP_PLOT_TIP)
        self.follow_up_plot_action.triggered.connect(lambda: self.change_plot_with_model())
        self.plot_menu.addAction(self.follow_up_plot_action)
        # "Import plot…" beside File → Import… read as the same thing.
        self.import_plot_action = QAction("Add a plot from a &file…", self)
        self.import_plot_action.setStatusTip(
            "Give this story the facts and events from a plot file (.md)"
        )
        self.import_plot_action.triggered.connect(self.import_plot_into_story)
        self.plot_menu.addAction(self.import_plot_action)
        # The story's own world and cast filled in, so only the plot is written
        # (the author, Nov 2026: the editor could only start from nothing).
        self.edit_plot_action = QAction("&Open in the plot editor…", self)
        self.edit_plot_action.setStatusTip(EDIT_PLOT_TIP)
        self.edit_plot_action.triggered.connect(self.edit_story_plot)
        self.plot_menu.addAction(self.edit_plot_action)
        # Four ways out of the app, one submenu: the Story menu had seventeen items.
        self.export_menu = story_menu.addMenu("&Export")
        self.export_action = QAction("&Scenario…", self)
        self.export_action.setStatusTip("The shareable base story, without the playthrough")
        self.export_action.triggered.connect(self.export_scenario)
        self.export_menu.addAction(self.export_action)
        self.archive_action = QAction("Story &backup…", self)
        self.archive_action.setStatusTip("Everything, every branch and the API log, in one file")
        self.archive_action.triggered.connect(self.export_story_archive)
        self.export_menu.addAction(self.archive_action)
        self.markdown_action = QAction("&Markdown (this branch)…", self)
        self.markdown_action.setStatusTip(
            "The whole branch being read as a Markdown file: the prose alone, to read or share"
        )
        self.markdown_action.triggered.connect(lambda: self.export_markdown(chapter_only=False))
        self.export_menu.addAction(self.markdown_action)
        self.chapter_markdown_action = QAction("Current &chapter as Markdown…", self)
        self.chapter_markdown_action.setStatusTip(
            "Only what came after the last chapter summary, as a Markdown file"
        )
        self.chapter_markdown_action.triggered.connect(
            lambda: self.export_markdown(chapter_only=True)
        )
        self.export_menu.addAction(self.chapter_markdown_action)
        self.export_menu.addSeparator()
        self.card_export_action = QAction("SillyTavern c&ard…", self)
        self.card_export_action.setStatusTip(
            "A character as a SillyTavern card, with their portrait: for SillyTavern, Chub "
            "and the rest"
        )
        self.card_export_action.triggered.connect(lambda: self.export_card())
        self.export_menu.addAction(self.card_export_action)
        self.lorebook_export_action = QAction("SillyTavern &lorebook…", self)
        self.lorebook_export_action.setStatusTip("The story's lore as a SillyTavern lorebook")
        self.lorebook_export_action.triggered.connect(self.export_lorebook)
        self.export_menu.addAction(self.lorebook_export_action)
        self.usage_action = QAction("Usage &and cost…", self)
        self.usage_action.setStatusTip(
            "What this story has cost so far, call by call and model by model"
        )
        self.usage_action.triggered.connect(self.show_usage)
        story_menu.addAction(self.usage_action)

        view_menu = self.menuBar().addMenu("&View")
        # The Stories list, put away while a story is open (window_layout.py).
        view_menu.addAction(self.stories_list_action)
        view_menu.addSeparator()
        self.storyteller_view_action = QAction("What the storyteller s&ees", self)
        self.storyteller_view_action.setCheckable(True)
        self.storyteller_view_action.setShortcut(QKeySequence("Ctrl+Shift+V"))
        self.storyteller_view_action.setStatusTip(
            "Show chapter summaries where the prose has been archived, as the storyteller "
            "gets them; off, the whole story as written"
        )
        self.storyteller_view_action.toggled.connect(self.set_storyteller_view)
        view_menu.addAction(self.storyteller_view_action)
        self.prompt_page_action = QAction("&Prompt page (advanced)", self)
        self.prompt_page_action.setCheckable(True)
        self.prompt_page_action.setChecked(self.config.prompt_page)
        self.prompt_page_action.setStatusTip(
            "A page beside the story with everything the storyteller was sent, to check or copy"
        )
        self.prompt_page_action.toggled.connect(self.show_prompt_page)
        view_menu.addAction(self.prompt_page_action)
        self._find_actions(view_menu)
        # A view choice, so it lives here (it was a Settings tab of its own).
        self.dice_rolls_action = QAction("Show &dice rolls", self)
        self.dice_rolls_action.setCheckable(True)
        self.dice_rolls_action.setChecked(self.config.show_dice_rolls)
        self.dice_rolls_action.setStatusTip(
            "Show each roll on the turn it was made for; hidden rolls are still recorded "
            "with the story and in the API log"
        )
        self.dice_rolls_action.toggled.connect(self.set_show_dice_rolls)
        view_menu.addAction(self.dice_rolls_action)
        self.calls_action = QAction("&AI calls this session…", self)
        self.calls_action.setStatusTip(
            "Every call made to a model since SealedLore started: where it went, how it "
            "travelled, its tokens and cost (nothing that was said)"
        )
        self.calls_action.triggered.connect(self.show_calls)
        view_menu.addAction(self.calls_action)
        self._answers_action(view_menu)
        self._looks_actions(view_menu)
        self._board_action(view_menu)
        self._text_size_actions(view_menu)
        self._background_actions(view_menu)

        help_menu = self.menuBar().addMenu("&Help")
        # The manual isn't in the AppImage: the public repository's copy.
        manual_action = QAction("User &manual", self)
        manual_action.setStatusTip("Open the user manual in your web browser")
        manual_action.triggered.connect(self._open_manual)
        help_menu.addAction(manual_action)
        samples_action = QAction("&Plot format guide and samples", self)
        samples_action.setStatusTip(
            "Open the folder with the plot file format guide and the sample plots"
        )
        samples_action.triggered.connect(self._open_samples)
        help_menu.addAction(samples_action)
        writing_action = QAction(WRITING_LABEL, self)
        writing_action.setStatusTip(WRITING_TIP)
        writing_action.triggered.connect(lambda: open_guide(self))
        help_menu.addAction(writing_action)
        trouble_menu = help_menu.addMenu("Model &trouble")
        slow_action = QAction("The model takes too &long before it writes…", self)
        slow_action.setStatusTip(
            "Time your current route against other hosts: is it the host, the model or the prompt?"
        )
        slow_action.triggered.connect(lambda: self.open_model_trouble("slow"))
        trouble_menu.addAction(slow_action)
        worse_action = QAction("The model's writing has got &worse…", self)
        worse_action.setStatusTip(
            "Send your story's last prompt to a few hosts and compare the replies blind"
        )
        worse_action.triggered.connect(lambda: self.open_model_trouble("worse"))
        trouble_menu.addAction(worse_action)
        tuning_action = QAction("Models SealedLore recommends and adjusts &for…", self)
        tuning_action.setStatusTip(
            "The models measured best for each use, and every model SealedLore treats "
            "differently: what it changes in the prompt or the request, and why"
        )
        tuning_action.triggered.connect(lambda: show_model_tuning(self))
        help_menu.addAction(tuning_action)
        about_action = QAction("&About SealedLore", self)
        about_action.triggered.connect(self._show_about)
        help_menu.addAction(about_action)

        send_action = QAction("Send turn", self)
        send_action.setShortcuts([QKeySequence("Ctrl+Return"), QKeySequence("Ctrl+Enter")])
        send_action.triggered.connect(self.send_turn)
        self.addAction(send_action)
        # Esc stops a generation, as the Stop button does; otherwise it closes
        # the story map.
        stop_action = QAction("Stop", self)
        stop_action.setShortcut(QKeySequence(Qt.Key_Escape))
        stop_action.triggered.connect(self._on_escape)
        self.addAction(stop_action)

    def _keep_draft(self) -> None:
        """Keep what is typed for the story it was typed in (`_draft_of`): it
        carried into the next story or chat, where Enter sent it (the author,
        Oct 29 2026: separate per story). In memory, for the run: a
        memory-only chat's draft is never written either."""
        if self._draft_of is None:
            return
        session = self.session
        if (
            session is not None
            and session.story.id == self._draft_of
            and session.in_private
            and session.open_span.keep == "memory"
        ):
            # Never one typed in a memory-only scene: put back as the story
            # opened again, without the scene, Enter sent it to the story's
            # model (the leak rule). A scene that ends drops its own
            # (window_private `_drop_scene_draft`).
            self._drafts.pop(self._draft_of, None)
            return
        text, ooc = self.composer.draft()
        if text.strip() or (ooc or "").strip():
            self._drafts[self._draft_of] = (text, ooc)
        else:
            self._drafts.pop(self._draft_of, None)

    def _restore_draft(self, story_id: str | None) -> None:
        """The draft kept for `story_id` back in the composer, or none: in a
        story of the author's own text that has no message yet, their opening
        turn, which waits to be sent (storage/first_turn.py)."""
        text, ooc = self._drafts.get(story_id, ("", None)) if story_id else ("", None)
        if story_id and not text and self.session is not None and not self.session.nodes:
            text = self.session.bundle.first_turn
        self.composer.set_draft(text, ooc)
        self._draft_of = story_id

    def _show_first_page(self) -> None:
        """The page a story opens on: who is in it, by their faces (People);
        a chat, which has no cast, its chapters."""
        session = self.session
        if session is None:
            return
        if session.story.chat:
            self.right_tabs.setCurrentWidget(self.summaries_panel)
        else:
            self.right_tabs.setCurrentWidget(self.people_page)

    # --- the People page -------------------------------------------------------

    def _wire_people(self) -> None:
        page = self.people_page
        page.profile_requested.connect(self._open_profile)
        page.card_requested.connect(self.make_card)
        page.draw_requested.connect(lambda card_id: self._on_card_picture(card_id, "", "new"))
        page.file_requested.connect(self._choose_card_picture)
        page.play_requested.connect(self._play_as)
        page.look_requested.connect(self._show_look)
        page.board_requested.connect(lambda card_id: self.show_cast_board(True, card_id or None))
        page.whole_requested.connect(
            lambda name, file: (
                self.session is not None
                and self._show_whole(name, self.session.pictures.read(file))
            )
        )
        page.variant_requested.connect(self._on_card_picture)
        page.wanted_requested.connect(
            lambda card_id, ref_id, wanted: self._on_card_picture(
                card_id, ref_id, "edit", wanted=wanted
            )
        )
        page.draw_all_requested.connect(lambda: self.draw_card_pictures())
        page.background_requested.connect(lambda: self.generate_image(background=True))
        page.background_file_requested.connect(self.choose_background)
        page.settings_requested.connect(lambda: self.open_settings("Images"))
        page.scene_requested.connect(self._correct_scene)
        page.add_requested.connect(self._add_character)
        page.collection_requested.connect(lambda: self.add_from_collection())
        page.presence_requested.connect(self._chat_presence)

    def _chat_presence(self, card_id: str, here: bool) -> None:
        """One of a chat's characters set aside, or brought back here."""
        if self.session is None:
            return
        try:
            self.session.set_chat_presence(card_id, here)
        except ValueError as exc:
            self.statusBar().showMessage(str(exc), 6000)
            return
        self._refresh_people()

    def _add_character(self) -> None:
        """A new card, on the cast board, its name ready to type."""
        if self.session is None or self._busy:
            return
        self.show_cast_page()
        self.cast_panel.add_character()

    def _refresh_people(self) -> None:
        """The People page from the story as it stands: built now if it is
        showing, else when it is next shown (the Cast page's every edit
        comes through here)."""
        self._people_dirty = True
        if self.right_tabs.currentWidget() is self.people_page:
            self._build_people()
        self._sync_stage()

    def _build_people(self) -> None:
        self._people_dirty = False
        self.people_page.set_view(self._people_view())

    def _people_view(self):
        """Who is in the story by their faces, as the People page and the
        stage show them."""
        session = self.session
        if session is None:
            return people_view([], [], SceneState(), None)
        # A card's {{char}} and {{user}} read as they are sent.
        named = session.placeholder_names().characters
        if session.story.chat:
            # A chat's characters, for their pictures alone (people_page.chat_view).
            here = session.chat_present()
            missing, _lore = session.without_pictures()
            return chat_view(
                named(here),
                named(c for c in session.cast if c not in here),
                story_id=session.story.id,
                missing=[c.name for c in missing],
                pictures_ready=session.config.images() is not None,
                background=bool(session.story.background_image),
                looks=session.looks_now(),
            )
        hidden = set() if self.config.show_plot_spoilers else session.hidden_ids()
        missing, _lore = session.without_pictures()
        return people_view(
            named(c for c in session.cast if c.id not in hidden),
            named(c for c in session.supporting if c.id not in hidden),
            session.story.scene,
            session.story.held_character_id,
            story_id=session.story.id,
            begun=bool(session.nodes),
            missing=[c.name for c in missing],
            pictures_ready=session.config.images() is not None,
            background=bool(session.story.background_image),
            looks=session.looks_now(),
            wanted=session.looks_wanted_now(),
        )

    def _show_look(self, card_id: str, ref_id: str) -> None:
        """Show as on a card of the People page: that picture from here on
        (their portrait, the first, goes back to none chosen)."""
        session = self.session
        if session is None:
            return
        if self._busy:
            self.statusBar().showMessage(
                "A look can be chosen once the story's current job is done.", 6000
            )
            return
        character = next((c for c in (*session.cast, *session.supporting) if c.id == card_id), None)
        first = character.reference_images[0].id if character and character.reference_images else ""
        try:
            session.show_look(card_id, None if ref_id == first else ref_id)
        except ValueError as exc:
            self.statusBar().showMessage(str(exc), 8000)
            return
        self._refresh_people()

    def _open_profile(self, card_id: str) -> None:
        """A card on the People page: their card, on the cast board."""
        self.show_cast_page(card_id)

    def _choose_card_picture(self, card_id: str) -> None:
        """A picture from disk for a card with none (the People page), as the
        Cast page's Choose a file… adds one."""
        if self.session is None:
            return
        if self._busy:
            self.statusBar().showMessage(
                "A picture can be chosen once the story's current job is done.", 6000
            )
            return
        self.cast_panel.select_character(card_id)
        if self.cast_panel.add_portrait_to(card_id):
            self.people_page.forget_pictures()
            self._refresh_people()

    def _play_as(self, card_id: str) -> None:
        """Play as this character, as choosing them under Playing does. What
        can't be done now says why: it did nothing, without a word."""
        if self.session is None:
            return
        if self.session.in_private:
            self.statusBar().showMessage(
                "Who you are playing is paused while the private scene is open: end it with "
                "End private scene beside the message box to play as someone else.",
                8000,
            )
            return
        if self._busy:
            self.statusBar().showMessage(
                "Someone else can be played once the story's current job is done.", 6000
            )
            return
        index = self.composer.held.findData(card_id)
        if index >= 0:
            self.composer.held.setCurrentIndex(index)

    def show_prompt_page(self, on: bool) -> None:
        """View → Prompt page: the Inspector's Prompt page shown (and gone
        to) or put away, kept for every story."""
        self.config.prompt_page = bool(on)
        index = self.right_tabs.indexOf(self.inspector)
        self.right_tabs.setTabVisible(index, bool(on))
        if on and self.session is not None:
            if not self._page_covers():
                self.inspector_dock.show()
            self.right_tabs.setCurrentWidget(self.inspector)
        elif not on and self.right_tabs.currentWidget() is self.inspector:
            self._show_first_page()
        if self.prompt_page_action.isChecked() != bool(on):
            self.prompt_page_action.setChecked(bool(on))

    def _on_page_changed(self, _index: int) -> None:
        self._sync_dock_title()
        if self.right_tabs.currentWidget() is self.inspector:
            # The prompt as the pages have it now, not as they had it a key ago.
            self._flush_edits()
        if self.right_tabs.currentWidget() is self.people_page and self._people_dirty:
            self._build_people()
        if self.right_tabs.currentWidget() is self.images_panel:
            # The cards' pictures change on their own pages: read afresh.
            self.refresh_images()

    def _sync_dock_title(self) -> None:
        """The panel beside the story is titled with its page and what the
        page shows (Oct 18 2026; it was "Inspector")."""
        if self.session is None or self.right_tabs.is_empty_shown():
            title = NO_STORY_TITLE
        else:
            page = self.right_tabs.currentWidget()
            name = self.right_tabs.tabText(self.right_tabs.currentIndex())
            about = PAGE_ABOUT.get(name, "")
            if page is self.summaries_panel and self.session.story.chat:
                about = "The chapter summaries that stand in for older messages"
            if page is self.people_page and self.session.story.chat:
                about = "This chat's characters, for their pictures"
            title = f"{name}  ·  {about}" if about else name
        self.inspector_dock.setWindowTitle(title)

    def _composer_resized(self, *_args) -> None:
        self._composer_dragged = True

    def _apply_composer_height(self) -> None:
        """The composer as tall as the author last left it."""
        saved = self.config.window.composer_height if self.config.window else 0
        if saved <= 0:
            return
        total = sum(self.story_split.sizes())
        height = max(self.composer.minimumSizeHint().height(), min(saved, total - 200))
        self.story_split.setSizes([total - height, height])

    def _keep_composer_more(self, on: bool) -> None:
        """More, open or put away: kept for every story (saved on close)."""
        self.config.composer_more = on

    def _on_escape(self) -> None:
        editing = self.transcript.open_editor(focused=True)
        # Typing in the find bar, Esc closes it, even while a passage streams.
        if self.find_open() and self.find_bar.isAncestorOf(self.focusWidget()):
            self.close_find()
        elif editing is not None:
            # In a message's editor, Esc cancels the edit (asked if changed).
            editing.escape_edit()
        elif self.lorebooks_shown():
            # As Your characters: back, unless typing in one of its fields.
            focus = self.focusWidget()
            if isinstance(focus, QLineEdit | QPlainTextEdit) and self.lorebooks_page.isAncestorOf(
                focus
            ):
                self.lorebooks_page.setFocus()
            else:
                self.show_lorebooks(False)
        elif self.collection_shown():
            # As the board: the page hides the story, so Esc there means "back";
            # but typing in one of its fields, Esc first leaves the field.
            focus = self.focusWidget()
            if isinstance(focus, QLineEdit | QPlainTextEdit) and self.collection_page.isAncestorOf(
                focus
            ):
                self.collection_page.setFocus()
            else:
                self.show_collection(False)
        elif self.board_shown():
            # Before Stop: the board hides the story, so Esc there means "back";
            # but typing in a card's field, Esc first leaves the field, as on
            # Your characters (the Cast page's fields are the board's now).
            focus = self.focusWidget()
            if isinstance(focus, QLineEdit | QPlainTextEdit) and self.cast_page.isAncestorOf(focus):
                self.cast_page.setFocus()
            else:
                self.show_cast_board(False)
        elif self._busy:
            self.stop_generation()
        elif self.map_shown():
            self.show_map(False)
        elif self.find_open():
            self.close_find()

    # --- stories -----------------------------------------------------------

    def new_story(self) -> None:
        """Write a story from scratch: the guide's four steps, then Start
        (gui/new_story_guide.py); or Setup, with every option, if the author
        skips to it. A memory-only scene or chat is asked about once the
        guide has a story to make (`guide_make_story`): asked here, a Yes
        then a guide cancelled at its first step cost the scene for nothing."""
        if self._busy:
            return
        guide = NewStoryGuide(self)
        self._guide = guide
        try:
            accepted = guide.exec() == QDialog.Accepted
        finally:
            self._guide = None
            self.return_cast_panel()
        made, full_setup = guide.made and not guide.discarded, guide.full_setup
        wishes = guide.plot_wishes if made and accepted else None
        guide.deleteLater()  # read; nothing else holds it
        if not made or self.session is None:
            return
        if not accepted:
            self.statusBar().showMessage(
                "Kept, not begun: Story → Start story… when it's ready", 10000
            )
            return
        if full_setup:
            if not self.open_setup():
                self.statusBar().showMessage(
                    "Not begun yet: Story → Start story… when it's ready", 8000
                )
                return
            if not self.session.cast:
                self.statusBar().showMessage(
                    "Next: add the cast on the cast board (People → Cast board…), then Story → "
                    "Start story…",
                    12000,
                )
                return
        # Its plot, if the last step asked for one; then Start: who to play,
        # and pictures for the cards, before the opening is written.
        self._then_plot(wishes, self.start_story)

    def _open_new_bundle(
        self, bundle: StoryBundle, *, review: bool = False, before_setup=None
    ) -> None:
        """Save and open a story made from a file or a setup, and begin it.

        `review`: Setup first, and Start only once it is saved, as for a
        premise draft (an import may want changes, the style above all,
        before its opening is written). Restart skips it: it follows a Setup
        the author has just saved, or asks for the setup as it stands.
        `before_setup`: what else is done to the story once it is open and
        before Setup (a story from a lorebook: its people made characters).
        """
        if not self._save_new(bundle):
            return
        self.stories.refresh(selected_id=bundle.story.id)
        self.open_story(bundle.story.id)
        if self.session is None or self.session.story.id != bundle.story.id:
            return
        if self.in_chat:
            # A chat has no Start: it begins with the first message. Setup,
            # when asked for, is its name and system prompt. (Restart and an
            # imported chat scenario used to go on to the story's Start
            # dialog, which then raised.)
            if review:
                self.open_setup()
            self.statusBar().showMessage("The chat begins with your first message.", 8000)
            return
        if before_setup is not None:
            before_setup()
            if self.session is None or self.session.story.id != bundle.story.id:
                return
        if review and not self.open_setup():
            self.statusBar().showMessage(
                "Not begun yet: Story → Start story… when it's ready", 8000
            )
            return
        self.start_story()

    def _correct_scene(self) -> None:
        """The People page's Correct the scene…: the Scene page, unless a
        private scene has frozen it (the page could only be looked at)."""
        if self.in_private:
            self.statusBar().showMessage(
                "The scene card is frozen while the private scene is open: end it to correct "
                "the scene.",
                8000,
            )
            return
        self.right_tabs.setCurrentWidget(self.scene_panel)

    def _say_wait(self, what: str) -> None:
        """A menu item that can't act while a job runs says so, rather than
        doing nothing at all."""
        self.statusBar().showMessage(f"{what} can be opened once the current job is done.", 6000)

    def new_from_chooser(self) -> None:
        """File → New…: the start page's choices in a dialog."""
        if self._busy:
            self._say_wait("A new story or chat")
            return
        dialog = NewDialog(self)
        dialog.exec()
        choice = dialog.choice
        dialog.deleteLater()
        if choice is not None:
            self._start_choice(*choice)

    def _start_choice(self, kind: str, value: object) -> None:
        """A choice on the start page or in File → New…, by the methods the
        File menu's own items called."""
        if kind == start_page.OPEN:
            self.open_story(str(value))
        elif kind == start_page.PREMISE:
            self.new_story_from_premise()
        elif kind == start_page.PASTE:
            self.start_from_text()
        elif kind == start_page.BLANK:
            self.new_story()
        elif kind == start_page.CHAT:
            self.new_chat()
        elif kind == start_page.IMPORT:
            self.import_file()
        elif kind == start_page.LINK:
            self.import_from_link()
        elif kind == start_page.COLLECTION:
            self.show_collection(True)
        elif kind == start_page.LOREBOOKS:
            self.show_lorebooks(True)
        elif kind == start_page.SAMPLE:
            self.import_sample(Path(str(value)))

    def import_sample(self, path: Path) -> None:
        """A new story from a sample plot file, exactly as File → Import… would.
        The samples are inside the AppImage, at a mount point that changes
        every launch: Import… could never find them there."""
        if self._busy:
            return
        self._import_plot_file(path)

    def import_file(self) -> None:
        """A new story from a scenario, a story backup, a plot file; a
        SillyTavern character card, or a backup of characters, into Your
        characters; a SillyTavern lorebook into the open story's lore; or a
        prompt set, into the prompt editor. Only what opens another story
        asks about a memory-only scene or chat (`_import_path`)."""
        if self._busy:
            self._say_wait("Import")
            return
        self._import_path(
            "Import",
            # Every kind, shown together by default: split by kind, a plot
            # file once needed "All files" to be seen at all.
            f"SealedLore files and SillyTavern cards (*{SCENARIO_SUFFIX} *{ARCHIVE_SUFFIX} "
            f"*{BACKUP_SUFFIX} *{PLOT_SUFFIX} *{PROMPT_SET_SUFFIX} *.png *.json *.charx "
            "*.lorebook);;"
            f"Scenarios (*{SCENARIO_SUFFIX});;"
            f"Story backups (*{ARCHIVE_SUFFIX});;"
            f"Backups of your characters (*{BACKUP_SUFFIX});;"
            f"Plot files (*{PLOT_SUFFIX});;"
            f"Prompt sets (*{PROMPT_SET_SUFFIX});;"
            "SillyTavern cards and lorebooks (*.png *.json *.charx *.lorebook);;"
            "All files (*)",
        )

    def open_plot_editor(self) -> None:
        """The plot file editor, one window, kept while the app runs
        (gui/window_plot.py, which also opens it on a story)."""
        self._show_plot_editor()

    def _start_from_plot_file(self, path: Path) -> None:
        if self._busy:
            self._warn_plain("Busy", "Wait for the current response to finish, then try again.")
            return
        self._import_plot_file(path)
        self.raise_()
        self.activateWindow()

    def _import_path(self, title: str, filters: str) -> None:
        """Ask for a file and import it as whatever it turns out to be."""
        path, _ = file_dialogs.open_file_name(self, title, str(Path.home()), filters)
        if not path:
            return
        if user_files.remote(path) and Path(path).suffix.lower() != PLOT_SUFFIX:
            self._import_from_share(Path(path))
            return
        self._import_file_at(path)

    def _import_from_share(self, path: Path) -> None:
        """File → Import… of a file on a network share: read once, off the
        window's thread (gui/user_files.py), and then told apart and imported
        from what was read, never from the share. Every look at it was on the
        window's thread: a story backup on a share cut a moment before froze
        the window for 82 seconds as its kind was told (Windows 11 lab, Nov 29
        2026), before its own import, which read it off the thread, began.
        Nothing of it is written here first (a memory-only chat's backup comes
        back with nothing written). A plot file reads itself off the thread,
        with the pictures beside it (`_import_plot_file`)."""
        try:
            raw = user_files.read_bytes(path, parent=self)
        except user_files.Cancelled:
            return
        except OSError as exc:
            self._warn_plain("Could not import", f"{path}: {exc}")
            return
        self._import_file_at(str(path), raw)

    def _fetched(self, path: str | Path, title: str) -> tuple[bool, bytes | None]:
        """A file chosen to be read in: (True, None) on this computer's own
        disks, read where it is as ever; (True, its bytes) on a network share,
        read once off the window's thread (`user_files.chosen_bytes`); (False,
        None) when Cancel was pressed or it couldn't be read (said, under
        `title`)."""
        try:
            return True, user_files.chosen_bytes(path, parent=self._dialog_parent())
        except user_files.Cancelled:
            return False, None
        except OSError as exc:
            self._warn_plain(title, f"{Path(path).name}: {exc}")
            return False, None

    @user_files.stops_on_cancel
    def _import_file_at(self, path: str, raw: bytes | None = None) -> None:
        """Import the file at `path` as whatever it turns out to be; `raw`,
        its bytes read already (a file on a network share), else it is read
        where it is."""
        parent = self._dialog_parent()
        what = user_files.read_in(path, lambda: _what_it_is(Path(path), raw), parent=parent)
        # A card, a lorebook or a prompt set leaves the story open. What opens
        # another asks about a memory-only scene or chat once the file is read
        # and the new story certain (`_leave_for_new`): asked first, a file
        # with errors, or notes answered Cancel, still cost the scene.
        if what == "plot":
            self._import_plot_file(Path(path))
        elif what == "characters":
            # Your characters, put back: no story opens, nothing is asked.
            self.restore_collection(Path(path), data=raw)
        elif what == "lorebook":
            self._import_lorebook_file(Path(path), raw)
        elif what == "card":
            self._import_card(Path(path), raw)
        elif what == "backup":
            self._import_archive(Path(path), raw=raw)
        elif what == "prompts":
            # Not a story: the prompts, into the editor, kept on its Save.
            self.open_prompt_editor(import_path=Path(path), import_data=raw)
        else:
            # Anything else gets the scenario reader's plain-words error.
            self._import_scenario(Path(path), raw)

    def _import_lorebook_file(self, path: Path, raw: bytes | None = None) -> None:
        """File → Import… of a lorebook (SillyTavern's, or one it converts):
        kept in Lorebooks, a story started with it, or into the open story's
        lore, as the author says (gui/window_lorebooks.py). It used to be lore
        for the open story only, refused with none open (the author, Nov 20
        2026: a lorebook on its own had no way in)."""
        read = self._read_lorebook_file(path, data=raw)
        if read is not None:
            self.lorebook_arrived(read, path.stem, path.name)

    @user_files.stops_on_cancel
    def _import_scenario(self, path: Path, raw: bytes | None = None) -> None:
        def read() -> tuple[StoryBundle, list[str]]:
            bundle = bundle_from_scenario(read_scenario(path, raw))
            return bundle, self._cleaned_of_hidden_data(bundle)

        try:
            # Read and cleaned off the window's thread, all of it before a
            # memory-only scene or chat is left for it: Cancel costs nothing.
            bundle, said = user_files.read_in(path, read, parent=self._dialog_parent())
        except ScenarioError as exc:
            self._warn_plain("Could not read scenario", str(exc))
            return
        if not self._leave_for_new():
            return
        if said:
            # Before Setup opens over the status bar, where it would go unread.
            self._inform_plain("Imported with changes to its pictures", " ".join(said))
        self._open_new_bundle(bundle, review=True)

    def _cleaned_of_hidden_data(self, bundle: StoryBundle) -> list[str]:
        """A bundle from outside with nothing hidden left in its pictures
        (ref_images.clean_incoming), and nothing left pointing at a picture
        that was left out: a card's picture, the background or a drawn
        picture's record named a file that wasn't there. What was made
        smaller or left out, in sentences for the author."""
        said: list[str] = []
        before = set(bundle.pending_files)
        bundle.pending_files = clean_incoming(bundle.pending_files, said)
        left = before - set(bundle.pending_files)
        if left:
            forget_pictures(bundle, left)
        return said

    def _read_plot_file(self, path: Path) -> ParsedPlotFile | None:
        """Parse a plot file, and show what it had trouble with.

        Errors stop the import; notes are shown and the author decides.
        """
        try:
            # Off the window's thread when it is on a network share.
            data = user_files.read_bytes(path, limit=PLOT_FILE_MOST, parent=self)
            text = data.decode("utf-8")
        except user_files.Cancelled:
            return None
        except (OSError, UnicodeDecodeError) as exc:
            self._warn_plain("Could not read plot file", f"{path.name}: {exc}")
            return None
        parsed = parse_plot_markdown(text, fallback_title=path.name.removesuffix(PLOT_SUFFIX))
        if parsed.ok and parsed.pictures:
            # The pictures its cards name, from the folder the file is in. One
            # that can't be read is a note among the others, never a stop.
            parsed.problems += load_plot_pictures(parsed, path.parent, parent=self)
            parsed.problems.sort(key=lambda problem: problem.line)
        if not parsed.problems:
            return parsed
        details = "\n".join(problem.describe() for problem in parsed.problems)
        if not parsed.ok:
            box = QMessageBox(
                QMessageBox.Warning,
                "Plot file has errors",
                f"{path.name} can't be imported until these are fixed.",
                QMessageBox.Ok,
                self,
            )
            box.setDetailedText(details)
            box.exec()
            return None
        box = QMessageBox(
            QMessageBox.Information,
            "Import plot file",
            f"{path.name} was read, with {len(parsed.problems)} note(s). Import it?",
            QMessageBox.Yes | QMessageBox.Cancel,
            self,
        )
        box.setDetailedText(details)
        return parsed if box.exec() == QMessageBox.Yes else None

    def _import_plot_file(self, path: Path) -> None:
        parsed = self._read_plot_file(path)
        if parsed is None or not self._leave_for_new():
            return
        bundle = bundle_from_scenario(parsed.scenario)
        self._open_new_bundle(bundle, review=True)

    def import_plot_into_story(self) -> None:
        """Give the open story a plot file's facts and events, and nothing else."""
        if self.session is None or self._busy:
            return
        path, _ = file_dialogs.open_file_name(
            self, "Import plot", str(Path.home()), f"Plot files (*{PLOT_SUFFIX});;All files (*)"
        )
        if not path or (parsed := self._read_plot_file(Path(path))) is None:
            return
        if parsed.scenario.plot is None:
            self._warn_plain("No plot", f"{Path(path).name} has no Facts, Timeline or Events.")
            return
        if self.session.story.plot is not None:
            answer = QMessageBox.question(
                self,
                "Replace plot",
                "This story already has a plot. Replace it with this one?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return
        scenario = parsed.scenario
        # The file's cards go with the plot only to re-key its links (who an
        # event brings in, whose place a condition tests) to this story's
        # cards of the same names; the cards themselves are not used.
        problems = self.session.attach_plot(
            scenario.plot, people=[*scenario.cast, *scenario.supporting], lore=scenario.lore
        )
        # The file's storyteller's notes are a story's, as its world is.
        unused = (
            "world, cast, places and storyteller's notes"
            if scenario.storyteller_notes
            else "world, cast and places"
        )
        self.statusBar().showMessage(
            f"Plot attached: its facts and events. The {unused} in the file "
            "were not used; start a new story from the file to use those too.",
            10000,
        )
        if problems:
            self._warn_plain(
                "Plot attached, with gaps",
                "The plot names people or places this story doesn't have:\n\n"
                + "\n".join(f"• {problem}" for problem in problems),
            )

    def restart_story(self, *, review: bool = False) -> None:
        """A fresh playthrough of this story's setup, leaving this one untouched.

        `review` (the menu's Restart): Setup first, since a new playthrough is
        the only place person and tense can change once a story has begun.
        """
        if self.session is None or self._busy:
            return
        again = "new chat" if self.session.story.chat else "new playthrough"
        title = f"{self.session.story.title} ({again})"
        files = reference_files(self.session.bundle, self.root)
        self._open_new_bundle(fresh_playthrough(self.session.bundle, title, files), review=review)

    def _keep_stories_sort(self, sort: str) -> None:
        self.config.stories_sort = sort
        self._save_config()

    def _open_found_story(self, story_id: str, words: str) -> None:
        """A search's result opened: at what was searched for, where it is in
        the story's messages (it may be in its lore, or on another branch)."""
        self.open_story(story_id)
        if words and self.session is not None and self.session.story.id == story_id:
            self.open_find()
            self.find_bar.field.setText(words)

    # --- the stories list's menu ---------------------------------------------

    def _bundle_for(self, story_id: str, *, quiet: bool = False) -> StoryBundle | None:
        """The open story's live bundle, or the one on disk."""
        if self.session is not None and self.session.story.id == story_id:
            self._flush_edits()
            self.session.save()
            return self.session.bundle
        try:
            return load_story_bundle(story_id, root=self.root)
        except (FileNotFoundError, ValueError) as exc:
            if not quiet:
                self._warn_plain("Could not read story", str(exc))
            return None

    def duplicate_story_settings(self, story_id: str) -> None:
        if self._busy:
            return
        if (source := self._bundle_for(story_id)) is None:
            return
        bundle = fresh_playthrough(
            source, f"{source.story.title} (copy)", reference_files(source, self.root)
        )
        # Once, before anything is written: a chat kept in memory only was
        # asked about here, and again as the copy opened.
        if not self._leave_for_new() or not self._save_new(bundle):
            return
        self.stories.refresh(selected_id=bundle.story.id)
        self.open_story(bundle.story.id)
        next_step = (
            "Type the first message to begin."
            if bundle.story.chat
            else "Story → Start story… to begin."
        )
        self.statusBar().showMessage(
            f"Created “{bundle.story.title}” — same setup, unplayed. {next_step}", 8000
        )

    def duplicate_entire_story(self, story_id: str) -> None:
        if self._busy:
            return
        if (source := self._bundle_for(story_id)) is None or not self._leave_for_new():
            return
        try:
            copy = copy_story(story_id, title=f"{source.story.title} (copy)", root=self.root)
        except (OSError, ValueError) as exc:
            self._warn_plain(
                "Could not duplicate story",
                f"“{source.story.title}” couldn't be copied: {save_problem(exc)}. Nothing of "
                "the copy was kept.",
            )
            return
        self.stories.refresh(selected_id=copy.story.id)
        self.open_story(copy.story.id)
        self.statusBar().showMessage(f"Created “{copy.story.title}”, a complete copy", 8000)

    def delete_story(self, story_id: str) -> None:
        if self._busy:
            return
        # A story that can't be read can still be deleted: that is often the
        # only thing left to do with it.
        source = self._bundle_for(story_id, quiet=True)
        if source is not None:
            title = source.story.title
            count = len(source.nodes)
            text = (
                f"Delete “{title}”?\n\nIts {count} message{'s' if count != 1 else ''}, "
                "every branch, its summaries and its cost history go to the Trash, where "
                "you can still restore them."
            )
        else:
            title = story_id
            text = (
                f"Delete the story folder “{story_id}”?\n\nIt couldn't be read, so nothing in "
                "it can be shown. It goes to the Trash, where you can still restore it."
            )
        answer = QMessageBox.question(
            self,
            "Delete story",
            text,
            QMessageBox.Yes | QMessageBox.Cancel,
            QMessageBox.Cancel,
        )
        if answer != QMessageBox.Yes:
            return
        if self.session is not None and self.session.story.id == story_id:
            self._close_story()
        self._drafts.pop(story_id, None)
        folder = story_dir(story_id, self.root)
        trashed = QFile.moveToTrash(str(folder))
        if isinstance(trashed, tuple):  # PySide6 returns (ok, path in trash)
            trashed = trashed[0]
        if not trashed:
            answer = QMessageBox.warning(
                self,
                "Delete story",
                f"The Trash isn't available for {folder}.\n\nDelete “{title}” permanently? "
                "This can't be undone.",
                QMessageBox.Yes | QMessageBox.Cancel,
                QMessageBox.Cancel,
            )
            if answer != QMessageBox.Yes:
                self.stories.refresh()
                return
            try:
                remove_story(story_id, root=self.root)
            except OSError as exc:
                self._warn_plain("Could not delete story", f"{folder}: {exc.strerror or exc}")
        self.stories.refresh(selected_id=self.session.story.id if self.session else None)
        self.statusBar().showMessage(
            f"Deleted “{title}”" + (" (it's in the Trash)" if trashed else ""), 8000
        )

    def _open_story_folder(self, story_id: str) -> None:
        """The story's folder in the desktop's file manager (the story list's
        right-click menu)."""
        self._flush_edits()  # its files as the pages have them
        folder = story_dir(story_id, self.root)
        if not folder.is_dir():
            self._warn_plain("No folder", f"{folder} isn't there any more.")
            self.stories.refresh(selected_id=self.session.story.id if self.session else None)
            return
        if not user_launch.open_for_user(QUrl.fromLocalFile(str(folder))):
            self._warn_plain("Couldn't open the folder", f"The story's files are in\n{folder}")

    def close_story(self) -> None:
        """File → Close story: back to the start page. A chat or a private
        scene kept in memory only asks first, and is gone on Yes."""
        if self.session is None or self._busy or not self._private_allows_close():
            return
        self._close_story()
        self.stories.refresh()

    def _close_story(self) -> None:
        """Back to the no-story state the window starts in."""
        self._flush_edits()
        self.show_collection(False)
        self.show_lorebooks(False)
        self.show_cast_board(False)
        self.show_map(False)
        self._forget_find()
        if self.session is not None:
            if self.session.memory_only:
                bad_hosts().forget_session()
            self.session.close(wait_seconds=0)
            self.session.save()
        self.session = None
        self._sync_unsaved_story()
        self.composer.choices.clear()
        self._sync_answers_action()
        # Its messages' drawings go with it (a memory-only chat's words
        # mustn't stay in the process after it), and its pictures as shown.
        forget_drawn_text()
        self.shown_pictures.forget()
        self._keep_draft()
        self._restore_draft(None)
        self._sync_stories_list()
        self.setWindowTitle("SealedLore")
        self.statusBar().clearMessage()
        self.status_strip.reset_session_cost()
        self.status_strip.set_budget(None)
        self.status_strip.set_lore(None)
        self.cast_panel.set_cast([], [], [])
        self._condense_soon.stop()
        self._lore_vectors_soon.stop()
        self._lore_vectors_timer.stop()
        self._refresh_cast_room()
        self.composer.clear_cast()
        self.scene_panel.set_scene(SceneState(), [])
        self._refresh_plot_panel()
        self.lore_panel.set_entries([])
        self.summaries_panel.set_summaries([], on_path_ids=set(), archivable_turns=0)
        self.staleness.hide()
        self.held_away.hide()
        # Only refresh_summaries hides it, and with no story it returns early:
        # it stood over the start page with an Archive now that did nothing.
        self.over_budget.hide()
        self.inspector.clear()
        self.refresh_images()
        self._apply_background()
        self.reload_transcript()
        self._tee_state = ""
        self._sync_chat_ui()
        self._update_controls()

    def export_scenario(self) -> None:
        if self.session is None:
            return
        self._flush_edits()
        story = self.session.story
        safe = "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in story.title).strip()
        path = user_files.where_to_save(
            self,
            "Export as scenario",
            str(Path.home() / f"{safe or 'story'}{SCENARIO_SUFFIX}"),
            f"SealedLore scenarios (*{SCENARIO_SUFFIX})",
            endings=(".json",),
            ending=SCENARIO_SUFFIX,
        )
        if path is None:
            return
        try:
            files = reference_files(self.session.bundle, self.root)
            scenario = scenario_from_bundle(self.session.bundle, files)
            if user_files.remote(path):
                # Off the window's thread: written on the window's, a scenario
                # for a share cut a moment before froze it for 83 seconds
                # (Windows 11 lab, Nov 29 2026).
                user_files.write_bytes(path, scenario_bytes(scenario), parent=self)
            else:
                write_scenario(path, scenario)
        except user_files.Cancelled:
            self.statusBar().showMessage("The scenario wasn't written", 6000)
            return
        except OSError as exc:
            self._warn_plain("Could not export scenario", f"{path}: {exc.strerror or exc}")
            return
        except ScenarioError as exc:
            self._warn_plain("Could not export scenario", str(exc))
            return
        self.statusBar().showMessage(f"Scenario exported to {path}", 6000)

    def open_setup(self) -> bool:
        """Story → Setup…; True if the author saved it."""
        if self.session is None or self._busy:
            return False
        path = self.session.path()
        start_before = _how_it_starts(self.session.story)
        # The Characters tab is the Cast page, lent (gui/window_cast.py).
        lent = None if self.session.story.chat else self.lend_cast_panel()
        model_before = self.session.model
        dialog = SetupDialog(
            self.session.story,
            self.session.cast,
            hidden=frozenset(
                set() if self.config.show_plot_spoilers else self.session.hidden_ids()
            ),
            first_message=path[0] if path else None,
            texts=self.session.texts,
            parent=self,
            characters=lent,
            models=ModelChoices(
                self.config,
                self._browse_models_and_route,
                self._route_endpoint_of,
                self._hosts_of,
                self._qualify_recommended,
            ),
            describe_style=lambda: describe_style(
                self._setup_dialog, self.session, self.catalog.models
            ),
            saved_prompts=self.saved_prompts(),
            placeholders_used=bool(placeholders_view(self.session.bundle)),
            supporting=self.session.supporting,
            in_use=self._story_in_use,
        )
        self._setup_dialog = dialog
        style_picture: tuple[str, tuple[bytes, str] | None] = ("keep", None)
        try:
            accepted = dialog.exec() == SetupDialog.Accepted
            if accepted and not self.session.story.chat:
                style_picture = dialog.picture_style.picture_choice()
        finally:
            self._setup_dialog = None
            self.return_cast_panel()
            dialog.deleteLater()
        if lent is not None:
            # Cards made on the tab were saved as they were made; the pages
            # that list them follow, whether or not Setup was saved.
            self.refresh_panels()
            self._refresh_people()
        if not accepted:
            return False
        self._apply_style_picture(style_picture)
        self.session.forget_review_undo()
        self.session.story.updated_at = utc_now_iso()
        # Not begun: the scene it will begin in is Setup's, now, not only at Start.
        self.session.sync_unstarted_scene()
        self.session.save()
        self._refresh_scene_panel()
        self.composer.set_default_agency(self.session.story.defaults.agency_mode)
        # When characters played by their own model answer may have changed.
        self._sync_answers_action()
        # Setup's Style tab replaced the style: the Style page must edit the new one.
        self.style_panel.set_style(
            self.session.story.style, started=bool(self.session.nodes), texts=self.session.texts
        )
        self.composer.set_default_length(self.session.story.style.response_style)
        self.setWindowTitle(self._window_title())
        self.stories.refresh(selected_id=self.session.story.id)
        self.reload_transcript()
        self._fetch_host_prices()
        if self.in_chat and self.session.model != model_before:
            self._chat_model_changed(model_before)
        self._reassemble_inspector()
        self._update_controls()
        # The opening, the starting scene and the suggested character are only
        # read when a story begins; changed on one already under way, they
        # used to be saved with nothing to show for it.
        if self.session.nodes and _how_it_starts(self.session.story) != start_before:
            self._offer_new_playthrough()
        return True

    def _apply_style_picture(
        self, choice: tuple[str, tuple[bytes, str] | None], session=None
    ) -> None:
        """A style picture chosen with the style (gui/picture_style.py): kept
        with the story (or the author's own characters), or let go."""
        session = session or self.session
        what, picture = choice
        if what == "set" and picture is not None:
            session.set_style_picture(*picture)
        elif what == "clear":
            session.clear_style_picture()

    def _offer_new_playthrough(self) -> None:
        answer = QMessageBox.question(
            self,
            "Start a new playthrough?",
            "This story has already begun, so the new opening and starting scene "
            "take effect in a new playthrough.\n\n"
            "Start one now? It is a new story with this setup; the story so far is "
            "kept as it is. (Later: Story → Restart as new playthrough….)",
            QMessageBox.Yes | QMessageBox.No,
        )
        if answer == QMessageBox.Yes:
            self.restart_story()

    def start_story(self) -> None:
        """Pick who to play, then run the opening (§ story setup)."""
        if self.session is None or self._busy or self.session.nodes or self.in_chat:
            return
        story = self.session.story
        opening = story.setup.opening_text.strip()
        written_by_model = bool(opening) and story.setup.opening_mode != "as_written"
        if written_by_model and self.config.active_provider() is None and not self.use_mock:
            # Before anything is chosen: said at the end, the swaps were made
            # and whoever wasn't picked set aside for a story that didn't begin.
            QMessageBox.information(
                self,
                "No endpoint set up",
                "Set a base URL, API key and model in Settings first.",
            )
            return
        lore_by_id = {entry.id: entry for entry in self.session.bundle.lore}
        start_places = [lore_by_id[i] for i in story.setup.start_places if i in lore_by_id]
        offered = ([], [])
        if self.session.config.images() is not None:
            people, lore = self.session.without_pictures()
            # The dialog can switch to a different start before it requests pictures.
            offered_ids = {entry.id for entry in lore}
            lore.extend(
                entry
                for entry in start_places
                if entry.enabled
                and not entry.reference_images
                and entry.id not in offered_ids
                and not entry.until_mentioned
            )
            offered = (people, lore)
        kept = read_kept(template_of(story), self.root) if template_of(story) else None
        dialog = StartDialog(
            story,
            # Whom the plot keeps out until an event brings them: not offered
            # to play or pin (a spoiler), unless spoilers are shown.
            self.session.cast if self.config.show_plot_spoilers else self.session.visible_cast(),
            parent=self,
            without_pictures=offered,
            kept=kept,
            browse_models=self._browse_models,
            routes=(self._browse_models_and_route, self._route_endpoint_of, self._hosts_of),
            qualify=self._qualify_recommended,
            swappable=self._swappable_for_start(),
            choose_swap=self._choose_swap,
            start_places=start_places,
        )
        accepted = dialog.exec() == StartDialog.Accepted
        swaps = dialog.swaps()
        start_place = dialog.start_place()
        left_to_story = dialog.left_to_story()
        held = dialog.held_character_id()
        own_models = dialog.own_models()
        round_order = dialog.round_order()
        kept_wanted = kept is not None and dialog.kept_wanted()
        pinned = dialog.pinned()
        pictures_wanted = dialog.pictures_wanted()
        # Read, then freed: kept as the window's child, every Start stayed.
        dialog.deleteLater()
        if not accepted:
            return
        # Where it begins, first: whoever is made up for a part reads it.
        if start_place is not None:
            self.session.choose_start(start_place)
        # Then the player's own characters in the parts they chose, under
        # the parts' ids, so everything after (who plays whom, the pins, the
        # character held) holds for them.
        made, swap_notes = self._apply_swaps(swaps)
        if swap_notes:
            self._warn_plain("Not every part was swapped", "\n".join(swap_notes))
        # Then someone made up for each part the player left to the story,
        # the player's own first, so a partner is made up for them.
        made_up_notes = self._make_up_parts(left_to_story, held)
        if made_up_notes:
            self._warn_plain("Not every part was filled", "\n".join(made_up_notes))
        # How they came to be in their parts, before anything is written of them.
        self._write_backstories(made)
        if kept_wanted:
            self._add_kept_pictures(kept)
        # Who a model of their own plays, before the opening: its passage is
        # the first they answer.
        if round_order is not None:
            self.session.story.defaults.round_order = round_order
        if apply_chosen(self.session.cast, own_models):
            self._on_cast_changed()
            self.refresh_panels()
        elif round_order is not None:
            self.session.save()
        self._sync_answers_action()
        # Before holding: pinning resets the roster the held character joins.
        if pinned is not None:
            self.session.pin_at_start(*pinned)
        # On the GUI thread first, so the composer shows who is held (and not
        # whoever wasn't picked) before the opening streams in; begin()
        # repeats both harmlessly.
        if self.session.set_aside_unchosen(held):
            self.refresh_panels()
        self._on_held_changed(held or "")
        # Characters from Your characters put in before anyone was played.
        self.name_kept_users()
        if pictures_wanted:
            # Before the opening: drawn in the background while it runs. Of
            # the cards still in the story: whoever wasn't picked of a "play
            # one of these" is set aside, and their portrait was lost.
            self.draw_card_pictures(*self.session.without_pictures())

        # Read again: a swap says it with the names of whoever plays the parts.
        opening = story.setup.opening_text.strip()
        if not opening:
            list(self.session.begin(held))
            self.reload_transcript()
            self._reassemble_inspector()
            self._update_controls()
            return
        if story.setup.opening_mode == "as_written":
            # No call writes it, but the scene read after it is one, on the
            # worker like any other: it places whoever the opening put there.
            self.session.provider = self._current_provider()
            self.transcript.clear()
            self.transcript.add_message("Narrator", opening, "assistant")
            self._start(lambda: self.session.begin(held), streaming=False)
            return
        self.session.provider = self._current_provider()
        self.transcript.clear()
        self.transcript.add_message(
            "Direction", story.setup.opening_text.strip(), kind_for(DIRECTOR_SPEAKER_ID)
        )
        self._start(lambda: self.session.begin(held))

    def _add_kept_pictures(self, kept) -> None:
        """The pictures the author kept for this story's template, on its
        characters by name (storage/template_pictures.py)."""
        session = self.session
        characters = [*session.cast, *session.supporting, *session.story.setup.set_aside]
        try:
            added = apply_kept(
                kept, characters, session.pictures.read, session.pictures.write, self.root
            )
        except OSError as exc:
            self._warn_plain("Couldn't add the kept pictures", str(exc))
            return
        self._on_cast_changed()
        self.cast_panel.refresh_pictures()
        self.people_page.forget_pictures()
        self._refresh_people()
        self.statusBar().showMessage(
            f"Added your {added} picture{'' if added == 1 else 's'} for {kept.template}.", 8000
        )

    def open_story(self, story_id: str) -> None:
        if self._busy:
            return
        # Before the story is read: the same one opened again has what was
        # typed in it a moment ago.
        self._flush_edits()
        # Leaving a memory-only chat or scene loses it, whichever story opens
        # next (the same one again comes back from disk, without it): asked,
        # and let go only once the story to open has been read.
        if self.session is not None and not (
            self._private_may_close() and self._may_leave_unsaved()
        ):
            return
        newer_ok = False
        while True:
            try:
                session = StorySession.load(
                    story_id,
                    self.config,
                    self._current_provider(),
                    root=self.root,
                    estimator=self.estimator,
                    learn_corrections=not self.use_mock,
                    embeddings=self._current_embeddings(),
                    newer_ok=newer_ok,
                    on_saving=self._watch_saving,
                )
                break
            except NewerStory as exc:
                if newer_ok or not self._open_newer_anyway(exc):
                    return
                newer_ok = True
            except (OSError, ValueError) as exc:
                # Nothing has changed yet: the window is as it was. The view
                # used to be switched first, and a story that couldn't be read
                # left an empty transcript under a greyed composer where the
                # start page had been, with no way back but opening and
                # closing another.
                known = isinstance(exc, OSError) and exc.errno is not None
                self._warn_plain(
                    "Could not open story",
                    f"The story couldn't be opened: {save_problem(exc, writing=False)}."
                    if known
                    else str(exc),
                )
                return
        if self.session is not None:
            self._discard_edits(leaving=True)
            self._discard_memory_scene()
        self.show_collection(False)
        self.show_lorebooks(False)
        self.show_cast_board(False)
        self.show_map(False)
        if self.session is not None:
            # Background chapters of the story being left are logged, not
            # lost. The same story opened again was left running: two
            # sessions did and paid for the same work (the map's art, when
            # there was a map, the old one's written over the new's).
            self.session.close(wait_seconds=0)
        self.session = session
        self._after_open()

    def show_calls(self) -> None:
        """View → AI calls this session…: one window, kept open beside the
        story while wanted (gui/call_log_view.py)."""
        view = getattr(self, "_calls_view", None)
        if view is None:
            view = CallLogDialog(lambda: self.config, self)
            # Freed once closed (it keeps nothing worth keeping).
            view.setAttribute(Qt.WA_DeleteOnClose)
            view.destroyed.connect(self._calls_view_gone)
            self._calls_view = view
        view.show()
        view.raise_()
        view.activateWindow()

    def _calls_view_gone(self, *_args) -> None:
        self._calls_view = None

    def _open_newer_anyway(self, exc: NewerStory) -> bool:
        """A story a newer SealedLore saved: opened here only if the author
        says so, knowing what goes (storage/formats.py)."""
        answer = QMessageBox.question(
            self,
            "Saved by a newer SealedLore",
            f"{exc}\n\nOpen it here anyway? Whatever this version doesn't know of is lost "
            "from the story the first time it saves, and the newer version finds it without.",
            QMessageBox.Open | QMessageBox.Cancel,
            QMessageBox.Cancel,
        )
        return answer == QMessageBox.Open

    def _may_save_settings(self) -> bool:
        """Before the author's own save of Settings or the prompts: settings a
        newer SealedLore saved, or that couldn't be opened, are written over
        only if they say so."""
        if (why := config_unread(self.root)) is not None:
            return self._may_replace_settings(why)
        found = config_newer(self.root)
        if found is None:
            return True
        answer = QMessageBox.question(
            self,
            "Save over a newer version's settings?",
            f"These settings were saved by a newer SealedLore (format {found}). Saved here, "
            "whatever only it knows of is lost from them. Your changes apply either way until "
            "you quit.\n\nSave over them?",
            QMessageBox.Save | QMessageBox.Cancel,
            QMessageBox.Cancel,
        )
        if answer != QMessageBox.Save:
            return False
        save_over_newer(self.root)
        return True

    def _after_open(self) -> None:
        """Everything that follows a story being opened, from disk or (a
        memory-only chat) from memory."""
        self._sync_unsaved_story()
        # The story left's messages' drawings go with it (`_close_story`).
        forget_drawn_text()
        self.shown_pictures.forget()
        # A route to one host is checked against that host's price.
        self.session.host_price = self._host_price
        self._fetch_host_prices()
        self._forget_find()
        self.setWindowTitle(f"SealedLore — {self.session.story.title}")
        # A notice still showing is about the story left ("Scene: …" over a
        # chat just opened, a playtest of Oct 29 2026).
        self.statusBar().clearMessage()
        # A list of its pictures or videos that can't be read is put right
        # now, and said with the rest (storage/picture_store.py `mend_lists`).
        mend = getattr(self.session.pictures, "mend_lists", None)
        if mend is not None:
            mend()
            self.session.bundle.notices.extend(self.session.pictures.take_notices())
        if notices := self.session.bundle.notices:
            self.statusBar().showMessage(" ".join(notices), 20000)
        # Length and outcome stick from turn to turn, but not from one story
        # to the next: this story's defaults are its own.
        self.composer.reset_turn_shape()
        # Choices offered were the last story's.
        self.composer.choices.clear()
        # Nor who speaks: kept, a chat's Narration (or a character the next
        # story hasn't) opened the story as "Playing John / Speaking as
        # Narration" (the mode audit, Oct 29 2026). Emptied, as Close story
        # does, the speaker is the character held once the panels refresh.
        self.composer.clear_cast()
        self._keep_draft()
        self.status_strip.reset_session_cost()
        self._counted_summaries.clear()
        self._staleness_dismissed = False
        session = self.session

        def check_model() -> None:
            # A scene resumed above keeps what resuming found (being checked,
            # held back): cleared here, a held scene's model button said nothing.
            if session.open_span is None:
                self._tee_state = ""
            self._attest_chat()

        # Each part by itself: a story's files may hold what one of them
        # can't show (a backup is anyone's, and its reader can't foresee
        # every number), and the first to raise used to leave everything
        # after it undone: the story open, and not a message of it shown.
        # In this order: each line's reason is beside what it runs.
        parts: tuple[tuple[str, Callable[[], object]], ...] = (
            ("what the story has cost", self._refresh_story_cost),
            ("its private scene", self._resume_private),
            # Pictures drawn for its cards, or to be its background, while
            # another story was open; a card's pictures its as-written
            # opening shows.
            ("its opening's pictures", self._take_opening_pictures),
            ("the pictures drawn for its cards", self._take_cards_at_open),
            ("its new background", self._take_background),
            ("its pages", self.refresh_panels),
            # Before the first page: a story opened from a chat found People
            # still hidden, and the pages refuse a hidden one (it opened on
            # Story so far).
            ("its pages", self._sync_chat_ui),
            ("what you had typed", lambda: self._restore_draft(session.story.id)),
            ("its pages", self._show_first_page),
            ("the Media page", self.refresh_images),
            ("its videos", self._resume_videos),
            ("its background", self._apply_background),
            ("its messages", self.reload_transcript),
            ("Story so far", self.refresh_summaries),
            ("the Lore page's report", self.refresh_retrieval),
            ("the Prompt page", self.refresh_inspector),
            ("the check of its model", check_model),
            ("its controls", self._update_controls),
            ("the Stories list", self._sync_stories_list),
        )
        failed: list[str] = []
        for what, show in parts:
            if self.session is not session:
                return  # closed, or another opened, by what a part asked
            try:
                show()
            except Exception as exc:  # noqa: BLE001 - said below; the other parts are still shown
                traceback.print_exc()
                failed.append(f"{what} ({type(exc).__name__}: {str(exc)[:160]})")
        # Cards over the cast's room are condensed while the author reads, and
        # the lore's vectors made for the turns (engine/session_lore_vectors.py).
        self._condense_soon.start()
        self._lore_vectors_later()
        if failed:
            self._warn_plain(
                "Part of this story couldn't be shown",
                f"Something in “{session.story.title}” isn't as SealedLore writes it, and "
                f"this couldn't be shown: {'; '.join(dict.fromkeys(failed))}. The rest of "
                "the story is shown as it is.",
            )

    def _take_cards_at_open(self) -> None:
        """Before the pages are filled, so nothing of them is brought up to
        date here (`_take_card_pictures`). What the disk has no room for goes
        on the cards once it has, as the banner says: it was called a story
        that isn't as SealedLore writes it."""
        try:
            self.session.take_card_pictures()
        except OSError as exc:
            self._write_later("cards", self._take_card_pictures, exc)

    def _take_background(self) -> None:
        try:
            self.session.take_background_pictures()
        except OSError as exc:
            self._write_later("cards", self._take_card_pictures, exc)
        except ValueError as exc:
            self.statusBar().showMessage(f"Couldn't use the new background: {exc}", 12000)

    def _refresh_cast_list(self) -> set[str]:
        """The cast board's list of the story's characters as it stands (one
        the plot hasn't brought in yet only with spoilers on); who is left out."""
        hidden = set() if self.config.show_plot_spoilers else self.session.hidden_ids()
        self._shown_hidden = hidden
        self.cast_panel.set_cast(
            self.session.cast,
            self.session.supporting,
            self.session.character_suggestions,
            hidden=hidden,
        )
        return hidden

    def refresh_panels(self) -> None:
        if self.session is None:
            return
        story = self.session.story
        # What the plot hasn't brought in stays out of the author's way too,
        # unless they have chosen to see the plot.
        hidden = self._refresh_cast_list()
        self._refresh_scene_panel()
        # A card brought in or changed elsewhere may put the cast over its room.
        self._cast_changed_soon()
        self.lore_panel.set_entries(self.session.bundle.lore, hidden=hidden)
        self.lore_panel.set_firing(self.session.story.defaults.lore_firing)
        self._sync_always_on()
        self.lore_panel.set_embeddings_available(self.session.embeddings is not None)
        self.style_panel.set_style(
            story.style, started=bool(self.session.nodes), texts=self.session.texts
        )
        self._refresh_composer()

    def refresh_retrieval(self) -> None:
        """Show what the last turn injected, and how it was found (§7)."""
        if self.session is None:
            return
        report = self.session.last_retrieval
        self.lore_panel.show_retrieval(report)
        self.status_strip.set_lore(report)

    def refresh_summaries(self) -> None:
        """Reload the chapter panel, the staleness banner and the status counter."""
        if self.session is None:
            return
        split = self.session.split()
        self.summaries_panel.set_summaries(
            self.session.summaries,
            on_path_ids={summary.id for summary in split.summaries},
            archivable_turns=turns_in(self.session.next_chunk(allow_partial=True)),
            numbers=chapter_numbers(split.summaries),
            rebuilding=self.session.rebuilding_ids(),
        )
        self.status_strip.set_archive(len(split.summaries))
        self.summaries_panel.set_kept_warning(self._kept_warning())
        self.summaries_panel.set_recall(self.session.last_recall)

        self._refresh_over_budget()

        stale = stale_summaries(split.summaries)
        rebuilding = self.session.rebuilding_ids()
        if stale and not self._staleness_dismissed and not self._page_covers():
            self.staleness.show_stale(
                stale,
                positions=self._chapter_numbers(stale),
                rebuilding=any(summary.id in rebuilding for summary in stale),
                chat=self.in_chat,
            )
        else:
            self.staleness.hide()

    def _kept_warning(self) -> str | None:
        """A chat's kept messages are sent every turn: say so once they take
        a fifth of the budget."""
        if self.session is None or not self.session.story.chat:
            return None
        kept = self.session.kept_tokens()
        budget = self.session.story.defaults.context_token_budget
        if not budget or kept <= KEPT_WARNING_SHARE * budget:
            return None
        return (
            f"Messages kept in full take ~{kept:,} tokens, {kept / budget:.0%} of the context "
            "budget, and are sent with every message. Unmark some (⋯ → Keep in full) to "
            "leave more room for the conversation."
        )

    def _refresh_over_budget(self) -> None:
        """Offer archival when the prompt is over budget and nothing else will."""
        prompt = (
            self.session.context_overflow()
            if self.session is not None and not self.config.auto_archive and not self._busy
            else None
        )
        if prompt is None or self._page_covers():
            self.over_budget.hide()
            return
        self.over_budget.show_over(
            full_total=prompt.full_total,
            budget=prompt.budget.budget,
            left_out=len(prompt.excluded_node_ids),
            chat=self.in_chat,
        )

    def archive_to_target(self) -> None:
        """The banner's Archive now: whole chunks down to the target, with a progress dialog."""
        # A TEE chat's messages go to its model: not while it is refused or
        # being attested, said as Send says it.
        if self.session is None or self._busy or not self._tee_allows_send():
            return
        self.session.provider = self._current_provider()
        self.over_budget.hide()
        self._start(
            self.session.archive_down,
            streaming=False,
            busy_text="Archiving the oldest turns into chapters…",
            job="Archiving",
        )

    def _archive_automatically(self) -> None:
        """Turn automatic archival on; the next turn archives in the background."""
        self.config.auto_archive = True
        self._save_config()
        self.over_budget.hide()
        self.statusBar().showMessage(
            "Automatic archival is on: chapters will be written in the background from "
            "the next turn",
            8000,
        )

    def _chapter_numbers(self, summaries: list[Summary]) -> list[int]:
        """As the reader counts them along the active path; a chapter on another
        branch falls back to its place among all chapters."""
        assert self.session is not None
        on_path = chapter_numbers(self.session.split().summaries)
        return [
            on_path.get(summary.id) or chapter_number(self.session.summaries, summary)
            for summary in summaries
        ]

    def save_story(self) -> None:
        session = self.session
        if session is not None and self._story_in_use(session):
            # A thread has the story (a turn being played, a dialog's call):
            # it is saved once that is done. Saved here beside it, a
            # memory-only scene's first turn, attached between this save's
            # look at the story and its writing of it, went to the disk.
            self._wait_for_story(session, "save")
        elif session is not None:
            session.save()
        self._save_config()
        self.stories.refresh(selected_id=self.session.story.id if self.session else None)

    def _save_story_once_free(self) -> None:
        """The open story saved, once no thread has it: at once when none
        does. A route chosen for the story (Help → Model trouble's Use this
        host, the route button) while a job ran was saved beside the job."""
        if self._story_in_use():
            self._wait_for_story(self.session, "save")
        else:
            self.session.save()

    def _reload_unless_editing(self) -> None:
        """A rebuild nobody asked for (a job ending, a rebuild landing, a
        picture arriving): it waits while a message's editor is open, since
        the rebuild destroys every widget and the editor with it, mid-sentence
        (the review, Oct 20 2026). It runs when the editor closes. The
        phones' view doesn't wait with it: it is built from the story, not
        from these widgets, and left for the editor to close it showed the
        story as it was for as long as an editor stood open."""
        if self.transcript.editing():
            self._reload_deferred = True
            self._phone_settled()
            return
        self.reload_transcript()

    def _on_edit_closed(self) -> None:
        if self._reload_deferred and not self._busy:
            self.reload_transcript()

    def reload_transcript(self) -> None:
        self._reload_deferred = False
        if self.session is None:
            self.transcript.clear()
            self.refresh_branch_bar()
            missing = [] if self.use_mock else setup_missing(self.config)
            if missing:
                # Nothing but a backup can be used before this is set up.
                self._show_start(False)
                self.transcript.show_placeholder(
                    welcome_html(
                        missing,
                        partly_set=len(missing) < 3,
                        nothing_saved=not self.config.providers,
                    ),
                    # Nothing saved yet: a button for each service the
                    # welcome offers. Something saved: Settings as it is.
                    [
                        ("Set up NanoGPT…", self.open_settings),
                        ("Set up Kitani…", lambda: self.open_settings(kitani=True)),
                        ("Import…", self.import_file),
                    ]
                    if not self.config.providers
                    else [("Open Settings…", self.open_settings), ("Import…", self.import_file)],
                    rich=True,
                )
                self._phone_settled()
                return
            self.start_page.rebuild(self.stories.recent(start_page.RECENT_COUNT))
            self._show_start(True)
            self._phone_settled()
            return
        self._show_start(None)
        self._show_nodes(self.session.full_path())
        self.refresh_branch_bar()
        self._refresh_find()
        # The phones' view is rebuilt from the same state (gui/window_phone.py).
        self._phone_settled()

    def _show_start(self, start: bool | None) -> None:
        """With no story open (`start` True for the start page, False for the
        first-run welcome in the transcript's place) the composer and the row
        above the transcript are put away: greyed, they only looked usable.
        None: a story is open, and they are back."""
        open_story = start is None
        if self.collection_shown() or self.lorebooks_shown():
            # Your characters fill the window: what goes back when they close
            # is decided then (`show_collection`).
            return
        # The branch bar is the branches' to show (`refresh_branch_bar`).
        for widget in (self.stories_button, self.view_toggle, self.find_button):
            widget.setVisible(open_story)
        if not open_story:
            self.close_find()
            self.composer.setVisible(False)
            self.centre_stack.setCurrentWidget(self.start_page if start else self.transcript)
        elif self.centre_stack.currentWidget() is self.start_page:
            self.centre_stack.setCurrentWidget(self.transcript)
            self.composer.setVisible(True)

    def _show_nodes(self, nodes: list[Node]) -> None:
        assert self.session is not None
        self.transcript.set_chat(self.session.story.chat, tee=self.session.tee_chat)
        split = self.session.split()
        setup = self.session.story.setup
        # A story not begun says what Start does and has the button for it
        # (Oct 18 2026: a line naming a menu was easy to read past).
        about = (setup.description or "").strip()
        lead = f"{about}\n\n" if about else ""
        empty_actions: list[tuple[str, Callable[[], None]]] = []
        if not nodes and self.session.nodes:
            # A branch's first message, the story's very first, taken back:
            # the story has messages, on its other branches, and stands on
            # none of them until the message is sent again. Never the words
            # and buttons of a story not begun.
            empty_text = TAKEN_BACK_FIRST
        elif self.session.story.chat:
            empty_text = "Write your first message below. Story → Setup… changes the system prompt."
        elif setup.opening_text.strip():
            empty_text = (
                f"{lead}This story hasn't begun. Start it to choose who you play; the "
                "opening is then written for you. Or type below to begin it yourself."
            )
            empty_actions = [
                ("Start the story…", self.start_story),
                ("Look over the setup…", self.open_setup),
                ("Ask for changes…", lambda: self.change_story_with_model()),
            ]
        else:
            empty_text = (
                f"{lead}Nothing written yet. Set up its world and opening, or type below "
                "to begin the story."
            )
            empty_actions = [
                ("Set up the world and opening…", self.open_setup),
                ("Start the story…", self.start_story),
            ]
        if self._storyteller_view:
            self._show_storyteller_view(nodes, split)
            return
        self.transcript.show_path(
            nodes,
            self.session.cast,
            archived_ids=split.archived_ids,
            asides_for=self.session.asides_at,
            empty_text=empty_text,
            show_rolls=self.config.show_dice_rolls,
            variant_of=self.session.take_positions(),
            marked_ids=frozenset(self.session.review_marks),
            pictures_for=self._pictures_for,
            branch_starts=self.session.branch_start_names(),
            empty_actions=empty_actions,
            can_continue=self._continues_last(nodes),
            faces_for=self._passage_faces(nodes),
        )

    def _continues_last(self, nodes: list[Node]) -> bool:
        """Whether the last of the messages shown is the passage Continue
        would carry on: the story as it stands, not a part of it shown while
        an older passage is retaken."""
        latest = self.session.full_path()
        return (
            bool(nodes and latest) and nodes[-1].id == latest[-1].id and self.session.can_continue()
        )

    def _chapter_cards(self, nodes: list[Node], split) -> list[ChapterCard]:
        """The chapters on this path, numbered as the navigator numbers them."""
        position = {node.id: index for index, node in enumerate(nodes, start=1)}
        cards = []
        numbers = chapter_numbers(split.summaries)
        for summary in split.summaries:
            number = numbers[summary.id]
            first, last = summary.covered_node_ids[0], summary.covered_node_ids[-1]
            span = f"messages {position.get(first, '?')}–{position.get(last, '?')}"
            kind = (
                f"Chapters {number}–{number + len(summary.merged_from) - 1}  ·  "
                "merged into one part"
                if summary.merged_from
                else f"Chapter {number}"
            )
            text = summary.content
            if self.config.story_ledger and summary.ledger:
                text += "\n\n" + summary.ledger
            if self.session is not None and self.session.story.chat:
                # A chat's parts, with the messages kept in full after them, as
                # they are sent (engine/chat.render_chat_summaries).
                kind = kind.replace("Chapters", "Parts").replace("Chapter", "Part")
                index = {node.id: node for node in nodes}
                for node_id in summary.covered_node_ids:
                    node = index.get(node_id)
                    if node is not None and node.meta.keep_full:
                        who = "Assistant" if node.kind == "assistant" else "You"
                        text += f"\n\nKept in full — {who}:\n{node.content.strip()}"
            cards.append(ChapterCard(f"{kind}  ·  {span}  ·  summary", text, summary.stale))
        return cards

    def _show_storyteller_view(self, nodes: list[Node], split) -> None:
        assert self.session is not None
        prompt = self.session.last_prompt
        if prompt is None:
            try:
                prompt = self.session.assemble(
                    self._current_turn(self.composer.text() or "(nothing typed yet)")
                )
            except Exception:  # a preview only; the view still shows without it
                prompt = None
        excluded = frozenset(prompt.excluded_node_ids) if prompt is not None else frozenset()
        self.transcript.show_storyteller_view(
            self._chapter_cards(nodes, split),
            list(split.verbatim),
            self.session.cast,
            excluded_ids=excluded,
            show_rolls=self.config.show_dice_rolls,
            variant_of=self.session.take_positions(),
            marked_ids=frozenset(self.session.review_marks),
            branch_starts=self.session.branch_start_names(),
        )

    def set_storyteller_view(self, on: bool) -> None:
        """As written, or as sent to the storyteller (the view toggle). An
        edit on a message the other view doesn't show (summarised prose, in
        the storyteller's) is asked about first; the rest stay open."""
        if on == self._storyteller_view:
            return
        if self.session is not None and not self._busy:
            # What the other view shows: the prose still sent word for word,
            # or every message.
            shown = (
                {node.id for node in self.session.split().verbatim}
                if on
                else self._path_ids_without(())
            )
            if not self._edit_allows_leave(keeping=shown):
                self.view_toggle.set_mode(self._storyteller_view)
                self.storyteller_view_action.setChecked(self._storyteller_view)
                return
        self._storyteller_view = on
        self.view_toggle.set_mode(on)
        self.storyteller_view_action.setChecked(on)
        if not self._busy:
            self.reload_transcript()

    def set_show_dice_rolls(self, on: bool) -> None:
        if self.config.show_dice_rolls == on:
            return
        self.config.show_dice_rolls = on
        self._save_config()
        if not self._busy:
            self.reload_transcript()

    def _page_covers(self) -> bool:
        """Your characters or the cast board has the whole window: the story's
        own bars and banners wait under it, worked out again from the story
        when it closes (window_collection.py, window_board.py)."""
        return self.collection_shown() or self.lorebooks_shown() or self.board_shown()

    def refresh_branch_bar(self) -> None:
        if self.session is None:
            self.branch_bar.set_branches([])
            self.branch_bar.hide()
            return
        listed = self.session.branch_list()
        pending = self.session.pending_branch
        self.branch_bar.set_branches(
            listed, self._branch_openings(), pending=pending[1] if pending else None
        )
        # Only once there is more than one line to read (Oct 18 2026): "Branch:
        # Main, the only one" and a diagram of one lane said nothing to a new
        # player. ⋯ → New branch from here… makes the second.
        self.branch_bar.setVisible((len(listed) > 1 or bool(pending)) and not self._page_covers())

    def _branch_openings(self) -> dict[str | None, str]:
        """How each branch begins: its first message's opening words."""
        if self.session is None:
            return {}
        by_id = {node.id: node for node in self.session.nodes}
        found: dict[str | None, str] = {}
        for branch in self.session.branch_list():
            first = branch.start_id
            if first is None and branch.end_id in by_id:
                first = path_to(self.session.nodes, branch.end_id)[0].id
            if first in by_id:
                found[branch.start_id] = opening_words(by_id[first].content)
        return found

    # --- branches (§2.2, §10) ------------------------------------------------

    def _after_navigation(self, focus_id: str | None = None) -> None:
        self.reload_transcript()
        # The scene lives on the passages, so another branch has its own.
        self._refresh_scene_panel()
        self._refresh_composer()
        self.refresh_summaries()
        self._reassemble_inspector()
        self._update_controls()
        if focus_id:
            QTimer.singleShot(0, self, lambda: self.transcript.scroll_to_node(focus_id))

    def _switch_variant(self, node_id: str, delta: int) -> None:
        """‹ › on a passage: the other take stands in its place, and the story
        after it stays (a take is never a branch)."""
        if self.session is None or self._busy:
            return
        ids = [take.id for take in self.session.takes(node_id)]
        target = ids.index(node_id) + delta
        if not 0 <= target < len(ids):
            return
        # The take showing goes from the story; what followed it stays.
        if not self._edit_allows_leave(keeping=self._path_ids_without([node_id])):
            return
        try:
            stale = self.session.switch_take(node_id, delta)
        except ValueError as exc:
            self.statusBar().showMessage(str(exc), 8000)
            return
        self._after_navigation(ids[target])
        if stale:
            self.statusBar().showMessage(
                "The chapter covering this passage is out of date: rebuild it from the banner.",
                8000,
            )

    # --- branches: named lines, made by rewriting (engine/branches.py) -------

    # --- the story map --------------------------------------------------------

    def map_shown(self) -> bool:
        return self.centre_stack.currentWidget() is self.story_map

    def show_map(self, on: bool) -> None:
        """Every branch on one diagram, in the transcript's place."""
        on = bool(on and self.session is not None and not self.session.in_private)
        if not on and (self.collection_shown() or self.lorebooks_shown()):
            return  # the page has the window; the map isn't there to leave
        if on:
            self.show_collection(False)
            self.show_lorebooks(False)
        leaving = not on and self.map_shown()
        self.centre_stack.setCurrentWidget(self.story_map if on else self.transcript)
        self.composer.setVisible(not on)
        self.view_toggle.setEnabled(not on)
        if self.branch_bar.map_button.isChecked() != on:
            self.branch_bar.map_button.blockSignals(True)
            self.branch_bar.map_button.setChecked(on)
            self.branch_bar.map_button.blockSignals(False)
        if on:
            self._map_focus = None
            self.refresh_map()
            self.story_map.view.setFocus()
        elif leaving:
            focus, self._map_focus = self._map_focus, None
            if focus:
                QTimer.singleShot(0, self, lambda: self.transcript.scroll_to_node(focus))

    def refresh_map(self, *, keep_view: bool = False) -> None:
        if self.session is None:
            self.story_map.set_lanes([], here=None, text_of=lambda _i: "", openings={})
            return
        by_id = {node.id: node for node in self.session.nodes}
        lanes = self.session.story_map()
        self.story_map.set_lanes(
            lanes,
            here=len(self.session.full_path()) or None,
            text_of=lambda node_id: by_id[node_id].content if node_id in by_id else "",
            openings=self._branch_openings(),
            keep_view=keep_view,
        )

    def _select_from_map(self, start_id: str | None, node_id: str | None) -> None:
        """A click on the map: the story moves to that branch (its end), and
        the map stays, redrawn with it as the one being read. The message
        clicked is where the story opens when the map closes."""
        if self.session is None or self._busy:
            return
        current = self.session.current_branch()
        if current is None or current.start_id != start_id:
            self._switch_branch(start_id)
            self.refresh_map(keep_view=True)
        self._map_focus = node_id

    def _open_from_map(self, start_id: str | None, node_id: str | None) -> None:
        """A double-click on the map: that branch, and the story, scrolled to
        the message (or its end, from its name)."""
        if self.session is None or self._busy:
            return
        self._select_from_map(start_id, node_id)
        self.show_map(False)

    def _edit_allows_leave(
        self, *, keeping: Collection[str] = (), discard: bool = True, leaving: bool = False
    ) -> bool:
        """Messages' edits open and changed: asked about before the story goes
        or moves on (they were dropped without a word), every one of them (it
        asked about the first only). `keeping`: the messages still shown
        after the rebuild that follows, whose editors it opens again with
        what was typed (transcript `_reopen`): only the others are asked
        about. On Discard they are closed, unless `discard` is False: closing
        the window asks every question before it lets go of anything.
        `leaving`: the story itself goes, and with it a chapter's edit on
        Story so far not yet saved (the panel keeps one through anything
        else), asked about in the same question."""
        changed = self._edits_lost(keeping)
        chapter = leaving and self.summaries_panel.unsaved_edit()
        if not changed and not chapter:
            return True
        word = self.summaries_panel.chapter_word
        if chapter and changed:
            title = "Discard your edits?"
            messages = f"{len(changed)} message{'s' if len(changed) != 1 else ''}"
            text = (
                f"{messages} and a {word} on Story so far you were editing haven't been "
                "saved. Discard them?"
            )
        elif chapter:
            title = "Discard your edit?"
            text = f"A {word} you were editing on Story so far hasn't been saved. Discard the edit?"
        elif len(changed) == 1:
            title = "Discard your edit?"
            text = "A message you were editing hasn't been saved. Discard the edit?"
        else:
            title = "Discard your edits?"
            text = f"{len(changed)} messages you were editing haven't been saved. Discard them?"
        answer = QMessageBox.question(
            self, title, text, QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Cancel
        )
        if answer != QMessageBox.Discard:
            return False
        if discard:
            self._discard_edits(keeping, leaving=leaving)
        return True

    def _edits_lost(self, keeping: Collection[str] = ()) -> list[MessageWidget]:
        return [
            widget
            for widget in self.transcript.open_editors()
            if widget.edit_changed() and widget.node_id not in keeping
        ]

    def _discard_edits(self, keeping: Collection[str] = (), *, leaving: bool = False) -> None:
        """The changed edits the author agreed to lose (`_edit_allows_leave`)."""
        for widget in self._edits_lost(keeping):
            widget.cancel_edit()
        if leaving:
            self.summaries_panel.drop_edit()

    def _path_ids_without(self, node_ids: Collection[str]) -> set[str]:
        """The messages the transcript will still show once `node_ids` go."""
        if self.session is None:
            return set()
        return {node.id for node in self.session.full_path()} - set(node_ids)

    def _switch_branch(self, start_id: str | None) -> None:
        if self.session is None or self._busy or self.session.in_private:
            return
        if not self._edit_allows_leave():
            return
        leaf = self.session.switch_branch(start_id)
        self._after_navigation(leaf.id)
        current = self.session.current_branch()
        if current is not None:
            self.statusBar().showMessage(f"Now reading branch “{current.name}”", 5000)

    def _rename_branch(self, start_id: str | None) -> None:
        if self.session is None or self._busy:
            return
        branch = next((b for b in self.session.branch_list() if b.start_id == start_id), None)
        if branch is None:
            return
        name, ok = QInputDialog.getText(self, "Rename branch", "Name:", text=branch.name)
        if not ok or not name.strip():
            return
        given = self.session.rename_branch(start_id, name)
        self.refresh_branch_bar()
        if given != " ".join(name.split()):
            self.statusBar().showMessage(
                f"Another branch is already called that: named it “{given}”", 8000
            )
        place = self.transcript.place_of()
        self.reload_transcript()
        self.transcript.keep_place(place)
        if self.map_shown():
            self.refresh_map(keep_view=True)

    def _delete_branch(self, start_id: str | None) -> None:
        if self.session is None or self._busy or start_id is None:
            return
        branch = next((b for b in self.session.branch_list() if b.start_id == start_id), None)
        if branch is None or branch.is_main:
            return
        doomed = self.session.deletion_for(start_id)
        inside = [b.name for b in self.session.branch_list() if b.parent_start_id == start_id]
        count = len(doomed.node_ids)
        messages = "its one message" if count == 1 else f"its {count} messages"
        answer = QMessageBox.question(
            self,
            "Delete branch",
            f"Delete the branch “{branch.name}”: {messages}"
            + (f", and the branches made from it ({', '.join(inside)})" if inside else "")
            + "? Pictures are kept. This can't be undone.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        if not self._edit_allows_leave(keeping=self._path_ids_without(doomed.node_ids)):
            return
        self.session.delete_branch(start_id)
        self._after_navigation(self.session.story.active_leaf_id)
        if self.map_shown():
            self.refresh_map(keep_view=True)
        self.statusBar().showMessage(f"Deleted the branch “{branch.name}”", 6000)

    def _default_branch_name(self) -> str:
        return next_branch_name(self.session.branch_list()) if self.session is not None else ""

    def _rewrite_from(
        self, node_id: str, text: str, name: str = "", ooc: str | None = None
    ) -> None:
        """⋯ → New branch from here…: the message, changed or not, as the
        start of a new branch, under the name given (blank: "Branch N"). A
        turn is answered at once; a passage is the author's, and waits.
        `ooc`: the turn's OOC note as edited ("" for none); None keeps the
        original's. Refused, the editor (closed as Save was pressed) opens
        again with what was typed, and the reason is said: the text used to
        go with it, and a private scene's message raised in the slot."""
        if self.session is None or self._busy:
            return
        node = next((n for n in self.session.nodes if n.id == node_id), None)
        if node is None:
            return
        if not text.strip():
            # It closed and did nothing, without a word (the editor's Save is
            # off while it is blank; Enter in the name field came here).
            self._edit_again(node_id, text, name, ooc, EMPTY_EDIT)
            return
        if not may_branch(node.meta.private_span, self._open_scene()):
            self._edit_again(
                node_id,
                text,
                name,
                ooc,
                self._say(
                    "End the private scene to start a branch."
                    if self.session.in_private
                    else "A private scene's messages can't start a branch: only the private "
                    "model ever saw them."
                ),
            )
            return
        if node.kind == "user" and self.config.active_provider() is None and not self.use_mock:
            QMessageBox.information(
                self,
                "No endpoint set up",
                "Set a base URL, API key and model in Settings first.",
            )
            self._edit_again(node_id, text, name, ooc)
            return
        typed_name = name
        before = path_to(self.session.nodes, node_id)[:-1]
        # The new branch shows the story up to the message: an edit open after
        # it is asked about first.
        if not self._edit_allows_leave(keeping={n.id for n in before}):
            self._edit_again(node_id, text, typed_name, ooc)
            return
        current = self.session.current_branch()
        listed = self.session.branch_list()
        name = " ".join(name.split())
        name = unique_branch_name(name, listed) if name else next_branch_name(listed)
        told = (
            f"Started the branch “{name}” at message {len(before) + 1} (rename it from "
            f"the branch bar). “{current.name if current else 'The story'}” is kept."
        )
        if node.kind != "user":
            try:
                list(self.session.rewrite_from(node_id, text, name=name))
            except ValueError as exc:
                self._edit_again(node_id, text, typed_name, ooc, f"No new branch: {exc}.")
                return
            self._after_navigation(self.session.story.active_leaf_id)
            self.statusBar().showMessage(told, 10000)
            return
        self.session.forget_review_undo()
        self.session.provider = self._current_provider()
        # The story as it stood before the message, then the rewritten turn,
        # with its answer streaming in below.
        self._show_nodes(before)
        label = speaker_label_for(node.speaker_id, self.session.cast)
        shown_ooc = (ooc.strip() or None) if ooc is not None else node.ooc
        if self.in_chat:
            shown_ooc = None  # a chat sends no notes, and shows none
        self.transcript.add_message(label, text, kind_for(node.speaker_id), shown_ooc)
        self.statusBar().showMessage(told, 10000)
        self._start(lambda: self.session.rewrite_from(node_id, text, name=name, ooc=ooc))

    def _edit_again(
        self, node_id: str, text: str, name: str, ooc: str | None, reason: str = ""
    ) -> None:
        """A new branch refused: its editor open again with what was typed."""
        widget = self.transcript.message_widget(node_id)
        if widget is not None:
            widget.edit_again(text, ooc, name, rewrite=True)
        if reason:
            self.statusBar().showMessage(reason, 10000)

    def _scroll_to_node(self, node_id: str) -> None:
        if self._busy and self._streaming_job:
            # A jump far back rebuilds the transcript's window, under the
            # passage being written.
            self.statusBar().showMessage(
                "The story can go to a chapter once the passage is in.", 6000
            )
            return
        self.transcript.scroll_to_node(node_id)

    # --- export, import, usage (§9, §8.3) ------------------------------------

    def export_story_archive(self) -> None:
        if self.session is None:
            return
        self._flush_edits()
        files = self.session.backup_files()
        video_bytes = sum(len(data) for name, data in files.items() if is_video_file(name))
        if video_bytes:
            # Videos are megabytes each, and base64 in a backup a third more.
            box = QMessageBox(self)
            box.setWindowTitle("Videos in the backup")
            box.setText(
                f"This story's videos come to {video_bytes / 1_000_000:.1f} MB. Put them in "
                "the backup, or leave them out? Left out, the backup keeps everything else, "
                "pictures included, and the videos stay here."
            )
            keep = box.addButton("With videos", QMessageBox.AcceptRole)
            leave = box.addButton("Leave videos out", QMessageBox.AcceptRole)
            box.addButton(QMessageBox.Cancel)
            box.exec()
            if box.clickedButton() is leave:
                files = without_videos(files)
            elif box.clickedButton() is not keep:
                return
        path = self._save_path("Export story backup", ARCHIVE_SUFFIX, "SealedLore backups")
        if not path:
            return
        try:
            # From memory for a chat kept there: its log and its pictures.
            bundle, log = self.session.bundle_to_save(), self._story_log_read()
            if user_files.remote(path):
                self._write_archive_to_share(Path(path), bundle, log, files)
            else:
                write_archive(path, bundle, log, files)
        except user_files.Cancelled:
            self.statusBar().showMessage("The story backup wasn't written", 6000)
            return
        except OSError as exc:
            self._warn_plain("Could not write the story backup", f"{path}: {exc.strerror or exc}")
            return
        self.statusBar().showMessage(f"Story backup written to {path}", 6000)

    def _write_archive_to_share(self, path: Path, bundle, log, files) -> None:  # noqa: ANN001
        """A story backup for a folder on a network share: written there a
        piece at a time by a Python of its own, off the window's thread
        (gui/user_files.py), so a share that has gone can't freeze it; never
        a copy anywhere else first (a chat kept in memory only keeps nothing
        on this computer). The story as it is now: the window may go on
        while it is written."""
        bundle = bundle.model_copy(deep=True)
        log = list(log)
        user_files.off_the_window(
            f"Writing {path.name} to the network share…",
            lambda cancel: write_archive(
                path, bundle, log, files, opened=lambda p: disk.writing(p, cancel=cancel)
            ),
            parent=self,
            lasting=True,
        )

    @user_files.stops_on_cancel
    def _import_archive(self, path: Path, *, raw: bytes | None = None) -> None:
        """A story backup into a new story; `raw`, its bytes read already."""

        def read() -> tuple[StoryBundle, list[dict]]:
            found, log = read_archive(path) if raw is None else read_archive(path, raw)
            found.notices += self._cleaned_of_hidden_data(found)
            return found, log

        try:
            # Read off the window's thread when it is on a network share.
            if raw is None and user_files.remote(path):
                raw = user_files.read_bytes(path, parent=self)
        except user_files.Cancelled:
            return
        except OSError as exc:
            self._warn_plain("Could not import the story backup", f"{path}: {exc}")
            return
        try:
            # Off the window's thread, its clips and pictures cleaned there.
            bundle, api_log = user_files.read_in(path, read, parent=self._dialog_parent())
            if bundle.story.chat and bundle.story.chat_keep == "memory":
                # Exported from a chat kept in memory only: back into memory,
                # with nothing written, or saved as an ordinary chat.
                where = self._ask_memory_import(bundle.story.title)
                if where is None or not self._leave_for_new():
                    return
                if where == "memory":
                    files, bundle.pending_files = bundle.pending_files, {}
                    self.open_memory_chat(bundle, files=files, log=api_log)
                    said = " ".join(
                        [f"Opened {bundle.story.title} in memory only.", *bundle.notices]
                    )
                    self.statusBar().showMessage(said, 20000 if bundle.notices else 6000)
                    return
            elif not self._leave_for_new():
                return
            bundle = restore_archive(bundle, api_log, root=self.root)
        except ArchiveError as exc:
            self._warn_plain("Could not import the story backup", str(exc))
            return
        except OSError as exc:
            self._warn_plain("Could not import the story backup", f"{path}: {exc.strerror or exc}")
            return
        self.stories.refresh(selected_id=bundle.story.id)
        self.open_story(bundle.story.id)
        said = " ".join([f"Imported {bundle.story.title}.", *bundle.notices])
        self.statusBar().showMessage(said, 20000 if bundle.notices else 6000)

    def _ask_memory_import(self, title: str) -> str | None:
        """ "memory", "disk", or None to cancel: where a memory-only chat's
        backup comes back."""
        box = QMessageBox(self)
        box.setWindowTitle("A chat kept in memory only")
        box.setText(
            f"“{title}” was a chat kept in memory only. Open it in memory again (nothing "
            "is written, and closing it loses it), or save it as an ordinary chat?"
        )
        memory = box.addButton("Open in memory only", QMessageBox.AcceptRole)
        disk = box.addButton("Save as a normal chat", QMessageBox.AcceptRole)
        box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(memory)
        box.exec()
        clicked = box.clickedButton()
        return "memory" if clicked is memory else "disk" if clicked is disk else None

    def export_markdown(self, *, chapter_only: bool) -> None:
        if self.session is None:
            return
        story = self.session.story
        nodes = list(self.session.split().verbatim) if chapter_only else self.session.path()
        if not nodes:
            self.statusBar().showMessage("Nothing to export yet", 4000)
            return
        path = self._save_path("Export as Markdown", ".md", "Markdown")
        if not path:
            return
        subtitle = (f"The current {'part' if story.chat else 'chapter'}") if chapter_only else None
        text = render_markdown(
            story.title,
            nodes,
            self.session.cast,
            subtitle=subtitle,
            user_name=markdown_user_name(story, self.session.cast),
        )
        try:
            # Whole or not at all (a disk that filled part-way left half of it
            # over a good one), with the lines this system's own text files
            # end with. On a network share off the window's thread, and never
            # a copy here first (a chat kept in memory only).
            user_files.write_bytes(path, utf8(text.replace("\n", os.linesep)), parent=self)
        except user_files.Cancelled:
            self.statusBar().showMessage("Nothing was exported", 6000)
            return
        except OSError as exc:
            self._warn_plain("Could not export", f"{path}: {exc.strerror or exc}")
            return
        self.statusBar().showMessage(f"Exported {len(nodes)} messages to {path}", 6000)

    def _save_path(self, title: str, suffix: str, label: str) -> Path | None:
        assert self.session is not None
        name = self.session.story.title
        safe = "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in name).strip()
        return user_files.where_to_save(
            self,
            title,
            str(Path.home() / f"{safe or 'story'}{suffix}"),
            f"{label} (*{suffix})",
            endings=(f".{suffix.rpartition('.')[2]}",),
            ending=suffix,
        )

    def _story_log(self) -> list[dict]:
        """The open story's API log: from disk, or a memory-only chat's own."""
        if self.session is not None and self.session.memory_only:
            return list(self.session.memory_log)
        return read_api_log(self.session.story.id, root=self.root)

    def _story_log_read(self) -> Iterable[dict]:
        """`_story_log`, read from disk a record at a time as it is used, for
        what writes it out (a story backup): never held whole."""
        if self.session is not None and self.session.memory_only:
            return list(self.session.memory_log)
        return iter_api_log(self.session.story.id, root=self.root)

    def show_usage(self) -> None:
        if self.session is None:
            return
        report = usage_report(
            self._story_log(),
            self.config.model_prices,
            cache_ttl=self.config.cache_ttl,
        )
        dialog = UsageDialog(self.session.story.title, report, self)
        dialog.exec()
        dialog.deleteLater()

    def _usage_from_status(self) -> None:
        """A click on the spend readout: Story → Usage and cost…, when the
        menu offers it (a story open, nothing running)."""
        if self.usage_action.isEnabled():
            self.show_usage()
        elif self.session is not None:
            self.statusBar().showMessage("Usage and cost opens once the current job is done.", 4000)

    def _refresh_story_cost(self) -> None:
        if self.session is None:
            return
        story_id = self.session.story.id
        if self.session.memory_only:
            total = usage_report(
                self.session.memory_log, self.config.model_prices, cache_ttl=self.config.cache_ttl
            ).total
            self.status_strip.set_story_cost(
                total.cost, total.unpriced, total.calls, total.estimated
            )
            return
        cached_id, offset, entries = self._log_cache
        if cached_id != story_id:
            offset, entries = 0, []
        new, start, end = read_api_log_since(story_id, offset, root=self.root, keep=usage_fields)
        if start != offset:  # the file was replaced: start over
            entries = []
        entries = entries + new
        self._log_cache = (story_id, end, entries)
        total = usage_report(
            entries, self.config.model_prices, cache_ttl=self.config.cache_ttl
        ).total
        self.status_strip.set_story_cost(total.cost, total.unpriced, total.calls, total.estimated)

    # --- provider ----------------------------------------------------------

    def _current_provider(self) -> ChatProvider:
        """The provider for this session, built once and reused.

        Rebuilt only when the settings change: each endpoint's client opens
        its own httpx client, so building one per turn would leak a
        connection pool every turn. One provider routes every request to
        the endpoint its model names (providers/endpoints.py); an
        end-to-end encrypted chat's sealing client is made there too.
        """
        if self._provider is None:
            self._provider = self._build_provider()
        return self._provider

    def _build_provider(self) -> ChatProvider:
        if self.use_mock:
            return MockChatProvider()
        if self.config.active_provider() is None:
            # Never the mock by accident: a job started without an endpoint
            # fails with the reason instead of saving canned text as story.
            return UnconfiguredProvider()
        return make_session_provider(self.config)

    def _current_embeddings(self) -> EmbeddingBackend | None:
        """The embeddings client, built once. None means keyword retrieval (§7)."""
        if self._embeddings is None:
            settings = self.config.embeddings()
            if settings is not None:
                self._embeddings = make_embeddings(settings, self.root)
        return self._embeddings

    def _discard_provider(self) -> None:
        provider, self._provider = self._provider, None
        close = getattr(provider, "close", None)
        if close is not None:
            close()

        embeddings, self._embeddings = self._embeddings, None
        close_embeddings = getattr(embeddings, "close", None)
        if close_embeddings is not None:
            close_embeddings()

    def _current_turn(self, text: str) -> TurnRequest:
        assert self.session is not None
        if self.in_chat:
            return self._chat_turn(text)
        return TurnRequest(
            speaker_id=self.composer.speaker_id(),
            user_text=text,
            controlled_character_id=self.composer.held_character_id(),
            ooc=self.composer.ooc_text(),
            npc_scope=self.composer.npc_scope(),
            npc_scope_ids=self.composer.npc_scope_ids(),
            agency_mode=self.composer.agency_mode(),
            response_style=self.composer.response_style(),
            dice_domain=self.composer.dice_domain(),
            difficulty=self.composer.difficulty_level(),
        )

    def _current_shape(self) -> TurnShape | None:
        """The composer's per-turn controls, for a retake that follows them.
        A chat has none: a retake is the same message again."""
        if self.in_chat:
            return None
        return TurnShape(
            response_style=self.composer.response_style(),
            agency_mode=self.composer.agency_mode(),
            npc_scope=self.composer.npc_scope(),
            npc_scope_ids=self.composer.npc_scope_ids(),
            difficulty=self.composer.difficulty_level(),
            dice_domain=self.composer.dice_domain(),
        )

    def _shape_summary(self) -> str:
        """What a retake is about to change to, named in the status bar."""
        if self.in_chat:
            return "Regenerating"  # a chat's retake is the same message again
        length = self.composer.length.currentText().removesuffix(DEFAULT_SUFFIX)
        outcome = self.composer.agency.currentText().removesuffix(DEFAULT_SUFFIX)
        return f"Regenerating — {length}, {outcome}"

    # --- generation --------------------------------------------------------

    def send_turn(self) -> None:
        # Ctrl+Enter in a message's editor saves that edit: it used to send the
        # composer's draft as a turn, the edit left open above it.
        editing = self.transcript.open_editor(focused=True)
        if editing is not None:
            editing.commit_edit()
            return
        if self.session is None or (self._busy and not self._can_queue()):
            return
        if self._page_covers() or self.map_shown():
            # Ctrl+Enter typed in a card's field: the story's box isn't there.
            # Nor under the Branches diagram, which put the composer away: its
            # draft went out unseen, and the passage streamed under the map.
            return
        text = self.composer.text()
        if not text or not self._tee_allows_send():
            return
        if self.config.active_provider() is None and not self.use_mock:
            QMessageBox.information(
                self,
                "No endpoint set up",
                "Set a base URL, API key and model in Settings first.",
            )
            return

        if self.composer.is_question():
            self._submit_ask(text)
            return
        # Built now, from the composer as the author set it; if it has to wait
        # for the background reads, it goes as it was sent.
        self._submit_turn(text, self._current_turn(text))

    def _submit_ask(self, text: str, *, origin: str = "desktop") -> None:
        """A Question, now or once the background reads finish. The caller
        has checked it may be sent."""

        def ask() -> None:
            self.session.provider = self._current_provider()
            self._phone_turn_sent("Question", text, "question", origin)
            sent = _Sent(text, None, origin, self.session.story.active_leaf_id, question=True)
            self._start(lambda: self.session.ask(text), question=text, sent=sent)

        self._queue_or_run(ask, text, None, origin=origin)

    def _submit_turn(self, text: str, turn: TurnRequest, *, origin: str = "desktop") -> None:
        """A turn, now or once the background reads finish. The caller has
        checked it may be sent; `origin` says whose it is ("desktop", or
        a phone's, naming the phone: `window_phone.phone_origin`; such a turn
        leaves the composer alone)."""
        label = speaker_label_for(turn.speaker_id, self.session.cast)

        def send() -> None:
            # A turn written under the new settings is the story moving on; the
            # review's snapshot no longer describes the settings as they stand.
            self.session.forget_review_undo()
            self.session.provider = self._current_provider()
            # Written at the newest message, wherever the reader was.
            self.transcript.ensure_at_latest()
            self.transcript.add_message(label, text, kind_for(turn.speaker_id), turn.ooc)
            self._phone_turn_sent(label, text, kind_for(turn.speaker_id), origin)
            sent = _Sent(text, turn.ooc, origin, self.session.story.active_leaf_id)
            self._start(lambda: self.session.send(turn), sent=sent)

        self._queue_or_run(
            send, text, turn.ooc, shown=(label, kind_for(turn.speaker_id)), origin=origin
        )

    def _can_queue(self) -> bool:
        return (
            self._busy and self._background and self._queued is None and not self._close_when_idle
        )

    def _queue_or_run(
        self,
        run: Callable[[], None],
        text: str,
        ooc: str | None,
        *,
        shown: tuple[str, str] | None = None,
        origin: str = "desktop",
    ) -> None:
        """Send now, or, while the last turn's background reads run, once they finish.

        The reads are the worker's; the author's next turn can't start until
        they are done, but there is no reason to stop them writing it. A
        phone's turn leaves the composer as it is: the author may be writing
        there.
        """
        if origin == "desktop":
            self.composer.clear_turn()
        if not self._busy:
            run()
            return
        self._queued = run
        self._queued_text = (text, ooc)
        self._queued_origin = origin
        if shown is not None:
            self.transcript.add_message(shown[0], text, shown[1], ooc)
        self.statusBar().showMessage(
            "Queued: your turn goes as soon as the background reads finish", 8000
        )
        self._update_controls()

    def _on_passage_done(self) -> None:
        """The passage is in: the composer opens while the reads run."""
        self._background = True
        self._update_controls()
        # Back in the box only if the author wasn't busy elsewhere: the find
        # bar, a message's editor or a full-window page keep the keyboard.
        if not (self._page_covers() or self.map_shown()):
            self.composer.take_focus_back(also=self.transcript)

    def _run_queued(self) -> None:
        if self._asked_to_close:
            # Asked whether to close and lose it: sent behind the question,
            # "Close and lose it" lost nothing, and it was paid for and saved.
            return
        run, self._queued, self._queued_text = self._queued, None, None
        self._queued_origin = "desktop"
        if run is not None and self.session is not None and not self._busy:
            run()

    def _drop_queued(self) -> None:
        """Stopped before it could go: the turn goes back where it was written
        to send again, the composer or the phone."""
        if self._queued_text is not None:
            text, ooc = self._queued_text
            if self._queued_origin == "desktop":
                self.composer.input.setPlainText(text)
                if ooc:
                    self.composer.ooc.setPlainText(ooc)
            else:
                self.queued_turn_returned.emit(self._queued_origin, text)
        self._queued = None
        self._queued_text = None
        self._queued_origin = "desktop"

    def regenerate(self, shape: TurnShape | None = None, *, note: str | None = None) -> None:
        """Another take of the latest passage. `shape` is the phone's; the
        desktop's is the composer's, read here. `note`: the author's words
        for this take alone (⋯ → Regenerate with a note…)."""
        if self.session is None or self._busy:
            return
        path = self.session.full_path()
        if not path or not self._tee_allows_send():
            return
        if (refusal := self._retake_refusal(path)) is not None:
            self.statusBar().showMessage(refusal, 8000)
            return
        self.session.provider = self._current_provider()
        # The composer's controls are what the author has in front of them, so
        # a retake follows them: "make it longer" then Regenerate used to come
        # back at exactly the old length.
        if shape is None:
            shape = self._current_shape()
            self.statusBar().showMessage(self._shape_summary(), 6000)
        self._start(lambda: self.session.regenerate(shape=shape, note=note))

    def reroll(self, node_id: str = "", shape: TurnShape | None = None) -> None:
        """Roll again for the latest dice turn: a new sibling take, new outcome."""
        if self.session is None or self._busy:
            return
        path = self.session.full_path()
        if not path or (node_id and path[-1].id != node_id):
            return
        if (refusal := self._retake_refusal(path)) is not None:
            self.statusBar().showMessage(refusal, 8000)
            return
        self.session.provider = self._current_provider()
        if shape is None:
            shape = self._current_shape()
        self._start(lambda: self.session.regenerate(reroll=True, shape=shape))

    def continue_passage(self, shape: TurnShape | None = None) -> None:
        """More of the latest passage, written into it. The composer's Length
        says how much (`shape` is the phone's); nothing else about the turn
        changes."""
        if self.session is None or self._busy:
            return
        if not self.session.can_continue() or not self._tee_allows_send():
            return
        self.session.provider = self._current_provider()
        words = "Continuing"
        if shape is None:
            shape = self._current_shape()
            if not self.in_chat:
                length = self.composer.length.currentText().removesuffix(DEFAULT_SUFFIX)
                words = f"Continuing — {length}"
        self.statusBar().showMessage(words, 6000)
        passage = self.session.full_path()[-1]
        self._start(lambda: self.session.continue_passage(shape), continuing=passage.id)

    def _continue_node(self, node_id: str) -> None:
        """⋯ → Continue this passage, offered on the latest passage only."""
        if self.session is None or self._busy:
            return
        path = self.session.full_path()
        if path and path[-1].id == node_id:
            self.continue_passage()

    def _retake_actions(self, story_menu) -> None:
        """Regenerate and Continue from the keyboard and the Story menu, in a
        chat too: SillyTavern's players reach for keys, and Ctrl+Enter is
        Send here. Ctrl+R and Ctrl+Shift+Enter: no shortcut of the window's,
        no standard key on Linux or Windows, and no text box's own key."""
        story_menu.addSeparator()
        regenerate, carry_on = RETAKE_WORDS[False]
        regenerate_key, continue_key = RETAKE_KEYS
        self.regenerate_action = _KeyedAction(regenerate, self)
        self.regenerate_action.setShortcut(QKeySequence(regenerate_key))
        self.regenerate_action.triggered.connect(
            lambda _checked=False: self._retake_from(self.regenerate_action, self.regenerate)
        )
        story_menu.addAction(self.regenerate_action)
        self.continue_action = _KeyedAction(carry_on, self)
        # Enter and Return both, as Send has them; Enter first, as the menu
        # shows it: the key's name on the keyboard and in the manual.
        self.continue_action.setShortcuts(
            [QKeySequence(continue_key), QKeySequence("Ctrl+Shift+Return")]
        )
        self.continue_action.triggered.connect(
            lambda _checked=False: self._retake_from(self.continue_action, self.continue_passage)
        )
        story_menu.addAction(self.continue_action)

    def _sync_retake_actions(self) -> None:
        """On exactly when the composer's Regenerate and Continue are, and
        worded for a chat's replies in a chat."""
        chat = self.in_chat
        for action, button, words, tip in zip(
            (self.regenerate_action, self.continue_action),
            (self.composer.regenerate_button, self.composer.continue_button),
            RETAKE_WORDS[chat],
            RETAKE_TIPS[chat],
            strict=True,
        ):
            action.setEnabled(button.isEnabled())
            action.setText(words)
            action.setStatusTip(tip)

    def _retake_from(self, action: _KeyedAction, act: Callable[[], None]) -> None:
        """What the composer's button does, through the same code. Its key
        typed in a message's editor is the editor's (Ctrl+Enter there saves
        the edit, `send_turn`), and under Your characters or the cast board,
        whose fields have the keyboard, it does nothing, as Ctrl+Enter does
        nothing there; the menu's entry acts wherever it is chosen. The story
        comes back first wherever it was put away, so the take is written
        where it can be watched, and stopped."""
        if action.by_key and (
            self._page_covers() or self.transcript.open_editor(focused=True) is not None
        ):
            return
        if self.collection_shown():
            self.show_collection(False)
        if self.lorebooks_shown():
            self.show_lorebooks(False)
        if self.board_shown():
            self.show_cast_board(False)
        if self.map_shown():
            # The take is at the end, not at the message last clicked on the map.
            self._map_focus = None
            self.show_map(False)
        act()

    def _regenerate_node(
        self, node_id: str, shape: TurnShape | None = None, *, note: str | None = None
    ) -> None:
        """Another take of any passage; the old one stays as a sibling (§2.2).
        `note`: the author's words for this take alone."""
        if self.session is None or self._busy:
            return
        path = self.session.full_path()
        if path and path[-1].id == node_id:
            self.regenerate(shape, note=note)
            return
        if (refusal := self._retake_refusal(path_to(self.session.nodes, node_id))) is not None:
            self.statusBar().showMessage(refusal, 8000)
            return
        # Show the story as it stood before that passage while the new take
        # streams in, so it doesn't appear below the later messages: an edit
        # open on one of those is asked about first.
        before = path_to(self.session.nodes, node_id)[:-1]
        if not self._edit_allows_leave(keeping={node.id for node in before}):
            return
        self.session.provider = self._current_provider()
        self._show_nodes(before)
        if shape is None:
            shape = self._current_shape()
            self.statusBar().showMessage(self._shape_summary(), 6000)
        self._focus_after_job = before[-1].id if before else None
        self._start(lambda: self.session.regenerate(node_id, shape=shape, note=note))

    def _take_back(self, node_id: str) -> None:
        """Return an author turn to the composer, and remove it and what followed.

        The manual version of this is copying the text out, deleting the turn
        and its reply, and pasting it back — which is what the author was doing
        to change a setting and send the same turn again.
        """
        if self.session is None or self._busy or self._refuse_outside_scene(node_id):
            return
        node = next((n for n in self.session.nodes if n.id == node_id), None)
        if node is None or node.kind != "user":
            return
        if not may_retake(node.meta.private_span, self._open_scene()):
            # A scene that has ended: back in the box, its words went to the
            # story's model with the next Send, and the scene and its approved
            # summary were deleted on the way (the leak rule).
            self._warn_plain(
                self._say("Not from a private scene that has ended"),
                self._say(
                    "A private scene's messages stay as they are once it has ended: taken "
                    "back, its words would be in the box to send to the story's model, "
                    "which only ever had its summary."
                ),
            )
            return
        try:
            deletion = self.session.deletion_for(node_id)
        except KeyError:
            return

        after = deletion.on_path - 1
        chat = self.in_chat
        details = [
            "The message comes back in the composer, ready to edit and send."
            if chat
            else "The turn comes back in the composer with its settings, ready to edit and send."
        ]
        if after:
            details.append(f"{after} message(s) after it will be removed.")
        if deletion.other_branches:
            details.append(f"{deletion.other_branches} other take(s) below it will go too.")
        if deletion.summaries:
            details.append(
                "The summary covering it will be removed; the messages it covered go back "
                "to the model word for word."
                if chat
                else "The chapter summary covering it will be removed; the prose it "
                "covered goes back to the model word for word."
            )
        if self.composer.text().strip():
            # It takes the box's place: what is typed there now would be lost.
            details.append(
                "What you are writing in the box now is replaced by it (copy it first to keep it)."
            )
        details.append("This can't be undone.")

        word = "message" if chat else "turn"
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle(f"Take back this {word}")
        box.setText(f"Take this {word} back to the composer?")
        box.setInformativeText("\n\n".join(details))
        take_back = box.addButton("Take back", QMessageBox.AcceptRole)
        cancel = box.addButton(QMessageBox.Cancel)
        # Enter on a box that says "This can't be undone" must not do it.
        box.setDefaultButton(cancel)
        box.exec()
        if box.clickedButton() is not take_back:
            return
        # An edit open on what goes with it is asked about; the rest stay open.
        if not self._edit_allows_leave(keeping=self._path_ids_without(deletion.node_ids)):
            return
        self._return_turn(node)
        self.reload_transcript()
        self.refresh_panels()
        self.refresh_summaries()
        self._reassemble_inspector()
        self._update_controls()
        self.statusBar().showMessage(
            f"{'Message' if chat else 'Turn'} taken back — edit it and send again", 6000
        )

    def _return_turn(self, node: Node) -> None:
        """The author's turn back in the composer with its settings, and it
        and what followed gone from the story (Take back; a turn whose
        passage never came).

        The story steps back first: the composer's taking the turn's
        character up again runs `hold()`, which cuts the scene to them, and
        done before the delete that cut scene was all the first turn's take
        back left of the starting scene (the review, Oct 20 2026).

        `take_back`: the story stays where the turn stood, and a branch's
        first turn leaves its name for the turn sent in its place.
        """
        assert self.session is not None
        try:
            self.session.delete_from(node.id, take_back=True)
        finally:
            # Whatever became of the story, what the author wrote is theirs.
            self.composer.restore_turn(node)

    # --- archival and summaries (§5.2, §5.3) --------------------------------

    def archive_now(self) -> None:
        """Archive the next chunk on demand, rather than waiting for the budget."""
        if self.session is None or self._busy or not self._tee_allows_send():
            return
        if not self.session.next_chunk(allow_partial=True):
            self.statusBar().showMessage(
                "Not enough history to archive yet — the recent turns always stay verbatim", 6000
            )
            return
        self.session.provider = self._current_provider()
        self._start(
            self._archive_job,
            streaming=False,
            busy_text="Summarising the oldest chapter…",
            job="Archiving",
        )

    def _archive_job(self):
        session = self.session
        assert session is not None
        if not session.next_chunk(allow_partial=True):
            return
        # Chapters the background job has written, or is writing, come in
        # first: they are paid for, and they cover the turns asked for. Only
        # when none lands on this path is a chapter written here.
        on_path = len(session.split().summaries)
        worker = self._worker
        yield from session.take_background_chapters(
            stopping=lambda: worker is not None and worker.stopping
        )
        if len(session.split().summaries) > on_path:
            return
        # Asked for by hand, so a short chapter is the author's call (§5.2).
        chunk = session.next_chunk(allow_partial=True)
        if not chunk:
            return
        summary = session.archive(chunk)
        numbers = chapter_numbers(self.session.split().summaries)
        yield SessionNotice(
            f"Archived {turns_in(chunk)} turns into chapter "
            f"{numbers.get(summary.id) or chapter_number(self.session.summaries, summary)}"
        )
        yield from self.session.suggest_characters_after_archive(chunk)
        yield from self.session.suggest_after_archive(chunk)

    def _rebuild_summary(self, summary_id: str) -> None:
        if self.session is None or self._busy:
            return
        try:
            summary = self.session.summary_by_id(summary_id)
        except KeyError:
            return
        if summary.hand_edited and not self._confirm_overwrite([summary]):
            return
        self._rebuild([summary_id])

    def _rebuild_stale(self) -> None:
        """The banner's one action (§5.3)."""
        if self.session is None or self._busy:
            return
        stale = stale_summaries(self.session.split().summaries)
        hand_edited = [summary for summary in stale if summary.hand_edited]
        if hand_edited and not self._confirm_overwrite(hand_edited):
            return
        if stale:
            self._rebuild([summary.id for summary in stale])

    def _confirm_overwrite(self, summaries: list[Summary]) -> bool:
        """§5.2: rebuilding must confirm before discarding the author's words."""
        chapters = ", ".join(f"Chapter {number}" for number in self._chapter_numbers(summaries))
        answer = QMessageBox.question(
            self,
            "Overwrite your edits?",
            f"{chapters} was written by you. Rebuilding replaces your text with a "
            "fresh summary from the model, and your version is not kept.",
            QMessageBox.Cancel | QMessageBox.Yes,
            QMessageBox.Cancel,
        )
        return answer == QMessageBox.Yes

    def _rebuild(self, summary_ids: list[str]) -> None:
        assert self.session is not None
        if not self._tee_allows_send():  # as `archive_now`
            return
        self.session.provider = self._current_provider()
        self._staleness_dismissed = False
        if self.session.can_rebuild_in_background():
            # Off the worker entirely: the author plays on, and the old
            # chapters are sent until the new ones are in (_poll_rebuild).
            try:
                started = self.session.start_rebuild(summary_ids)
            except (ValueError, ProviderError) as exc:  # a private scene, a refused TEE model
                self.statusBar().showMessage(str(exc), 8000)
                return
            if started:
                self._rebuild_timer.start()
                self.statusBar().showMessage(
                    "Rebuilding in the background — keep playing; the new summaries go in "
                    "when they're written",
                    8000,
                )
            self.refresh_summaries()
            return
        self._start(
            lambda: self._rebuild_job(summary_ids),
            streaming=False,
            busy_text="Rebuilding the chapter summaries…",
            job="Rebuild",
        )

    def _rebuild_job(self, summary_ids: list[str]):
        assert self.session is not None
        for summary_id in summary_ids:
            self.session.rebuild_summary(summary_id, force=True)
            yield SessionNotice(f"Rebuilt chapter summary ({summary_id[:8]})")

    def _poll_rebuild(self) -> None:
        """Put a finished rebuild in, once nothing else is writing the story.

        A turn started meanwhile takes it in itself, before its prompt; a
        dialog's thread working on the story holds it back until done (the
        timer keeps looking, and `_story_returned` looks at once)."""
        session = self.session
        if session is None or not session.rebuilding_ids():
            self._rebuild_timer.stop()
            if session is not None:
                self.refresh_summaries()
            return
        if self._story_in_use(session) or not session.rebuild_ready():
            return
        notices = session.adopt_rebuild()
        if not session.rebuilding_ids():
            self._rebuild_timer.stop()
        for usage in session.unreported_usage:
            self.status_strip.add_cost(usage)
        session.unreported_usage.clear()
        self._absorb_summary_costs()
        self._refresh_story_cost()
        self._reload_unless_editing()
        self.refresh_summaries()
        self._reassemble_inspector()
        if notices:
            self.statusBar().showMessage(" ".join(notices), 12000)

    def _keep_as_written(self, summary_id: str, keep: bool) -> None:
        if self.session is None or self._busy:
            return
        try:
            self.session.set_keep_as_written(summary_id, keep)
        except KeyError:
            return
        self.refresh_summaries()
        self._reassemble_inspector()
        self.statusBar().showMessage(
            "Kept as written: never merged into a part"
            if keep
            else "This chapter may be merged with others again",
            5000,
        )

    def _save_summary(self, summary_id: str, content: str) -> None:
        if self.session is None:
            return
        self.session.edit_summary(summary_id, content)
        self.refresh_summaries()
        self._reassemble_inspector()
        self.statusBar().showMessage("Summary saved as your words", 4000)

    def _edit_node(self, node_id: str, content: str, ooc: str | None = None) -> None:
        """Edit any message and report what it made stale — never block it
        (§5.3). `ooc`: an author turn's OOC note as edited ("" clears it);
        None leaves it as it was."""
        if self.session is None or self._busy:
            return
        try:
            went_stale = self.session.edit_node(node_id, content, ooc=ooc)
        except KeyError:
            return
        except ValueError as exc:
            # Refused (a blank message): the editor open again with what was typed.
            widget = self.transcript.message_widget(node_id)
            if widget is not None:
                widget.edit_again(content, ooc)
            self.statusBar().showMessage(str(exc), 10000)
            return
        if went_stale:
            self._staleness_dismissed = False
        place = self.transcript.place_of(node_id)
        self.reload_transcript()
        self.transcript.keep_place(place)
        self.refresh_summaries()
        self._reassemble_inspector()
        if not went_stale:
            self.statusBar().showMessage("Message edited", 4000)

    def _delete_node(self, node_id: str) -> None:
        """Delete a message and everything after it, once the author confirms."""
        if self.session is None or self._busy or self._refuse_outside_scene(node_id):
            return
        try:
            deletion = self.session.deletion_for(node_id)
        except KeyError:
            return

        after = deletion.on_path - 1
        text = f"Delete this message and the {after} after it?" if after else "Delete this message?"
        details = []
        if deletion.other_branches:
            details.append(f"{deletion.other_branches} other take(s) below it will be deleted too.")
        if deletion.summaries:
            # A chat's words, as Take back's box has them: a chat has parts.
            details.append(
                "The summary covering it will be removed; the messages it covered go back "
                "to the model word for word."
                if self.in_chat
                else "The chapter summary covering it will be removed; the prose it "
                "covered goes back to the model word for word."
            )
        if deletion.asides:
            details.append(f"{len(deletion.asides)} question(s) asked here will go with it.")
        details.append("This can't be undone.")

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("Delete messages")
        box.setText(text)
        box.setInformativeText("\n\n".join(details))
        delete = box.addButton("Delete", QMessageBox.DestructiveRole)
        box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(QMessageBox.Cancel)
        box.exec()
        if box.clickedButton() is not delete:
            return
        # An edit open on what goes is asked about; the rest stay open.
        if not self._edit_allows_leave(keeping=self._path_ids_without(deletion.node_ids)):
            return

        self.session.delete_from(node_id)
        self.reload_transcript()
        # Deleting steps the scene back to the one standing where the story now ends.
        self.refresh_panels()
        self.refresh_summaries()
        self._reassemble_inspector()
        self._update_controls()
        self.statusBar().showMessage(f"Deleted {len(deletion.node_ids)} message(s)", 5000)

    def _delete_aside(self, aside_id: str) -> None:
        if self.session is None or self._busy:
            return
        self.session.delete_aside(aside_id)
        self.reload_transcript()

    def _dismiss_staleness(self) -> None:
        self._staleness_dismissed = True
        self.staleness.hide()

    def _absorb_summary_costs(self) -> None:
        """Summarising is spend like any other; fold it into the session total."""
        if self.session is None:
            return
        for summary in self.session.summaries:
            key = (summary.id, summary.edited_at or summary.created_at)
            if key in self._counted_summaries:
                continue
            self._counted_summaries.add(key)
            self.status_strip.add_cost(summary.usage)

    def _start(
        self,
        factory,
        *,
        streaming: bool = True,
        question: str | None = None,
        busy_text: str | None = None,
        provider=None,
        job: str | None = None,
        sent: _Sent | None = None,
        continuing: str | None = None,
        revising: str | None = None,
        progress: bool = False,
        background: bool = False,
    ) -> None:
        """Run a job on the worker thread.

        `busy_text` is for jobs that don't stream into the transcript — a
        review, a summary, a scan: with nothing else moving on screen they
        looked as if they had failed, so a progress dialog says what's running
        and offers Stop. `job` names it in a failure ("Review failed"); `sent`
        is the turn or Question it answers; `continuing` the passage the job
        writes more of, which streams onto its end; `revising` the passage it
        writes again with a change, which a phone shows written in that
        passage's place. `progress`: the job's notices say how far it has
        got, in its progress dialog (a plot being written). `background`: a
        job the author shouldn't wait on (the choices after a passage): the
        box stays open, a turn sent meanwhile waits for it as for a passage's
        reads, and a failure is said in the status bar, not a dialog.
        """
        # What was typed on the pages is in the story already: saved before
        # the worker becomes its only writer.
        self._flush_edits()
        self._job_name = job or ("Question" if question is not None else "Generation")
        self._progress_in_dialog = progress
        self._sent = sent
        self._failed = None
        # A phone's turn or Question; a phone's retake says so once it has
        # started (window_phone `_started`).
        self._asked_by_phone = sent is not None and sent.origin != "desktop"
        if question is not None:
            self.transcript.begin_aside(question)
        elif continuing is not None:
            self.transcript.begin_continuing(continuing)
        elif streaming:
            self.transcript.begin_streaming()
        self._streaming_job = streaming
        # An aside isn't a turn: its cost is counted, but there is no passage
        # to validate and `last_result` still describes the last real turn.
        self._asking = question is not None
        self._asides_before = len(self.session.bundle.asides) if self.session else 0
        # The result this job's reply replaces: one that failed before its
        # request went out leaves the last job's, which isn't counted again.
        self._result_before = self.session.last_result if self.session else None

        if provider is None and self.session is not None:
            # Stop reaches whichever model the job is talking to: in a private
            # scene, the private one.
            private = self.session.private_provider if self.session.in_private else None
            provider = private or self.session.provider
        worker = GenerationWorker(factory, provider=provider)
        thread = WorkerThread(self, session=self.session)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.text_delta.connect(self.transcript.append_streaming)
        worker.notice.connect(self._on_notice)
        worker.waiting.connect(self._waits.wait)
        worker.passage_done.connect(self._on_passage_done)
        worker.failed.connect(self._on_failed)
        # Busy before the phones are told: the state they are sent with the
        # job's start says so, and the page shows Stop from the first word.
        # Set after, the page kept Send until the passage was in.
        self._busy = True
        self._background = background
        self._quiet_job = background
        if streaming and not background:
            # Choices offered for the passage this job answers or rewrites.
            self.composer.choices.clear()
        self._phone_job_started(
            worker,
            streaming=streaming,
            question=question,
            continuing=continuing,
            revising=revising,
        )
        worker.finished.connect(thread.quit)
        # Cleanup hangs off the thread rather than the worker: the worker must
        # stay alive until its own thread has actually stopped, so dropping
        # references while `finished` is still being delivered would free the
        # object out from under Qt.
        thread.finished.connect(self._on_generation_finished)

        self._worker = worker
        self._thread = thread
        self._update_controls()
        self._show_busy(busy_text)
        thread.start()

    def _show_busy(self, text: str | None) -> None:
        if text is None:
            return
        dialog = JobProgress(text, "Stop", 0, 0, self._dialog_parent())
        dialog.setWindowTitle("SealedLore")
        dialog.setWindowModality(Qt.WindowModal)
        dialog.setMinimumDuration(0)
        dialog.setAutoClose(False)
        dialog.setAutoReset(False)
        dialog.setMinimumWidth(420)
        dialog.canceled.connect(self._on_busy_stopped)
        dialog.show()
        self._busy_dialog = dialog

    def _on_busy_stopped(self) -> None:
        # It stays until the job has ended (`_hide_busy`): gone at once, the
        # window was left as it is under a job, with no word of why.
        if self._busy_dialog is not None:
            self._busy_dialog.stop_shown("Stopping…")
        self.stop_generation()

    def _hide_busy(self) -> None:
        dialog, self._busy_dialog = self._busy_dialog, None
        if dialog is None:
            return
        # hide(), not close(): a QProgressDialog's close emits canceled.
        dialog.canceled.disconnect(self._on_busy_stopped)
        dialog.hide()
        dialog.deleteLater()

    def stop_generation(self) -> None:
        if self._busy and self._worker is not None:
            self._waits.stop()
            self._worker.stop()
            # The lore's vectors being made in the background go on: Stop is
            # the turn's, and stopping them left none to be made until the
            # next passage, which a Stop during the reads never set going
            # either. Closing the story ends them.
            if self._background:
                self._drop_queued()
                self.statusBar().showMessage("Stopping the background reads", 4000)
            else:
                self.statusBar().showMessage(self._stopping_words(), 4000)
            worker = self._worker
            QTimer.singleShot(LET_GO_MS, self, lambda: self._still_stopping(worker))

    def _still_stopping(self, worker: GenerationWorker) -> None:
        """LET_GO_MS after a Stop, for a job it hasn't ended: every request
        ends at once, so what is left is the disk (the stories on a network
        share that is gone). The job has the story, so the window stays as it
        is under one, and says so until it ends; but its progress dialog goes,
        or the window under it couldn't be closed, which lets go of the job
        (`_let_go_of_job`)."""
        if not self._busy or worker is not self._worker or not worker.stopping:
            return  # it ended, or took the Stop for a skip and went on
        self._hide_busy()
        self.statusBar().showMessage(STILL_STOPPING)

    def _stopping_words(self) -> str:
        """What Stop says of the job it stops. Only a passage being written
        keeps what had come: a change to a passage attaches nothing unless it
        came whole, and a review, a summary or a Question has no part to keep
        (every one was told "partial text is kept")."""
        if self._job_name == "The change":
            return "Stopping — the passage stays as it was"
        if self._job_name == "Generation" and self._streaming_job:
            return "Stopping — partial text is kept"
        return "Stopping…"

    def _on_notice(self, text: str) -> None:
        self._waits.stop()
        self.statusBar().showMessage(text, 12000)
        dialog = self._busy_dialog
        if getattr(self, "_progress_in_dialog", False) and dialog and not dialog.stopping:
            dialog.setLabelText(text)

    def _on_failed(self, message: str) -> None:
        # Said once the job has let go of the story (`_say_failed`): the
        # dialog is modal, and shown here the finish handler ran under it,
        # before the turn was back in the composer.
        self._failed = message

    def _say_failed(self, returned: bool) -> None:
        self._saying_failure = True
        try:
            self._say_failure(returned)
        finally:
            self._saying_failure = False

    def _say_failure(self, returned: bool) -> None:
        failed, self._failed = self._failed, None
        if failed is None:
            return
        title = f"{self._job_name} failed"
        if getattr(self, "_quiet_job", False):
            self.statusBar().showMessage(f"{title}: {failed}", 10000)
            return
        if returned:
            failed += (
                f"\n\nYour {'message' if self.in_chat else 'turn'} is back in the composer, "
                "ready to send again."
            )
        self.statusBar().showMessage(f"{title}: {failed}", 10000)
        if self._asked_by_phone:
            # No dialog for a job a phone asked for: with nobody at the
            # desktop to answer it, every phone was refused as "waiting for
            # an answer" from then on. The phone is told by its own events.
            self._keep_phone_failure(title, failed)
            return
        if self._offer_free_tier_budget(title, failed):
            return
        # The message can carry the endpoint's own words; never render it as HTML.
        self._warn_plain(title, failed)

    def _offer_free_tier_budget(self, title: str, failed: str) -> bool:
        """Kitani's free tier refused a request that may have been too large
        for it: offer to lower the story's context budget to what it takes, in
        the failure's own dialog. Every story starts at a budget twice that,
        and the message alone left the change to be found under Settings. Not
        set for every story on Kitani: a paid account takes more. Whether it
        was asked (True) or there was nothing to offer."""
        session = self.session
        if (
            session is None
            or self.in_private
            or FINAL_REFUSALS["free_tier_limit"] not in failed
            or session.story.defaults.context_token_budget <= KITANI_FREE_BUDGET
        ):
            return False
        budget = session.story.defaults.context_token_budget
        box = QMessageBox(
            QMessageBox.Warning,
            title,
            f"{failed}\n\nThis {'chat' if self.in_chat else 'story'} has a context budget of "
            f"{budget:,} tokens. Lower it to {KITANI_FREE_BUDGET:,}, which the free tier takes? "
            "Leave it if your Kitani account is a paid one, or if today's free requests are "
            "what ran out.",
            QMessageBox.NoButton,
            self._dialog_parent(),
        )
        box.setTextFormat(Qt.PlainText)
        lower = box.addButton(f"Lower to {KITANI_FREE_BUDGET:,}", QMessageBox.AcceptRole)
        box.addButton("Leave it", QMessageBox.RejectRole)
        box.setDefaultButton(lower)
        box.exec()
        if box.clickedButton() is not lower or self.session is not session:
            return True
        session.story.defaults.context_token_budget = KITANI_FREE_BUDGET
        session.save()
        self._refresh_over_budget()
        self.refresh_inspector()
        self.statusBar().showMessage(
            f"The context budget is now {KITANI_FREE_BUDGET:,} tokens (Settings → Context).", 8000
        )
        return True

    def _keep_phone_failure(self, title: str, failed: str) -> None:
        """What failed, kept under the story's latest message (`NodeMeta.notes`,
        as the session keeps its own failures) for the author to find at the
        desktop: the status bar's word is gone in seconds."""
        session = self.session
        if session is None:
            return
        first = (failed.splitlines() or [""])[0][:300]
        notice = session._kept_notice(f"{title}, asked from a phone: {first}", severity="failure")
        if notice.node_id is not None:
            self._reload_unless_editing()

    def _return_unanswered(self) -> bool:
        """After a job: a turn or Question whose answer never came goes back
        where it was typed, and True. Stopped before the job began (a Stop
        within the thread's start), nothing was written and the text alone
        comes back; a turn attached and left with no passage (the request
        failed, or was stopped before any text) comes back with its settings
        and leaves the story, as Take back does. Live, the turn stayed in
        the transcript over an empty composer, and typed again it was there
        twice (Oct 20 2026). A passage with any text is kept."""
        sent, self._sent = self._sent, None
        session = self.session
        if sent is None or session is None:
            return False
        if self._worker is not None and self._worker.never_ran:
            if sent.origin != "desktop":
                self.queued_turn_returned.emit(sent.origin, sent.text)
                return True
            self.composer.input.setPlainText(sent.text)
            if sent.ooc:
                self.composer.ooc_toggle.setChecked(True)
                self.composer.ooc.setPlainText(sent.ooc)
            return True
        if sent.question or sent.origin != "desktop":
            return False
        path = session.full_path()
        leaf = path[-1] if path else None
        if leaf is None or leaf.kind != "user" or leaf.id == sent.leaf_before:
            return False
        self._return_turn(leaf)
        return True

    def _warn_plain(self, title: str, message: str, notes: Sequence[str] = ()) -> None:
        box = QMessageBox(
            QMessageBox.Warning, title, message, QMessageBox.Ok, self._dialog_parent()
        )
        box.setTextFormat(Qt.PlainText)
        list_in(box, notes)
        box.exec()

    def _inform_plain(self, title: str, message: str) -> None:
        """Something to know, not gone wrong; as plain text, like `_warn_plain`."""
        box = QMessageBox(
            QMessageBox.Information, title, message, QMessageBox.Ok, self._dialog_parent()
        )
        box.setTextFormat(Qt.PlainText)
        box.exec()

    def _open_samples(self) -> None:
        """The plot format guide and sample plots, in the file manager."""
        folder = samples_dir()
        if folder is None:
            self._warn_plain(
                "Samples not found",
                "The plot format guide and sample plots aren't installed with this copy "
                "of SealedLore (they are in SampleStories/ in the source).",
            )
            return
        if not user_launch.open_for_user(QUrl.fromLocalFile(str(folder))):
            self._warn_plain("Couldn't open the folder", f"The samples are in\n{folder}")

    def _open_manual(self) -> None:
        if not user_launch.open_for_user(QUrl(MANUAL_URL)):
            self._warn_plain(
                "Couldn't open the manual", f"No web browser opened it. It is at\n{MANUAL_URL}"
            )

    def _no_story_page(self) -> QWidget:
        """The inspector while no story is open."""
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 16, 12, 12)
        title = QLabel("No story open")
        title.setObjectName("emptyTitle")
        text = QLabel(
            "This side shows the open story: its cast, the scene, lore, style, "
            "chapters, pictures and the prompt the storyteller was sent. Pick a "
            "story in Stories on the left, or start one."
        )
        text.setObjectName("hintLabel")
        text.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(text)
        layout.addStretch(1)
        return page

    def _show_about(self) -> None:
        """The version and where the data lives: what a bug report needs."""
        folder = self.root if self.root is not None else data_home()
        samples = samples_dir()
        # Rich on purpose (message boxes are plain text otherwise,
        # gui/plain_text.py); the folders are this computer's, escaped.
        box = QMessageBox(
            QMessageBox.Information,
            "About SealedLore",
            f"<b>SealedLore {__version__}</b><br><br>"
            f"Data folder: {html.escape(str(folder))}<br>"
            "Sample stories and the plot format guide: "
            f"{html.escape(str(samples)) if samples else 'not found'}<br>"
            f"PySide6 {pyside_version}",
            QMessageBox.Ok,
            self,
        )
        box.setTextFormat(Qt.RichText)
        box.exec()
        box.deleteLater()

    def _on_generation_finished(self) -> None:
        # The job's thread: what finishing it offers may start the next job.
        done = self._thread
        self._busy = False
        self._background = False
        self._waits.stop()
        self._hide_busy()
        if self.statusBar().currentMessage() == STILL_STOPPING:
            self.statusBar().clearMessage()
        # Done whether or not the window closes next: it may yet stay (a
        # picture begun meanwhile is asked about), and skipped, it was left
        # streaming, with the job's controls and a stale transcript.
        self.transcript.end_streaming()
        # Each step whatever became of the one before: the window was left
        # with the job's controls, and the turn in neither the story nor the
        # composer, when a full disk stopped the first of them.
        self._go_on_past(self._phone_job_finished)
        returned = bool(self._go_on_past(self._return_unanswered))
        self._go_on_past(self._finish_job)
        self._go_on_past(self._update_controls)
        if self._close_when_idle:
            # thread.finished fires just before the thread exits; wait out that
            # moment, or closeEvent could still see it running and ignore the
            # close again with nothing left to retry it.
            self._free_thread(done)
            # The worker's finalizer has saved; closeEvent does the rest.
            QTimer.singleShot(0, self, self.close)
            return
        self._free_thread(done)
        if returned and self._failed is None:
            self.statusBar().showMessage(
                "No passage came: your turn is back in the composer, ready to send again.", 10000
            )
        self._say_failed(returned)

    def _free_thread(self, thread: QThread | None) -> None:
        """A job's thread, finished, deleted once its signal is delivered
        (deleteLater). Made the window's child, it stayed until the window
        closed: one more for every turn, read and summary of the session."""
        if thread is None:
            return
        # finished is emitted just before the thread exits: deleted while it
        # still runs, Qt aborts the process.
        thread.wait()
        if self._thread is thread:
            self._thread = None
        thread.deleteLater()

    def _story_in_use(self, session=None) -> bool:
        """Whether a thread is working on the story's session (the open
        story's, or `session`): the window's job, or a dialog's thread
        writing a prompt from it (gui/workers.py). Nothing may change it
        meanwhile; what would has to wait (`_wait_for_story`)."""
        session = session if session is not None else self.session
        if session is None:
            return False
        return (self._busy and session is self.session) or lent(session)

    def _wait_for_story(self, session, what: str) -> None:
        """`what` runs once the threads working on `session` are done with
        it (`_story_returned`)."""
        self._waiting_on_story.add((session.story.id, what))

    def _story_returned(self, session) -> None:
        """No thread works on `session` any more (gui/workers.py): what
        waited for it runs now. The window's own job is done here too, or
        its finish has run what waited already."""
        if session is not self.session and session is not self._collection:
            return  # another window's, or a story closed meanwhile
        if self._story_in_use(session):
            return  # another took it meanwhile; it comes back again
        story_id = session.story.id
        waiting = {what for sid, what in self._waiting_on_story if sid == story_id}
        self._waiting_on_story -= {(story_id, what) for what in waiting}
        if session is self.session:
            if "edits" in waiting:
                self._flush_edits()
            if "save" in waiting:
                session.save()
            if self._rebuild_timer.isActive():
                self._poll_rebuild()
            if self._condense_timer.isActive():
                self._poll_condensing()
            if "condense" in waiting:
                self._condense_if_needed()
            if self._lore_vectors_timer.isActive():
                self._poll_lore_vectors()
            if "vectors" in waiting:
                self._lore_vectors_if_needed()
            if "pictures" in waiting:
                self._take_card_pictures()
            if "waiting" in waiting:
                self._start_waiting()
        elif session is self._collection:
            if "pictures" in waiting:
                self._collection_pictures_landed()
            elif "waiting" in waiting:
                self._start_waiting()

    def _finish_job(self) -> None:
        # The worker mutated the session on its own thread; rebuild the view
        # from story state now that it is finished, so the two cannot drift.
        # A reader who scrolled up while it ran stays where they were: the
        # rebuild goes to the end.
        place = None if self.transcript.following else self.transcript.place_of()
        # An opening just written gets its pictures before the rebuild, not
        # in a second one after (`_take_card_pictures` below).
        self._take_opening_pictures()
        self._reload_unless_editing()
        self.transcript.keep_place(place)
        focus, self._focus_after_job = self._focus_after_job, None
        if focus is not None:
            QTimer.singleShot(0, self, lambda: self.transcript.scroll_to_node(focus))
        self.refresh_summaries()
        self.refresh_retrieval()
        # Suggestions an archive or Look over the recent story brought.
        self._suggestions_job_done()
        # Card pictures that came back while the worker owned the story.
        self._take_card_pictures()
        # The board's cards may be changed again.
        self._refresh_board()
        if self._streaming_job:
            # The kept prompt is exactly what was sent, so show that.
            self.refresh_inspector()
        else:
            # Archival changed the story under it; the kept prompt is history.
            self._reassemble_inspector()

        self._absorb_summary_costs()
        # The log is the complete record: turns, summaries, asides and scans.
        self._refresh_story_cost()
        # A TEE/ model the job attested again first, and replies of it that
        # failed their check with nothing to mark (window_private).
        self._take_reattestation()
        self._say_tee_failures()
        if self.session is not None:
            for usage in self.session.unreported_usage:
                self.status_strip.add_cost(usage)
            self.session.unreported_usage.clear()
            if self.session.character_suggestions:
                self.refresh_panels()
            # The scene read moves the roster on after every passage, and the
            # speakers the composer offers follow who is present.
            self._refresh_scene_panel()
            self._refresh_composer()
            self._after_cast_job()
            self._after_lore_vectors_job()
        if self._asking:
            if self.session is not None and len(self.session.bundle.asides) > self._asides_before:
                self.status_strip.add_usage(self.session.bundle.asides[-1].usage)
            self.stories.refresh(selected_id=self.session.story.id if self.session else None)
            self._update_controls()
            return
        result = self.session.last_result if self.session else None
        if (
            self._streaming_job
            and result is not None
            and result is not self._result_before
            and not result.stopped_early
        ):
            # A reply stopped before it ended reports no usage: the cache
            # readout keeps the last call's, rather than blanking as if the
            # cache had been lost.
            self.status_strip.add_usage(result.usage)
        self.stories.refresh(selected_id=self.session.story.id if self.session else None)
        self._update_controls()
        self._sync_private_ui()
        if self._close_when_idle:
            # Closing once this is done: nothing is offered, or its dialog
            # would stand in the way as the window goes (closeEvent offers it
            # should the window stay after all).
            return
        self._offer_what_came()
        if self._queued is not None:
            # After the thread has let go of the job, not inside its signal.
            QTimer.singleShot(0, self, self._run_queued)
        elif self._choices_due(result):
            QTimer.singleShot(0, self, self._offer_choices)

    def _offer_what_came(self) -> None:
        """What the job that has just ended brought for the author to look at."""
        # What the job's starter wanted done once it is in (`_after_job`:
        # Fill with lore characters…, window_cast.py). Taken before anything
        # is offered: an offer may start the next job with its own (approving
        # a private scene's summary), which this one's end used to run at
        # once, while that job was still adding the summary.
        after, self._after_job = getattr(self, "_after_job", None), None
        self._offer_pending_tiers()
        self._offer_pending_review()
        self._offer_pending_scene()
        self._offer_private_summary()
        if after is not None:
            QTimer.singleShot(0, self, lambda: self._after_said(after))

    def _after_said(self, after: Callable[[], object]) -> None:
        """`after`, once the job's failure has been said and answered: run
        under its box, the Start dialog came up over "Writing the plot
        failed", and the opening could be written behind it."""
        if self._saying_failure:
            QTimer.singleShot(100, self, lambda: self._after_said(after))
            return
        after()

    # --- panels ------------------------------------------------------------

    def _on_character_renamed(self, character_id: str, old_name: str) -> None:
        if self.session is None:
            return
        character = next(
            (c for c in (*self.session.cast, *self.session.supporting) if c.id == character_id),
            None,
        )
        if character is not None:
            self.session.rename_on_rosters(character, old_name)

    def _lore_from_their_book(self, character: Character) -> int | None:
        """How many of the open story's lore entries came from `character`'s
        own lorebook; None when the story's lore says nowhere where it came
        from (lore from before entries kept it)."""
        lore = self.session.bundle.lore if self.session is not None else []
        theirs = their_lorebook(character.name)
        count = sum(entry.came_from == theirs for entry in lore)
        if count or any(entry.came_from for entry in lore) or not lore:
            return count
        return None

    def _remove_character(self, character_id: str) -> None:
        """The cast board's Remove (in Setup and the guide too): out of the
        story, everything that named them by id with them."""
        if self.session is None:
            return
        setup = self._setup_dialog
        untouched = setup is not None and not setup.edited()
        try:
            self.session.remove_character(character_id)
        except ValueError as exc:
            QMessageBox.information(self._dialog_parent(), "This character stays", str(exc))
            return
        if setup is not None:
            setup.character_removed(untouched=untouched)

    def _on_cast_changed(self) -> None:
        """The cast changed (on the Cast page, the board, with pictures):
        kept, and what shows it brought up to date, now (gui/window_edits.py;
        a key typed in a card waits a moment)."""
        self._story_edited(CAST)

    def _after_tier_change(self, select_id: str | None = None) -> None:
        assert self.session is not None
        self.refresh_panels()
        if select_id:
            self.cast_panel.select_character(select_id)
        self._reassemble_inspector()

    def _promote_character(self, character_id: str) -> None:
        if self.session is None or self._busy:
            return
        self.session.promote(character_id)
        self._after_tier_change(character_id)
        self.statusBar().showMessage(
            "Now a main character: on the roster, and one cache miss next turn", 6000
        )

    def _demote_character(self, character_id: str) -> None:
        if self.session is None or self._busy:
            return
        try:
            self.session.demote(character_id)
        except ValueError:
            QMessageBox.information(
                self,
                "Playing this character",
                "You are playing this character. Choose someone else under Playing first.",
            )
            return
        self._after_tier_change(character_id)

    def _accept_suggestion(self, suggestion_id: str, to_cast: bool) -> None:
        if self.session is None or self._busy:
            return
        card = self.session.accept_suggestion(suggestion_id, to_cast=to_cast)
        self._after_tier_change(card.id)

    def _dismiss_suggestion(self, suggestion_id: str) -> None:
        if self.session is None or self._busy:
            return
        self.session.dismiss_suggestion(suggestion_id)
        self.refresh_panels()

    # --- authoring: drafting from a premise, reviewing settings ---------------

    # --- Help → Model trouble -------------------------------------------------------

    def _trouble_context(self) -> TroubleContext:
        """Each distinct model and route as play uses them now, and whether the
        story's last prompt may go to other hosts (and if not, why). The
        hosts are the story model's endpoint's (NanoGPT's); a role whose
        model is on another endpoint is left out, since its hosts aren't
        that endpoint's to choose."""
        session = self.session
        story_model = session.model if session is not None else ""
        endpoint = (
            self.config.endpoint_for(story_model) if story_model else self.config.active_provider()
        )
        roles: list[TroubleRole] = []
        in_scene = session is not None and session.in_private
        if in_scene:
            # Nothing reaches the main endpoint while a scene is open: its
            # model is timed where the scene's calls go, with that key.
            endpoint = session.private_endpoint()
            span = session.open_span
            model = span.model if span is not None else ""
            roles = [
                TroubleRole(
                    "story",
                    "Private model",
                    model,
                    {},
                    session.reasoning_sent("story", model),
                    privacy=session.privacy(model),
                )
            ]
        else:
            groups: dict[tuple[str, str], list[str]] = {}
            for role in ROUTE_ROLES:
                if session is not None:
                    used, model = session.route_role(role), session.role_model(role)
                else:
                    used, model = config_role_model(self.config, role)
                on_endpoint = self.config.endpoint_for(model) if model else None
                if model and (endpoint is None or on_endpoint is endpoint):
                    groups.setdefault((used, model), []).append(TROUBLE_ROLE_NAMES[role])
            for (used, model), names in groups.items():
                kind = "story" if used == "story" else "side"
                if session is not None:
                    route = session.route_for(used, model)
                    reasoning = session.reasoning_sent(kind, model)
                else:
                    route = config_route(self.config, used, model)
                    reasoning = config_reasoning(self.config, kind, model)
                # The endpoint is sent the bare id.
                bare = split_model(model)[1]
                privacy = session.privacy(model) if session else privacy_of(model, self.config)
                roles.append(
                    TroubleRole(used, ", ".join(names), bare, route, reasoning, privacy=privacy)
                )
        prompt, for_others, tokens, why = None, None, 0, ""
        if session is None:
            why = "Open a story first: this uses what its storyteller was last sent."
        elif session.in_private:
            why = "A private scene is open: nothing from it goes to any model but the private one."
        elif session.privacy(session.model).private:
            why = "This chat's model is a TEE or encrypted model: its prompts go to no other host."
        elif session.last_prompt is None:
            why = "Send a turn first: this uses what the storyteller was last sent."
        else:
            prompt = tuple(session.last_prompt.messages)
            # The storyteller's notes go to the storyteller's model alone.
            for_others = tuple(as_shown(session.last_prompt).messages)
            tokens = session.last_prompt.budget.total
        return TroubleContext(
            endpoint=endpoint,
            roles=roles,
            on_nanogpt=endpoint is not None and on_nanogpt(endpoint.base_url),
            prices=dict(self.config.model_prices),
            story_prompt=prompt,
            story_prompt_for_others=for_others if for_others != prompt else None,
            story_prompt_tokens=tokens,
            story_prompt_why=why or TroubleContext.story_prompt_why,
            memory_only=session is not None and session.memory_only,
            private_ids=self._private_ids_at(endpoint),
            # A scene's calls take no route, and the story's isn't its to set.
            use_host=None if in_scene else self._use_host,
        )

    def _private_ids_at(self, endpoint: ProviderConfig | None) -> list[str]:
        """The private models the list has at that endpoint's address, by
        their bare ids: what one there can be compared with."""
        if endpoint is None:
            return []
        found = []
        for ref in self.catalog.models or {}:
            on = self.config.endpoint_for(ref)
            if (
                on is not None
                and key_origin(on.base_url) == key_origin(endpoint.base_url)
                and self._privacy_of(ref).private
            ):
                found.append(split_model(ref)[1])
        return found

    def open_model_trouble(self, mode: str) -> ModelTroubleDialog | None:
        """Help → Model trouble: is it the host, the model, or the prompt?"""
        if self._needs_provider():
            return None
        context = self._trouble_context()
        if not context.roles:
            self._warn_plain("No model to check", "Choose a story model in Settings first.")
            return None
        bad_hosts().keep = not context.memory_only
        dialog = ModelTroubleDialog(context, mode, self)  # type: ignore[arg-type]
        dialog.exec()
        # Freed once back in the event loop: each one kept the story's prompt.
        dialog.deleteLater()
        return dialog

    def _use_host(self, role: str, model: str, host: Host) -> None:
        """A host chosen in Help → Model trouble becomes the role's route."""
        route = ModelRoute(priority="host", host=host.id, host_model=model, fp8=host.fp8_or_better)
        if role == "story":
            self._set_story_route(route)
        elif self.session is not None and self.session.story.defaults.own_model(role):
            # A route goes with its model, here this story's own.
            self.session.story.defaults.model_routes[role] = route
            self._save_story_once_free()
        else:
            self.config.model_routes[role] = route
            self._save_config()
        self._update_controls()

    def _needs_provider(self) -> bool:
        """True (after telling the author) when there is no endpoint to call."""
        if self.config.active_provider() is None and not self.use_mock:
            QMessageBox.information(
                self,
                "No endpoint set up",
                "Set a base URL, API key and model in Settings first.",
            )
            return True
        return False

    def _remember_authoring_model(self, model: str) -> None:
        chosen = model.strip() or None
        if chosen != self.config.authoring_model:
            self.config.authoring_model = chosen
            self._save_config()

    def start_from_text(self) -> None:
        """Start from your own text (gui/paste_start_dialog.py): a pasted
        scenario sorted into a story's parts and checked by the author, the
        story made from their own paragraphs, the character they play held,
        and their opening turn left in the box to send. Nothing is written
        for them: the story has no opening of its own."""
        if self._busy or self._needs_provider():
            return
        provider_config = self.config.active_provider()
        chat_model = provider_config.model if provider_config and provider_config.model else ""
        dialog = PasteStartDialog(
            self._current_provider(),
            model=self.config.authoring_model or "",
            default_model=chat_model,
            browse=self._browse_models,
            texts=texts_in_force(self.config.prompt_edits),
            parent=self,
            route_for=lambda model: config_route(self.config, "authoring", model),
            reasoning_for=lambda model: config_reasoning(self.config, "side", model),
            privacy_of=self._privacy_of,
        )
        accepted = dialog.exec() == PasteStartDialog.Accepted
        self._remember_authoring_model(dialog.model_text())
        made, sorting = dialog.made, dialog.sorting
        # Read, then freed: kept as the window's child, it held the paste.
        dialog.deleteLater()
        if not accepted or made is None or sorting is None:
            return
        bundle = bundle_from_scenario(made.scenario)
        bundle.first_turn = made.opening_turn
        if not self._save_new(bundle, lambda: sorting.log(bundle.story.id, root=self.root)):
            return
        self.stories.refresh(selected_id=bundle.story.id)
        self.open_story(bundle.story.id)
        if self.session is None or self.session.story.id != bundle.story.id:
            # The author stayed where they were (a memory-only chat, say).
            self.statusBar().showMessage(
                f"“{bundle.story.title}” is in the Stories list, for when you open it.", 10000
            )
            return
        held = made.player_id
        # As Start does for a story with no opening: held first, so the
        # composer shows who speaks; begin() writes nothing.
        self._on_held_changed(held or "")
        list(self.session.begin(held))
        self.reload_transcript()
        self._reassemble_inspector()
        self._update_controls()
        self.statusBar().showMessage(
            "Your story is ready: your first turn is in the box. Story → Setup… changes "
            "anything first.",
            10000,
        )

    def new_story_from_premise(self, characters: list | None = None) -> None:
        """`characters`: the author's own (Your characters) to build the story
        around (gui/window_card_start.py). A memory-only scene or chat is
        asked about as the draft opens (`open_story`): asked first, a Cancel
        of the dialog had already cost it."""
        if self._busy or self._needs_provider():
            return
        provider_config = self.config.active_provider()
        chat_model = provider_config.model if provider_config and provider_config.model else ""
        dialog = GenerateDialog(
            self._current_provider(),
            model=self.config.authoring_model or "",
            default_model=chat_model,
            browse=self._browse_models,
            texts=texts_in_force(self.config.prompt_edits),
            parent=self,
            route_for=lambda model: config_route(self.config, "authoring", model),
            reasoning_for=lambda model: config_reasoning(self.config, "side", model),
            characters=characters or (),
            # Any of the author's own may go in, once they keep some.
            choose=self._choose_kept if characters or self._kept() else None,
            privacy_of=self._privacy_of,
        )
        accepted = dialog.exec() == GenerateDialog.Accepted
        self._remember_authoring_model(dialog.model_text())
        draft = dialog.draft
        wishes = dialog.plot_wishes() if accepted and draft is not None else None
        # Read, then freed: kept as the window's child, each held its premise.
        dialog.deleteLater()
        if not accepted or draft is None:
            return
        chosen = (
            {"kept": self._kept(), "read": self._collection_store().read}
            if getattr(draft, "characters", None)
            else {}
        )
        try:
            built = self._written_or_given_up(lambda: draft.build(root=self.root, **chosen))
        except ValueError as exc:
            self._warn_plain("Could not use the draft", str(exc))
            return
        if built is None:
            return
        bundle, warnings = built
        self.stories.refresh(selected_id=bundle.story.id)
        self.open_story(bundle.story.id)
        if self.session is None or self.session.story.id != bundle.story.id:
            return

        def look_it_over() -> None:
            # Read it before playing it: Setup first (the style too), then
            # its plot if one was asked for, then the Start dialog. Cancel
            # leaves the draft saved but not begun: before, the opening was
            # written anyway, in whatever style the draft had chosen.
            if self.open_setup():
                self._then_plot(wishes, self.start_story)
            else:
                self.statusBar().showMessage(
                    "The draft is saved but not begun: Story → Start story… when it's ready"
                    + (
                        ", and Story → Plot → Write a plot with the model… for its plot"
                        if wishes
                        else ""
                    ),
                    10000,
                )

        # The author (Nov 6 2026): a reply to what was drafted ("I like the
        # world, but…") first, with what the draft left out said there.
        self.change_story_with_model(
            then=look_it_over,
            go_on="Go on to Setup…",
            drafted=True,
            notes=warnings[:12],
            brought=getattr(draft, "brought", ()),
        )

    def _toggle_review_mark(self, node_id: str) -> None:
        if self.session is None:
            return
        marked = self.session.mark_for_review(node_id)
        count = len(self.session.review_marks)
        self.statusBar().showMessage(
            (
                f"Marked as evidence for the next review ({count} marked)."
                if marked
                else f"No longer marked ({count} marked)."
            ),
            6000,
        )

    def review_settings(self) -> None:
        if self.session is None or self._busy or self._needs_provider():
            return
        last = self.session.last_review
        dialog = ReviewRequestDialog(
            sizes=self.session.review_sizes(),
            model=self.session.story.defaults.authoring_model or self.config.authoring_model or "",
            default_model=self.session.authoring_model,
            context_for=self.session.cached_context_length,
            price_for=self.session.cached_price,
            output_limit_for=self.session.cached_output_limit,
            browse=self._browse_models,
            last_complaint=self._review_typed.get(
                self.session.story.id, last.complaint if last else ""
            ),
            clear_marks=self.session.review_marks.clear,
            parent=self,
            privacy_of=self._privacy_of,
        )
        accepted = dialog.exec() == ReviewRequestDialog.Accepted
        typed_model = dialog.model_text()
        complaint = dialog.complaint_text()
        replies = dialog.reply_count()
        whole_prompt = dialog.include_whole_prompt()
        side_texts = dialog.include_side_texts()
        dialog.deleteLater()  # read, then freed: kept, each held its complaint
        if not accepted:
            self.reload_transcript()  # the marks may have been cleared
            return
        self._review_typed[self.session.story.id] = complaint
        if self.session.story.defaults.authoring_model:
            # This story's own stays its own: a model typed here is this story's.
            self.session.story.defaults.authoring_model = typed_model or None
        else:
            self._remember_authoring_model(typed_model)
        model = typed_model or None
        self.session.provider = self._current_provider()
        self._pending_review = None
        self._review_request = (complaint, model or self.session.authoring_model)
        self._start(
            lambda: self._review_job(complaint, replies, whole_prompt, model, side_texts),
            streaming=False,
            busy_text=(
                f"Reviewing this story's settings with {model or self.session.authoring_model}…"
                "\n\nThis usually takes between ten seconds and a minute."
            ),
            job="Review",
        )

    def _review_job(
        self,
        complaint: str,
        replies: int,
        whole_prompt: bool,
        model: str | None,
        side_texts: bool = False,
    ):
        assert self.session is not None
        review = self.session.review_settings(
            complaint,
            replies=replies,
            whole_prompt=whole_prompt,
            model=model,
            side_texts=side_texts,
        )
        self._pending_review = review
        self._review_typed.pop(self.session.story.id, None)
        count = len(review.changes)
        yield SessionNotice(f"Review ready: {count} proposed change{'s' if count != 1 else ''}")

    def _offer_pending_review(self) -> None:
        """Show the proposals; nothing changes unless the author ticks and applies."""
        if self._pending_review is None or self.session is None:
            return
        review, self._pending_review = self._pending_review, None
        complaint, model = self._review_request
        dialog = ReviewResultDialog(
            review, self.session.bundle, parent=self, complaint=complaint, model=model
        )
        accepted = dialog.exec() == ReviewResultDialog.Accepted
        chosen = dialog.selected_changes() if accepted else []
        send_direction = accepted and dialog.send_director_turn() and bool(review.director_turn)
        dialog.deleteLater()  # read, then freed: kept, each held the story's bundle
        if not accepted:
            self._update_controls()
            return
        left = ""
        if send_direction and any((part or "").strip() for part in self.composer.draft()):
            # As a suggestion asks (`_take_suggestion`): put in without a word,
            # it replaced what was being written, past Ctrl+Z.
            answer = QMessageBox.question(
                self,
                "Replace what you wrote?",
                "The box already holds something you wrote. Replace it with the review's "
                "Director turn? If not, the turn stays in Story → Last review….",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                send_direction = False
                left = " Its Director turn is in Story → Last review…."
        results = self.session.apply_review(chosen, sent_director_turn=send_direction)
        applied = [change for change in chosen if results.get(change.id) is None]
        problems = [
            f"{describe(change)}: {results[change.id]}"
            for change in chosen
            if results.get(change.id)
        ]
        self.composer.set_default_agency(self.session.story.defaults.agency_mode)
        self.setWindowTitle(f"SealedLore — {self.session.story.title}")
        self.stories.refresh(selected_id=self.session.story.id)
        self.refresh_panels()
        self._refresh_composer()
        self._reassemble_inspector()
        self._update_controls()
        if send_direction and review.director_turn:
            self.composer.set_direction(review.director_turn)
        if applied:
            names = ", ".join(describe(change) for change in applied)
            self.statusBar().showMessage(
                f"Applied: {names}. The next turn uses the new settings; Story → Undo review "
                f"changes puts them back.{left}",
                15000,
            )
        elif left:
            self.statusBar().showMessage(left.strip(), 15000)
        if problems:
            # The first of them: a line each for up to a thousand (what a
            # review may propose) was a box taller than the screen.
            shown = [f"• {problem}" for problem in problems[:PROBLEMS_SHOWN]]
            if len(problems) > PROBLEMS_SHOWN:
                shown.append(f"… and {len(problems) - PROBLEMS_SHOWN:,} more.")
            self._warn_plain("Some changes weren't applied", "\n".join(shown))
        self._offer_restart_after_review(review, applied, directed=send_direction)

    def _characters_changed_by(self, changes: Sequence[SettingsChange]) -> list[Character]:
        """The cards a review touched, for the branch offer."""
        assert self.session is not None
        names = {
            (change.target or "").strip().lower()
            for change in changes
            if change.kind in ("character", "character_move")
        }
        names |= {
            str(change.value.get("name", "")).strip().lower()
            for change in changes
            if change.kind == "character_add" and isinstance(change.value, dict)
        }
        return [
            character
            for character in (*self.session.cast, *self.session.supporting)
            if character.name.strip().lower() in names
        ]

    def _offer_restart_after_review(
        self, review: SettingsReview, applied: Sequence[SettingsChange], *, directed: bool
    ) -> None:
        """The story so far is the strongest signal the storyteller has, so a
        changed card may not take against it: offer a fresh start or a branch
        from before the character's first appearance. `directed`: the
        review's Director turn is in the composer."""
        assert self.session is not None
        changed = self._characters_changed_by(applied)
        if not (review.history_bound or changed) or not self.session.nodes:
            return
        path = self.session.path()
        position = {node.id: index for index, node in enumerate(path, start=1)}
        # The earliest first appearance among the changed cards, if it isn't
        # the very first message: branching from before it re-introduces them.
        first: tuple[int, Character, Node] | None = None
        for character in changed:
            node = self.session.first_appearance(character)
            if node is not None and position[node.id] > 1:
                candidate = (position[node.id], character, node)
                if first is None or candidate[0] < first[0]:
                    first = candidate

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Information)
        box.setWindowTitle("The story so far")
        box.setText("The settings are changed, but the story so far may pull against them.")
        details = [
            "The storyteller reads the recent story every turn, and it is the strongest "
            "signal it has: a character written one way for many passages tends to stay "
            "that way whatever their card now says."
        ]
        if directed:
            details.append("The Director turn in the composer tells it what changes from here.")
        details.append(
            "To have things be as they should from the start, you can restart the story "
            "with these settings as a new playthrough (this one is kept)"
            + (
                f", or branch from before {first[1].name} first appeared (message {first[0]}) "
                "and play on from there."
                if first
                else "."
            )
        )
        box.setInformativeText("\n\n".join(details))
        restart = box.addButton("Restart with these settings", QMessageBox.AcceptRole)
        branch = (
            box.addButton(f"Branch before message {first[0]}", QMessageBox.ActionRole)
            if first
            else None
        )
        box.addButton("Continue from here", QMessageBox.RejectRole)
        box.setDefaultButton(QMessageBox.StandardButton.NoButton)
        box.exec()
        clicked = box.clickedButton()
        if clicked is restart:
            self.restart_story()
        elif branch is not None and clicked is branch and first is not None:
            parent_id = first[2].parent_id
            if parent_id is not None:
                name = f"Before {first[1].name} appeared"
                self.session.branch_from(parent_id, name)
                self._after_navigation(parent_id)
                self.statusBar().showMessage(
                    f"Continuing from message {first[0] - 1} as the branch “{name}”, which "
                    "starts with your next turn; the story as it was is kept. The next "
                    "passage will introduce them afresh.",
                    10000,
                )

    def show_last_review(self) -> None:
        if self.session is None or self._busy or self.session.last_review is None:
            return
        record = self.session.last_review
        dialog = ReviewResultDialog(
            record.review,
            self.session.bundle,
            parent=self,
            complaint=record.complaint,
            model=record.model,
            applied_ids=record.applied_ids,
            read_only=True,
        )
        dialog.exec()
        dialog.deleteLater()

    def undo_review(self) -> None:
        if self.session is None or self._busy or self.session.review_undo is None:
            return
        if not self.session.undo_review():
            return
        self.composer.set_default_agency(self.session.story.defaults.agency_mode)
        self.setWindowTitle(f"SealedLore — {self.session.story.title}")
        self.stories.refresh(selected_id=self.session.story.id)
        self.refresh_panels()
        self._refresh_composer()
        self._reassemble_inspector()
        self._update_controls()
        self.statusBar().showMessage("The settings are back as they were before the review.", 8000)

    # --- models -------------------------------------------------------------

    def _model_source(self) -> tuple[ChatProvider, str, bool]:
        """Every endpoint's models, through the session's routing provider
        (each endpoint with its own key); keyed by the endpoints as saved."""
        if self.config.active_provider() is None and not self.use_mock:
            raise ValueError("Set a base URL and API key in Settings first.")
        endpoint = listing_key(self.config) if not self.use_mock else "mock"
        return self._current_provider(), endpoint, False

    def _browse_models(self, current: str, **limits) -> str | None:
        return pick_model(
            self.catalog,
            self._model_source,
            current,
            self,
            privacy_of=self._privacy_of,
            **limits,
        )

    def _privacy_lead(self) -> str:
        """The open scene's or chat's model's level, in one sentence and a
        paragraph break, to lead the model button's tooltip; "" for none."""
        session = self.session
        if session is None:
            return ""
        span = session.open_span
        if span is not None:
            privacy = session.scene_move_judge()(span.model)
        elif session.story.chat:
            privacy = session.chat_move_judge()(session.model)
        else:
            return ""
        return level_line(privacy) + "\n\n" if privacy.private else ""

    def _privacy_of(self, model: str) -> Privacy:
        """How private a model reference is on the endpoint it names, for the
        model fields and the picker (providers/privacy.py)."""
        return privacy_of(model, self.config)

    def _route_endpoint_of(self, model: str) -> str | None:
        """The address of the endpoint a model's reference resolves to, for
        its route (NanoGPT's); None when it has none."""
        if self.use_mock:
            return None
        provider = self.config.endpoint_for(model)
        return provider.base_url if provider is not None else None

    def _browse_models_and_route(self, current: str, route):
        """Browse… for a field with a route (New simple chat)."""
        return pick_model_and_route(
            self.catalog,
            self._model_source,
            current,
            route,
            self._route_endpoint_of,
            self,
            privacy_of=self._privacy_of,
        )

    def _qualify_recommended(self, model_id: str) -> str:
        """A recommended id (NanoGPT's) as a field holds it: named with the
        NanoGPT endpoint when that isn't the default (models/config.py)."""
        return recommended_reference(
            model_id, self.config.providers, self.config.active_provider_name
        )

    def _nanogpt_url(self) -> str | None:
        """A NanoGPT endpoint's address, the default's first: the hosts
        listing is public and the same from any of them."""
        default = self.config.active_provider()
        ordered = [default, *self.config.providers] if default is not None else []
        return next((p.base_url for p in ordered if p is not None and on_nanogpt(p.base_url)), None)

    def _host_price(self, model: str, host: str) -> HostPrice | None:
        """A host's listed price, if its model's hosts have been fetched. On
        the reply's thread: it reads the catalog's kept list and fetches
        nothing (`_fetch_host_prices` does, when a story opens)."""
        provider = self.config.endpoint_for(model)
        found = (
            hosts_catalog().hosts(provider.base_url, split_model(model)[1]) if provider else None
        )
        listed = found.host(host) if found is not None else None
        if listed is None or listed.input_price is None or listed.output_price is None:
            return None
        return HostPrice(listed.input_price, listed.output_price, listed.cache_read_price)

    def _fetch_host_prices(self) -> None:
        """The hosts of every model routed to one host, so its replies can
        be checked against its price."""
        url = self._nanogpt_url()
        if url is None or self.use_mock:
            return
        routes = list(self.config.model_routes.values())
        if self.session is not None:
            defaults = self.session.story.defaults
            routes += defaults.model_routes.values()
            if defaults.main_route:
                routes.append(defaults.main_route)
        for route in routes:
            if route.priority == "host" and route.host_model:
                hosts_catalog().ensure(url, split_model(route.host_model)[1])

    def _hosts_of(self, model: str) -> tuple[str, ...] | None:
        """A model's hosts from the endpoint's list; None until it's loaded."""
        info = (self.catalog.models or {}).get(model) if self.catalog.models else None
        if not self.catalog.models:
            return None
        return info.hosts if info is not None else ()

    def _can_regenerate(self) -> bool:
        if self.session is None:
            return False
        return self._retakeable(self.session.full_path())

    def _retakeable(self, path: Sequence[Node]) -> bool:
        return self._retake_refusal(path) is None

    def _retake_refusal(self, path: Sequence[Node]) -> str | None:
        """Why the last message of `path` can't be regenerated, or None when
        it can: an author turn (a retry), or a passage answering one. An
        as-written opening has no author turn before it (nothing wrote it),
        and a private scene's summary is the author's approved text, not a
        take; the session refused both with a raw error (the review, Oct 20
        2026). Nor, as the session has it (transcript `may_retake`), a turn
        of a private scene that has ended, or one outside the scene open:
        offered, each ended in "Generation failed"."""
        if not path or path[-1].meta.private_summary_of is not None:
            return NOT_A_TAKE
        turn = path[-1] if path[-1].kind == "user" else path[-2] if len(path) > 1 else None
        if turn is None or turn.kind != "user":
            return NOT_A_TAKE
        open_scene = self._open_scene()
        if may_retake(turn.meta.private_span, open_scene):
            if open_scene is not None and self.session.private_provider is None:
                # The scene was kept on disk and reopened with no private
                # model set: nothing can write a take of it.
                return self._say(
                    "The private scene has no model to send to (Settings → Private): "
                    "end the scene to go on."
                )
            return None
        if open_scene is not None:
            return self._say("Leave the private scene to retake a passage from before it.")
        return self._say("That private scene has ended: its messages stay as they are.")

    def _open_scene(self) -> str | None:
        """The private scene open now, by its id; None when none is."""
        session = self.session
        return session.open_span.id if session is not None and session.in_private else None

    def _refresh_model_button(self) -> None:
        # The line above the transcript says the same things, and more; an
        # attestation finishing refreshes only this.
        self.session_line.show_session(self.session, tee_state=self._tee_state)
        self._refresh_route_button()
        private = self._private_model_text()
        if private is not None:
            self.model_button.setText(literal(private))
            # Its level's words first, the three levels last (providers/privacy.py).
            lead = self._privacy_lead()
            levels = "\n\n" + PRIVACY_LEVELS if lead else ""
            if self.in_private:
                self.model_button.setToolTip(
                    lead
                    + self._say(
                        "A private scene: every turn goes to the private model only. End "
                        "it with the Private button, under More beside Send."
                    )
                    + self._tee_tip()
                    + levels
                )
                self.model_button.setEnabled(False)
            else:
                self.model_button.setToolTip(
                    lead + "A private chat: every call goes to this model, attested when the "
                    "chat opened and again every 15 minutes. Click to move to another "
                    "model at its level of privacy or higher." + self._tee_tip() + levels
                )
                self.model_button.setEnabled(not self._busy)
            self.model_button.setVisible(True)
            return
        model = self.session.model if self.session else ""
        # The id's last part reads best in a status bar: "claude-sonnet-4.6",
        # with its endpoint when that isn't the default: "opus-5-5 · Anthropic".
        endpoint, bare = split_model(model)
        named = short(bare.rsplit("/", 1)[-1]) or "no model"
        # A story's storyteller SealedLore words its prompt for, or sends less
        # of the lore, says so, as a model field does; a chat's prompt is its own.
        tuned = bool(model) and not self.in_chat and sent_differently(model, "storyteller")
        mark = " · tuned" if tuned else ""
        where = f" · {short(endpoint)}" if endpoint else ""
        self.model_button.setText(f"{literal(named + where)}{mark} ▾")
        shown = model_label(model) if model else "none set"
        if self.session is None or self.in_chat:
            tip = f"Storyteller model: {shown}. Click to choose another."
        elif self.session.story.defaults.main_model:
            tip = (
                f"Storyteller model: {shown}, this story's own. Click to choose another for "
                "this story; Story → Setup → Models puts it back to Settings'."
            )
        else:
            tip = (
                f"Storyteller model: {shown}, as in Settings. Click to choose another for "
                "this story alone."
            )
        if tuned:
            tip += "\n\n" + tuning_summary(model, role="storyteller")
        choice = recommended_for(model, RECOMMENDED_TEXT_MODELS.get("story", ()))
        if choice is not None and not self.in_chat:
            tip += f"\n\nRecommended as the storyteller ({choice.tag or 'recommended'}): "
            tip += choice.note
        self.model_button.setToolTip(plain_tip(tip))
        self.model_button.setVisible(self.session is not None)
        self.model_button.setEnabled(self.session is not None and not self._busy)

    def choose_story_model(self) -> None:
        """The model button: pick this story's storyteller from the endpoint's list."""
        if self.session is None or self._busy:
            return
        chosen = self._browse_models(self.session.model, **self._chat_model_limits())
        if not chosen or chosen == self.session.model:
            return
        if not self._chat_model_allowed(chosen):
            return
        defaults = self.session.story.defaults
        before = self.session.model
        if self.in_chat:
            defaults.main_model = chosen
        else:
            # This story's alone (the settings' story model is the one for
            # every story that has none of its own, and they all follow it);
            # the settings' own model is going back to them.
            provider = self.config.active_provider()
            following = provider is not None and chosen == provider.model
            defaults.main_model = None if following else chosen
            if following:
                defaults.model_routes.pop("story", None)
        self.session.save()
        if self.in_chat:
            self._chat_model_changed(before)
        else:
            # A storyteller lore from the full entry goes to, or doesn't
            # (engine/model_tuning.py): its vectors, made ahead.
            self._lore_vectors_later()
        self.stories.refresh(selected_id=self.session.story.id)
        self._reassemble_inspector()
        self._update_controls()
        whose = (
            ""
            if self.in_chat
            else (" for this story" if defaults.main_model else ", as in Settings")
        )
        self.statusBar().showMessage(
            f"Storyteller model{whose}: {chosen}. The next turn re-sends the whole prompt once.",
            8000,
        )

    # --- the storyteller's route -------------------------------------------------

    def _story_route_endpoint(self) -> str | None:
        """The endpoint the storyteller's route applies on, or None when it
        has none: a model NanoGPT can't route (another endpoint, a TEE or
        encrypted model), a model with one host, or a private scene or part."""
        if self.session is None or self.in_private or self.use_mock:
            return None
        model = self.session.model
        provider = self.config.endpoint_for(model)
        if provider is None or not routable(provider.base_url, model):
            return None
        hosts = self._hosts_of(model)
        return provider.base_url if hosts is None or len(hosts) >= 2 else None

    def _story_route(self) -> ModelRoute | None:
        """The storyteller's route as it applies to its model now (a host
        chosen for another model is the subscription's routing)."""
        route = self.session.role_route("story")
        return route if route_body(route, self.session.model) else None

    def _set_story_route(self, route: ModelRoute | None) -> None:
        """A route goes with its model: a chat's is its own, as is a story's
        with a model of its own; a story following the settings has the
        storyteller's route in the settings, for every story that does."""
        story = self.session.story if self.session is not None else None
        if story is not None and story.chat:
            story.defaults.main_route = route
            self._save_story_once_free()
            return
        if story is not None and story.defaults.main_model:
            if route is None:
                story.defaults.model_routes.pop("story", None)
            else:
                story.defaults.model_routes["story"] = route
            self._save_story_once_free()
            return
        if route is None:
            self.config.model_routes.pop("story", None)
        else:
            self.config.model_routes["story"] = route
        self._save_config()

    def _refresh_route_button(self) -> None:
        shown = self._story_route_endpoint() is not None
        self.route_button.setVisible(shown)
        if shown:
            text, tip = route_label(self._story_route())
            if not self.in_chat:
                tip += (
                    " It goes with this story's own model."
                    if self.session.story.defaults.main_model
                    else " It is the storyteller's route in every story following "
                    "Settings → Models."
                )
            self.route_button.setText(literal(text))
            self.route_button.setToolTip(tip)
            self.route_button.setEnabled(not self._busy)

    def choose_story_route(self) -> None:
        """The route button: which host serves the storyteller's model, one
        click from another when a host lets it down, as the model button is."""
        endpoint = self._story_route_endpoint()
        if endpoint is None or self._busy:
            return
        # NanoGPT's hosts are listed by the bare id.
        dialog = RouteDialog(
            endpoint, split_model(self.session.model)[1], self._story_route(), self
        )
        try:
            if dialog.exec() != QDialog.Accepted:
                return
            route = dialog.route()
        finally:
            dialog.deleteLater()
        if route == self._story_route():
            return
        self._set_story_route(route)
        self._fetch_host_prices()
        self._reassemble_inspector()
        self._update_controls()
        self.statusBar().showMessage(f"Storyteller route: {describe_route(route)}.", 8000)

    def infer_competence(self, character_id: str) -> None:
        if self.session is None or self._busy:
            return
        if self.config.active_provider() is None and not self.use_mock:
            QMessageBox.information(
                self,
                "No endpoint set up",
                "Set a base URL, API key and model in Settings first.",
            )
            return
        self.session.provider = self._current_provider()
        self._pending_tiers = None
        character = next(
            (c for c in (*self.session.cast, *self.session.supporting) if c.id == character_id),
            None,
        )
        self._start(
            lambda: self._infer_job(character_id),
            streaming=False,
            busy_text=f"Suggesting skills for {character.name if character else 'this character'}…",
            job="Skill suggestion",
        )

    def _infer_job(self, character_id: str):
        assert self.session is not None
        tiers = self.session.infer_competence(character_id)
        self._pending_tiers = (character_id, tiers)
        yield SessionNotice(f"Suggested {len(tiers)} skills")

    def _offer_pending_tiers(self) -> None:
        """Show drafted skills; nothing changes unless the author accepts (§2.3)."""
        if self._pending_tiers is None or self.session is None:
            return
        character_id, tiers = self._pending_tiers
        self._pending_tiers = None
        character = next(
            (c for c in (*self.session.cast, *self.session.supporting) if c.id == character_id),
            None,
        )
        if character is None:
            return
        listing = "\n".join(f"  {domain} — {tier}" for domain, tier in tiers.items())
        box = QMessageBox(self)
        box.setWindowTitle("Suggested skills")
        box.setText(f"Suggested skills for {character.name}:\n\n{listing}")
        if character.competence.tiers:
            box.setInformativeText("These replace the current skills. You can edit them after.")
        else:
            box.setInformativeText("You can edit them after.")
        use = box.addButton("Use these", QMessageBox.AcceptRole)
        box.addButton("Discard", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is use:
            self.cast_panel.show_suggested_skills(character_id, tiers)

    def scan_for_characters(self) -> None:
        if self.session is None or self._busy:
            return
        if not self.session.path():
            self.statusBar().showMessage("Nothing written yet to look through", 4000)
            return
        if self.config.active_provider() is None and not self.use_mock:
            QMessageBox.information(
                self,
                "No endpoint set up",
                "Set a base URL, API key and model in Settings first.",
            )
            return
        self.session.provider = self._current_provider()
        self._start(
            self.session.scan_recent,
            streaming=False,
            busy_text="Looking for new characters in the recent story…",
            job="Character scan",
        )

    def _on_scene_changed(self) -> None:
        self._story_edited(SCENE)

    def _undo_scene_update(self) -> None:
        if self.session is None or self._busy:
            return
        if self.session.undo_scene_update():
            self._refresh_scene_panel()
            self._refresh_composer()
            self._reassemble_inspector()
            self.statusBar().showMessage("Scene put back as it was before this passage", 5000)

    def _refresh_scene_panel(self) -> None:
        if self.session is None:
            return
        session = self.session
        # Supporting characters as the Cast page shows them: the plot's
        # hidden ones stay out unless spoilers are on.
        hidden = set() if self.config.show_plot_spoilers else session.hidden_ids()
        self.scene_panel.set_scene(
            session.story.scene,
            [c for c in session.cast if c.id not in hidden],
            supporting=[c for c in session.supporting if c.id not in hidden],
            held_id=session.story.held_character_id,
            log=session.scene_log_on_path(),
            show_time=session.scene_time_shown(),
        )
        self.scene_panel.show_changes(
            session.story.scene, passage=len(session.path()), can_undo=session.scene_changed_here()
        )
        self.scene_panel.show_age(session.scene_age(), kept=self.config.scene_reads == "every_turn")
        # Held-back lore follows the leaf too: a mention is on one branch only.
        self.lore_panel.set_held_back(session.held_back_ids())
        self._refresh_plot_panel()
        self._refresh_people()
        self._sync_held_away()
        # The scene moved: the place's picture behind the story, and the button.
        self._sync_place_picture()

    def _held_away(self) -> Character | None:
        """The character the author plays, when the scene here doesn't have
        them (see `HeldAwayBanner`); None otherwise, and in a chat, a private
        scene (who is held is frozen there) or a story not yet begun."""
        session = self.session
        if session is None or session.story.chat or session.in_private:
            return None
        story = session.story
        held = next((c for c in session.visible_cast() if c.id == story.held_character_id), None)
        if held is None or not session.path() or held.id in story.scene.present_character_ids:
            return None
        return held

    def _sync_held_away(self) -> None:
        held = self._held_away()
        session = self.session
        if held is None or session is None or self._page_covers():
            self.held_away.hide()
            return
        if self._held_away_left == (session.story.active_leaf_id, held.id):
            self.held_away.hide()
            return
        self.held_away.show_away(held.name)
        self.held_away.put_back_button.setEnabled(not self._busy)

    def _put_held_back(self) -> None:
        """The banner's one click: hold them again, which cuts the scene to them."""
        held = self._held_away()
        if held is None or self._busy:
            self._sync_held_away()
            return
        self._on_held_changed(held.id)

    def _leave_held_away(self) -> None:
        held = self._held_away()
        if held is not None and self.session is not None:
            self._held_away_left = (self.session.story.active_leaf_id, held.id)
        self.held_away.hide()

    def _refresh_plot_panel(self) -> None:
        """The plot's clock and facts at the leaf; they follow it like the scene.

        The Plot page is shown only for a story with a plot: for the rest it
        held a paragraph saying there was none (Story → Import plot… gives
        one, and Help → Plot format guide and samples explains them)."""
        session = self.session
        plot = session.plot_in_play() if session is not None else None
        self.right_tabs.setTabVisible(self.right_tabs.indexOf(self.plot_panel), plot is not None)
        chronicle = session.chronicle if session is not None else None
        started = bool(session and session.path())
        days = session.plot_days() if session is not None and plot is not None else {}
        armed_ids = (
            frozenset(item.event.id for item in session.armed_now())
            if session is not None and plot is not None
            else frozenset()
        )
        held_back: list[tuple[str, str, bool]] = []
        if session is not None and plot is not None:
            still_hidden = session.hidden_ids()
            held_back = [
                (
                    item.id,
                    getattr(item, "name", None) or getattr(item, "title", ""),
                    item.id not in still_hidden,
                )
                for item in (*session.cast, *session.supporting, *session.bundle.lore)
                if item.plot_hidden
            ]
        self.plot_panel.set_plot(
            plot,
            chronicle,
            started=started,
            spoilers=self.config.show_plot_spoilers,
            days=days,
            armed_ids=armed_ids,
            held_back=held_back,
        )
        self.plot_panel.show_changes(
            chronicle,
            passage=len(session.path()) if session else 0,
            can_undo=bool(session and session.chronicle_changed_here()),
        )
        self.clock_button.setVisible(chronicle is not None)
        # An event that brings someone in, or a move to a branch where it
        # hasn't yet, changes what the Cast and Lore tabs may show. Rebuilt
        # only when that changes: rebuilding on every refresh would reset a
        # card the author is in the middle of editing.
        if session is not None and not self.config.show_plot_spoilers:
            hidden = session.hidden_ids()
            if hidden != self._shown_hidden:
                self._shown_hidden = hidden
                self.cast_panel.set_cast(session.cast, hidden=hidden)
                self.lore_panel.set_entries(session.bundle.lore, hidden=hidden)
                self._refresh_composer()
        if chronicle is not None:
            self.clock_button.setText(format_clock(chronicle.minutes))

    def set_story_clock(self) -> None:
        if self.session is None or self._busy or (chronicle := self.session.chronicle) is None:
            return
        dialog = ClockDialog(chronicle.minutes, parent=self)
        accepted = dialog.exec() == ClockDialog.Accepted
        minutes = dialog.minutes()
        dialog.deleteLater()
        if not accepted:
            return
        self.session.set_clock(minutes)
        self._refresh_plot_panel()
        self._reassemble_inspector()

    def _on_fact_changed(self, name: str, value: str) -> None:
        if self.session is None or self._busy:
            return
        try:
            self.session.set_fact(name, value)
        except ValueError as exc:
            self._warn_plain("Couldn't set the fact", str(exc))
        self._refresh_plot_panel()
        self._reassemble_inspector()

    def _on_spoilers_toggled(self, on: bool) -> None:
        self.config.show_plot_spoilers = on
        self._save_config()
        self.refresh_panels()
        # The Prompt page shows the storyteller's notes only with spoilers.
        # Nothing is assembled while a job is the story's one writer.
        if self.session is not None and (self.session.last_prompt is not None or not self._busy):
            self.refresh_inspector()

    def _on_event_marked(self, event_id: str, state: str) -> None:
        if self.session is None or self._busy:
            return
        try:
            self.session.mark_event(event_id, state)  # type: ignore[arg-type]
        except ValueError as exc:
            self._warn_plain("Couldn't mark the event", str(exc))
        self._refresh_plot_panel()
        self._reassemble_inspector()

    def _on_bring_in(self, item_id: str) -> None:
        if self.session is None or self._busy:
            return
        try:
            self.session.bring_in(item_id)
        except ValueError as exc:
            self._warn_plain("Couldn't bring them in", str(exc))
        self._refresh_plot_panel()
        self._reassemble_inspector()

    def _undo_chronicle_update(self) -> None:
        if self.session is None or self._busy:
            return
        if self.session.undo_chronicle_update():
            self._refresh_plot_panel()
            self._reassemble_inspector()
            self.statusBar().showMessage(
                "Clock and facts put back as they were before this passage", 5000
            )

    def update_scene_from_story(self) -> None:
        """Read the scene back out of the recent prose, for the author to approve."""
        if self.session is None or self._busy:
            return
        self._pending_scene = None
        self._start(
            self._scene_update_job,
            streaming=False,
            busy_text=(
                f"Reading the recent passages with {self.session.scene_model}…\n\n"
                "This usually takes a few seconds."
            ),
            job="Scene update",
        )

    def _scene_update_job(self):
        assert self.session is not None
        self._pending_scene = self.session.suggest_scene()
        yield SessionNotice("Scene read from the story")

    def _offer_pending_scene(self) -> None:
        """Show what the model read, and apply it only if the author says so."""
        proposal = self._pending_scene
        self._pending_scene = None
        if proposal is None or self.session is None:
            return
        scene = self.session.story.scene
        names = {character.id: character.name for character in self.session.cast}
        lines = []
        for label, before, after in (
            ("Location", scene.location, proposal.location),
            ("Time", scene.time_of_day, proposal.time_of_day),
            ("Situation", scene.situation, proposal.situation),
        ):
            if after and after != before:
                lines.append(f"{label}: {after}")
        if proposal.found_anyone and (
            proposal.present_character_ids != list(scene.present_character_ids)
            or proposal.present_others != list(scene.present_others)
        ):
            here = [
                names.get(character_id, character_id)
                for character_id in proposal.present_character_ids
            ]
            lines.append(f"In the scene: {', '.join(here) or '(no cast member)'}")
            if proposal.present_others:
                lines.append(f"Also here: {', '.join(proposal.present_others)}")
        if proposal.privacy and proposal.privacy != scene.privacy:
            lines.append(f"Privacy: {proposal.privacy}")
        if not lines:
            self.statusBar().showMessage("The scene already matches the story", 5000)
            return

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle("Update the scene")
        box.setText("Set the scene to what the story says?")
        box.setInformativeText("\n\n".join(lines))
        box.setTextFormat(Qt.PlainText)
        apply_it = box.addButton("Update scene", QMessageBox.AcceptRole)
        box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(apply_it)
        box.exec()
        if box.clickedButton() is not apply_it:
            return

        leaf = self.session.path()
        self.session.set_scene(proposal.applied_to(scene, leaf_id=leaf[-1].id if leaf else None))
        self.refresh_panels()
        self._refresh_composer()
        self._reassemble_inspector()
        self.statusBar().showMessage("Scene updated from the story", 5000)

    def _on_lore_changed(self) -> None:
        self._story_edited(LORE)

    def reembed_lore(self) -> None:
        """Rebuild every vector — for when the model changed outside the app."""
        if self.session is None or self._busy:
            return
        if self.session.embeddings is None:
            self.statusBar().showMessage(
                "No embeddings endpoint configured — retrieval is using keywords", 6000
            )
            return
        if self.session.in_private:
            # Nothing but the scene's own model is called while it is open
            # (the session refuses too); the button is paused with the rest.
            self.statusBar().showMessage(self._say(REEMBED_PAUSED), 8000)
            return
        self._start(
            self._reembed_job, streaming=False, busy_text="Embedding the lorebook…", job="Embedding"
        )

    def _reembed_job(self):
        assert self.session is not None
        vectors = self.session.reembed_lore()
        entries = sum(1 for entry in self.session.bundle.lore if entry.id in vectors)
        parts = len(vectors) - entries
        also = f" and {parts} parts of those sent condensed" if parts else ""
        yield SessionNotice(f"Embedded {entries} lore entries{also}")

    def _on_held_changed(self, character_id: str) -> None:
        """Taking up a character hands them the voice, and the scene follows them.

        Someone the scene knows to be elsewhere is not pulled into it: the
        story moves to where they are (StorySession.hold). Human testing found
        the other half of this: holding Paul while the roster said he was
        elsewhere told the model the author's own character couldn't see or
        hear the scene, and since only present characters can be speakers, the
        turn went in as a first-person Director message instead.
        """
        if self.session is None:
            return
        moved = self.session.hold(character_id or None)
        self._refresh_scene_panel()
        self._refresh_composer()
        if character_id:
            self.composer.select_speaker(character_id)
        self._reassemble_inspector()
        if moved:
            name = next((c.name for c in self.session.cast if c.id == character_id), "them")
            self.statusBar().showMessage(
                f"The scene moves to {name}. The next passage fills in who is with them.", 8000
            )

    def _refresh_composer(self) -> None:
        assert self.session is not None
        story = self.session.story
        self.composer.refresh(
            # A chat's characters are for their pictures: nobody to speak as.
            [] if story.chat else self.session.visible_cast(),
            story.scene,
            story.held_character_id,
            default_length=story.style.response_style,
        )
        self.composer.set_default_agency(story.defaults.agency_mode)
        # A character played by their own model: their answers can be shown.
        self._sync_answers_action()

    def _on_style_changed(self) -> None:
        self._story_edited(STYLE)

    def _reassemble_inspector(self) -> None:
        """Re-derive the prompt because story state changed since the last turn.

        The inspector otherwise keeps showing the last request that was sent,
        which is what you want straight after a turn and misleading after an
        edit, an archival or a change to the cast, scene or held character.
        """
        if self.session is None:
            return
        self.session.last_prompt = None
        self.refresh_inspector()
        # What changed may be the lore, its rules or the budget.
        self._sync_always_on()

    def refresh_inspector(self) -> None:
        if self.session is None:
            return
        prompt = self.session.last_prompt
        if prompt is None:
            draft = self.composer.text() or "(nothing typed yet)"
            if self.composer.is_question():
                prompt = self.session.assemble_question(draft)
            else:
                prompt = self.session.assemble(self._current_turn(draft))
        self.inspector.show_prompt(
            prompt,
            model=self.session.model,
            params=config_params(self.session.config, "story", self.session.model),
            use_cache_control=self.session.uses_cache_control(),
            approximate=self.estimator.is_approximate,
            warnings=self._prompt_warnings(),
            extra_body=self.session.route_for("story"),
            # What the story hides (the storyteller's notes) only when asked.
            secrets=self.config.show_plot_spoilers,
        )
        self.status_strip.set_budget(prompt.budget, approximate=self.estimator.is_approximate)

    def _prompt_warnings(self) -> list[str]:
        stale = stale_voicing_notes(self.session.story.style.notes, self.session.cast)
        if not stale:
            return []
        return [
            f"Style notes say who plays whom ({len(stale)} sentence"
            f"{'s' if len(stale) != 1 else ''}): the roster already does, and changes when "
            "you switch. Remove them from Style → Other notes, or let a settings review do it."
        ]

    def open_settings(self, tab: str = "", *, kitani: bool = False) -> None:
        """`tab`: the page to open on, by its label ("Images"). `kitani`: the
        welcome's Set up Kitani, Kitani filled in (`begin_with_kitani`)."""
        # Applying settings replaces the provider and saves the story, and the
        # worker is the only writer while it runs.
        if self._busy:
            self.statusBar().showMessage(
                "Settings can be opened once the story's current job is done.", 6000
            )
            return
        if self._settings_paused():
            return
        story = self.session.story if self.session else None
        model_before = [self.session.model if self.session else None]
        dialog = SettingsDialog(
            self.config,
            story,
            self,
            catalog=self.catalog,
            image_catalog=self.image_catalog,
            video_catalog=self.video_catalog,
            fetch_models=not self.use_mock,
            root=self.root,
            unlock=self.unlock_keychain,
        )
        if tab:
            for index in range(dialog.tabs.count()):
                if dialog.tabs.tabText(index) == tab:
                    dialog.tabs.setCurrentIndex(index)
        if kitani:
            dialog.begin_with_kitani()
        self._settings_dialog = dialog

        def applied() -> None:
            # Save, the dialog staying open: everything a Save and Close does,
            # now, and the chat's model compared with what was saved next time.
            self._settings_saved(story, model_before[0])
            model_before[0] = self.session.model if self.session else None

        def keys_filled() -> None:
            # A Save there read the keys the keychain held back, as Unlock does.
            self.unlock_button.setVisible(keys_held_back(self.config, self.root))
            self._keys_renewed()

        dialog.saved.connect(applied)
        dialog.keys_filled.connect(keys_filled)
        try:
            accepted = dialog.exec() == SettingsDialog.Accepted
        finally:
            self._settings_dialog = None
        # Freed once closed: kept as the window's child, every Settings opened
        # stayed, each holding in its fields the keys typed there, Cancel too.
        dialog.deleteLater()
        if accepted:
            self._settings_saved(story, model_before[0])

    # --- Unlock -----------------------------------------------------------------

    def unlock_keychain(self) -> None:
        """Unlock (the status bar's, Settings'): the keychain asks for its
        password where the desktop asks, once, with nothing waiting for it here
        (keychain.unlock), so Cancel, Close and Quit stay the author's. Once
        it is given, the keys it held back are read (`_keychain_answered`)."""
        said = keychain.unlock(lambda unlocked: post(self, self._keychain_answered, unlocked))
        if said == keychain.OPEN_ALREADY:
            self._keychain_answered(True)
            return
        self.unlock_button.setEnabled(False)
        self.statusBar().showMessage(
            "The keychain asks for its password: enter it where your desktop asks for it, "
            "and the API keys are read then.",
            20000,
        )

    def _keychain_answered(self, unlocked: bool) -> None:
        """The prompt was answered. Unlocked: the keys read off this thread
        (`refill_keys`, each read with the keychain's own limit), then put in
        (`_keys_refilled`). Left locked: Unlock offered again."""
        dialog = self._settings_dialog
        if dialog is not None:
            dialog.keychain_answered(unlocked)
        if not unlocked:
            self.unlock_button.setEnabled(True)
            self.statusBar().showMessage(
                "The keychain stayed locked: its password wasn't given. Unlock keychain… "
                "asks again.",
                20000,
            )
            return
        if self._refilling:
            return  # Unlock pressed twice, one prompt answered: read once
        self._refilling = True
        copy = copy_config(self.config)
        run_detached(
            self, lambda: refill_keys(copy, self.root), self._keys_refilled, name="keys-refill"
        )

    def _keys_refilled(self, result: tuple[Config, str | None] | None, error: str | None) -> None:
        self._refilling = False
        if error is not None or result is None:
            self.unlock_button.setEnabled(True)
            self.statusBar().showMessage(f"The API keys couldn't be read: {error}", 20000)
            return
        refilled, note = result
        filled = keep_refilled(self.config, refilled, self.root)
        held = keys_held_back(self.config, self.root)
        self.unlock_button.setEnabled(True)
        self.unlock_button.setVisible(held)
        dialog = self._settings_dialog
        if dialog is not None:
            dialog.keys_read()
        if filled:
            self._keys_renewed()
        said = "The API keys kept in the keychain are read." if filled else ""
        message = " ".join(x for x in (said, note or "") if x)
        if message:
            self.statusBar().showMessage(message, 20000)

    def _keys_renewed(self) -> None:
        """The keys read after Unlock, in use: the provider and embeddings made
        again with them (as a Settings save does), once no job holds them."""
        if (
            self._busy
            or self._settings_dialog is not None
            or self._story_in_use()
            or (self._collection is not None and self._story_in_use(self._collection))
            or QApplication.activeModalWidget() is not None
        ):
            # A job uses the provider until it ends, and Settings' own Save
            # renews it; so does a dialog's own thread (a picture's prompt, a
            # draft, Write with AI), whose call was cut off, and may have
            # been paid for, when the provider was closed under it: looked
            # at again shortly.
            QTimer.singleShot(1000, self, self._keys_renewed)
            return
        self._discard_provider()
        self._renew_collection_provider()
        if self.session is not None:
            self.session.provider = self._current_provider()
            self.session.embeddings = self._current_embeddings()
            self.lore_panel.set_embeddings_available(self.session.embeddings is not None)
        else:
            # The first-run welcome gives way, or says what is still missing.
            self.reload_transcript()
        self._update_controls()

    def _settings_saved(self, story: Story | None, model_before: str | None) -> None:
        """What saving Settings does: the settings written, the provider, keys and
        embeddings renewed, the open story saved and reassembled, the lists and
        controls brought up to date. On Save and Close, and on Save, which keeps
        the dialog open."""
        if self._may_save_settings():
            # the author's own doing: a locked keychain is asked for its password
            # here, once (keychain.users_own), and never by a save after anything else
            with keychain.users_own():
                saved = self._save_config()
            if not saved:
                self._say_not_saved("Settings not saved", "Your settings")
        if keychain.last_problem and self.config.key_storage == "keychain":
            self.statusBar().showMessage(
                f"API keys are in config.json for now: {keychain.last_problem}.", 20000
            )
        self._discard_provider()
        self._renew_collection_provider()
        if self.session is not None:
            # Undo restores the story's settings wholesale; after a save
            # here it would take these edits with it.
            self.session.forget_review_undo()
            self.session.save()
            self.session.provider = self._current_provider()
            self.session.embeddings = self._current_embeddings()
            self.lore_panel.set_embeddings_available(self.session.embeddings is not None)
            self._reassemble_inspector()
            # Another embeddings model, budget or storyteller: the lore's
            # vectors for the turns, made ahead.
            self._lore_vectors_later()
            # The budget or the archival switch may have changed, and
            # with them the cast's room.
            self.refresh_summaries()
            self._cast_changed_soon()
            if self.in_chat and self.session.model != model_before:
                self._chat_model_changed(model_before or "")
        else:
            # The first-run welcome gives way, or says what is still missing.
            self.reload_transcript()
        # Which stories' models differ from the settings may have changed.
        self.stories.refresh(selected_id=story.id if story is not None else None)
        self._update_controls()

    def open_prompt_editor(
        self, import_path: Path | None = None, import_data: bytes | None = None
    ) -> None:
        """File → Prompts (advanced)…: the texts for this story and for every
        story. `import_path`: a prompt set from File → Import…, taken in as
        the editor's Import… takes one (`import_data`: its bytes, read
        already)."""
        if self._busy or self._settings_paused():
            return
        story = self.session.story if self.session else None
        dialog = PromptEditorDialog(self.config, story, root=self.root, parent=self)
        if import_path is not None and not dialog.import_set(import_path, data=import_data):
            dialog.deleteLater()
            return
        accepted = dialog.exec() == PromptEditorDialog.Accepted
        if accepted:
            dialog.apply_to(self.config, story)
        dialog.deleteLater()  # read, then freed: kept, every one opened stayed
        if not accepted:
            return
        if self._may_save_settings() and not self._save_config():
            self._say_not_saved("Prompts not saved", "The prompts for every story")
        if self.session is not None:
            # Undo restores the story's settings wholesale; after a save here
            # it would take these edits with it.
            self.session.forget_review_undo()
            self.session.save()
            self.style_panel.set_style(self.session.story.style, texts=self.session.texts)
            self._reassemble_inspector()
        self._update_controls()

    def _update_controls(self) -> None:
        busy = self._busy
        has_story = self.session is not None
        can_continue = has_story and self.session.can_continue()
        self._refresh_model_button()
        self.transcript.offer_continue(can_continue)
        self.transcript.offer_for_scene(self._open_scene())
        self.composer.set_busy(
            busy,
            has_story=has_story,
            can_regenerate=self._can_regenerate(),
            can_continue=can_continue,
            background=self._background,
            queued=self._queued is not None,
        )
        self._sync_retake_actions()
        # Edit and ⋯ on every message are off too (the worker is the only
        # writer); an editor already open keeps its text until the job ends.
        self.transcript.set_busy(busy)
        self.held_away.put_back_button.setEnabled(not busy)
        self.stories.setEnabled(not busy)
        self.close_story_action.setEnabled(has_story and not busy)
        self.close_story_action.setVisible(has_story)
        self.story_menu.menuAction().setVisible(has_story)
        self.status_strip.set_routes(self.session.route_checks() if has_story else [])
        self.settings_action.setEnabled(not busy)
        self.prompts_action.setEnabled(not busy)
        # With no story the inspector shows its empty page, not greyed forms
        # that look usable and answer nothing (their scrollbars included).
        self.right_tabs.show_empty(not has_story)
        self._sync_inspector_dock(has_story)
        self._sync_dock_title()
        self.cast_panel.setEnabled(has_story)
        self.scene_panel.setEnabled(has_story)
        self.plot_panel.setEnabled(has_story)
        self.clock_button.setEnabled(has_story and not busy)
        self.summaries_panel.setEnabled(has_story)
        self.style_panel.setEnabled(has_story)
        # Looked through, not changed, while a job runs (gui/busy_lock.py).
        for lock in self._busy_locks:
            lock.set_locked(busy)
        self.find_action.setEnabled(has_story)
        self.find_button.setEnabled(has_story)
        # A chat's too: its characters are there for their pictures.
        self.board_action.setVisible(has_story)
        if self.session is not None:
            # A story that has begun keeps its person and tense.
            self.style_panel.set_started(bool(self.session.nodes))
        self.lore_panel.setEnabled(has_story)
        self.last_review_action.setEnabled(
            has_story and not busy and bool(self.session and self.session.last_review)
        )
        self.undo_review_action.setEnabled(
            has_story and not busy and bool(self.session and self.session.review_undo)
        )
        for action in (
            self.setup_action,
            self.review_action,
            self.import_plot_action,
            self.write_plot_action,
            self.edit_plot_action,
            self.restart_action,
            self.export_action,
            self.archive_action,
            self.markdown_action,
            self.chapter_markdown_action,
            self.usage_action,
        ):
            action.setEnabled(has_story and not busy)
        # A private scene freezes the plot and the setup (session
        # `_refuse_in_private`): offered, they only refused.
        if self.in_private:
            for action in (
                self.setup_action,
                self.import_plot_action,
                self.write_plot_action,
                self.edit_plot_action,
            ):
                action.setEnabled(False)
                action.setStatusTip("Paused while the private scene is open: end it first")
        else:
            self.setup_action.setStatusTip("The story's world, style, opening, cast and models")
            self.import_plot_action.setStatusTip(
                "Give this story the facts and events from a plot file (.md)"
            )
            self.edit_plot_action.setStatusTip(EDIT_PLOT_TIP)
            self.write_plot_action.setStatusTip(WRITE_PLOT_TIP)
        unstarted = has_story and not (self.session and self.session.nodes)
        self.start_action.setEnabled(unstarted and not busy)
        # Once the story has begun it can only restart: greyed for good, it
        # was one more item to read past.
        self.start_action.setVisible(unstarted and not self.in_chat)
        # A follow-up changes a story before it begins (Review settings, one
        # under way), and a plot whenever the story has one.
        self.follow_up_action.setVisible(unstarted and not self.in_chat)
        self.follow_up_action.setEnabled(unstarted and not busy and not self.in_private)
        has_plot = bool(self.session and self.session.story.plot is not None)
        self.follow_up_plot_action.setVisible(not self.in_chat)
        self.follow_up_plot_action.setEnabled(
            has_story and has_plot and not busy and not self.in_private and not self.in_chat
        )
        self._update_image_controls()
        self._update_video_controls()
        self._update_private_controls()
        # What only a story has isn't shown in a chat: greyed for good, each
        # was one more item to read past (as Start story… once it has begun).
        self._update_suggestions_action()
        for action in (
            self.review_action,
            self.story_suggestions_action,
            self.import_plot_action,
            self.write_plot_action,
            self.edit_plot_action,
            self.last_review_action,
            self.undo_review_action,
        ):
            action.setVisible(not self.in_chat)
        # A chat has none of the plot's four: the submenu goes with them.
        self.plot_menu.menuAction().setVisible(not self.in_chat)
        if self.in_chat:
            # And nothing written for a memory-only chat.
            for action in (
                self.start_action,
                self.review_action,
                self.import_plot_action,
                self.write_plot_action,
                self.edit_plot_action,
                self.last_review_action,
                self.undo_review_action,
            ):
                action.setEnabled(False)
        # A memory-only chat's pictures are kept in memory with it
        # (storage.picture_store), and it can be exported (a backup,
        # Markdown) but not restarted or made a scenario: not shown, as above.
        for action in (self.restart_action, self.export_action):
            action.setVisible(not self.memory_chat)

    def _may_close(self, running: bool) -> bool:
        """Every question closing the window asks, before anything is stopped:
        a turn waiting to go, a message's edit, a memory-only scene or
        chat, and what can't be saved (with a job `running`, once it is done:
        closeEvent), none of them let go until all are answered; then pictures
        and videos still being made, which stop as soon as they are answered
        (window_images, window_videos)."""
        if self._queued is not None:
            if not self._may_lose_queued():
                return False
            self._lose_agreed = True
        if not self._private_may_close():
            return False
        if not running and not self._unsaved_allows_close():
            return False
        return self._images_allow_close() and self._videos_allow_close()

    def _may_lose_queued(self) -> bool:
        """Closing with a turn still waiting to go: asked, Keep playing first."""
        text = (self._queued_text or ("", None))[0]
        shown = text if len(text) <= 120 else text[:117] + "…"
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle("A turn is waiting")
        box.setText("A turn is still waiting to be sent. Close anyway and lose it?")
        box.setInformativeText(shown)
        box.setTextFormat(Qt.PlainText)
        lose = box.addButton("Close and lose it", QMessageBox.DestructiveRole)
        keep = box.addButton("Keep playing", QMessageBox.RejectRole)
        box.setDefaultButton(keep)
        box.exec()
        return box.clickedButton() is lose

    def showEvent(self, event) -> None:  # noqa: N802 - Qt naming
        super().showEvent(event)
        self._fit_centre_width()
        if not self._tokenizer_warming:
            # Once, at the first show, when the splitter has its height.
            QTimer.singleShot(0, self, self._apply_composer_height)
            self._tokenizer_warming = True
            QTimer.singleShot(WARM_UP_DELAY_MS, self, self._warm_tokenizer)
            QTimer.singleShot(WARM_UP_DELAY_MS, self, self._move_keys_to_keychain)
            QTimer.singleShot(WARM_UP_DELAY_MS, self, self._maybe_start_phone)
            QTimer.singleShot(WARM_UP_DELAY_MS, self, self._warn_store_python)

    def _warm_tokenizer(self) -> None:
        """tiktoken reads its vocabulary on first use (~0.25s, holding the
        interpreter): off the GUI thread, and once the window is up. Started
        while the window was being built, it took most of that time from the
        window's first paint. A story opened meanwhile waits a moment for the
        rest of the load, and no longer than that (engine/tokens.py)."""
        warm_up()

    def _warn_store_python(self) -> None:
        """On the Microsoft Store's Python the data folder is kept inside
        Python's package and goes when it is uninstalled
        (`paths.hidden_by_store_python`). Said at every start, as long as it
        is so: the author's call (Nov 10 2026)."""
        home = self.root or data_home()
        hidden = hidden_by_store_python(home)
        if hidden is None:
            return
        box = self._store_python_box(home, hidden)
        box.exec()
        if box.clickedButton() is box.property("open_button"):
            # File Explorer runs outside Python's package: it sees the real files.
            user_launch.open_for_user(QUrl.fromLocalFile(str(hidden)))

    def _store_python_box(self, home: Path, hidden: Path) -> QMessageBox:
        box = QMessageBox(
            QMessageBox.Warning,
            "Python from the Microsoft Store",
            store_python_warning(home, hidden),
            QMessageBox.Ok,
            self._dialog_parent(),
        )
        box.setTextFormat(Qt.PlainText)
        box.setProperty("open_button", box.addButton("Open that folder", QMessageBox.ActionRole))
        box.setDefaultButton(QMessageBox.Ok)
        return box

    def _move_keys_to_keychain(self) -> None:
        """Keys an older config.json holds in plain text go into the keychain
        once the window is up (opening it costs ~60 ms), and the author is
        told. With no keychain they stay, as Settings says."""
        if not keychain.keys_in_file(self.config):
            return
        self._save_config()
        if not keychain.keys_in_file(self.config):
            self.statusBar().showMessage(
                f"Your API keys and passwords were moved out of config.json into "
                f"{keychain.where()}.",
                15000,
            )

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt naming
        self._lose_agreed = False
        # The editor's unsaved file gets its own say before the app goes: a
        # question as any below, so nothing that waits goes behind it. (Asked
        # before the window marked itself as closing, a turn waiting for the
        # reads was sent behind "Save the changes to this plot file first?",
        # and whether to lose it was never asked.)
        if self._plot_editor is not None and self._plot_editor.isVisible():
            asked, self._asked_to_close = self._asked_to_close, True
            try:
                self._plot_editor.close()
            finally:
                self._asked_to_close = asked
            if self._plot_editor.isVisible():
                self._close_called_off()
                event.ignore()
                return
        running = self._job_running()
        if not self._close_when_idle:
            # Every question first, before anything is stopped: answered
            # Cancel, the job goes on and the window is as it was. The job
            # used to be stopped first, and a Cancel after it left the window
            # half finished, to close by itself when the next job ended.
            self._asked_to_close = True
            try:
                may = self._may_close(running)
                if may and running and not self._job_running():
                    # It ended while a question was up: nothing is left to stop,
                    # and nothing would have closed the window. It stayed, saying
                    # it was stopping, until the end of the next turn closed it.
                    may = self._unsaved_allows_close()
            finally:
                self._asked_to_close = False
            if not may:
                self._close_called_off()
                event.ignore()
                return
            if self._job_running():
                # Agreed lost, to close: back where it was written all the
                # same, not thrown away. Should the window stay after all
                # (what can't be saved, or a picture, asked about once the
                # job has stopped), it was in neither the story nor the box.
                self._drop_queued()
                # Waiting here with a timeout could save under the worker and
                # destroy a running thread. Close once thread.finished says it
                # is done instead (the Stop reaches every wait of a job's in
                # moments), or, should it still run after LET_GO_MS, let it
                # go (`_let_go_of_job`): it saves nothing from then on, the
                # story stands as last saved, and the process ends without
                # waiting for it. It used to close only when the job ended,
                # if ever.
                if self._worker is not None:
                    self._worker.stop(for_good=True)
                self._close_when_idle = True
                self.statusBar().showMessage("Stopping — closes when the current response ends")
                # For this job alone: the close called off and another job
                # begun and closed on within the wait, the first timer let go
                # of the second at once.
                stopping = self._thread
                QTimer.singleShot(LET_GO_MS, self, lambda: self._let_go_of_job(stopping))
                event.ignore()
                return
        elif running:
            event.ignore()  # still stopping: thread.finished closes the window
            return
        elif not self._job_let_go and not (
            self._unsaved_allows_close()
            and self._images_allow_close()
            and self._videos_allow_close()
        ):
            # The job is done; only what couldn't be saved, or a picture or
            # video begun while it stopped, is asked about, and kept, the
            # window stays as the job left it: what it brought is offered now
            # (`_finish_job` offered nothing, closing). Left waiting, a scene's
            # summary that was stopped was asked about after the next turn.
            # With the job let go of nothing is asked: the window can't stay,
            # as nothing more of the story would be kept.
            self._close_when_idle = False
            event.ignore()
            # In place of "Stopping — closes when…", which it won't now.
            self.statusBar().showMessage("Not closed. What was being written was stopped.", 8000)
            QTimer.singleShot(0, self, self._offer_what_came)
            return
        # A turn waiting to go, its job ended behind the question, is lost as agreed.
        self._queued = None
        self._queued_text = None
        self._queued_origin = "desktop"
        # From here on it closes, and every step is taken whatever another
        # raises: a full disk used to stop it at the first save, with phone
        # access and tor still running and the rest never kept.
        for step in self._closing_steps(self._job_let_go):
            self._go_on_past(step)
        self._saves_retry.stop()
        self._settings_soon.stop()
        super().closeEvent(event)
        self.closed.emit()

    def _close_called_off(self) -> None:
        """A question of closing was answered "stay": what was held back
        behind it goes on now."""
        if self._queued is not None and self._lose_agreed:
            # "Close and lose it", and then the window didn't close (a later
            # question called it off): the turn is neither sent, which was
            # paid for though the author had just said to lose it, nor lost.
            self._drop_queued()
        elif self._queued is not None and not self._busy:
            # What it waited for ended behind the question: it goes now.
            QTimer.singleShot(0, self, self._run_queued)
        elif self._choices_held and self._queued is None:
            QTimer.singleShot(0, self, self._offer_choices)
        self._choices_held = False
        self._start_waiting()  # a new look's row, held back the same way

    def _job_running(self) -> bool:
        """Whether a job still holds the window, until its end has been taken in
        (`_on_generation_finished`), not only while its thread runs: closed
        between the two, a turn waiting to go was lost without a question, and
        a failure was said over no window. One let go of (`_let_go_of_job`)
        no longer does."""
        return self._busy and self._thread is not None and not self._job_let_go

    def _closing_steps(self, let_go: bool) -> list[Callable[[], object]]:
        """What closing the window does once nothing more is asked, in order.
        `let_go`: its job couldn't be ended (`_let_go_of_job`)."""
        steps: list[Callable[[], object]] = []
        if not let_go:
            # What the answers agreed to lose, now that nothing else writes the story.
            steps.append(self._discard_memory_scene)
        steps += [
            self.stories.stop_search,
            self.stop_link_fetch,
            # Nothing else is waited for: the model listings, attestations, the
            # hosts fetch and a speed test run on daemon threads (gui/workers.py),
            # and what they bring back now is dropped. Quitting waited up to 35
            # seconds for each of them in turn, and a QThread still running after
            # that was destroyed, which aborts. A speed test's requests are ended.
            speed_tests().stop_all,
            # The phones are told it stopped, nothing listens any more, tor ends:
            # waited for here (a bounded while), so none outlives us holding its lock.
            self.stop_phone_access,
            self._end_tor_now,
            # Under a full page the composer and the docks are put away: their
            # sizes are remembered as the story has them.
            lambda: self.show_collection(False),
            lambda: self.show_lorebooks(False),
            lambda: self.show_cast_board(False),
            # Nothing more is set going: a job out ends with the story's close.
            self._lore_vectors_soon.stop,
            self._lore_vectors_timer.stop,
        ]
        if self.session is not None and not let_go:
            steps += [self.session.close, self.session.save]
        steps.append(self._close_collection)
        if not let_go:
            steps.append(self._discard_provider)  # in use still by the job let go of
        steps += [
            self._remember_layout,
            # Not waited for long behind a save of the job's (one let go of may
            # hold the config's lock for good).
            lambda: self._save_config(wait=CLOSE_SAVE_WAIT_SECONDS),
        ]
        return steps

    def _ended_unheard(self, thread: QThread) -> None:
        if self._thread is thread:
            self._on_generation_finished()

    def _let_go_of_job(self, stopping: QThread | None = None) -> None:
        """The window is closing and its job hasn't ended LET_GO_MS after
        its Stop (a wait no Stop reaches: a disk or a share that has gone, a
        call into a library): let go of (gui/workers.let_go), so nothing it
        writes from now on reaches the disk and the story stands as last
        saved (`StorySession.let_go`), and the window closes. The process
        ends without waiting for it (gui/app.py `_leave`)."""
        thread = self._thread
        if not self._close_when_idle or thread is None:
            return
        if stopping is not None and thread is not stopping:
            return  # the job it was set for has ended; this is another
        if not thread.isRunning():
            # Ended, and heard of in a moment; or never started (no thread to be
            # had), which nothing will be heard of: the window couldn't be closed.
            QTimer.singleShot(0, self, lambda: self._ended_unheard(thread))
            return
        self._job_let_go = True
        let_go(thread, self._worker)
        if self.session is not None:
            self.session.let_go()
        self.statusBar().showMessage(
            "Closing: the response couldn't be stopped in time and is left unsaved"
        )
        self.close()
