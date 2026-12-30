"""Turn orchestration: assemble, stream, record, persist.

This is the seam the GUI will sit on in Phase 2 — it has no GUI imports and no
knowledge of Qt, so the same code path serves the CLI and the window. It owns
the story bundle in memory and writes it back after each turn.
"""

from __future__ import annotations

import json
import random
import threading
import time
import traceback
import weakref
from collections.abc import Callable, Collection, Generator, Iterator, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sealedlore.call_log import CALLS
from sealedlore.engine import background
from sealedlore.engine.archival import (
    PathSplit,
    build_summary_messages,
    chapter_number,
    chapter_numbers,
    characters_in,
    mark_stale,
    plan_chunk,
    render_chunk,
    split_path,
    summary_unfit,
    swap_covered,
    turns_in,
)
from sealedlore.engine.authoring import (
    EVIDENCE_REPLIES,
    REVIEW_MAX_TOKENS,
    REVIEW_TEMPERATURE,
    apply_change,
    build_review_messages,
    ordered_for_apply,
    parse_review,
    render_exchange,
    render_prompt_catalogue,
    render_whole_prompt,
    reply_nodes,
    review_prompt_keys,
    review_system,
    settings_view,
)
from sealedlore.engine.branches import (
    Branch,
    MapLane,
    branch_starts,
    branches,
    line_left,
    map_columns,
    next_branch_name,
    unique_branch_name,
)
from sealedlore.engine.card_fill import (
    CARD_FILL_MAX_TOKENS,
    CardFill,
    FillMode,
    build_card_fill_messages,
    parse_card_fill,
)
from sealedlore.engine.catalog import ModelInfo, chat_models
from sealedlore.engine.characters import (
    build_extraction_messages,
    card_from_suggestion,
    known_names,
    mentioned,
    parse_suggestions,
)
from sealedlore.engine.chronicle import (
    chronicle_at,
    day_of,
)
from sealedlore.engine.competence import build_inference_messages, parse_tiers
from sealedlore.engine.continuation import (
    NOT_CONTINUABLE,
    carried_start,
    continuable,
    continue_request,
    continued,
    pieces,
    repeat_length,
    text_digest,
)
from sealedlore.engine.dice import explain, roll_for
from sealedlore.engine.director import (
    render_story_time_block,
)
from sealedlore.engine.ledger import build_ledger_messages, check_ledger, ledger_on, normalised
from sealedlore.engine.lore_cast import (
    LORE_CAST_MAX_TOKENS,
    LoreCast,
    build_lore_cast_messages,
    parse_lore_cast,
)
from sealedlore.engine.lore_people import (
    FIND_MAX_TOKENS,
    SPLIT_MAX_TOKENS,
    FoundPerson,
    FoundRules,
    LorePeople,
    Placement,
    Shown,
    TakenApart,
    batches,
    find_messages,
    parse_find,
    parse_split,
    shown_entries,
    single,
    split_messages,
    take_apart,
)
from sealedlore.engine.lore_pick import (
    JEV_THRESHOLD,
    PICK_MAX_TOKENS,
    build_pick_messages,
    choose_picked,
    jev_batches,
    jev_state,
    parse_pick,
    pick_candidates,
    scene_line,
)
from sealedlore.engine.model_tuning import tuned_texts
from sealedlore.engine.part_make_up import (
    MAKE_UP_MAX_TOKENS,
    build_make_up_messages,
    character_from_reply,
)
from sealedlore.engine.pricing import estimate_cost
from sealedlore.engine.prompt import (
    SECTION_REMINDER,
    AssembledPrompt,
    AssemblyOptions,
    TurnRequest,
    as_shown,
    assemble_chat,
    assemble_prompt,
    assemble_question,
    scene_time_shown,
)
from sealedlore.engine.prompt_edits import texts_in_force
from sealedlore.engine.prompt_texts import PromptTexts
from sealedlore.engine.reactions import answers_turn
from sealedlore.engine.recall import RecallItem
from sealedlore.engine.retrieval import (
    LoreLayout,
    RetrievalReport,
    content_hash,
    cosine_scores,
    embedding_text,
    keyword_window,
    lore_layout,
    query_text,
    select_lore,
    turn_query,
    turn_ranking,
)
from sealedlore.engine.revision import (
    NOT_REVISABLE,
    NOTHING_ASKED,
    SECTION_REVISE,
    SECTION_REVISE_FROM,
    nothing_came,
    revisable,
    revise_request,
)
from sealedlore.engine.routing import (
    HostPrice,
    RouteCheck,
    check_route,
    describe_sent,
    role_in_use,
    routable,
    route_body,
)
from sealedlore.engine.scene_state import (
    SCENE_LOG_KEPT,
    closed_entry,
    describe_changes,
    diff,
    log_on_path,
    move_into_cast,
    move_out_of_cast,
    rename_in_scene,
    same_person,
    scene_at,
    snapshot_index,
)
from sealedlore.engine.scene_update import (
    READ_MAX_TOKENS,
    SEED_CONTEXT_NODES,
    Resolved,
    SceneDelta,
    SceneProposal,
    build_read_messages,
    build_scene_messages,
    cut_to,
    parse_delta,
    parse_scene,
    strict_perspective,
)
from sealedlore.engine.session_archival import LEDGER_MAX_TOKENS, ArchivalRuntime
from sealedlore.engine.session_cast import CastRuntime
from sealedlore.engine.session_followup import FollowUpRuntime, FollowUpUndo
from sealedlore.engine.session_images import ImageRuntime
from sealedlore.engine.session_looks import LooksRuntime
from sealedlore.engine.session_lore_condense import LoreCondenseRuntime
from sealedlore.engine.session_lore_vectors import (
    LORE_VECTORS_COMING,
    LoreVectorsRuntime,
    VectorPlan,
)
from sealedlore.engine.session_merge import MergeRuntime, _close
from sealedlore.engine.session_placeholders import PlaceholdersRuntime
from sealedlore.engine.session_plot import NoticeSeverity, PlotRuntime, SessionNotice
from sealedlore.engine.session_plot_draft import PlotDraftRuntime
from sealedlore.engine.session_portraits import PortraitRuntime
from sealedlore.engine.session_private import PrivateRuntime, checked_where_marked
from sealedlore.engine.session_reactions import ReactionRuntime
from sealedlore.engine.session_reasoning import LISTING_WAIT_SECONDS, ReasoningRuntime
from sealedlore.engine.session_rebuild import RebuildRuntime
from sealedlore.engine.session_recall import EmbeddingStopped, RecallRuntime
from sealedlore.engine.session_record import RecordRuntime
from sealedlore.engine.session_story_suggestions import StorySuggestionsRuntime
from sealedlore.engine.session_suggest import SuggestRuntime
from sealedlore.engine.session_tavern import CONTINUE, NEW_TURN, RETAKE, TavernRuntime
from sealedlore.engine.session_views import ViewsRuntime
from sealedlore.engine.story_plot import plot_uses, take_out_character
from sealedlore.engine.swap import settle_templates, swap_in
from sealedlore.engine.swap_backstory import (
    SWAP_BACKSTORY_MAX_TOKENS,
    add_backstory,
    backstory_from_reply,
    build_swap_backstory_messages,
)
from sealedlore.engine.tokens import TokenEstimator, updated_correction_factor
from sealedlore.engine.validators import locate_quote, mentions
from sealedlore.ids import new_id, utc_now_iso
from sealedlore.models.aside import Aside
from sealedlore.models.authoring import ReviewRecord, SettingsChange, SettingsReview
from sealedlore.models.character import Character, CompetenceTier
from sealedlore.models.config import Config, ModelPrice
from sealedlore.models.embedding import EmbeddingCacheEntry
from sealedlore.models.generation import GenerationParams
from sealedlore.models.lore import LoreEntry
from sealedlore.models.node import (
    DIRECTOR_SPEAKER_ID,
    NARRATOR_SPEAKER_ID,
    AgencyMode,
    Difficulty,
    Node,
    NodeMeta,
    NpcScope,
    ResponseStyle,
    Usage,
)
from sealedlore.models.private import PrivateSpan
from sealedlore.models.route import ROUTE_ROLES, ModelRoute
from sealedlore.models.scene import SceneByHand, SceneLogEntry, SceneSource, SceneState
from sealedlore.models.story import Story
from sealedlore.models.summary import Summary
from sealedlore.models.supporting import CharacterSuggestion
from sealedlore.models.swap import Swap
from sealedlore.providers.base import (
    ChatProvider,
    ChatRequest,
    ProviderError,
    ReasoningDelta,
    StreamCancelled,
    StreamCompleted,
    StreamEvent,
    TextDelta,
    declined,
    parse_usage,
    why_not_whole,
)
from sealedlore.providers.decisions import DecisionsClient, build_decisions_payload
from sealedlore.providers.embeddings import EmbeddingBackend
from sealedlore.providers.privacy import move_refusal, service_words
from sealedlore.providers.wire import should_use_cache_control
from sealedlore.storage.paths import ensure_story_dir, has_folder
from sealedlore.storage.picture_store import DiskPictures, MemoryPictures, PictureStore
from sealedlore.storage.repository import (
    CONFIG_LOCK,
    StoryBundle,
    append_api_log,
    changing_config,
    load_story_bundle,
    save_config,
    save_story_bundle,
)
from sealedlore.threads import BackgroundThread, let_go_here, on_window_thread
from sealedlore.tree import (
    active_path,
    index_nodes,
    link_child,
    move_continuation,
    path_to,
    subtree_ids,
    takes_of,
)

# The model list the review checks suggestions against; refetched after this.
MODELS_MAX_AGE = timedelta(hours=1)
# How many of the endpoint's other models the reviewer is shown, so a model
# suggestion is an id that exists. The full list runs to hundreds.
REVIEW_ALTERNATIVES = 20

# Listed prices move; refetch after this long.
PRICE_MAX_AGE = timedelta(days=7)


def _stale(price: ModelPrice) -> bool:
    if not price.fetched_at:
        return True
    try:
        fetched = datetime.fromisoformat(price.fetched_at)
    except ValueError:
        return True
    return datetime.now(UTC) - fetched > PRICE_MAX_AGE


# How many chunks one turn may archive before giving up and sending a
# shortened window instead. Each round is a paid summariser call, so a budget
# set far too low must not quietly spend its way down to it. Catching up from
# a long story or a lowered budget can legitimately take several chunks at
# once — the cap is against runaway spending, not against a deep catch-up.
MAX_AUTO_ARCHIVE_ROUNDS = 8
# How long closing a story waits, at most, for the jobs still out in the
# background (`close`): all of them together, on the window's thread.
CLOSE_WAIT_SECONDS = 2.0
# And how long for an entry another thread is writing to the API log just then.
CLOSE_LOG_SECONDS = 2.0
# How often a wait a job makes on a thread of its own looks for its Stop.
STOP_POLL_SECONDS = 0.1
# How long the window's thread waits for another thread's save of the settings
# (CONFIG_LOCK, held across the keychain and the disk) when it is the session
# that has something to put in them: as long as the window's own saves wait
# (gui/window_saves.py SAVE_WAIT_SECONDS).
WINDOW_SAVE_SECONDS = 1.0
# The notes kept under one message (`_kept_notice`): the latest, a retake
# or a resent turn can repeat its warnings.
MAX_NOTES = 6
# The most people one scan for new characters may suggest, and the most that
# wait at once: past the second no scan is made (the author hasn't looked,
# each is a call, and every name that waits goes into the next one's request
# and is saved with the story). Neither is reached by a story as it is
# played: a reply that named 50,000 people had them all kept, 12 MB of them,
# to be dismissed one at a time.
SCAN_KEEPS = 50
SUGGESTED_MOST = 500
SUGGESTED_WAITING = (
    "suggested characters are waiting already (the Cast board): add them or dismiss them first"
)
# A private scene open with no model to send it to: one kept on disk, the app
# reopened in it with nothing set under Settings → Private.
PRIVATE_NO_MODEL = (
    "the private scene has no model to send to (Settings → Private); end the scene to go on"
)
# An edit or a new branch refused for having no text (`edit_node`).
EMPTY_MESSAGE = "A message can't be empty: delete it instead."


@dataclass(frozen=True)
class PassageDone:
    """The storyteller's passage is in and saved; what follows is background.

    The scene read and the plot's read come after it. The window lets the
    author write their next turn from here (and queues it if they send before
    the reads finish), since nothing left in the job is theirs to wait for.
    """


@dataclass(frozen=True)
class TurnShape:
    """How the author wants the next passage shaped, right now.

    What the composer's per-turn controls hold: the length, the outcome mode,
    who may be voiced, and the dice settings. `regenerate` takes one so a new
    take follows the controls as they stand rather than the ones the first
    take was sent with.
    """

    response_style: ResponseStyle | None = None
    length_hint: str | None = None
    agency_mode: AgencyMode | None = None
    npc_scope: NpcScope | None = None
    npc_scope_ids: tuple[str, ...] = ()
    difficulty: Difficulty | None = None
    dice_domain: str | None = None


@dataclass(frozen=True)
class Deletion:
    """What deleting a message takes with it, for the confirmation and the report."""

    node_ids: tuple[str, ...]
    # How many of those are on the active path; the rest are other takes and
    # branches below the deleted message.
    on_path: int
    summaries: tuple[Summary, ...]
    asides: tuple[Aside, ...]

    @property
    def other_branches(self) -> int:
        return len(self.node_ids) - self.on_path


@dataclass(frozen=True)
class ReviewSizes:
    """Token estimates for what a settings review can be sent (see review_sizes)."""

    settings: int
    system_prompt: int
    # The per-turn instructions, always sent with the system prompt.
    tail: int
    whole_prompt: int
    # One per reply, newest first.
    exchanges: tuple[int, ...]
    # How many of the newest replies the whole prompt already carries.
    in_prompt: int
    # Passages the author marked as evidence, by node id, newest first, with
    # their sizes; sent whether or not they are among the newest replies.
    marked: tuple[tuple[str, int], ...] = ()
    # The storyteller's prompt texts the review may change (always sent), and
    # the side calls' (sent when the author asks).
    prompt_texts: int = 0
    side_texts: int = 0

    def total(self, replies: int, whole_prompt: bool, side_texts: bool = False) -> int:
        chosen = self.exchanges[:replies]
        skip = self.in_prompt if whole_prompt else 0
        prompt = self.whole_prompt if whole_prompt else self.system_prompt + self.tail
        marked = sum(size for _, size in self.marked)
        texts = self.prompt_texts + (self.side_texts if side_texts else 0)
        return self.settings + prompt + sum(chosen[skip:]) + marked + texts


@dataclass(frozen=True)
class ReviewSnapshot:
    """The settings as they were before a review's changes were applied, so
    they can be put back. Story, cast, supporting and lore: everything a
    change can touch, deep-copied."""

    story: Story
    cast: list[Character]
    supporting: list[Character]
    lore: list[LoreEntry]
    record_id: str | None
    # A move or a supporting rename rewrites the scene on every node, and a
    # model change becomes the provider's default: both come back too.
    scenes: dict[str, tuple[SceneState | None, SceneByHand | None]] = field(default_factory=dict)
    # The scene cards as applying the review left them, the starting scene's
    # and the live one's under their own names: one that reads otherwise by
    # the time of the Undo has been changed since, by hand or by a read.
    applied: dict[str, Any] = field(default_factory=dict)
    provider_model: str | None = None


@dataclass
class GenerationResult:
    node: Node | None
    text: str
    reasoning: str | None
    usage: Usage
    finish_reason: str | None
    stopped_early: bool
    # The model, or its endpoint's filter, declined to write it (`declined`).
    refused: bool = False

    @property
    def unread(self) -> bool:
        """Not read after it is written: stopped partway, or refused. A
        refusal's text is what came before the model stopped, or its words
        about declining, not a passage the story goes on from: the author
        retakes it or rewrites the turn, and a read would have moved the
        roster, the clock and the looks on from it."""
        return self.stopped_early or self.refused


# `StorySession.on_saving`: the session, "story" or "settings", and why it
# couldn't be written, or None for a story that is on disk again. Called on
# whichever thread saved.
SavingWatch = Callable[["StorySession", str, Exception | None], None]


def _as(suggestion: CharacterSuggestion) -> Character:
    """A suggestion as a card, to match names against (`same_person`)."""
    return Character(id="", name=suggestion.name, aliases=list(suggestion.aliases))


CUT_OFF = "The passage was cut off at the length limit"
# A stream that ended with neither a finish reason nor its end marker: a
# gateway closing the connection partway reads as a clean end of stream.
UNFINISHED = "The passage may be cut off"
UNFINISHED_NOTICE = (
    f"{UNFINISHED}: the connection ended before the model said it was done. Continue "
    "carries it on from there; Regenerate writes it again."
)
# A reply the model, or its endpoint's content filter, declined to write.
DECLINED = "The model declined to write this"
# The notes about how a passage ended, which a continuation takes away.
ENDING_NOTES = (CUT_OFF, UNFINISHED, DECLINED)


def declined_notice(completed: StreamCompleted, *, chat: bool = False) -> str:
    """What to tell the author of a passage (or a chat's reply) the model
    declined to write."""
    if completed.finish_reason == "content_filter":
        who = " (the endpoint's content filter stopped it)"
    elif completed.refusal_category:
        who = f" (its reason: {completed.refusal_category})"
    else:
        who = ""
    if chat:
        return (
            f"{DECLINED} reply{who}. What came before it stopped is kept as it was. "
            "Regenerate asks again; a change to the message, or another model, may be what "
            "it takes."
        )
    return (
        f"{DECLINED} passage{who}. What came before it stopped is kept as it was, and the "
        "scene, the plot and the looks weren't read from it. Regenerate asks again; a change "
        "to the turn, or another story model, may be what it takes."
    )


def whole_reply(completed: StreamCompleted | None) -> bool:
    """Whether a reply came back whole: ended by the model of its own
    accord, not stopped, cut off at the limit, left unfinished or declined
    (`NodeMeta.finished`)."""
    return (
        completed is not None
        and not completed.unterminated
        and completed.finish_reason != "length"
        and not declined(completed)
    )


def cut_off_notice(max_tokens: int | None, completed: StreamCompleted) -> str:
    """What to tell the author when a passage stopped at the token limit.

    Live (GLM 5.3): 1,246 of a 1,500-token limit went on reasoning and the
    passage ended mid-sentence, saved as if it were whole.
    """
    raw = completed.raw_usage or {}
    thinking = (raw.get("completion_tokens_details") or {}).get("reasoning_tokens") or raw.get(
        "reasoning_tokens"
    )
    spent = f"; {thinking:,} of them went on the model's reasoning" if thinking else ""
    return (
        f"{CUT_OFF} ({max_tokens or 0:,} tokens{spent}). Continue carries it on from "
        "there; raising Max tokens under Settings → Generation keeps it from happening again."
    )


def added_usage(first: Usage, more: Usage) -> Usage:
    """Two calls' usage as one message's: a passage and its continuation."""
    return Usage(
        prompt_tokens=first.prompt_tokens + more.prompt_tokens,
        completion_tokens=first.completion_tokens + more.completion_tokens,
        cache_creation_tokens=first.cache_creation_tokens + more.cache_creation_tokens,
        cache_read_tokens=first.cache_read_tokens + more.cache_read_tokens,
        cost=first.cost + more.cost,
        cost_estimated=first.cost_estimated or more.cost_estimated,
        cost_reported=first.cost_reported and more.cost_reported,
    )


@dataclass
class _LedgerJob:
    """A ledger update in flight beside a chapter's summary call."""

    request: ChatRequest
    previous: str | None
    thread: threading.Thread | None = None
    reply: tuple[str, StreamCompleted] | None = None
    error: str | None = None


@dataclass
class _LorePick:
    """The lore model's pick for the passage after `node`, made beside the reads."""

    node: Node
    entries: tuple[LoreEntry, ...]
    prose: str
    scene: str
    vectors: dict[str, tuple[float, ...]]
    model: str
    # Everything the thread needs from the session, read before it starts:
    # the passage as it stood, the route (`route_for`), the parameters
    # (`side_params`, which can read the model's facts from the endpoint and
    # save the config), the prompt texts and the embeddings client. The thread
    # itself never touches the session.
    passage: str
    params: GenerationParams
    texts: PromptTexts
    embeddings: EmbeddingBackend | None = None
    route: dict[str, Any] = field(default_factory=dict)
    candidates: list[LoreEntry] = field(default_factory=list)
    request: ChatRequest | None = None
    reply: tuple[str, StreamCompleted] | None = None
    error: BaseException | None = None
    thread: threading.Thread | None = None


# The pick runs beside the reads (~1.5s on DeepSeek V4.1 Flash, p90 3.6s); this
# only bounds a hung call, after which the next turn falls back to similarity.
LORE_PICK_WAIT_SECONDS = 60


def _weak_watch(
    method: Callable[[ChatRequest, StreamCompleted], None],
) -> Callable[[ChatRequest, StreamCompleted], None]:
    ref = weakref.WeakMethod(method)

    def watch(request: ChatRequest, completed: StreamCompleted) -> None:
        found = ref()
        if found is not None:
            found(request, completed)

    return watch


def _weak_lock(method: Callable[[str, Any], str | None]) -> Callable[[str, Any], str | None]:
    """`method` held weakly, as `_weak_watch`: answers None once it is gone."""
    ref = weakref.WeakMethod(method)

    def lock(model: str, found: Any) -> str | None:
        method = ref()
        return method(model, found) if method is not None else None

    return lock


@dataclass
class _SceneRead:
    """A scene read that has been prepared but not yet answered."""

    node: Node
    before: SceneState
    opening: bool
    request: ChatRequest
    log_ref: str
    # Only this was read, the end of the passage: what Continue added to one
    # whose card the author had set.
    added: str = ""


# What is read of a passage's text, beside the scene and the plot: kept by a
# copy of it with the same text (`_carry_state`).
_READ_OF_THE_TEXT = (
    "scene",
    "scene_by_hand",
    "scene_read",
    "scene_shortcuts",
    "looks_wanted",
    "reactions",
    "public_record",
    "public_notes",
    "public_record_of",
    "seen_parts",
    "seen_parts_of",
)


class StorySession(
    PlotRuntime,
    PlotDraftRuntime,
    FollowUpRuntime,
    MergeRuntime,
    ArchivalRuntime,
    RebuildRuntime,
    RecallRuntime,
    ImageRuntime,
    PortraitRuntime,
    PrivateRuntime,
    ReasoningRuntime,
    LooksRuntime,
    CastRuntime,
    SuggestRuntime,
    ReactionRuntime,
    RecordRuntime,
    ViewsRuntime,
    StorySuggestionsRuntime,
    TavernRuntime,
    LoreCondenseRuntime,
    LoreVectorsRuntime,
    PlaceholdersRuntime,
):
    def __init__(
        self,
        bundle: StoryBundle,
        config: Config,
        provider: ChatProvider,
        *,
        root: Path | None = None,
        estimator: TokenEstimator | None = None,
        learn_corrections: bool = True,
        embeddings: EmbeddingBackend | None = None,
        on_saving: SavingWatch | None = None,
    ) -> None:
        self.bundle = bundle
        self.config = config
        # Told when the story or the settings can't be written (a full disk),
        # and then when they are again; the window's (gui/window_saves.py).
        # With nobody to tell (the command line) a save that fails raises.
        self.on_saving = on_saving
        # Why the story's last save failed: what has changed since the one
        # before it is in memory alone. None when the disk has everything.
        self.unsaved: Exception | None = None
        # Log entries the disk had no room for, oldest first.
        self._unlogged: list[dict[str, Any]] = []
        self._settle_models()
        # What each routed call's bill said about its route, latest per route
        # (`route_checks`); `host_price` is the window's lookup of a host's
        # listed price, None where it doesn't know it.
        self._route_lock = threading.Lock()
        self._route_checks: dict[tuple[str, str], tuple[str, RouteCheck]] = {}
        self.host_price: Callable[[str, str], HostPrice | None] | None = None
        self._init_reasoning()
        self.provider = provider
        # Optional by design: with no embeddings endpoint, retrieval falls back
        # to keywords silently (§7).
        self.embeddings = embeddings
        self.root = root
        self.estimator = estimator or TokenEstimator(factors=config.token_correction_factors)
        # Usage reported by a stand-in provider says nothing about a real
        # tokenizer, so callers driving a mock turn this off rather than
        # teaching the estimator from invented numbers.
        self.learn_corrections = learn_corrections
        self.last_prompt: AssembledPrompt | None = None
        self.last_result: GenerationResult | None = None
        # Continue: the last continuation began by writing its passage out
        # again, and the repeat was left out (`_without_repeat`).
        self.repeat_dropped = False
        self.last_retrieval: RetrievalReport | None = None
        # The author's turn it was chosen for: its message's id, and its words.
        self._retrieved_for: tuple[str | None, str] = (None, "")
        # The title and text each entry it holds had then, its names in.
        self._retrieved_as: dict[str, tuple[str, str]] = {}
        self._decisions_client: DecisionsClient | None = None
        # Spend outside a turn or a summary — character scans — waiting for
        # the window to add it to the session's running cost.
        self.unreported_usage: list[Usage] = []
        # A memory-only chat's API log, which is never written (`memory_only`).
        self.memory_log: list[dict[str, Any]] = []
        # Set at the end of `close()`, or by `let_go`: nothing more is logged
        # for the story, on whichever thread a call comes back (the worker's, a
        # picture job's, the portrait prompt writer's second lane).
        self._closed = False
        # How many people the last scan for new characters found and didn't
        # keep (`_keep_suggested`), for its notice.
        self._scan_left_out = 0
        # What waits for the log goes no further either: the story was left
        # while an entry was still being written (`let_go`, `close`).
        self._abandoned = False
        # Whether the story has a folder of its own yet, which only a save makes
        # from then on (`_write_waiting`).
        self._has_folder = not self.memory_only and has_folder(self.story.id, root)
        # Held for `_unlogged` and these flags alone, never while the disk is
        # written: leaving the story waited for a write that had stalled.
        self._closing = threading.Lock()
        # Set while no thread is writing the log (`_write_log`: one at a time).
        self._log_idle = threading.Event()
        self._log_idle.set()
        # A memory-only chat's pictures (`pictures`); a story's are on disk.
        self._memory_pictures: MemoryPictures | None = None
        # Prices fetched for a memory-only chat, never written to the config.
        self._session_prices: dict[str, ModelPrice] = {}
        # Why the last archival's ledger update was refused, if it was.
        self.ledger_problem: str | None = None
        # Cards whose condensed text couldn't be written (session_cast.py).
        self._condense_failed: dict[str, tuple[str, str]] = {}
        # Models whose price couldn't be found this session: don't ask again.
        self._price_misses: set[str] = set()
        # The endpoint's model list, and when it was fetched (see endpoint_models).
        self._models: dict[str, ModelInfo] | None = None
        self._models_at: datetime | None = None
        # The settings before the last review was applied, until something
        # else changes them (see apply_review / undo_review).
        self.review_undo: ReviewSnapshot | None = None
        # What Write with AI was asked for a character, by card and way,
        # until it has answered (gui/card_fill.py).
        self.card_fill_asked: dict[tuple[str, str], tuple[str, str]] = {}
        # The author's follow-ups this session, by target, and what undoes
        # them, newest last (engine/session_followup.py).
        self.follow_ups: dict[str, list] = {}
        self.follow_up_undo: list[FollowUpUndo] = []
        # Passages the author marked as evidence for the next review.
        self.review_marks: list[str] = []
        # A branch named before its first message exists (the review's
        # "Branch before message N"): the message the next turn follows, and
        # the name that turn carries.
        self.pending_branch: tuple[str | None, str] | None = None
        # Dice (§4.2). A seeded Random in tests; the system's everywhere else.
        self.rng = random.Random()
        # A memory-only private scene the app closed in the middle of is gone.
        self.recover_private_spans()
        self._settle_first_scenes()
        # A chat's privacy as it is now, if it has none recorded yet: made
        # just now, or before Nov 14 2026.
        self.settle_chat_privacy()
        self._sync_scene()
        if self.nodes:
            # Under way with nobody named as its {{user}}: whom they play.
            self.settle_placeholder_user()
        elif settle_templates(self.bundle):
            # A plot written with placeholders for its swappable parts
            # (engine/part_words.py): read as written until a swap fills
            # them for someone else.
            self.save()

    @classmethod
    def load(
        cls,
        story_id: str,
        config: Config,
        provider: ChatProvider,
        *,
        root: Path | None = None,
        estimator: TokenEstimator | None = None,
        learn_corrections: bool = True,
        embeddings: EmbeddingBackend | None = None,
        newer_ok: bool = False,
        on_saving: SavingWatch | None = None,
    ) -> StorySession:
        bundle = load_story_bundle(story_id, root=root, newer_ok=newer_ok)
        session = cls(
            bundle,
            config,
            provider,
            root=root,
            estimator=estimator,
            learn_corrections=learn_corrections,
            embeddings=embeddings,
            on_saving=on_saving,
        )
        session.clean_stored_images()
        return session

    # --- state -------------------------------------------------------------

    @property
    def story(self) -> Story:
        return self.bundle.story

    @property
    def cast(self) -> list[Character]:
        return self.bundle.cast

    @property
    def nodes(self) -> list[Node]:
        return self.bundle.nodes

    def full_path(self) -> list[Node]:
        """Every message on the active path, private scenes included: what the
        author sees. Nothing that goes to a model reads this."""
        return active_path(self.nodes, self.story.active_leaf_id)

    def path(self) -> list[Node]:
        """The active path as models may see it: a private scene's messages
        left out (its approved summary stands in for them). Every model-facing
        read goes through here or `_path_to`, which is the leak rule."""
        return self.model_nodes(self.full_path())

    @staticmethod
    def model_nodes(nodes: Sequence[Node], include_span: str | None = None) -> list[Node]:
        """`nodes` without private messages, except those of `include_span`."""
        return [
            node
            for node in nodes
            if node.meta.private_span is None or node.meta.private_span == include_span
        ]

    def _path_to(self, node_id: str) -> list[Node]:
        return self.model_nodes(path_to(self.nodes, node_id))

    def _kept_notice(
        self,
        text: str,
        *,
        node: Node | None = None,
        turn: TurnRequest | None = None,
        severity: NoticeSeverity = "warning",
    ) -> SessionNotice:
        """A warning or a failure: said, and kept under the message it is
        about (`NodeMeta.notes`), which the transcript shows. The status bar
        alone lost it to the next notice within seconds.

        `node` is that message; else the turn's own (`turn.turn_node_id`:
        archival before its passage), else the latest message on the path.
        In a private scene only the scene's own messages take a note: one
        on a public message would be saved even for a memory scene, whose
        own messages, notes and all, `bundle_to_save` never writes.
        """
        if node is None and turn is not None and turn.turn_node_id:
            node = next((n for n in self.nodes if n.id == turn.turn_node_id), None)
        if node is None:
            path = self.full_path() if self.in_private else self.path()
            node = path[-1] if path else None
        if node is not None and self.in_private and node.meta.private_span is None:
            node = None
        if node is not None and text not in node.meta.notes:
            node.meta.notes.append(text)
            del node.meta.notes[:-MAX_NOTES]
            self.save()
        return SessionNotice(text, severity=severity, node_id=node.id if node else None)

    def _failed_notice(
        self,
        text: str,
        exc: BaseException,
        *,
        node: Node | None = None,
        turn: TurnRequest | None = None,
    ) -> SessionNotice:
        """A call that failed, kept as a note; one the author stopped is a
        stop, said and not kept."""
        if isinstance(exc, StreamCancelled):
            return SessionNotice(text)
        return self._kept_notice(text, node=node, turn=turn, severity="failure")

    def _side_failure(self, what: str, exc: BaseException) -> str:
        """What stopped a side call, in words for its notice.

        A failure of the call or of its reply (`ProviderError`, `ValueError`)
        is said as it is. Anything else is a fault of the program's own, most
        likely a reply in a shape its parser never met: caught with the rest
        all the same, since no side call may cost the turn its passage, and
        put in the API log (`side_call_error`, with where it was raised) so
        that it is there to be found, not only read past in a notice.
        """
        if isinstance(exc, (ProviderError, ValueError)):
            return str(exc)
        words = f"{type(exc).__name__}: {exc}"
        self._log(
            "side_call_error",
            {
                "what": what,
                "error": words,
                "traceback": "".join(traceback.format_exception(exc, limit=-8, chain=False)),
            },
        )
        return words

    # --- what the plot has brought into the story -------------------------------

    def character_by_name(self, name: str) -> Character | None:
        lowered = name.strip().lower()
        for character in self.cast:
            if character.name.lower() == lowered:
                return character
            if any(alias.lower() == lowered for alias in character.aliases):
                return character
        return None

    def _settle_models(self) -> None:
        """Once for a story saved before it could go with the settings: it
        was given the default model when it was made, so one still on the
        default follows it from here. One on another model stays there, and
        shows as its own: a model is never changed under a story without a
        word. A chat's model is always its own."""
        defaults = self.story.defaults
        if defaults.models_settled:
            return
        defaults.models_settled = True
        provider = self.config.active_provider()
        if not self.story.chat and provider is not None and defaults.main_model == provider.model:
            defaults.main_model = None
        if defaults.summarization_model == self.config.summarization_model:
            defaults.summarization_model = None

    @property
    def model(self) -> str:
        provider_config = self.config.active_provider()
        default = provider_config.model if provider_config else ""
        return self.story.defaults.main_model or default

    @property
    def summarization_model(self) -> str:
        """§5.2: the story's own, else the one set for every story, else the
        story's main model. A TEE chat's summaries are its own model's: the
        conversation never leaves it."""
        if self.tee_chat:
            return self.model
        return (
            self.story.defaults.summarization_model or self.config.summarization_model or self.model
        )

    @property
    def scene_model(self) -> str:
        """The model that reads the scene after each passage: small and fast is right."""
        return (
            self.story.defaults.scene_model or self.config.scene_model or self.summarization_model
        )

    @property
    def provider(self) -> ChatProvider:
        return self._provider

    @provider.setter
    def provider(self, provider: ChatProvider) -> None:
        """Every provider the session is given reports its routed replies,
        replies that reasoned unasked, and every reply for a TEE/ model's check
        (`_watch_tee`), here (held weakly: a provider outlives the session that
        set it)."""
        self._provider = provider
        provider.route_watch = _weak_watch(self._watch_route)
        provider.reasoning_watch = _weak_watch(self._watch_reasoning)
        provider.tee_watch = _weak_watch(self._watch_tee)
        # The routing client sends the chat's model only where it keeps the
        # privacy the chat was made with (`_privacy_lock`).
        provider.privacy_lock = _weak_lock(self._privacy_lock)

    def _watch_route(self, request: ChatRequest, completed: StreamCompleted) -> None:
        """On whichever thread the reply came back: record what its bill says."""
        sent = request.extra_body.get("provider") or {}
        preferred = None
        order = sent.get("order") or []
        if order and self.host_price is not None:
            preferred = self.host_price(request.model, str(order[0]))
        check = check_route(request.model, sent, completed.usage, preferred)
        key = (request.model, json.dumps(sent, sort_keys=True))
        with self._route_lock:
            self._route_checks[key] = (utc_now_iso(), check)

    def route_checks(self) -> list[tuple[str, RouteCheck, list[str]]]:
        """(when, the latest check, the roles on that route) for each route
        used: what the status bar shows."""
        with self._route_lock:
            found = list(self._route_checks.items())
        roles_by_key: dict[tuple[str, str], list[str]] = {}
        for role in ROUTE_ROLES:
            _role, model = self._role_in_use(role)
            body = self.route_for(role)
            if body:
                key = (model, json.dumps(body["provider"], sort_keys=True))
                roles_by_key.setdefault(key, []).append(role)
        return [(at, check, roles_by_key.get(key, [])) for key, (at, check) in found]

    def role_model(self, role: str) -> str:
        """The model a role's calls go to, its fallbacks followed."""
        return self._role_in_use(role)[1]

    def route_role(self, role: str) -> str:
        """The role whose route a role's calls take, its fallbacks followed."""
        return self._role_in_use(role)[0]

    def route_text(self, role: str) -> str | None:
        """The role's route as it is sent ("Fastest first word · FP8+"), or
        None when its calls go on NanoGPT's own routing or can't be routed."""
        body = self.route_for(role)
        return describe_sent(body["provider"]) if body else None

    def _role_in_use(self, role: str) -> tuple[str, str]:
        """(the role whose model a call uses, that model): a blank role takes
        its fallback's model, and with it that role's route."""
        defaults = self.story.defaults
        own = {
            "summarisation": defaults.summarization_model or self.config.summarization_model,
            "scene": defaults.scene_model or self.config.scene_model,
            "plot": defaults.plot_model or self.config.plot_model,
            "lore": defaults.lore_model or self.config.lore_model,
            "authoring": defaults.authoring_model or self.config.authoring_model,
            "image_prompt": defaults.image_prompt_model or self.config.image_prompt_model,
            "record": defaults.record_model or self.config.record_model,
        }
        role = role_in_use(role, own)
        if self.tee_chat:
            role = "story"  # a TEE chat's every call (its summaries) is its own model's
        return role, (self.model if role == "story" else own[role] or self.model)

    def route_for(self, role: str, model: str | None = None) -> dict[str, Any]:
        """The request fields that send `role`'s call to the host its route
        asks for (engine/routing.py): none on another endpoint, for a TEE or
        encrypted model, or in a private scene (its calls are the private
        model's). A chat's own model has its own route. `model`: the one the
        call is actually sent to, when a caller chose it (the picture dialog's
        prompt writer). Only when the model's reference resolves to a NanoGPT
        endpoint (models/config.py): another endpoint has no routes."""
        if self.open_span is not None:
            return {}
        role, in_use = self._role_in_use(role)
        model = model or in_use
        provider = self.config.endpoint_for(model)
        if provider is None or not routable(provider.base_url, model, provider.api):
            return {}
        return route_body(self.role_route(role), model)

    def role_route(self, role: str) -> ModelRoute | None:
        """A role's route as chosen: it goes with the role's model, so a model
        of this story's own has the story's route and one from Settings has
        Settings'. A chat's own model has its own."""
        defaults = self.story.defaults
        if role == "story" and self.story.chat:
            return defaults.main_route
        if defaults.own_model(role):
            return defaults.model_routes.get(role)
        return self.config.model_routes.get(role)

    @property
    def summaries(self) -> list[Summary]:
        return self.bundle.summaries

    @property
    def texts(self) -> PromptTexts:
        """The prompt texts in force for this story: the defaults, the
        author's edits for every story over them, this story's over those."""
        return texts_in_force(self.config.prompt_edits, self.story.prompt_edits)

    def storyteller_texts(self, model: str | None = None) -> PromptTexts:
        """The texts in force for the storyteller: the story model's own
        wording where SealedLore adjusts for it (engine/model_tuning.py),
        under the author's edits. `model`: another model playing the
        storyteller (a private scene's)."""
        return tuned_texts(self.texts, model or self.model, "storyteller")

    def assembly_options(self) -> AssemblyOptions:
        return AssemblyOptions(
            token_budget=self.story.defaults.context_token_budget,
            min_cacheable_tokens=self.config.min_cacheable_tokens,
            cache_exchanges_outside_prefix=self.config.cache_exchanges_outside_prefix,
            cast_token_cap=self.config.cast_cap(self.story.defaults.context_token_budget),
            # A chat's prompts are its own, never a story's tuned for a model.
            texts=self.texts if self.story.chat else self.storyteller_texts(),
            chapter_days=self.chapter_days(),
            model=self.model,
            prose_reminders=self.config.prose_reminders,
            storyteller_moves=self.config.storyteller_moves,
            # A chat's prompt is made from its card when the chat is made.
            names=None if self.story.chat else self.placeholder_names(),
        )

    def chapter_days(self) -> tuple[tuple[str, tuple[int, int]], ...]:
        """The story days each chapter on the path spans, from a plot's clock.

        Only for a plot story with `Config.plot_chapter_days`: there the
        storyteller already reads "it is now day N" from the same clock, so a
        chapter's days can't contradict it. Without a plot, a clock read from
        prose made the passages worse (CLAUDE.md, "Story time without a
        plot"). Read from the snapshots on archived messages, so it changes
        only when the summary block does."""
        plot = self.story.plot
        if plot is None or not self.config.plot_chapter_days:
            return ()
        path = self.path()
        position = {node.id: index for index, node in enumerate(path)}
        days: list[tuple[str, tuple[int, int]]] = []
        for summary in self.split(path).summaries:
            first = position.get(summary.covered_node_ids[0]) if summary.covered_node_ids else None
            last = position.get(summary.covered_node_ids[-1]) if summary.covered_node_ids else None
            if first is None or last is None:
                continue
            start = chronicle_at(path[:first], plot).minutes if first else plot.start_minutes
            end = chronicle_at(path[: last + 1], plot).minutes
            days.append((summary.id, (day_of(start), day_of(end))))
        return tuple(days)

    def uses_cache_control(self) -> bool:
        return self._cache_control_for(self.model)

    def _cache_control_for(self, model: str) -> bool:
        return should_use_cache_control(
            model,
            mode=self.config.cache_control_mode,
            patterns=self.config.anthropic_model_patterns,
        )

    # --- assembly ----------------------------------------------------------

    def _refuse_in_chat(self, what: str) -> None:
        """For what only a story has (engine/chat.py)."""
        if self.story.chat:
            raise ValueError(f"{what} isn't part of a simple chat.")

    @property
    def tee_chat(self) -> bool:
        """A chat on a TEE or end-to-end encrypted model (`privacy`), or one
        recorded as one (`Story.chat_privacy`) whose endpoint has since been
        edited or removed: attested, its replies' signatures checked, and
        every call it makes on that model (where, held back, nothing goes)."""
        return self.story.chat and (self.privacy(self.model).private or self.chat_held().private)

    def note_model_move(self, before: str, after: str) -> str | None:
        """A chat moved from `before` to `after` on another service (D8: a
        sealed chat to a sealed model of any service, a TEE chat up to one):
        said under its latest message (`NodeMeta.notes`), so the chat shows
        where its messages went from there on. Kept as the chat is (a
        memory-only chat's in memory). None when the service is the same."""
        if not self.story.chat or not before or before == after:
            return None
        was, now = self.chat_move_judge()(before), self.privacy(after)
        if was.service == now.service:
            return None
        text = (
            f"The chat moved from {before} ({service_words(was)}) to {after} "
            f"({service_words(now)}): its messages from here on go to {after}."
        )
        path = self.path()
        if not path:
            return None
        self._kept_notice(text, node=path[-1], severity="info")
        return text

    def check_chat_model(self, model: str) -> None:
        """A TEE chat moves only to another TEE model: it must never hand the
        conversation to one that can't be attested, and an end-to-end
        encrypted one never to one whose gateway reads it. Its own model is
        judged as private as it was recorded (`chat_move_judge`), whatever
        its endpoint says now."""
        reason = (
            move_refusal(self.model, model, privacy=self.chat_move_judge())
            if self.story.chat
            else None
        )
        if reason:
            raise ValueError(reason)

    def set_keep_full(self, node_id: str, keep: bool) -> None:
        """Keep a chat message word for word, never summarised (or stop).

        Once its part is summarised, the message is carried after that part's
        summary in the cached block, so a change there costs one cache miss."""
        node = index_nodes(self.nodes).get(node_id)
        if node is None:
            raise KeyError(f"unknown node id: {node_id!r}")
        node.meta.keep_full = keep
        self.save()

    def kept_tokens(self) -> int:
        """What the kept messages on this path cost, summarised or not."""
        return sum(
            self.estimator.estimate(node.content, self.model)
            for node in self.path()
            if node.meta.keep_full
        )

    def split(self, nodes: Sequence[Node] | None = None) -> PathSplit:
        """Which summaries stand in for which nodes on this path (§5.2)."""
        return split_path(self.bundle.summaries, self.path() if nodes is None else nodes)

    def assemble(
        self,
        turn: TurnRequest,
        *,
        history_nodes: Sequence[Node] | None = None,
        lore: Sequence[LoreEntry] | None = None,
        recall: Sequence[RecallItem] = (),
        path: Sequence[Node] | None = None,
    ) -> AssembledPrompt:
        """The prompt for `turn` after `history_nodes`. `path`: how far the
        story had come (`_as_of`), for a passage written again; the end of
        the story for one that comes next."""
        # Only the summaries that match this path are sent, and only the nodes
        # they don't already cover. On a branch that forks below the summarised
        # line nothing matches, so the prose goes verbatim instead.
        split = self.split(history_nodes)
        nodes = self.path() if history_nodes is None else list(history_nodes)
        if self.story.chat:
            prompt = assemble_chat(
                story=self.story,
                history_nodes=split.verbatim,
                tail=turn.user_text,
                summaries=split.summaries,
                nodes_by_id=index_nodes(self.nodes),
                estimator=self.estimator,
                options=self.assembly_options(),
                retake_note=turn.retake_note,
            )
            self.last_prompt = prompt
            return prompt
        if lore is None:
            # Assembling must never block on the network — the inspector calls
            # this on the GUI thread — so an unqualified assemble previews the
            # offline selection rather than embedding a query.
            lore = self.retrieve(turn, nodes, allow_network=False, path=path).entries
        plot = self.plot_in_play()
        if plot is not None and not turn.story_time:
            turn = replace(
                turn,
                story_time=render_story_time_block(
                    plot, chronicle_at(nodes, plot), texts=self.storyteller_texts()
                ),
            )
        prompt = assemble_prompt(
            story=self.story,
            cast=self.visible_cast(path),
            history_nodes=split.verbatim,
            turn=turn,
            summaries=split.summaries,
            lore=lore,
            recall=recall,
            standing_lore=self.lore_layout(path=path).standing,
            supporting=self.supporting_for(turn.user_text, nodes, path=path),
            on_file=self.visible_supporting(path),
            scene_log=log_on_path(self.story.scene_log, nodes),
            estimator=self.estimator,
            options=self.assembly_options(),
        )
        self.last_prompt = prompt
        return prompt

    # --- lore retrieval (§7) ------------------------------------------------

    def retrieve(
        self,
        turn: TurnRequest,
        history: Sequence[Node],
        *,
        allow_network: bool = True,
        trigger: Sequence[str] = NEW_TURN,
        path: Sequence[Node] | None = None,
    ) -> RetrievalReport:
        """Choose this turn's lore, semantically when possible. `path`: as
        `assemble`'s.

        A missing or failing embeddings endpoint is not an error: §7 says fall
        back to keywords silently and show an indicator, so the report carries
        the reason and the caller decides how loudly to say it.
        """
        named = self._layout_named(path=path)
        layout = self._fit_layout(named)  # as `lore_layout`
        query = query_text(turn.user_text, history, turns=self.config.lore_query_turns)
        report = self._chosen_lore(layout, turn, history, query, allow_network, trigger)
        # The always-on entries sent condensed that the turn is about, in full
        # beside it (engine/lore_whole_back.py).
        return self._with_in_full(
            report, turn, history, layout, named=named, allow_network=allow_network
        )

    def _chosen_lore(
        self,
        layout: LoreLayout,
        turn: TurnRequest,
        history: Sequence[Node],
        query: str,
        allow_network: bool,
        trigger: Sequence[str],
    ) -> RetrievalReport:
        """The lore the turn chooses, by the rules the story's lore fires by."""
        if layout.mode == "whole":
            # Nothing to choose: every entry is standing in the system block.
            return RetrievalReport(
                mode="whole",
                standing=layout.standing,
                condensed=layout.condensed,
                query_text=query,
            )
        if self.fires_like_tavern:
            # As SillyTavern fires a lorebook (engine/session_tavern.py).
            try:
                report = self.tavern_select(
                    layout.selectable, turn, history, trigger=trigger, standing=layout.standing
                )
            except Exception as exc:  # noqa: BLE001 - a stranger's lorebook
                # Never the turn: the standing entries go, and the Lore page
                # and the status bar say why nothing else did.
                report = RetrievalReport(
                    selector="sillytavern",
                    query_text=turn.user_text,
                    fallback_reason=(
                        "the lore couldn't be fired as SillyTavern fires it "
                        f"({type(exc).__name__}), so only the always-on entries went"
                    ),
                )
            return replace(report, standing=layout.standing, condensed=layout.condensed)
        report = self._select(layout.selectable, turn, history, query, allow_network=allow_network)
        return replace(report, standing=layout.standing, condensed=layout.condensed)

    def _lore_room(self) -> int:
        """The room this turn has for its chosen lore (`Config.lore_cap`): a
        share of the story's budget, or of a private scene's."""
        budget = (
            self.config.private_budget
            if self.in_private
            else self.story.defaults.context_token_budget
        )
        return self.config.lore_cap(budget)

    def lore_layout(
        self, budget: int | None = None, *, path: Sequence[Node] | None = None
    ) -> LoreLayout:
        """Whether the lorebook goes whole into the system block or is selected from.
        `budget`: another than the story's (a private scene's model has its own).
        `path`: the lore the models may see at its end, not the story's.
        The standing entries as sent: condensed where always-on lore is more
        than the lore budget holds (engine/session_lore_condense.py)."""
        return self._fit_layout(self._layout_named(budget, path), budget)

    def _layout_named(
        self, budget: int | None = None, path: Sequence[Node] | None = None
    ) -> LoreLayout:
        layout = self._layout_raw(budget, path)
        # The names in before anything reads them: a keyword "{{user}}'s farm"
        # matches the turn that names the farm, and what is sent reads so.
        names = self.placeholder_names()
        return replace(
            layout,
            standing=tuple(names.entries(layout.standing)),
            selectable=tuple(names.entries(layout.selectable)),
        )

    def _layout_raw(
        self, budget: int | None = None, path: Sequence[Node] | None = None
    ) -> LoreLayout:
        if self.fires_like_tavern:
            # SillyTavern fires a lorebook per turn, however small it is.
            return self.tavern_layout(path)
        if budget is None and self.in_private:
            # As the scene's own prompt lays it out (`private_assemble`): by
            # the story's budget, a lorebook that went whole into the story's
            # prompt but not the scene's was chosen from by nobody there.
            budget = self.config.private_budget
        return lore_layout(
            self.visible_lore(path),
            budget=budget or self.story.defaults.context_token_budget,
            share=self.config.lore_whole_share,
            count_tokens=self._count_lore_tokens,
        )

    def _select(
        self,
        entries: Sequence[LoreEntry],
        turn: TurnRequest,
        history: Sequence[Node],
        query: str,
        *,
        allow_network: bool,
    ) -> RetrievalReport:
        """This turn's entries by the author's chosen method; similarity when it can't."""
        selector = self.config.lore_selector
        note: str | None = None
        if selector == "picker":
            last = history[-1] if history and history[-1].kind == "assistant" else None
            if last is not None and last.meta.lore_picks is not None:
                ranked, _similar, _why, _text = self._turn_ranking(
                    entries, turn, history, allow_network=allow_network
                )
                return choose_picked(
                    entries,
                    last.meta.lore_picks,
                    turn_text=turn.user_text,
                    token_cap=self._lore_room(),
                    count_tokens=self._count_lore_tokens,
                    query=query,
                    turn_hits=ranked[: self.config.lore_retrieval_k],
                )
            note = "no picks for the last passage"
        elif selector == "jev":
            if not allow_network:
                note = "preview: Jev not asked"
            else:
                try:
                    return self._jev_select(entries, turn, history, query)
                except ProviderError as exc:
                    note = f"Jev failed: {exc}"
        keywords_over, reach = keyword_window(entries, turn.user_text, history)
        report = self._similarity(
            entries, keywords_over, turn, history, allow_network=allow_network, reach=reach
        )
        report = replace(report, keyword_reach=reach)
        return replace(report, selector_note=note) if note else report

    def _jev_select(
        self, entries: Sequence[LoreEntry], turn: TurnRequest, history: Sequence[Node], query: str
    ) -> RetrievalReport:
        """Jev scores every entry against the last passages and the turn (lore_pick)."""
        client = self._decisions()
        if client is None:
            raise ProviderError("no chat endpoint to ask")
        model = self.config.bare_model(self.config.lore_decision_model)
        state = jev_state(
            [node.content for node in history],
            turn.user_text,
            scene_line(self.story.scene.location, self._present_names()),
        )
        probabilities: dict[str, float] = {}
        state_tokens = self._count_lore_tokens(state)
        for batch in jev_batches(
            entries, self._count_lore_tokens, state_tokens=state_tokens, texts=self.texts
        ):
            payload = build_decisions_payload(model, state, batch)
            log_ref = self._log("lore_decision_request", {"payload": payload})
            decided = client.decide(model, state, batch, stopped=self.stop_pressed)
            self._log(
                "lore_decision_response",
                {"request_log_ref": log_ref, "usage": decided.raw_usage},
            )
            self.unreported_usage.append(self.priced(parse_usage(decided.raw_usage), model))
            probabilities.update(decided.probabilities)
        picked = sorted(
            (i for i, p in probabilities.items() if p >= JEV_THRESHOLD),
            key=lambda i: -probabilities[i],
        )
        return choose_picked(
            entries,
            picked,
            turn_text=turn.user_text,
            token_cap=self._lore_room(),
            count_tokens=self._count_lore_tokens,
            scores=probabilities,
            query=query,
            selector="jev",
        )

    def _start_lore_pick(self) -> _LorePick | None:
        """After a passage, ask the lore model what the next one will need.

        Only for the "picker" method on a lorebook too big to send whole. The
        call goes out on a detached client while the scene and plot reads run,
        and `_finish_lore_pick` applies it; a provider without `detached` (the
        scripted mock) is asked there, in turn.
        """
        if self.config.lore_selector != "picker" or self.story.chat or self.fires_like_tavern:
            return None
        result = self.last_result
        if result is None or result.node is None or result.unread:
            return None
        node = result.node
        layout = self.lore_layout()
        if layout.mode != "select" or not layout.selectable or not node.content.strip():
            return None
        path = self._path_to(node.id)
        vectors: dict[str, tuple[float, ...]] = {}
        if self.embeddings is not None:
            try:
                vectors, coming = self._vectors_for_turn(layout.selectable)
            except ProviderError:
                vectors, coming = {}, False
            if coming:
                vectors = {}  # by words while a job out makes them
        model = self.story.defaults.lore_model or self.config.lore_model or self.scene_model
        pick = _LorePick(
            node=node,
            entries=layout.selectable,
            prose="\n\n".join(n.content for n in path[-3:]),
            scene=scene_line(self.story.scene.location, self._present_names()),
            vectors=vectors,
            model=model,
            passage=node.content,
            route=self.route_for("lore"),
            params=self.side_params(model, max_tokens=PICK_MAX_TOKENS),
            texts=self.texts,
            embeddings=self.embeddings,
        )
        detached = getattr(self.provider, "detached", None)
        if callable(detached):
            client = detached()
            pick.thread = BackgroundThread(
                target=self._run_lore_pick, args=(pick, client, True), name="lore-pick", daemon=True
            )
            pick.thread.start()
        return pick

    @staticmethod
    def _run_lore_pick(pick: _LorePick, client: ChatProvider, close: bool) -> None:
        """The pick's calls, from what `_start_lore_pick` read: on a thread of
        its own beside the reads, so never the session (a static method)."""
        try:
            scores: dict[str, float] | None = None
            if pick.vectors and pick.embeddings is not None:
                query = pick.embeddings.embed([pick.passage], as_query=True).vectors
                ids = [e.id for e in pick.entries if e.id in pick.vectors]
                if query and ids:
                    found = cosine_scores(query[0], [pick.vectors[i] for i in ids])
                    scores = dict(zip(ids, found, strict=True))
            pick.candidates = pick_candidates(pick.entries, prose=pick.prose, scores=scores)
            if pick.candidates:
                pick.request = ChatRequest(
                    model=pick.model,
                    extra_body=pick.route,
                    purpose="lore_pick_request",
                    messages=build_pick_messages(
                        pick.passage, pick.scene, pick.candidates, texts=pick.texts
                    ),
                    params=pick.params,
                )
                pick.reply = client.complete(pick.request)
        except BaseException as exc:  # noqa: BLE001 - reported on the worker thread
            pick.error = exc
        finally:
            if close:
                _close(client)

    def _read_and_pick(self) -> Iterator[SessionNotice]:
        """The reads after a passage, with the lore pick for the next turn
        out beside them."""
        pick = self._start_lore_pick()
        done = False
        try:
            yield from self.read_after_turn()
            done = True
        finally:
            if not done and pick is not None and pick.thread is not None:
                # A Stop ends the reads there and closes this: a pick that has
                # come back is kept, and one still out goes on record, without
                # waiting for it. Either is paid for.
                for _notice in self._finish_lore_pick(pick, wait=False):
                    pass
        yield from self._finish_lore_pick(pick)

    def _finish_lore_pick(
        self, pick: _LorePick | None, *, wait: bool = True
    ) -> Iterator[SessionNotice]:
        if pick is None:
            return
        if pick.thread is None:
            self._run_lore_pick(pick, self.provider, False)
        else:
            # Waited for up to LORE_PICK_WAIT_SECONDS, and no longer than a
            # Stop: it was the whole minute, the worker unable to take its
            # Stop until the wait was over.
            waited_until = time.monotonic() + (LORE_PICK_WAIT_SECONDS if wait else 0)
            while pick.thread.is_alive() and time.monotonic() < waited_until:
                pick.thread.join(STOP_POLL_SECONDS)
                if self.stop_pressed():
                    break
            if pick.thread.is_alive() and (self.stop_pressed() or not wait):
                if pick.request is not None:
                    self._log(
                        "lore_pick_request",
                        {
                            "node_id": pick.node.id,
                            "payload": self.provider.build_payload(pick.request),
                            "stopped": True,
                        },
                    )
                return
            if pick.thread.is_alive():
                # The call is out and will be paid for; its reply arrives to
                # nobody. The request at least is on record.
                if pick.request is not None:
                    self._log(
                        "lore_pick_request",
                        {
                            "node_id": pick.node.id,
                            "payload": self.provider.build_payload(pick.request),
                            "timed_out": True,
                        },
                    )
                yield self._kept_notice(
                    "The lore pick is taking too long; the next turn uses similarity.",
                    node=pick.node,
                )
                return
        if pick.request is not None:
            log_ref = self._log(
                "lore_pick_request",
                {"node_id": pick.node.id, "payload": self.provider.build_payload(pick.request)},
            )
            if pick.reply is not None:
                text, completed = pick.reply
                self._log(
                    "lore_pick_response",
                    {"request_log_ref": log_ref, "text": text, "usage": completed.raw_usage},
                )
                self.unreported_usage.append(self.priced(completed.usage, pick.model))
        try:
            if pick.error is not None:
                raise pick.error
            picks = parse_pick(pick.reply[0], pick.candidates) if pick.reply else []
        except Exception as exc:  # noqa: BLE001 - the passage is written: never the job
            why = self._side_failure("lore pick", exc)
            yield self._failed_notice(
                f"Lore pick failed on {pick.model} ({why}); the next turn uses similarity. "
                "The lore model is set under Settings → Lore.",
                exc,
                node=pick.node,
            )
            return
        pick.node.meta.lore_picks = picks
        self.save()

    def _decisions(self) -> DecisionsClient | None:
        """Jev rides on the endpoint its model names (the chat endpoint for a
        bare id) and that endpoint's key; built once."""
        provider = self.config.endpoint_for(self.config.lore_decision_model)
        if provider is None:
            return None
        if self._decisions_client is None:
            sent = provider.sendable()
            self._decisions_client = DecisionsClient(
                sent.base_url, sent.api_key, key_withheld=sent.key_withheld, api=sent.api
            )
        return self._decisions_client

    def _present_names(self) -> list[str]:
        scene = self.story.scene
        names = [c.name for c in self.cast if c.id in scene.present_character_ids]
        return names + list(scene.present_others)

    def _turn_similarity(
        self, entries: Sequence[LoreEntry], text: str, *, allow_network: bool
    ) -> tuple[dict[str, float] | None, str | None]:
        """Each entry's similarity to `text` (the turn: `turn_query`), or None
        with why there is none (no endpoint, a preview, a failure)."""
        if self.embeddings is None:
            return None, None if self.config.embedding_provider is None else "no endpoint"
        if not allow_network:
            return None, "preview: not embedded"
        if not text.strip() or not entries:
            return None, None
        try:
            vectors, coming = self._vectors_for_turn(entries)
            if coming:
                # Ranked by words, as the parts are, rather than against
                # entries scored by meaning beside some scored by words alone.
                return None, LORE_VECTORS_COMING
            target = self.query_vector(text)
        except ProviderError as exc:
            return None, str(exc)
        if target is None:
            return None, "endpoint returned no vector"
        scored = [(entry.id, vectors[entry.id]) for entry in entries if entry.id in vectors]
        try:
            similarities = cosine_scores(target, [vector for _, vector in scored])
        except ValueError as exc:
            # A model change mid-story can leave cached vectors of another
            # width; drop them and let the next turn re-embed.
            self.bundle.embeddings.clear()
            self.save()
            return None, str(exc)
        found = zip(scored, similarities, strict=True)
        return {entry_id: score for (entry_id, _), score in found}, None

    def _vectors_for_turn(
        self, entries: Sequence[LoreEntry]
    ) -> tuple[dict[str, tuple[float, ...]], bool]:
        """The lore's vectors for a turn's own ranking, made here as ever, but
        while a job out is making some (engine/session_lore_vectors.py), what
        it has made so far taken in and the rest left to it: the turn and the
        job embedded the same entries. With whether any of `entries` is still
        being made: the turn never waits for it."""
        leave, making = self.take_lore_vectors_made()
        # A Stop ends the embedding (the turn stops with it), keeping what was made.
        vectors = self.ensure_lore_vectors(leave=leave, stopped=self.stop_pressed)
        return vectors, any(entry.id in making and entry.id not in vectors for entry in entries)

    def _turn_ranking(
        self,
        entries: Sequence[LoreEntry],
        turn: TurnRequest,
        history: Sequence[Node],
        *,
        allow_network: bool,
    ) -> tuple[list[tuple[str, float | None]], dict[str, float] | None, str | None, str]:
        """The turn's best matches (`turn_ranking`): by similarity where the
        embeddings endpoint answers, fused with keyword scoring over each
        entry's whole text, which is all there is without one. With the
        similarities, why there are none, and the text ranked by."""
        text = turn_query(turn.user_text, history)
        similarity, reason = self._turn_similarity(entries, text, allow_network=allow_network)
        ranked = turn_ranking(
            entries, text, similarity, threshold=self.config.lore_similarity_threshold
        )
        return ranked, similarity, reason, text

    def _similarity(
        self,
        entries: Sequence[LoreEntry],
        keyword_text: str,
        turn: TurnRequest,
        history: Sequence[Node],
        *,
        allow_network: bool,
        reach: int = 0,
    ) -> RetrievalReport:
        """The entries whose keywords the author's turn names, then the turn's
        best matches (`_turn_ranking`); when the turn names nothing, the
        entries the last few exchanges name come after the matches
        (`keyword_window`, `reach`)."""
        ranked, similarity, reason, text = self._turn_ranking(
            entries, turn, history, allow_network=allow_network
        )
        return select_lore(
            entries,
            query=text,
            keyword_text=keyword_text,
            scores=similarity,
            ranked=ranked,
            k=self.config.lore_retrieval_k,
            threshold=self.config.lore_similarity_threshold,
            token_cap=self._lore_room(),
            count_tokens=self._count_lore_tokens,
            used_embeddings=similarity is not None,
            fallback_reason=reason,
            named_first=reach == 0,
        )

    def _lore_vector_plan(
        self,
        parts: Mapping[str, str] | None = None,
        condensed: Collection[str] | None = None,
    ) -> VectorPlan:
        """What the lore's vectors are made of now: each entry a model may
        see, and each part of the entries sent condensed while parts go with
        the turn (`parts`, id → what is embedded; else the session's own,
        `_in_full_texts`), with the vectors kept for the model in use. Not the
        whole texts of the entries sent condensed (`condensed`, their ids;
        else the session's own) while their parts go: nothing ranks those
        (`in_full_ranking` ranks the parts), and one past the endpoint's
        context was refused after every passage."""
        settings = self.config.embeddings()
        model = settings.model if settings else ""
        wanted = settings.dimensions if settings else 0
        cache = {
            (row.content_hash, row.model): row
            for row in self.bundle.embeddings
            if not wanted or row.dimensions == wanted
        }
        # A held-back entry reaches no model, the embeddings endpoint's
        # included; it is embedded on the first turn after it is named. Nor
        # does lore the plot hasn't revealed yet (`visible_lore`).
        held = self.held_back_ids() | self.hidden_ids()
        # Embedded as it is matched and sent: with {{user}} and {{char}}
        # written out (engine/placeholders.py).
        names = self.placeholder_names()
        if parts is None:
            whole_unranked, part_texts = self._in_full_texts()
        else:
            whole_unranked, part_texts = set(condensed or ()), dict(parts)
        texts_of: dict[str, str] = {}
        entries: dict[str, LoreEntry] = {}
        for entry in self.bundle.lore:
            if not entry.enabled or entry.id in held or entry.id in whole_unranked:
                continue
            entries[entry.id] = entry
            texts_of[entry.id] = embedding_text(names.entry(entry))
        texts_of.update(part_texts)
        hashes = {item_id: content_hash(text) for item_id, text in texts_of.items()}
        return VectorPlan(model, cache, texts_of, entries, set(part_texts), hashes)

    def lore_without_vectors(self) -> list[LoreEntry]:
        """The entries, and the parts of those sent condensed while parts go
        with the turn (as items of its ranking, `part_items`), with no vector
        for the model in use: what `ensure_lore_vectors(embed_parts=True)`
        would embed now."""
        plan = self._lore_vector_plan()
        missing = {item_id for item_id in plan.texts_of if not plan.has(item_id)}
        found = [plan.entries[item_id] for item_id in plan.entries if item_id in missing]
        if plan.part_ids & missing:
            found += [item for item in self.part_items() if item.id in missing]
        return found

    def ensure_lore_vectors(
        self,
        *,
        stopped: Callable[[], bool] | None = None,
        embed: bool = True,
        parts: Mapping[str, str] | None = None,
        condensed: Collection[str] | None = None,
        embed_parts: bool = False,
        leave: Collection[str] = (),
    ) -> dict[str, tuple[float, ...]]:
        """Embed any entry whose text or model has changed; return id → vector.

        Vectors are cached by content hash *and* model, so editing one entry
        re-embeds one entry, and switching models re-embeds everything exactly
        once (§7). `stopped` ends it between requests (`embed_in_batches`):
        the entries done by then are kept and saved, and `EmbeddingStopped`
        is raised. While a private scene is open nothing is embedded,
        whoever asks: only the scene's own model is called then, and what
        has a vector already is all that is returned, as it is with `embed`
        off (the prompt's preview: never the network).

        While parts of the always-on entries sent condensed go with the turn
        (engine/lore_whole_back.py), each part (`parts`, id → what is
        embedded; else the session's own, `_in_full_texts`) has its vector
        kept as an entry's is and returned by its id with the entries'. Parts
        are embedded here only with `embed_parts`: the lore embedded now, on
        purpose (`embed_lore_now`, Re-embed lorebook). A turn never makes
        them (engine/session_lore_vectors.py does, ahead).

        `leave`: content hashes a job out is making (`take_lore_vectors_made`),
        not made here. Nor, but on purpose, is a text the endpoint refused for
        this model (`refused_lore_ids`): it would only be refused again.
        """
        plan = self._lore_vector_plan(parts, condensed)
        cache, model = plan.cache, plan.model
        refused = {} if embed_parts else self.refused_lore_ids(plan)
        pending = [
            item_id
            for item_id in plan.texts_of
            if not plan.has(item_id)
            and (embed_parts or item_id not in plan.part_ids)
            and plan.hashes[item_id] not in leave
            and item_id not in refused
        ]

        if pending and embed and self.embeddings is not None and not self.in_private:
            texts = [plan.texts_of[item_id] for item_id in pending]
            try:
                done = dict(enumerate(self.embed_in_batches(texts, stopped=stopped)))
            except EmbeddingStopped as stop:
                done, stopping = stop.vectors, stop
            else:
                stopping = None
            for index, vector in sorted(done.items()):
                item_id = pending[index]
                row = EmbeddingCacheEntry(
                    # Keyed by the model *we asked for*, not the name the
                    # endpoint echoes back: a proxy that renames the model
                    # would otherwise miss the cache on every single turn.
                    content_hash=plan.hashes[item_id],
                    model=model,
                    dimensions=len(vector),
                    vector=list(vector),
                )
                self.bundle.embeddings.append(row)
                cache[(row.content_hash, row.model)] = row
                if item_id in plan.entries:
                    plan.entries[item_id].embedding_hash = row.content_hash
            if stopping is not None:
                self.save()
                raise stopping
            self._prune_embeddings(set(plan.hashes.values()))
            self.save()

        vectors: dict[str, tuple[float, ...]] = {}
        for entry_id, digest in plan.hashes.items():
            row = cache.get((digest, model))
            if row is not None:
                vectors[entry_id] = tuple(row.vector)
        return vectors

    def reembed_lore(self) -> dict[str, tuple[float, ...]]:
        """Every vector made again (the Lore page's Re-embed lorebook), for
        an endpoint that changed what it serves under the same model id.
        Refused while a private scene is open, before anything is thrown
        away: nothing but the scene's own model is called until it ends."""
        self._refuse_in_private("Embedding the lorebook again")
        self.bundle.embeddings.clear()
        return self.ensure_lore_vectors(embed_parts=True)

    def _prune_embeddings(self, live_hashes: set[str]) -> None:
        """Drop vectors for text no entry holds any more, so the file can shrink.
        Recall's vectors are its own to prune (session_recall)."""
        self.bundle.embeddings = [
            row
            for row in self.bundle.embeddings
            if row.kind != "lore" or row.content_hash in live_hashes
        ]

    def _count_lore_tokens(self, text: str) -> int:
        return self.estimator.estimate(text, self.model)

    def _recall_query(self, turn: TurnRequest, history: Sequence[Node]) -> str:
        """Recall keys on the author's turn alone. Measured (Oct 2026) on 67
        turns that refer back to a merged chapter: lore's query (the last few
        messages and the turn) put the right chapter first 7 times, the turn
        alone 16, and with keywords 28; the recent scene swamps the turn."""
        return turn.user_text

    def _retrieve_for_turn(
        self,
        turn: TurnRequest,
        history: Sequence[Node],
        *,
        trigger: Sequence[str] = NEW_TURN,
        path: Sequence[Node] | None = None,
    ) -> tuple[LoreEntry, ...]:
        """Retrieve for a turn about to be sent, and keep the report for the UI.
        `trigger`: the kind of turn, for lore fired as SillyTavern fires it.
        `path`: as `assemble`'s."""
        if self.story.chat:  # a simple chat has no lore
            self.last_retrieval = None
            return ()
        report = self.retrieve(turn, history, trigger=trigger, path=path)
        self._tavern_pending = None
        if tuple(trigger) == NEW_TURN:
            self.record_tavern(turn, report)
        else:
            # Another take, or more of one: recorded once it has text. More
            # of one is added to what fired for the passage so far.
            self._tavern_pending = (turn, report, tuple(trigger) == CONTINUE)
        self.last_retrieval = report
        self._retrieved_for = (turn.turn_node_id, turn.user_text)
        names, chosen = self.placeholder_names(), {entry.id for entry in report.entries}
        read = [names.entry(entry) for entry in self.bundle.lore if entry.id in chosen]
        self._retrieved_as = {entry.id: (entry.title, entry.content) for entry in read}
        return report.entries

    # --- turns -------------------------------------------------------------

    def _character(self, character_id: str | None) -> Character | None:
        return next((c for c in self.cast if c.id == character_id), None)

    def _reshape(self, turn: TurnRequest, shape: TurnShape, user_node: Node) -> TurnRequest:
        """Apply the author's current per-turn choices to a turn being retaken.

        The choices are written back onto the author's node: they are the
        author's intent for that turn now, and the next take should reproduce
        this one rather than the shape the first take happened to use.
        """
        mode = shape.agency_mode or turn.agency_mode
        # The composer's skill and difficulty describe one attempt (the
        # difficulty resets to Standard after every send): they apply to a
        # roll made now, a turn moved into dice mode, never to a roll the
        # turn keeps or rolls again. Regenerate keeps the roll and Reroll is
        # "against the same odds" (§4): read from the composer, a Hard turn
        # was rerolled at Standard and written down as Standard.
        fresh_roll = mode == "dice" and turn.roll is None
        turn = replace(
            turn,
            response_style=shape.response_style,
            length_hint=shape.length_hint,
            agency_mode=mode,
            npc_scope=shape.npc_scope or turn.npc_scope,
            npc_scope_ids=shape.npc_scope_ids,
            difficulty=(shape.difficulty or turn.difficulty) if fresh_roll else turn.difficulty,
            dice_domain=(
                shape.dice_domain
                if fresh_roll and shape.dice_domain is not None
                else turn.dice_domain
            ),
        )
        # A roll belongs to dice mode. Leaving one on a turn the author has
        # moved to Contested would hand the model an outcome nothing asked for;
        # moving *to* dice with no roll needs one, and that isn't fishing
        # because there was no roll to dislike.
        if turn.agency_mode != "dice":
            turn = replace(turn, roll=None, roll_explanation=None)
        elif turn.roll is None:
            turn = self._rolled(turn)
        user_node.meta.response_style = turn.response_style
        user_node.meta.length_hint = turn.length_hint
        user_node.meta.agency_mode = turn.agency_mode
        user_node.meta.npc_scope = turn.npc_scope
        user_node.meta.npc_scope_ids = list(turn.npc_scope_ids)
        user_node.meta.difficulty = turn.difficulty
        user_node.meta.dice_domain = turn.dice_domain
        user_node.meta.roll = turn.roll
        return turn

    def _rolled(self, turn: TurnRequest) -> TurnRequest:
        """Roll for this turn if it's the author's character acting in dice mode.

        Only an in-character turn is an attempt. Direction and Narration are
        the author's fact, not something the dice get a say in.
        """
        if turn.agency_mode != "dice" or turn.roll is not None or self.story.chat:
            return turn  # a chat has no characters and no dice
        held = self._character(turn.controlled_character_id)
        if held is None or turn.speaker_id != held.id:
            return turn
        roll = roll_for(held, turn.dice_domain, turn.difficulty, self.rng)
        return replace(turn, roll=roll, roll_explanation=explain(roll, held.name))

    def send(self, turn: TurnRequest) -> Iterator[StreamEvent | SessionNotice | PassageDone]:
        """Append the author's turn, then stream the response into a new node."""
        self._tee_guard()
        # {{user}} from now on, in a story the author begins by writing.
        self.settle_placeholder_user(turn.controlled_character_id)
        turn = self._rolled(turn)
        history = self.path()
        user_node = Node(
            kind="user",
            speaker_id=turn.speaker_id,
            content=turn.user_text,
            # A chat's model is sent each message as written (render_chat_node):
            # a note would be kept and never sent (New branch from here copied
            # one an older edit had left).
            ooc=None if self.story.chat else turn.ooc,
            meta=NodeMeta(
                agency_mode=turn.agency_mode,
                npc_scope=turn.npc_scope,
                npc_scope_ids=list(turn.npc_scope_ids),
                controlled_character_id=turn.controlled_character_id,
                response_style=turn.response_style,
                length_hint=turn.length_hint,
                roll=turn.roll,
                dice_domain=turn.dice_domain,
                difficulty=turn.difficulty if turn.agency_mode == "dice" else None,
            ),
        )
        if self.in_private:
            # The scene's own flow: the private model, nothing else called.
            if self.private_provider is None:
                raise ValueError(PRIVATE_NO_MODEL)
            # Marked before it is attached: a turn that can't be sent must never
            # stand in the tree as a public message.
            user_node.meta.private_span = self.open_span.id
            full = self.full_path()
            self._attach(user_node, parent=full[-1] if full else None)
            yield from self._private_turn(turn, user_node)
            return
        # Under the last message the author sees, not the last a model reads:
        # an ended private scene's (its summary deleted) is the story's to
        # read, and attached before it, the turn took the scene off the page.
        # No model is sent it either way (`path()`).
        shown = self.full_path()
        under = shown[-1] if shown else None
        pending, self.pending_branch = self.pending_branch, None
        if pending is not None and pending[0] == (under.id if under else None):
            user_node.meta.branch_name = pending[1]
        if self.story.chat and not history:
            # A chat's first message usually sets it up: kept in full unless
            # the author says otherwise.
            user_node.meta.keep_full = True
        self._attach(user_node, parent=under)
        turn = replace(turn, turn_node_id=user_node.id)
        yield from self._read_if_unread(history)

        turn = yield from self.direct_turn(turn, user_node, history)
        if self.story.defaults.round_order == "after" and not self.story.chat:
            # Characters played by their own model answer this turn, having
            # seen it, before the storyteller writes (engine/session_reactions.py).
            yield from self.react_to_turn(user_node, history)
            turn = replace(turn, round_answers=tuple(user_node.meta.reactions))
        # A rebuild the author asked for goes in before this turn's prompt,
        # and so do cards condensed and lore vectors made since the last.
        for text in self._adopt_at_turn():
            yield SessionNotice(text)
        yield from self.archive_if_due(turn, history)
        lore = self._retrieve_for_turn(turn, history)
        recall = self._recall_for_turn(self._recall_query(turn, history), history)
        prompt = self.assemble(turn, history_nodes=history, lore=lore, recall=recall)
        yield from self._generate(prompt, turn, parent=user_node)
        # Only reached when the stream ran to its end: a Stop closes this
        # generator at the yield above, and a stopped passage isn't read.
        yield PassageDone()
        yield from self._read_and_pick()
        # The own-model round, after the reads so the roster the passage left
        # decides who answers (engine/session_reactions.py).
        yield from self.react_after_turn()
        # Off this thread entirely: adopted when archival is next due, and the
        # cards at the start of the next turn.
        self.prepare_archival()
        self.start_background_merge()
        self.start_condensing()
        self.start_lore_vectors()

    def _adopt_at_turn(self) -> list[str]:
        """What the background made since the last turn, taken in before this
        one's prompt: a rebuild the author asked for, condensed cards, the
        lore's vectors. The notices to show."""
        return [*self.adopt_rebuild(), *self.adopt_condensed(), *self.adopt_lore_vectors()]

    def begin(self, held_character_id: str | None) -> Iterator[StreamEvent | SessionNotice]:
        """Start an unplayed story from its setup, as the character the author picked.

        A "generate" opening goes in as a Director turn — exactly what the
        author would otherwise type by hand — so the lock applies to it and
        Regenerate gives another opening. An "as_written" opening is the first
        passage itself and costs no call. With no opening, the author writes
        first.
        """
        self._refuse_in_chat("Starting from an opening")
        if self.nodes:
            raise ValueError("this story has already begun")
        story = self.story
        self.set_aside_unchosen(held_character_id)
        self.sync_unstarted_scene()
        story.held_character_id = held_character_id
        if held_character_id and held_character_id not in story.scene.present_character_ids:
            # Holding someone the roster puts elsewhere tells the model the
            # author's own character can't see the scene.
            story.scene.present_character_ids.append(held_character_id)
        # {{user}} from now on, if the story named nobody: whom they play now.
        self.settle_placeholder_user()

        # The opening becomes the story's first message, which is the story's
        # own record: its names are written in (a card's greeting reads
        # "{{user}} walks in").
        opening = (self.placeholder_names().fill(story.setup.opening_text) or "").strip()
        if not opening:
            self.save()
            return
        if story.setup.opening_mode == "as_written":
            node = Node(
                kind="assistant",
                speaker_id=NARRATOR_SPEAKER_ID,
                content=opening,
                meta=NodeMeta(controlled_character_id=held_character_id),
            )
            self._attach(node, parent=None)
            self.save()
            # Read like any passage, or nobody the opening places is ever on
            # the roster. No call wrote it, so there is no result to keep.
            self.last_result = GenerationResult(
                node=node,
                text=opening,
                reasoning=None,
                usage=Usage(),
                finish_reason=None,
                stopped_early=False,
            )
            try:
                yield from self.read_after_turn()
                # Characters played by their own model answer it as they
                # answer any passage (a generated opening does, through send).
                yield from self.react_after_turn()
            finally:
                self.last_result = None
            # Written while the author reads the opening, for the first turn.
            self.start_condensing()
            self.start_lore_vectors()
            return
        yield from self.send(
            TurnRequest(
                speaker_id=DIRECTOR_SPEAKER_ID,
                user_text=opening,
                controlled_character_id=held_character_id,
                npc_scope=story.defaults.npc_scope,
                agency_mode=story.defaults.agency_mode,
            )
        )

    def sync_unstarted_scene(self) -> None:
        """While a story hasn't begun, its live scene is Setup's starting scene.

        `begin` starts from the live scene, and Setup wrote only the starting
        one, so a starting scene set in Setup before the first Start was
        never used: the story began with no location and nobody present.
        An empty starting scene (none was ever set) leaves the live one alone.
        """
        start = self.story.setup.starting_scene
        if self.nodes or start == SceneState():
            return
        self.story.scene = start.model_copy(deep=True)

    def pin_at_start(self, present: Sequence[str], absent: Sequence[str]) -> None:
        """Who the author has placed at the start: here, elsewhere; the rest
        are the opening's to place (`prompt.not_placed_at_start`). Kept on the
        setup, so a Restart places them the same way."""
        setup = self.story.setup
        pinned = list(dict.fromkeys(present))
        setup.starting_scene.present_character_ids = pinned
        setup.absent_at_start = [i for i in dict.fromkeys(absent) if i not in pinned]
        if not self.nodes:
            self.story.scene.present_character_ids = list(pinned)
        self.save()

    def set_aside_unchosen(self, held_character_id: str | None) -> list[Character]:
        """Play one of `setup.choose_one_of`; the others never enter the story.

        They leave the cast (and every roster) for `setup.set_aside`, which
        the scenario conversion puts back, so a restart offers the choice
        again. Directing, with nobody picked, keeps everyone. The GUI calls
        this before `begin` so the composer never lists them.
        """
        setup = self.story.setup
        if held_character_id not in setup.choose_one_of:
            return []
        unchosen = [
            character
            for character in self.cast
            if character.id in setup.choose_one_of and character.id != held_character_id
        ]
        if not unchosen:
            return []
        ids = {character.id for character in unchosen}
        self.bundle.cast[:] = [character for character in self.cast if character.id not in ids]
        setup.set_aside.extend(unchosen)
        setup.absent_at_start = [i for i in setup.absent_at_start if i not in ids]
        for scene in (self.story.scene, setup.starting_scene):
            scene.present_character_ids = [i for i in scene.present_character_ids if i not in ids]
            scene.offstage_but_nearby = [
                entry for entry in scene.offstage_but_nearby if entry.character_id not in ids
            ]
        self.save()
        return unchosen

    def swap_in(self, original_id: str, newcomer: Character) -> Swap:
        """One of the player's own characters (`newcomer`, already the
        story's: a linked copy with its pictures in) in the place of the
        story's card `original_id`, before the story begins (engine/swap.py).
        ValueError once it has begun: the story so far is the original's."""
        if self.nodes:
            raise ValueError("A character is swapped before the story begins, not after.")
        record = swap_in(self.bundle, original_id, newcomer)
        self.forget_review_undo()
        self.save()
        return record

    def _swapped_in(self, character_id: str) -> Character:
        card = next((c for c in (*self.cast, *self.supporting) if c.id == character_id), None)
        if card is None:
            raise ValueError("the part is no longer in the story")
        return card

    def write_swap_backstory(self, record: Swap) -> str:
        """A draft of how the player's character came to be in this world
        and in the part (engine/swap_backstory.py), by the authoring model,
        for the player to read and edit; nothing changes here. Raises
        ProviderError or ValueError."""
        self._refuse_in_private("Writing a backstory")
        self._refuse_in_chat("Writing a backstory")
        newcomer = self._swapped_in(record.original.id)
        model = self.authoring_model
        request = ChatRequest(
            model=model,
            extra_body=self.route_for("authoring"),
            messages=build_swap_backstory_messages(
                self.bundle, record.original, newcomer, texts=self.texts
            ),
            params=self.side_params(model, max_tokens=SWAP_BACKSTORY_MAX_TOKENS),
        )
        log_ref = self._log(
            "swap_backstory_request",
            {"character_id": newcomer.id, "payload": self.provider.build_payload(request)},
        )
        text, completed = self.provider.complete(request)
        self._log(
            "swap_backstory_response",
            {"request_log_ref": log_ref, "text": text, "usage": completed.raw_usage},
        )
        self.unreported_usage.append(self.priced(completed.usage, model))
        unfit = why_not_whole(completed)
        if unfit:
            raise ValueError(f"the draft wasn't whole: {unfit}")
        draft = backstory_from_reply(text)
        if not draft:
            raise ValueError("the reply held no backstory")
        return draft

    def make_up_part(
        self,
        original_id: str,
        player_id: str | None = None,
        *,
        player: Character | None = None,
        drafts: Mapping[str, Character] | None = None,
    ) -> Character:
        """Someone to play a part the player fills and left to the story
        (engine/part_make_up.py), made up by the authoring model from the
        part, the world and how the story opens, and `player_id`'s card when
        that is another part: a new character for `swap_in`, nothing changed
        here. `player`: whom the player plays, made up and not in the story
        yet (the player reviews whom the story made up before anyone takes
        a part). Raises ProviderError or ValueError."""
        self._refuse_in_private("Making up a character")
        self._refuse_in_chat("Making up a character")
        if self.nodes:
            raise ValueError("A part is filled before the story begins, not after.")
        part = self._swapped_in(original_id)
        if player is None and player_id:
            player = next((c for c in self.cast if c.id == player_id), None)
        model = self.authoring_model
        request = ChatRequest(
            model=model,
            extra_body=self.route_for("authoring"),
            messages=build_make_up_messages(
                self.bundle, part, player, drafts=drafts, texts=self.texts
            ),
            params=self.side_params(model, max_tokens=MAKE_UP_MAX_TOKENS),
        )
        log_ref = self._log(
            "swap_make_up_request",
            {"character_id": part.id, "payload": self.provider.build_payload(request)},
        )
        text, completed = self.provider.complete(request)
        self._log(
            "swap_make_up_response",
            {"request_log_ref": log_ref, "text": text, "usage": completed.raw_usage},
        )
        self.unreported_usage.append(self.priced(completed.usage, model))
        unfit = why_not_whole(completed)
        if unfit:
            raise ValueError(f"the character wasn't whole: {unfit}")
        taken = [c.name for c in (*self.cast, *self.supporting) if c.id != part.id]
        if drafts:
            taken.extend(card.name for part_id, card in drafts.items() if part_id != original_id)
        if player is not None and player.id != part.id:
            taken.append(player.name)
        return character_from_reply(text, part, taken)

    def give_backstory(self, character_id: str, backstory: str) -> bool:
        """Their backstory, as the player left it, added to their card in
        this story as "In this story: …", before the story begins. False
        when there was nothing to add."""
        if self.nodes:
            raise ValueError("A backstory is given before the story begins, not after.")
        added = add_backstory(self._swapped_in(character_id), backstory)
        if added:
            self.forget_review_undo()
            self.save()
        return added

    def takes(self, node_id: str) -> list[Node]:
        """The takes of this passage, in order (just itself if it has none)."""
        return takes_of(self.nodes, node_id, {node.id for node in self.full_path()})

    def take_position(self, node_id: str) -> tuple[int, int]:
        """1-based position and count, for ‹ 2 / 3 ›."""
        return self.take_positions()(node_id)

    def take_positions(self) -> Callable[[str], tuple[int, int]]:
        """`take_position` for the transcript, which asks it of every passage:
        the path and the index are made once, not once a passage (building
        500 messages walked the whole tree 460 times)."""
        index = index_nodes(self.nodes)
        active = {node.id for node in self.full_path()}

        def position(node_id: str) -> tuple[int, int]:
            ids = [take.id for take in takes_of(self.nodes, node_id, active, index)]
            return ids.index(node_id) + 1, len(ids)

        return position

    def switch_take(self, node_id: str, step: int) -> list[Summary]:
        """Show the take `step` along from this one, in its place: the story
        after the passage stays, and follows the take now showing.

        The author's rule (Sept 2026): a take is another version of one
        passage, never a branch. Switching one used to switch lines, taking
        along whatever had been written after it. Returns the chapters that
        went stale (they summarised the other take).
        """
        group = self.takes(node_id)
        span = self.open_span
        if span is not None and group[0].meta.private_span != span.id:
            raise ValueError(
                "Switching takes before the private scene waits until it ends: it would "
                "change the story the scene's model is reading."
            )
        ids = [take.id for take in group]
        target = ids.index(node_id) + step
        if not 0 <= target < len(ids) or step == 0:
            return []
        stale = self._swap_take(group[target - step], group[target])
        self.last_result = None
        self.save()
        return stale

    def _swap_take(self, old: Node, new: Node) -> list[Summary]:
        """`new` stands where `old` stood: what followed `old` follows `new`."""
        if self.story.active_leaf_id == old.id:
            self.story.active_leaf_id = new.id
        if old.children and new.meta.scene is None and new.meta.chronicle is None:
            self._carry_state(old, new, take=True)
        else:
            self._carry_corrections(old, new)
        move_continuation(self.nodes, old, new)
        for span in self.story.private_spans:
            # A scene that followed the old take follows the new one: it
            # begins there now (`bundle_to_save`, Discard).
            if span.start_parent_id == old.id:
                span.start_parent_id = new.id
        stale = swap_covered(self.bundle.summaries, old.id, new.id)
        dropped = {summary.id for summary in self.drop_stale_parts()}
        self._sync_scene()
        self.story.updated_at = utc_now_iso()
        return [summary for summary in stale if summary.id not in dropped]

    def branch_from(self, node_id: str, name: str | None = None) -> None:
        """Continue the story from `node_id`; everything after it stays.

        Not on the message menu any more: a branch is made by rewriting a
        message (`rewrite_from`). The review's "Branch before message N" still
        comes here, with a name the next turn will carry as its branch's.
        """
        index_nodes(self.nodes)[node_id]  # KeyError for an unknown id
        self.story.active_leaf_id = node_id
        self.last_result = None
        self.pending_branch = (node_id, name) if name else None
        self._sync_scene()
        self.save()

    # --- branches: lines of the story, named (engine/branches.py) -------------

    def _off_branch_ids(self) -> set[str]:
        """A discarded private scene's messages, kept on disk as a side line
        no model is sent: never a branch."""
        gone = {span.id for span in self.story.private_spans if span.status == "discarded"}
        return {node.id for node in self.nodes if node.meta.private_span in gone}

    def branch_list(self) -> list[Branch]:
        return branches(
            self.nodes,
            [node.id for node in self.full_path()],
            main_name=self.story.main_branch_name,
            excluded=self._off_branch_ids(),
        )

    def current_branch(self) -> Branch | None:
        return next((branch for branch in self.branch_list() if branch.is_current), None)

    def branch_start_names(self) -> dict[str, str]:
        """Each branch's first message and its name, for "starts here"."""
        return branch_starts(
            self.nodes, self._off_branch_ids(), [node.id for node in self.full_path()]
        )

    def story_map(self) -> list[MapLane]:
        """The story map's lanes: each branch, its line and its chapters."""
        listed = self.branch_list()
        lanes: list[MapLane] = []
        for (column, parent), branch in zip(map_columns(listed), listed, strict=True):
            path = path_to(self.nodes, branch.end_id)
            position = {node.id: index for index, node in enumerate(path, start=1)}
            chapters = tuple(
                (position[summary.covered_node_ids[0]], position[summary.covered_node_ids[-1]])
                for summary in self.split(self.model_nodes(path)).summaries
                if summary.covered_node_ids[0] in position
                and summary.covered_node_ids[-1] in position
            )
            lanes.append(
                MapLane(
                    branch=branch,
                    column=column,
                    parent_column=parent,
                    node_ids=tuple(node.id for node in path),
                    chapters=chapters,
                )
            )
        return lanes

    def switch_branch(self, start_id: str | None) -> Node:
        """Go to the end of a branch (None: the first line)."""
        self._refuse_in_private("Switching branches")
        branch = next(b for b in self.branch_list() if b.start_id == start_id)
        self.story.active_leaf_id = branch.end_id
        self.last_result = None
        self.pending_branch = None
        self._sync_scene()
        self.save()
        return index_nodes(self.nodes)[branch.end_id]

    def rename_branch(self, start_id: str | None, name: str) -> str:
        """Rename a branch; returns the name given, numbered if it was taken."""
        name = " ".join(name.split())
        if not name:
            raise ValueError("a branch needs a name")
        name = unique_branch_name(name, self.branch_list(), keep=start_id)
        if start_id is None:
            self.story.main_branch_name = name
        else:
            index = index_nodes(self.nodes)
            start = index[start_id]
            old = start.meta.branch_name
            # Its first passage's takes carry its name too (`takes_of`): left
            # with the old one they would be read as a branch of their own.
            if start.parent_id in index:
                siblings = index[start.parent_id].children
            else:
                siblings = [node.id for node in self.nodes if node.parent_id is None]
            for sibling_id in siblings:
                sibling = index.get(sibling_id)
                if sibling is not None and old and sibling.meta.branch_name == old:
                    sibling.meta.branch_name = name
            start.meta.branch_name = name
        self.save()
        return name

    def delete_branch(self, start_id: str) -> Deletion:
        """Delete a branch: its own messages, and any branch made from them.

        The first line can't be deleted. When the branch being read is the
        one deleted, or was made from it, the story goes first to the end of
        the branch the deleted one split from.
        """
        self._refuse_in_private("Deleting a branch")
        found = {b.start_id: b for b in self.branch_list()}
        branch = found.get(start_id)
        if branch is None or branch.is_main:
            raise ValueError("the first line of the story can't be deleted")
        if self.story.active_leaf_id in subtree_ids(self.nodes, start_id):
            # The branch being read, or one made from it (it goes too).
            self.switch_branch(branch.parent_start_id)
        return self.delete_from(start_id)

    def rewrite_from(
        self, node_id: str, text: str, *, name: str | None = None, ooc: str | None = None
    ) -> Iterator[StreamEvent | SessionNotice | PassageDone]:
        """Rewrite an earlier message as the start of a new branch. `ooc`: the
        turn's OOC note as rewritten ("" for none); None keeps the original's.

        The author's rule (Sept 2026): editing an earlier message forks (Edit
        corrects in place). The message's rewrite stands beside it with a
        name; the old line is kept, and keeps its own. An author turn is then
        answered, as if sent; a passage is the author's prose, and waits.
        """
        self._refuse_in_private("Rewriting from an earlier message")
        if not text.strip():
            raise ValueError(EMPTY_MESSAGE)
        index = index_nodes(self.nodes)
        original = index[node_id]
        if original.meta.private_span:
            raise ValueError("a private scene's messages can't start a branch")
        listed = self.branch_list()
        name = " ".join((name or "").split())
        name = unique_branch_name(name, listed) if name else next_branch_name(listed)
        parent = index.get(original.parent_id) if original.parent_id else None
        if original.kind == "user":
            # The rewritten turn goes out as a turn sent there would, with the
            # settings the original was sent with.
            self.story.active_leaf_id = parent.id if parent else None
            if self.path():
                self._sync_scene()
            else:
                start = original.meta.scene or self.story.setup.starting_scene
                self.story.scene = start.model_copy(deep=True)
            self.pending_branch = (parent.id if parent else None, name)
            meta = original.meta
            yield from self.send(
                TurnRequest(
                    speaker_id=original.speaker_id,
                    user_text=text,
                    controlled_character_id=meta.controlled_character_id,
                    ooc=(ooc.strip() or None) if ooc is not None else original.ooc,
                    npc_scope=meta.npc_scope or self.story.defaults.npc_scope,
                    npc_scope_ids=tuple(meta.npc_scope_ids),
                    agency_mode=meta.agency_mode or self.story.defaults.agency_mode,
                    response_style=meta.response_style,
                    length_hint=meta.length_hint,
                    dice_domain=meta.dice_domain,
                    difficulty=meta.difficulty or "standard",
                )
            )
            return
        node = Node(
            kind="assistant",
            speaker_id=original.speaker_id,
            content=text,
            meta=NodeMeta(
                controlled_character_id=original.meta.controlled_character_id,
                branch_name=name,
                # A private scene's summary rewritten is still its summary:
                # under the scene's last turn, but never a passage answering
                # it, to be carried on or retaken with that turn sent along.
                private_summary_of=original.meta.private_summary_of,
            ),
        )
        node.edited_at = utc_now_iso()
        self._carry_state(original, node, same=text.strip() == original.content.strip())
        self._attach(node, parent=parent)
        self.last_result = None
        self.pending_branch = None
        self._sync_scene()
        self.save()

    def regenerate(
        self,
        node_id: str | None = None,
        *,
        reroll: bool = False,
        shape: TurnShape | None = None,
        note: str | None = None,
    ) -> Iterator[StreamEvent | SessionNotice]:
        """Another take on the latest author turn, leaving any existing one intact.

        On a passage the story went on from, the new take stands in its place
        and the story after it stays (the author's rule, Sept 2026: a take is
        never a branch); no reads run, since they read where the story ends.

        Also serves as retry: when the leaf is an author turn with no response
        yet (the previous attempt failed, or was stopped before any text
        arrived), this produces its first take rather than a sibling.

        `shape` re-shapes the turn — the length, the outcome mode, who may be
        voiced — as the author has them set now. Without it a new take reuses
        what the turn was sent with, which is right for "give me another one"
        and wrong for "give me a longer one": asking for a longer passage and
        pressing Regenerate used to change nothing at all. The new shape is
        written back onto the author's turn, so it is what the next take
        reproduces.

        A dice roll is kept: another take rewrites the same outcome, so
        Regenerate can't be used to fish for a success. `reroll=True` is the
        deliberate exception, rolling again against the same odds.

        `note` (Regenerate with a note) is the author's instruction for this
        take alone: it rides the take's tail after their turn
        (`turn.retake_note`), out of character, and is kept on the take it
        made, never on the author's turn, so the next plain Regenerate goes
        without it. The take being replaced is not shown to the storyteller.
        A blank note is a plain Regenerate.
        """
        self._tee_guard()
        # Any message on the tree can be retaken, not only the newest: the
        # result is a sibling of it, and the path follows the new take.
        path = path_to(self.nodes, node_id) if node_id else self.full_path()
        if not path:
            raise ValueError("regenerate needs a turn to work from")

        if path[-1].kind == "user":
            user_node, previous, history = path[-1], None, path[:-1]
        else:
            if len(path) < 2 or path[-2].kind != "user":
                raise ValueError("the assistant node's parent is not an author turn")
            user_node, previous, history = path[-2], path[-1], path[:-2]
        span_id = user_node.meta.private_span
        if span_id is not None and (self.open_span is None or self.open_span.id != span_id):
            raise ValueError("that private scene has ended; its messages can't be retaken")
        if span_id is None and self.in_private:
            raise ValueError("leave the private scene before retaking a passage from outside it")
        if span_id is not None and self.private_provider is None:
            # A scene kept on disk, the app reopened in it with no private
            # model: said in words (it failed as "Generation failed").
            raise ValueError(PRIVATE_NO_MODEL)
        # Outside a private scene, the story's own messages only.
        history = self.model_nodes(history, include_span=span_id)

        turn = self._turn_of(user_node)
        if shape is not None:
            turn = self._reshape(turn, shape, user_node)
        if reroll:
            turn = self._rolled(replace(turn, roll=None))
            user_node.meta.roll = turn.roll
        elif turn.roll is not None:
            turn = self._explained(turn)
        if note and note.strip():
            turn = replace(turn, retake_note=note.strip())
        # The scene as this turn found it, not as the take being replaced left
        # it: that take's read moved the roster on past the author's turn.
        self._sync_scene([*history, user_node])
        carrier = previous if previous is not None and previous.children else None
        if carrier is not None:
            yield from self._retake_in_place(turn, user_node, carrier, history, span_id)
            return
        standing = previous.id if previous is not None else user_node.id
        try:
            # The same instruction as the take being replaced: the director is
            # asked once per author turn, as the dice are rolled once.
            if span_id is not None:
                yield from self._private_turn(turn, user_node, history=history)
                return
            turn = self._directed(turn, user_node.meta.direction, [*history, user_node])
            turn = yield from self._answered_first(turn, user_node, history)
            # A rebuild the author asked for goes in before this turn's prompt,
            # and so do cards condensed and lore vectors made since the last.
            for text in self._adopt_at_turn():
                yield SessionNotice(text)
            yield from self.archive_if_due(turn, history)
            as_of = self._as_of(user_node, previous)
            lore = self._retrieve_for_turn(turn, history, trigger=RETAKE, path=as_of)
            recall = self._recall_for_turn(self._recall_query(turn, history), history)
            prompt = self.assemble(
                turn, history_nodes=history, lore=lore, recall=recall, path=as_of
            )
            yield from self._generate(prompt, turn, parent=user_node)
        finally:
            if self.story.active_leaf_id == standing:
                # Nothing came (stopped or failed before any text, or before
                # the request went out, during archival): the passage being
                # retaken stands, and the live scene goes back to the one it
                # left. It was left where this turn found it, one passage
                # behind, and the next prompt listed people the standing
                # passage had sent away (the review, Oct 20 2026).
                self._sync_scene()
                self.save()
            taken = index_nodes(self.nodes).get(self.story.active_leaf_id or "")
            if (
                previous is not None
                and taken is not None
                and taken is not previous
                and taken.parent_id == user_node.id
            ):
                # A take of a branch's first passage is a take of that
                # branch's, and what the author had set by hand at the old
                # take stands. Here and not after: a take stopped partway is
                # kept too, and Stop ends this job at the stream. Named only
                # once the job had run to its end, a stopped take was an
                # unnamed one beside Main's passage: the story back on Main,
                # the branch's first passage out of reach of ‹ › (the review,
                # Nov 22 2026).
                taken.meta.branch_name = previous.meta.branch_name
                self._carry_corrections(previous, taken)
                self._sync_scene()
                self.save()
        yield PassageDone()
        yield from self._read_and_pick()
        # A fresh take is a fresh passage: its own-model round answers it.
        yield from self.react_after_turn()
        # Off this thread entirely: adopted when archival is next due, and the
        # cards at the start of the next turn.
        self.prepare_archival()
        self.start_background_merge()
        self.start_condensing()
        self.start_lore_vectors()

    def _as_of(self, user_node: Node, passage: Node | None) -> list[Node]:
        """How far the story had come when `passage`, being written again,
        was written: whom the plot had brought in by its end, and which lore
        the author had named. Read from the end of the story, a passage far
        back was given people and secrets it only comes to later. For the
        latest passage that is the end of the story."""
        return self._path_to((passage or user_node).id)

    def _round_owed(self, user_node: Node, history: Sequence[Node]) -> bool:
        """Whether another take of this turn's passage asks the characters
        played by their own model first: the story has them answer after the
        author's turn, this one is theirs to answer (`reactions.answers_turn`),
        and its round never ran to its end. Stopped, or the job failed in it,
        the turn stayed marked as answered with nobody for good, and no take
        of its passage ever asked them. A turn sent while they answered at
        the same time is not owed one when the passage before has their
        answers: those are what it was sent with, and go again."""
        if self.story.chat or self.story.defaults.round_order != "after":
            return False
        if user_node.meta.round_after or user_node.meta.private_span is not None:
            return False
        if not answers_turn(user_node):
            return False
        before = history[-1] if history else None
        return not (before is not None and before.kind == "assistant" and before.meta.reactions)

    def _answered_first(
        self, turn: TurnRequest, user_node: Node, history: Sequence[Node]
    ) -> Generator[SessionNotice, None, TurnRequest]:
        """`turn` for another take of its passage, the characters asked first
        when its round is still owed (`_round_owed`): once, since the round
        that runs to its end marks the turn."""
        if not self._round_owed(user_node, history):
            return turn
        yield from self.react_to_turn(user_node, history)
        return replace(turn, round_answers=tuple(user_node.meta.reactions))

    def _turn_of(self, user_node: Node) -> TurnRequest:
        """The turn an author's message was sent as, for another take of its
        passage or more of it."""
        return TurnRequest(
            speaker_id=user_node.speaker_id,
            user_text=user_node.content,
            controlled_character_id=user_node.meta.controlled_character_id,
            turn_node_id=user_node.id,
            ooc=user_node.ooc,
            npc_scope=user_node.meta.npc_scope or self.story.defaults.npc_scope,
            npc_scope_ids=tuple(user_node.meta.npc_scope_ids),
            agency_mode=user_node.meta.agency_mode or self.story.defaults.agency_mode,
            roll=user_node.meta.roll,
            # Without these a regenerated take would silently revert to the
            # story default and come back at the wrong length.
            response_style=user_node.meta.response_style,
            length_hint=user_node.meta.length_hint,
            dice_domain=user_node.meta.dice_domain,
            difficulty=user_node.meta.difficulty or "standard",
            # Answered after it (the story's round "after"): the same answers
            # again, edited if the author edited one.
            round_answers=(tuple(user_node.meta.reactions) if user_node.meta.round_after else None),
        )

    def _explained(self, turn: TurnRequest) -> TurnRequest:
        """A kept roll with its explanation, which isn't stored with it."""
        held = self._character(turn.controlled_character_id)
        return replace(
            turn, roll_explanation=explain(turn.roll, held.name if held else "The character")
        )

    def can_continue(self) -> bool:
        """Whether Continue has a passage to carry on now: the latest, written
        for a turn (`continuable`), and from the private scene that is open,
        or from outside any scene while none is (`continue_passage` refuses
        the rest)."""
        path = self.full_path()
        if not continuable(path):
            return False
        if self.in_private and self.private_provider is None:
            # A scene kept on disk, reopened with no private model to resume
            # it on: nothing may carry it on (`continue_passage` refuses).
            return False
        open_id = self.open_span.id if self.open_span is not None else None
        return path[-1].meta.private_span == open_id and path[-2].meta.private_span == open_id

    def continue_passage(
        self, shape: TurnShape | None = None
    ) -> Iterator[StreamEvent | SessionNotice | PassageDone]:
        """More of the latest passage: the storyteller carries it on from where
        it stops, into the same message (engine/continuation.py).

        The request is the passage's own turn as Regenerate would send it,
        then the passage so far and the request to carry it on. `shape` gives
        the length of what is added (the composer's Length as it stands); the
        turn itself is left as it was sent, so Regenerate still reproduces it.

        The reads then run over the whole passage, from the scene and plot as
        the author's turn found them, as after a new passage. A continuation
        stopped partway keeps what came and is not read, as a stopped passage
        isn't; one that brought nothing leaves the passage as it was.
        """
        self._tee_guard()
        path = self.full_path()
        if not continuable(path):
            raise ValueError(NOT_CONTINUABLE)
        passage, user_node = path[-1], path[-2]
        span_id = passage.meta.private_span
        if user_node.meta.private_span != span_id or (
            span_id is not None and (self.open_span is None or self.open_span.id != span_id)
        ):
            # The turn is sent again with the passage: a scene's turn never
            # goes to any model but that scene's, while it is open.
            raise ValueError("that private scene has ended; its messages can't be continued")
        if span_id is None and self.in_private:
            raise ValueError("leave the private scene before continuing a passage from outside it")
        if span_id is not None and self.private_provider is None:
            # As `send` refuses: a scene reopened from disk with no private
            # model would otherwise be carried on by the story's own.
            raise ValueError(PRIVATE_NO_MODEL)
        history = self.model_nodes(path[:-2], include_span=span_id)
        turn = self._turn_of(user_node)
        if shape is not None:
            turn = replace(turn, response_style=shape.response_style, length_hint=shape.length_hint)
        if turn.roll is not None:
            turn = self._explained(turn)
        # The scene as the author's turn found it, as the passage was written
        # against; put back to the passage's own once the request is out.
        self._sync_scene([*history, user_node])
        span = self.open_span if span_id is not None else None
        try:
            if span is not None:
                prompt = self.private_assemble(turn, history, span)
                provider, model = self.private_provider, span.model
            else:
                turn = self._directed(turn, user_node.meta.direction, [*history, user_node])
                lore = self._retrieve_for_turn(turn, history, trigger=CONTINUE)
                recall = self._recall_for_turn(self._recall_query(turn, history), history)
                prompt = self.assemble(turn, history_nodes=history, lore=lore, recall=recall)
                provider, model = None, None
            reminder = prompt.section(SECTION_REMINDER)
            so_far = passage.content.rstrip()
            request = continue_request(
                self.texts,
                passage=so_far,
                reminder=reminder.text if reminder else "",
                chat=self.story.chat,
            )
            prompt = continued(
                prompt,
                pieces(so_far, passage.meta.continued_at, passage.meta.continued_sha),
                request,
                self.estimator,
                cache_from=self.config.min_cacheable_tokens,
            )
            self.last_prompt = prompt
            self.repeat_dropped = False
            yield from self._generate(
                prompt,
                turn,
                parent=user_node,
                provider=provider,
                model=model,
                span=span,
                extend=passage,
            )
        finally:
            self._sync_scene()
            self.save()
        if self.repeat_dropped:
            yield SessionNotice(
                "The storyteller began by writing the passage out again: the repeat is left "
                "out, and the passage goes on from where it stopped."
                if self.last_result is not None and self.last_result.node is not None
                else "The storyteller only wrote the passage out again; it is as it was."
            )
        yield PassageDone()
        if span is not None:
            # Only when the continuation added something: a reply that only
            # wrote the passage out again was left out, and its check would
            # stand for text it didn't write.
            if self.last_result is not None and self.last_result.node is passage:
                self._check_tee(passage)
            self.save()
            if not self.last_result or not self.last_result.unread:
                yield from self.update_looks_after_turn(self._prepare_look_read(passage))
            return
        result = self.last_result
        if result is None or result.node is None or result.unread:
            return
        yield from self._read_and_pick()
        # A carried-on passage is answered afresh: the earlier round answered
        # less of it (engine/session_reactions.py replaces them).
        yield from self.react_after_turn()
        self.prepare_archival()
        self.start_background_merge()

    def can_revise(self, node_id: str) -> bool:
        """Whether Change this passage… has a passage to change at `node_id`:
        one written for a turn (`revisable`), any on the tree and not the
        latest alone, and from the private scene that is open, or from
        outside any scene while none is (`revise_passage` refuses the rest)."""
        try:
            path = path_to(self.nodes, node_id)
        except (KeyError, ValueError):
            return False
        if not revisable(path):
            return False
        if self.in_private and self.private_provider is None:
            return False
        open_id = self.open_span.id if self.open_span is not None else None
        return path[-1].meta.private_span == open_id and path[-2].meta.private_span == open_id

    def revise_passage(
        self, node_id: str, instruction: str
    ) -> Iterator[StreamEvent | SessionNotice | PassageDone]:
        """The passage written again with the change the author asks for, as
        a new take beside it (engine/revision.py).

        The request is the passage's own turn as Regenerate would send it,
        then the passage and the request to change it. The reply is a whole
        passage and joins the story exactly as a take of Regenerate's does:
        on a passage the story went on from it stands in its place, what
        followed moves onto it, no reads run and a chapter covering the old
        take goes stale; on the latest passage the reads run as after any
        new passage. The passage it was made from is kept (‹ ›), and the new
        take says what it was made from and what was asked
        (`NodeMeta.revised_from`, `revise_note`), which no request reads.

        A reply stopped partway is not a passage with a change made, and one
        that came back empty is nothing: neither is attached, and the
        passage stands as it was (the API log keeps what came).
        """
        self._tee_guard()
        change = instruction.strip()
        if not change:
            raise ValueError(NOTHING_ASKED)
        path = path_to(self.nodes, node_id)
        if not revisable(path):
            raise ValueError(NOT_REVISABLE)
        original, user_node = path[-1], path[-2]
        span_id = original.meta.private_span
        if user_node.meta.private_span != span_id or (
            span_id is not None and (self.open_span is None or self.open_span.id != span_id)
        ):
            # The turn and the passage are sent again: a scene's never go
            # to any model but that scene's, while it is open.
            raise ValueError("that private scene has ended; its messages can't be changed")
        if span_id is None and self.in_private:
            raise ValueError("leave the private scene before changing a passage from outside it")
        if span_id is not None and self.private_provider is None:
            raise ValueError(PRIVATE_NO_MODEL)
        history = self.model_nodes(path[:-2], include_span=span_id)
        turn = self._turn_of(user_node)
        if turn.roll is not None:
            turn = self._explained(turn)
        # The scene as the author's turn found it, as the passage was written
        # against.
        self._sync_scene([*history, user_node])
        span = self.open_span if span_id is not None else None
        carried = bool(original.children)
        leaf = self.story.active_leaf_id
        new: Node | None = None
        try:
            if span is not None:
                prompt = self.private_assemble(turn, history, span)
                provider, model = self.private_provider, span.model
            else:
                turn = self._directed(turn, user_node.meta.direction, [*history, user_node])
                as_of = self._as_of(user_node, original)
                lore = self._retrieve_for_turn(turn, history, trigger=RETAKE, path=as_of)
                recall = self._recall_for_turn(self._recall_query(turn, history), history)
                prompt = self.assemble(
                    turn, history_nodes=history, lore=lore, recall=recall, path=as_of
                )
                provider, model = None, None
            reminder = prompt.section(SECTION_REMINDER)
            request = revise_request(
                self.texts,
                change=change,
                reminder=reminder.text if reminder else "",
                chat=self.story.chat,
            )
            prompt = continued(
                prompt,
                original.content.rstrip(),
                request,
                self.estimator,
                sections=(SECTION_REVISE_FROM, SECTION_REVISE),
            )
            self.last_prompt = prompt
            yield from self._generate(
                prompt,
                turn,
                parent=user_node,
                provider=provider,
                model=model,
                span=span,
                revises=original,
                change=change,
            )
        finally:
            made = index_nodes(self.nodes).get(self.story.active_leaf_id or "")
            if made is not None and made.id != leaf and made.meta.revised_from == original.id:
                new = made
                if carried:
                    # The story went on from the passage: the new take stands
                    # in its place, and the story stays where it was.
                    self.story.active_leaf_id = leaf
                    self._swap_take(original, new)
                else:
                    self._carry_corrections(original, new)
            self._sync_scene()
            self.save()
        if new is None:
            # Only reached when the reply ran to its end: a Stop closes this
            # generator at the stream, and the window says the rest.
            result = self.last_result
            yield SessionNotice(nothing_came(result.finish_reason, result.refused))
            return
        yield PassageDone()
        if span is not None:
            self._check_tee(new)
            self.save()
            if not carried and not self.last_result.unread:
                yield from self.update_looks_after_turn()
            return
        if carried or self.last_result is None or self.last_result.unread:
            return
        yield from self._read_and_pick()
        # A changed passage is answered afresh, as a carried-on one is.
        yield from self.react_after_turn()
        self.prepare_archival()
        self.start_background_merge()
        self.start_condensing()
        self.start_lore_vectors()

    def _retake_in_place(
        self,
        turn: TurnRequest,
        user_node: Node,
        carrier: Node,
        history: list[Node],
        span_id: str | None,
    ) -> Iterator[StreamEvent | SessionNotice | PassageDone]:
        """A new take of a passage the story went on from, swapped in.

        The swap happens even when the take is stopped partway (a stopped
        passage is kept, as any other); with no text at all, nothing changes.
        """
        leaf = self.story.active_leaf_id
        try:
            if span_id is not None:
                yield from self._private_turn(turn, user_node, history=history)
            else:
                turn = self._directed(turn, user_node.meta.direction, [*history, user_node])
                turn = yield from self._answered_first(turn, user_node, history)
                as_of = self._as_of(user_node, carrier)
                lore = self._retrieve_for_turn(turn, history, trigger=RETAKE, path=as_of)
                recall = self._recall_for_turn(self._recall_query(turn, history), history)
                prompt = self.assemble(
                    turn, history_nodes=history, lore=lore, recall=recall, path=as_of
                )
                yield from self._generate(prompt, turn, parent=user_node)
        finally:
            index = index_nodes(self.nodes)
            new = index.get(self.story.active_leaf_id or "")
            self.story.active_leaf_id = leaf
            if new is not None and new.id != leaf and new.parent_id == user_node.id:
                new.meta.branch_name = carrier.meta.branch_name
                self._swap_take(carrier, new)
            else:
                self._sync_scene()
            self.save()
        if span_id is None:
            yield PassageDone()  # a private turn yields its own

    def _generate(
        self,
        prompt: AssembledPrompt,
        turn: TurnRequest,
        *,
        parent: Node,
        provider: ChatProvider | None = None,
        model: str | None = None,
        span: PrivateSpan | None = None,
        extend: Node | None = None,
        revises: Node | None = None,
        change: str = "",
    ) -> Iterator[StreamEvent | SessionNotice]:
        """Stream a passage into a new message under `parent`, or, with
        `extend`, onto the end of that one (Continue). With `revises`, the
        new message is that passage written again with `change` made (Change
        this passage…): a take of its turn, attached only when the reply
        came back whole."""
        if span is not None and provider is None:
            # A private scene's passage goes to its own model or nowhere:
            # never the story's provider by default.
            raise ValueError(PRIVATE_NO_MODEL)
        self._tee_guard()
        provider = provider or self.provider
        model = model or self.model
        request = ChatRequest(
            model=model,
            extra_body=self.route_for("story", model),
            messages=prompt.messages,
            params=self.story_params(model),
            use_cache_control=self._cache_control_for(model),
            cache_ttl=self.config.cache_ttl,
        )
        payload = provider.build_payload(request)
        body: dict[str, Any] = {"node_id": parent.id, "payload": payload}
        if extend is not None:
            body["continues"] = extend.id
        if revises is not None:
            body["revises"] = revises.id
        if turn.retake_note:
            # A memory-only scene's log keeps none of this (`_log_turn`).
            body["retake_note"] = turn.retake_note
        log_ref = self._log_turn("request", body, span)

        text: list[str] = []
        reasoning: list[str] = []
        completed: StreamCompleted | None = None
        # Continue: what goes between the passage and the new text, decided
        # by the first text that comes (the window shows it as it streams).
        before = extend.content.rstrip() if extend is not None else None
        whole = extend.meta.finished if extend is not None else None
        # After a whole reply the new text is a paragraph of its own: space
        # it starts with is held until its first word, and made one break.
        lead = ""
        try:
            # Checked where it is marked, on the passage (`_check_tee`).
            for event in checked_where_marked(provider.stream(request)):
                if isinstance(event, TextDelta):
                    if before is not None and not text and event.text:
                        lead += event.text
                        if whole and not lead.strip():
                            continue
                        event = TextDelta(carried_start(before, lead, whole))
                    text.append(event.text)
                elif isinstance(event, ReasoningDelta):
                    reasoning.append(event.text)
                elif isinstance(event, StreamCompleted):
                    completed = event
                yield event
        finally:
            self.settle_tavern(bool("".join(text).strip()))
            self._finalize(
                prompt=prompt,
                turn=turn,
                parent=parent,
                text="".join(text),
                reasoning="".join(reasoning) or None,
                completed=completed,
                log_ref=log_ref,
                model=model,
                span=span,
                extend=extend,
                revises=revises,
                change=change,
            )
        # What `_check_tee` (session_private) reads of the reply: a TEE reply's
        # response id, to fetch its record, or the enclave it was sealed to.
        self._last_completed = completed
        # An end-to-end encrypted reply: opened with the attested enclave's key.
        self._last_sealed = completed is not None and completed.sealed
        if span is None and self.last_result is not None:
            if self.story.chat:
                # A TEE chat's reply: signed by the enclave that was attested?
                self._check_tee(self.last_result.node)
            elif self._last_sealed and self.story_sealed(model):
                # A story whose every model is end-to-end encrypted: its
                # passage was opened with the attested key, and marked so.
                self._check_tee(self.last_result.node)
        if span is None:
            self._last_completed = None  # read above, and by nothing after
        # A model caught reasoning though asked for nothing: said at once, and
        # kept under the passage, so the slow start reads as the model's.
        written = self.last_result.node if self.last_result is not None else None
        if revises is not None and written is None:
            # No passage came of the change, so there is none to keep a note
            # under: `revise_passage` says what happened.
            pass
        elif completed is not None and completed.finish_reason == "length":
            # Under the passage too: it looks whole once the notice is gone.
            yield self._kept_notice(
                cut_off_notice(request.params.max_tokens, completed), node=written or parent
            )
        elif completed is not None and declined(completed):
            # Under the passage, or the author's turn when nothing came: the
            # turn this was written for, wherever the story's last message is
            # (a take of an older passage noted itself under the newest one).
            yield self._kept_notice(
                declined_notice(completed, chat=self.story.chat), node=written or parent
            )
        elif completed is not None and completed.unterminated and written is not None:
            # Kept, as a passage stopped partway is, but never passed off
            # as whole: the text is all that came, and may be only a start.
            yield self._kept_notice(UNFINISHED_NOTICE, node=written)
        for note in self.reasoning_notices(written):
            yield SessionNotice(note)

    def _finalize(
        self,
        *,
        prompt: AssembledPrompt,
        turn: TurnRequest,
        parent: Node,
        text: str,
        reasoning: str | None,
        completed: StreamCompleted | None,
        log_ref: str,
        model: str | None = None,
        span: PrivateSpan | None = None,
        extend: Node | None = None,
        revises: Node | None = None,
        change: str = "",
    ) -> None:
        model = model or prompt.model or self.model
        # Priced from what is known: nothing is asked of an endpoint, nor
        # waited for, between a passage and its being kept (its price is
        # looked up below, once it is).
        stated = completed.usage if completed else Usage()
        usage = self.priced(stated, model, fetch=False)
        carried = extend.meta.usage if extend is not None else None
        raw_text = text

        # A request that failed or was stopped before any text arrived has
        # nothing to record, however much it had reasoned (the API log keeps
        # that). Attaching an empty node would leave a dead turn in the tree
        # and in the transcript; leaving the author's turn as the leaf instead
        # means regenerate() can simply retry it, and the window gives the
        # turn back to the composer. A reply that came back whole with nothing
        # but reasoning (it spent the limit thinking) is kept: its passage
        # carries the note that says why it is empty and how to carry it on.
        node: Node | None = None
        self.repeat_dropped = False
        if extend is not None:
            added = self._without_repeat(extend.content.rstrip(), text, extend.meta.finished)
            if added.strip():
                node = extend
                self._carry_on(
                    extend, added, reasoning, usage, model, finished=whole_reply(completed)
                )
            text = added if added.strip() else ""
        elif revises is not None and (completed is None or not text.strip()):
            # A passage being changed, and the reply stopped partway or empty:
            # half a rewrite must never stand where the whole passage stood.
            # Nothing is attached; the log below keeps what came.
            pass
        elif text or (reasoning and completed is not None):
            node = Node(
                kind="assistant",
                speaker_id="__narrator__",
                content=text,
                meta=NodeMeta(
                    model=model,
                    usage=usage,
                    reasoning=reasoning,
                    private_span=span.id if span is not None else None,
                    agency_mode=turn.agency_mode,
                    roll=turn.roll,
                    npc_scope=turn.npc_scope,
                    npc_scope_ids=list(turn.npc_scope_ids),
                    controlled_character_id=turn.controlled_character_id,
                    request_log_ref=log_ref,
                    # Regenerate with a note: what the author asked of this take.
                    retake_note=turn.retake_note or None,
                    # Change this passage…: the take it was made from (whose
                    # branch it stays on), and what was asked.
                    revised_from=revises.id if revises is not None else None,
                    revise_note=(change or None) if revises is not None else None,
                    finished=whole_reply(completed),
                    branch_name=revises.meta.branch_name if revises is not None else None,
                    # A TEE model's passage is marked as it is written, and
                    # the mark raised once its reply is checked (`_check_tee`).
                    tee=(mark := self._written_mark(model, span)),
                    tee_service=self._tee_service(model) if mark == "encrypted" else None,
                ),
            )
            self._attach(node, parent=parent)

        self._log_turn(
            "response",
            {
                "request_log_ref": log_ref,
                "node_id": node.id if node else None,
                "text": raw_text,
                "reasoning": reasoning,
                "finish_reason": completed.finish_reason if completed else None,
                "usage": completed.raw_usage if completed else {},
                "stopped_early": completed is None,
                **({"unterminated": True} if completed and completed.unterminated else {}),
                **(
                    {"refusal_category": completed.refusal_category}
                    if completed and completed.refusal_category
                    else {}
                ),
                **({"continues": extend.id} if extend is not None else {}),
                **({"revises": revises.id} if revises is not None else {}),
            },
            span,
        )

        self.last_result = GenerationResult(
            node=node,
            text=text,
            reasoning=reasoning,
            usage=usage,
            finish_reason=completed.finish_reason if completed else None,
            stopped_early=completed is None,
            refused=completed is not None and declined(completed),
        )
        self.save()
        self._update_correction_factor(prompt, usage, span)
        priced = self.priced(stated, model)
        if priced != usage:
            self.last_result.usage = priced
            if node is not None:
                node.meta.usage = added_usage(carried, priced) if carried is not None else priced
                self.save()

    def _carry_on(
        self,
        node: Node,
        text: str,
        reasoning: str | None,
        usage: Usage,
        model: str,
        *,
        finished: bool,
    ) -> None:
        """A continuation written onto its passage: the text joined (`text`
        starts with its joiner), the reasoning after the first's, the cost
        added. The note that it was cut off goes: it has been carried on."""
        # A TEE mark proves the text it was given for: the passage is unchecked
        # until the continuation's own reply is checked, and then keeps the
        # less proven of the two marks (`_check_tee`). An end-to-end encrypted
        # model's continuation is proved by its seal as it comes, as its
        # passage was (`_written_mark`); `model` is the one it went to, the
        # open private scene's judged on the scene's own endpoint (`privacy`).
        self._carried_mark = (node.id, node.meta.tee)
        self._carried_upstream = (node.id, node.meta.tee_upstream)
        node.meta.tee_upstream = None
        if node.meta.tee is not None and self._is_story_passage(node):
            # A story's passage keeps its mark only while everything the
            # story sends is still sealed (`story_sealed`): carried on by a
            # plain model, or with a plain model now reading it, it has none,
            # nor has the author's turn, which just went again with it.
            if not (node.meta.tee == "encrypted" and self.story_sealed(model)):
                node.meta.tee = None
                node.meta.tee_service = None
                node.meta.tee_sealing = None
                self._unmark_sent(node)
        elif node.meta.tee is not None:
            sealed = node.meta.tee == "encrypted" and self.privacy(model).sealed
            node.meta.tee = "encrypted" if sealed else "unchecked"
        # The answers its characters gave were to the passage as it stood: a
        # round after this asks again, and a Stop leaves none.
        node.meta.reactions = []
        kept = node.content.rstrip()
        # Where this continuation begins, beside those before it while the
        # text is still the one they were taken in: the next Continue sends
        # the passage cut there (`continuation.pieces`).
        starts = node.meta.continued_at if node.meta.continued_sha == text_digest(kept) else []
        node.content = kept + text
        node.meta.continued_at = [*starts, len(kept)]
        node.meta.continued_sha = text_digest(node.content)
        node.meta.finished = finished
        if reasoning:
            node.meta.reasoning = "\n\n".join(
                part for part in (node.meta.reasoning, reasoning) if part
            )
        node.meta.usage = added_usage(node.meta.usage, usage)
        node.meta.model = model
        node.meta.notes = [note for note in node.meta.notes if not note.startswith(ENDING_NOTES)]
        node.edited_at = utc_now_iso()
        # What was found in the old text may no longer stand as it was.
        self.prune_shortcuts(node)
        mark_stale(self.bundle.summaries, node.id)

    def _without_repeat(self, before: str, text: str, whole: bool | None = None) -> str:
        """A continuation that began by writing the passage out again, from its
        first word, has added only what follows the repeat (`repeat_length`).
        The repeat is left out, said (`repeat_dropped`), and kept in the API
        log with the reply as it came."""
        repeat = repeat_length(before, text)
        if not repeat:
            return text
        self.repeat_dropped = True
        rest = text[repeat:]
        return carried_start(before, rest, whole) if rest.strip() else ""

    # --- archival (§5.2, §5.3) ---------------------------------------------

    def next_chunk(
        self, nodes: Sequence[Node] | None = None, *, allow_partial: bool = False
    ) -> list[Node]:
        """The run of nodes archival would take next, or empty if none can be.

        Automatic archival waits for a whole chunk; `allow_partial` is for the
        author asking for one deliberately (see `plan_chunk`).
        """
        return plan_chunk(
            self.split(nodes).verbatim,
            turns=self.config.archive_chunk_turns,
            allow_partial=allow_partial,
        )

    def archive_target_tokens(self) -> int:
        """The prompt size archival works down to once it has started.

        Archival is triggered at the budget but must not stop there. Stopping
        the moment the prompt fits leaves only the last chunk's savings as
        headroom — a few hundred tokens, three or four turns — and every one of
        those crossings costs a summariser call *and* a full cache write,
        because a new chapter rewrites the summary block. Working down to a
        fraction of the budget spends the same number of summaries over the
        story's life and buys tens of quiet turns with each one.
        """
        budget = self.story.defaults.context_token_budget
        return int(budget * self.config.archive_target_ratio)

    def archive_if_due(self, turn: TurnRequest, history: Sequence[Node]) -> Iterator[SessionNotice]:
        """Archive whole chunks down to the target, or until it's clear it can't.

        A summariser failure must never cost the author their turn: the prompt
        still assembles, the oldest nodes simply fall out of the window as they
        did before Phase 4, and the notice says so.
        """
        if not self.config.auto_archive:
            return
        prompt = self.assemble(turn, history_nodes=history)
        if not (prompt.budget.over_budget or prompt.needs_archival):
            return

        # Chapters written in the background go in first; the summary block is
        # changing anyway, so a part merged in the background goes in with them.
        yield from self.adopt_archival(history, turn=turn)
        part = self.adopt_merge()
        if part is not None:
            yield SessionNotice(f"Merged {part.chapters} old chapters into one part.")
        elif self.merge_problem:
            # Taken before it is said: a Stop on the notice left it to be
            # said again at the next archive.
            problem, self.merge_problem = self.merge_problem, None
            yield self._kept_notice(
                f"Old chapters weren't merged into a part ({problem}); they "
                "stand as they are, and the merge is tried again later.",
                turn=turn,
            )
        prompt = self.assemble(turn, history_nodes=history)
        if not (prompt.budget.over_budget or prompt.needs_archival):
            return
        if self.can_archive_in_background():
            # Never wait for a summariser: this turn's oldest prose falls out of
            # the window, and the chapters go in when they are written.
            if self._archive_job is not None or self.prepare_archival(force=True):
                yield SessionNotice(
                    "Archiving the oldest turns in the background; until it's done they "
                    "are left out of the prompt."
                )
            else:
                yield SessionNotice(self._cannot_archive_notice(history))
            return
        yield from self._archive_loop(turn, history, prompt)

    def archive_down(self) -> Iterator[SessionNotice]:
        """Archive now, down to the target: the author's button when the prompt
        is over budget and automatic archival is off. Asked for by hand, so a
        short last chapter is the author's call (§5.2)."""
        history = self.path()
        turn = self._next_turn()
        yield from self.adopt_archival(history)
        prompt = self.assemble(turn, history_nodes=history)
        yield from self._archive_loop(turn, history, prompt, allow_partial=True)

    def context_overflow(self) -> AssembledPrompt | None:
        """The next turn's prompt if it is over the budget, else None.

        For the window's banner, on the GUI thread: pure assembly, never a
        call, and `last_prompt` is left as the last turn sent it.
        """
        prompt = self._measure(self.path())
        return prompt if prompt.budget.over_budget or prompt.needs_archival else None

    def _archive_loop(
        self,
        turn: TurnRequest,
        history: Sequence[Node],
        prompt: AssembledPrompt,
        *,
        allow_partial: bool = False,
    ) -> Iterator[SessionNotice]:
        """Whole chunks, one call each, until the prompt is down to the target."""
        budget = self.story.defaults.context_token_budget
        target = self.archive_target_tokens()
        archived: list[Node] = []
        rounds = 0
        # `full_total`, not the reported total: trimming caps the total at the
        # budget, so archiving what is already being dropped would look like it
        # changed nothing and the loop would stop with the window still full.
        while prompt.full_total > target:
            if rounds >= MAX_AUTO_ARCHIVE_ROUNDS:
                yield self._kept_notice(
                    "Stopping after several chapters — the story is still over the budget. "
                    "The oldest turns will be left out of this prompt; archive again or "
                    "raise the budget.",
                    turn=turn,
                )
                break
            chunk = self.next_chunk(history, allow_partial=allow_partial)
            if not chunk:
                if not archived:
                    yield SessionNotice(self._cannot_archive_notice(history))
                break
            try:
                summary = self.archive(chunk)
            except ProviderError as exc:
                yield self._failed_notice(
                    f"Could not summarise the oldest turns ({exc}). Sending a shortened "
                    "window instead; nothing has been lost from the story.",
                    exc,
                    turn=turn,
                )
                break
            if self.ledger_problem:
                yield self._kept_notice(
                    f"The story ledger wasn't updated ({self.ledger_problem}); it stands as it "
                    "was, and this chapter's summary holds what it would have added.",
                    turn=turn,
                )
            archived.extend(chunk)
            rounds += 1
            prompt = self.assemble(turn, history_nodes=history)
            numbers = chapter_numbers(self.split(history).summaries)
            yield SessionNotice(
                f"Archived {turns_in(chunk)} turns into chapter "
                f"{numbers.get(summary.id) or chapter_number(self.bundle.summaries, summary)} — "
                f"prompt now ~{prompt.full_total:,} of {budget:,} tokens."
            )
        # One scan over everything archived this turn, not one per chapter:
        # each is a paid call, and a deep catch-up takes several chunks.
        if archived:
            yield from self.suggest_characters_after_archive(archived, turn=turn)
            yield from self.suggest_after_archive(archived, turn=turn)

    def _cannot_archive_notice(self, history: Sequence[Node]) -> str:
        """Why the budget can't be met, and which lever to reach for.

        The bad case is worth naming separately: once the budget is small
        enough that no verbatim prose fits at all, the model is writing from
        the summaries alone and the scene will read like it.
        """
        verbatim = self.split(history).verbatim
        prompt = self.last_prompt
        starved = (
            prompt is not None and bool(verbatim) and len(prompt.excluded_node_ids) >= len(verbatim)
        )
        if starved:
            return (
                "None of the recent prose fits in the context budget, so this turn is being "
                "written from the chapter summaries alone. Raise the budget — the scene will "
                "read as though it has forgotten itself otherwise."
            )
        return (
            f"Over the context budget, but there aren't yet {self.config.archive_chunk_turns} "
            "older turns to make a chapter from, so the oldest messages will be left out of "
            "this prompt instead. Raise the budget, lower turns-per-chapter, or archive a "
            "short chapter by hand."
        )

    def archive(self, chunk: Sequence[Node]) -> Summary:
        """Summarise `chunk` and record it as the next chapter.

        The summariser runs with default generation params rather than the
        story's: prose settings (and reasoning in particular) are tuned for
        writing, and would be paid for here to no purpose.
        """
        self._refuse_in_private("Archiving")
        # A TEE chat's messages go to its own model: not to one refused or
        # still being attested, and attested again once its attestation is old.
        self._tee_guard()
        if not chunk:
            raise ValueError("nothing to archive")

        previous = self.split(None).summaries
        # Out alongside the summary call, so the ledger costs no extra wait.
        ledger = self._start_ledger(
            chunk,
            ledger_on(previous),
            earlier="" if ledger_on(previous) else "\n\n".join(s.content for s in previous),
        )
        try:
            text, completed = self._summarise(chunk, previous[-1] if previous else None)
        except BaseException:
            if ledger is not None and ledger.thread is not None:
                # Already sent: on the log and in the cost, though the chapter
                # it was for isn't kept.
                self._finish_ledger(ledger)
            raise
        summary = Summary(
            covered_node_ids=[node.id for node in chunk],
            content=text,
            model=self.summarization_model,
            usage=self.priced(completed.usage, self.summarization_model),
            ledger=self._finish_ledger(ledger),
        )
        self.bundle.summaries.append(summary)
        self.save()
        return summary

    def _summarise(
        self, chunk: Sequence[Node], previous: Summary | None, **logged: Any
    ) -> tuple[str, StreamCompleted]:
        """The summariser's chapter of `chunk`, continuing from `previous`, on
        this thread (`archive`, `rebuild_summary`; the background chapters
        build theirs off the worker's thread and are checked as they are
        taken in, session_archival.py). Logged, `logged` ahead of the node
        ids; its text, stripped, and the reply. Raises ProviderError for no
        text or a reply that isn't whole."""
        request = ChatRequest(
            model=self.summarization_model,
            extra_body=self.route_for("summarisation"),
            messages=build_summary_messages(
                chunk,
                self.visible_cast(),
                previous=previous,
                target_words=self.config.summary_target_words,
                chat=self.story.chat,
                texts=self.texts,
            ),
            params=self.side_params(self.summarization_model),
        )
        log_ref = self._log(
            "summary_request",
            {
                **logged,
                "node_ids": [node.id for node in chunk],
                "payload": self.provider.build_payload(request),
            },
        )
        text, completed = self.provider.complete(request)
        text = text.strip()
        self._log(
            "summary_response",
            {"request_log_ref": log_ref, "text": text, "usage": completed.raw_usage},
        )
        if not text:
            raise ProviderError("the summariser returned no text")
        unfit = summary_unfit(completed)
        if unfit is not None:
            raise ProviderError(unfit)
        return text, completed

    def _start_ledger(
        self, chunk: Sequence[Node], previous: str | None, *, earlier: str = ""
    ) -> _LedgerJob | None:
        """The ledger update for `chunk`, sent on its own thread when it can be."""
        if not self.config.story_ledger or self.story.chat:
            return None
        prose = render_chunk(chunk, self.visible_cast(), texts=self.texts)
        request = ChatRequest(
            model=self.summarization_model,
            extra_body=self.route_for("summarisation"),
            purpose="ledger_request",
            messages=build_ledger_messages(
                previous,
                prose,
                names=[c.name for c in characters_in(prose, self.visible_cast())],
                earlier=earlier,
                texts=self.texts,
            ),
            params=self.side_params(self.summarization_model, max_tokens=LEDGER_MAX_TOKENS),
        )
        job = _LedgerJob(request=request, previous=previous)
        make_sibling = getattr(self.provider, "sibling", None)
        if callable(make_sibling):
            side = make_sibling()

            def call() -> None:
                try:
                    job.reply = side.complete(request)
                except Exception as exc:  # noqa: BLE001 - reported by _finish_ledger
                    job.error = str(exc) or type(exc).__name__

            job.thread = BackgroundThread(target=call, name="ledger", daemon=True)
            job.thread.start()
        return job

    def _finish_ledger(self, job: _LedgerJob | None) -> str | None:
        """The new ledger, or the previous one if the update can't be used.

        Never fails the archival: the chapter stands either way, and the
        ledger's facts from this chunk are in its summary meanwhile.
        """
        self.ledger_problem = None
        if job is None:
            return None
        if job.thread is not None:
            job.thread.join()
        else:
            try:
                job.reply = self.provider.complete(job.request)
            except ProviderError as exc:
                job.error = str(exc)
        log_ref = self._log("ledger_request", {"payload": self.provider.build_payload(job.request)})
        if job.reply is None:
            self._log("ledger_response", {"request_log_ref": log_ref, "error": job.error})
            self.ledger_problem = job.error or "no reply"
            return job.previous
        text, completed = job.reply
        self._log(
            "ledger_response",
            {"request_log_ref": log_ref, "text": text, "usage": completed.raw_usage},
        )
        self.unreported_usage.append(self.priced(completed.usage, job.request.model))
        problem = check_ledger(
            text,
            job.previous,
            finish_reason=completed.finish_reason,
            unfit=why_not_whole(completed),
        )
        if problem is not None:
            self._log("ledger_refused", {"request_log_ref": log_ref, "reason": problem})
            self.ledger_problem = problem
            return job.previous
        return normalised(text)

    def rebuild_summary(self, summary_id: str, *, force: bool = False) -> Summary:
        """Re-summarise the same run of nodes, keeping the summary's identity.

        The id and covered range are preserved so the path chain still matches;
        only the text changes. A hand-edited summary needs `force`, which is
        the confirmation §5.2 asks for.
        """
        self._refuse_in_private("Rebuilding a summary")
        self._tee_guard()  # as `archive`
        summary = self.summary_by_id(summary_id)
        if summary.hand_edited and not force:
            raise ValueError("this summary was edited by hand; rebuilding would overwrite it")
        if summary.merged_from:
            return self.rebuild_part(summary)

        index = {node.id: node for node in self.nodes}
        missing = [node_id for node_id in summary.covered_node_ids if node_id not in index]
        if missing or not summary.covered_node_ids:
            raise ValueError("the nodes this summary covers are no longer in the story")
        chunk = [index[node_id] for node_id in summary.covered_node_ids]

        text, completed = self._summarise(
            chunk, self.previous_on_branch(summary), summary_id=summary.id
        )
        summary.content = text
        summary.model = self.summarization_model
        summary.usage = self.priced(completed.usage, self.summarization_model)
        summary.hand_edited = False
        summary.stale = False
        summary.edited_at = utc_now_iso()
        self.drop_parts_over(summary.id)
        self.save()
        return summary

    def scene_time_shown(self) -> bool:
        """Whether the scene card's Time reaches the next prompt here."""
        split = self.split()
        return scene_time_shown(self.story, split.verbatim, split.summaries)

    def previous_on_branch(self, summary: Summary) -> Summary | None:
        """The record just before `summary` on its own branch: what it was
        (or would be) written to continue from.

        Not its neighbour in summaries.json, where every branch's chapters are
        interleaved as they were made: a rebuild on one branch was given
        another's chapter as "already recorded". None when nothing on its
        branch is summarised right up to its first message.
        """
        if not summary.covered_node_ids:
            return None
        first = next((n for n in self.nodes if n.id == summary.covered_node_ids[0]), None)
        if first is None or first.parent_id is None:
            return None
        split = self.split(self._path_to(first.parent_id))
        if split.verbatim or not split.summaries:
            return None
        return split.summaries[-1]

    def edit_summary(self, summary_id: str, content: str) -> Summary:
        """The author's own words win: hand-edited, and no longer stale (§5.2).

        A part merged from this chapter no longer says what it says, so it
        goes and its chapters stand in: before, the edit never reached a
        prompt while the part stood in for it."""
        summary = self.summary_by_id(summary_id)
        summary.content = content.strip()
        summary.hand_edited = True
        summary.stale = False
        summary.edited_at = utc_now_iso()
        self.drop_parts_over(summary.id)
        self.save()
        return summary

    def set_keep_as_written(self, summary_id: str, keep: bool) -> Summary:
        """Keep a chapter out of merges, or let it be merged again.

        Kept, it is sent as it is however long the story grows, and a part
        merged from it goes so that it stands on its own."""
        summary = self.summary_by_id(summary_id)
        summary.keep_as_written = keep
        if keep:
            self.drop_parts_over(summary.id)
        self.save()
        return summary

    def summary_by_id(self, summary_id: str) -> Summary:
        summary = next((s for s in self.bundle.summaries if s.id == summary_id), None)
        if summary is None:
            raise KeyError(f"unknown summary id: {summary_id!r}")
        return summary

    def edit_node(self, node_id: str, content: str, *, ooc: str | None = None) -> list[Summary]:
        """Edit any message, archived or not, and report what went stale (§5.3).

        The edit is never blocked and summaries are never rebuilt here — the
        caller shows the banner and offers the rebuild.
        """
        node = next((candidate for candidate in self.nodes if candidate.id == node_id), None)
        if node is None:
            raise KeyError(f"unknown node id: {node_id!r}")
        if not content.strip():
            # Stored blank, a chat's message went out as an empty one on every
            # later request (Anthropic's API refuses those) and a turn as its
            # bare label. Deleting is the way to take a message out.
            raise ValueError(EMPTY_MESSAGE)

        if content != node.content:
            # A TEE mark is for the text as it came, or as it was sent: edited,
            # the text is no longer that, nor whoever ran it.
            node.meta.tee = None
            node.meta.tee_upstream = None
            node.meta.tee_service = None
            node.meta.tee_instance = None
            node.meta.tee_sealing = None
        node.content = content
        if ooc is not None:
            node.ooc = ooc.strip() or None
        node.edited_at = utc_now_iso()
        if node.kind == "assistant":
            # What was found in the old text may no longer be in it.
            self.prune_shortcuts(node)

        went_stale = mark_stale(self.bundle.summaries, node_id)
        # A part is merged again, not rebuilt: its chapters stand in meanwhile.
        dropped = {summary.id for summary in self.drop_stale_parts()}
        self.story.updated_at = utc_now_iso()
        self.save()
        return [summary for summary in went_stale if summary.id not in dropped]

    def deletion_for(self, node_id: str) -> Deletion:
        """Everything `delete_from(node_id)` would remove, without removing it."""
        ids = subtree_ids(self.nodes, node_id)
        doomed = set(ids)
        # As the page shows it: an ended private scene's messages are on it
        # (`path()` leaves them out), and counted off it they were called other
        # takes, or "the -1 after it".
        on_path = sum(1 for node in self.full_path() if node.id in doomed)
        # A summary covers one exact run of nodes; lose any of them and it can
        # never match a path again, so it goes too.
        summaries = tuple(s for s in self.summaries if doomed.intersection(s.covered_node_ids))
        asides = tuple(a for a in self.bundle.asides if a.anchor_node_id in doomed)
        return Deletion(node_ids=tuple(ids), on_path=on_path, summaries=summaries, asides=asides)

    def delete_from(self, node_id: str, *, take_back: bool = False) -> Deletion:
        """Delete a message and everything after it, on every branch below it.

        The story steps back to the message's parent. Deleting a reply leaves
        its author turn as the leaf, so Regenerate can take another run at it.
        A parent that still carries a line on (the message was a branch's
        first) is no place to stop: the story goes to the end of that line,
        as `delete_branch` does (`line_left`).

        `take_back`: the turn goes back to the author to be sent again where
        it stood, so the story stays at its parent, and a branch's first
        turn leaves its name for the turn sent again (`pending_branch`).

        The API log keeps every request regardless; `nodes.json.bak` holds the
        tree as it was one save ago.
        """
        deletion = self.deletion_for(node_id)
        doomed = set(deletion.node_ids)
        node = index_nodes(self.nodes)[node_id]
        # The branch it began, as the list reads it: gone once it is deleted.
        began = self.branch_start_names().get(node_id) if take_back else None
        span = self.open_span
        if span is not None and node.meta.private_span != span.id:
            # As the window refuses it: deleting a message before the scene
            # would take the scene with it, and the place it returns to.
            raise ValueError(
                "End the private scene first: the messages before it are where it returns to."
            )
        if node.parent_id is not None:
            parent = index_nodes(self.nodes)[node.parent_id]
            parent.children = [child for child in parent.children if child != node_id]

        self.bundle.nodes[:] = [n for n in self.nodes if n.id not in doomed]
        gone_summaries = {summary.id for summary in deletion.summaries}
        self.bundle.summaries[:] = [s for s in self.summaries if s.id not in gone_summaries]
        gone_asides = {aside.id for aside in deletion.asides}
        self.bundle.asides[:] = [a for a in self.bundle.asides if a.id not in gone_asides]

        self.story.scene_log = [
            entry for entry in self.story.scene_log if entry.closed_at_node_id not in doomed
        ]

        if self.story.active_leaf_id in doomed:
            # A private scene's summary deleted leaves the story on the scene's
            # last message: its messages are the story's to read, kept only
            # from the models (and a memory scene's from the disk, by
            # `bundle_to_save`).
            self.story.active_leaf_id = node.parent_id
            if take_back:
                # Also where the turn was the story's very first: the story
                # stands on no message until it is sent again, as the first
                # message it was (the window says so over the empty page).
                # Sent to the end of the line that remains, the turn sent
                # again was added after Main's last passage, and the branch
                # it began was gone.
                if began:
                    self.pending_branch = (node.parent_id, began)
            elif self.open_span is None:
                # At a fork the line that remains was hidden: the page ended
                # on the message it split from (with no message at all when
                # that was the story's start), the next turn read as a new
                # "Branch from message N", and Regenerate on a turn that only
                # looked unanswered buried the line for good (the review, Nov
                # 22 2026). An open private scene stays where it is.
                self.story.active_leaf_id = line_left(
                    self.nodes, node.parent_id, self._off_branch_ids()
                )
        self.story.updated_at = utc_now_iso()
        self.last_result = None
        if node.meta.scene is not None and not self.path():
            # The story's first message taken out (its first after a private
            # scene it opened with, too): back to the scene it began in,
            # stamped on it when it was attached. With nothing left on the
            # path the live scene was whatever stood last (the review, Oct 20
            # 2026: a take back of the first turn kept the end's scene). An
            # opening used as written holds what its read made of it by now.
            read = node.meta.scene.source == "story"
            stamped = self._scene_at_start(node) if read else node.meta.scene
            self.story.scene = stamped.model_copy(deep=True)
        # Scene state lives on the nodes, so stepping back steps the roster back.
        self._sync_scene()
        self.sync_unstarted_scene()
        self.save()
        return deletion

    # --- cost (§8.3) --------------------------------------------------------

    def price_for(self, model: str, *, fetch: bool = True) -> ModelPrice | None:
        """The model's listed prices, fetched once and cached in config for a
        week. Without `fetch`, what is known already, however old."""
        cached = self.config.model_prices.get(model) or self._session_prices.get(model)
        if cached is not None and not _stale(cached):
            return cached
        if not fetch or model in self._price_misses or self.in_private:
            # In a private scene the main endpoint isn't called, not even for a price.
            return cached
        # The one listing fetch of the session, shared with reasoning.
        prices = self.listed_prices()
        if prices is None:
            return cached  # not read, which says nothing of the model
        price = prices.get(model)
        if price is None:
            self._price_misses.add(model)
            return cached
        price = price.model_copy()
        price.fetched_at = utc_now_iso()
        if self.memory_only:
            # Kept for this session only: an entry under the chat's model
            # would otherwise reach config.json with the window's next save.
            self._session_prices[model] = price
            return price

        def put() -> None:
            self.config.model_prices[model] = price

        # On whichever thread priced it (see CONFIG_LOCK); the window's
        # doesn't wait long for it.
        self._learned(put)
        return price

    def priced(self, usage: Usage, model: str, *, fetch: bool = True) -> Usage:
        """The usage with a cost: as reported, or estimated from listed prices
        (without `fetch`, from those already known)."""
        if (
            usage.cost
            or usage.cost_reported
            or not (usage.prompt_tokens or usage.completion_tokens)
            or not model
        ):
            return usage
        price = self.price_for(model, fetch=fetch)
        if price is None:
            return usage
        return usage.model_copy(
            update={
                "cost": estimate_cost(usage, price, model, cache_ttl=self.config.cache_ttl),
                "cost_estimated": True,
            }
        )

    # --- supporting characters ---------------------------------------------

    @property
    def supporting(self) -> list[Character]:
        return self.bundle.supporting.characters

    @property
    def character_suggestions(self) -> list[CharacterSuggestion]:
        return self.bundle.supporting.suggestions

    def supporting_for(
        self, text: str, history: Sequence[Node], *, path: Sequence[Node] | None = None
    ) -> list[Character]:
        """Supporting cards for this turn's tail — no network, ever. `path`:
        as `assemble`'s.

        Those named in this turn or the recent ones, and everyone the scene
        says is here: someone standing in the room belongs in the prompt
        whether or not the last ten passages happened to say their name.
        """
        visible = self.visible_supporting(path)
        if not visible:
            return []
        query = query_text(text, history, turns=self.config.supporting_recall_turns)
        cards = mentioned(visible, query, limit=self.config.supporting_limit)
        here = [
            card
            for card in visible
            if card not in cards
            and any(same_person(name, card) for name in self.story.scene.present_others)
        ]
        return cards + here

    def scans_have_room(self) -> bool:
        """Whether a scan for new characters is worth making: not while as
        many suggestions wait as anyone would go through (`SUGGESTED_MOST`)."""
        return len(self.bundle.supporting.suggestions) < SUGGESTED_MOST

    def _keep_suggested(self, found: Sequence[CharacterSuggestion]) -> list[CharacterSuggestion]:
        """Those of a scan's `found` that are kept as suggestions, kept:
        `SCAN_KEEPS` of them at most, and none past `SUGGESTED_MOST` waiting.
        How many were left out is `_left_out_words`'s to say."""
        suggestions = self.bundle.supporting.suggestions
        room = max(0, SUGGESTED_MOST - len(suggestions))
        kept = list(found[: min(SCAN_KEEPS, room)])
        suggestions.extend(kept)
        self._scan_left_out = len(found) - len(kept)
        return kept

    def _left_out_words(self) -> str:
        """What the last scan found and didn't keep, as a sentence to follow
        its notice ("" when it kept everyone)."""
        left = self._scan_left_out
        if not left:
            return ""
        return (
            f" {left:,} more were left out: a scan suggests {SCAN_KEEPS} at most, and no "
            f"more once {SUGGESTED_MOST} are waiting."
        )

    def scan_for_characters(self, nodes: Sequence[Node]) -> list[CharacterSuggestion]:
        """Ask the model who in `nodes` is new; keep them as suggestions
        (`_keep_suggested`: not past what anyone would go through).

        Raises ProviderError or ValueError on failure. Callers on the turn path
        use `suggest_characters_after_archive`, which never does.
        """
        kept = self._keep_suggested(self._characters_found(nodes))
        self.save()
        return kept

    def _characters_found(self, nodes: Sequence[Node]) -> list[CharacterSuggestion]:
        """Everyone new the model finds in `nodes`, kept nowhere yet."""
        self._refuse_in_private("Scanning for characters")
        prose = render_chunk(nodes, self.cast, texts=self.texts)
        if not prose.strip():
            return []
        supporting = self.bundle.supporting
        # Only who the models may know of: a plot-hidden card's name went to
        # the summariser as "already on file" (the mode audit, Oct 29 2026).
        # The reply is still checked against every card (`known_names`).
        on_file = [c.name for c in (*self.visible_cast(), *self.visible_supporting())]
        on_file += [suggestion.name for suggestion in supporting.suggestions]
        request = ChatRequest(
            model=self.summarization_model,
            extra_body=self.route_for("summarisation"),
            messages=build_extraction_messages(
                prose, on_file=on_file, declined=supporting.dismissed, texts=self.texts
            ),
            params=self.side_params(self.summarization_model),
        )
        log_ref = self._log(
            "characters_request",
            {
                "node_ids": [node.id for node in nodes],
                "payload": self.provider.build_payload(request),
            },
        )
        text, completed = self.provider.complete(request)
        self._log(
            "characters_response",
            {"request_log_ref": log_ref, "text": text, "usage": completed.raw_usage},
        )
        self.unreported_usage.append(self.priced(completed.usage, self.summarization_model))

        known = known_names(
            (*self.cast, *supporting.characters),
            [*supporting.dismissed, *(s.name for s in supporting.suggestions)],
        )
        return parse_suggestions(text, known=known)

    def scene_age(self) -> int:
        """Passages written since the scene was last set, by the author or a read.

        The count the Scene panel warns on. A scene never set is as old as the
        story: those are exactly the long games that drifted furthest.
        """
        path = self.path()
        index = snapshot_index(path)
        if index is None:
            return len(path)
        # A card carried onto another version of a passage (`_carry_state`)
        # says where it was set.
        set_at = path[index].meta.scene.set_at_node_id
        index = next((i for i, node in enumerate(path) if node.id == set_at), index)
        return len(path) - index - 1

    def suggest_scene(self, nodes: int = 8) -> SceneProposal:
        """Read the current scene back out of the recent prose.

        One call on the scene model, at the author's request. Raises
        ProviderError or ValueError on failure — nothing is applied here, the
        author accepts or edits the proposal.
        """
        self._refuse_in_private("Reading the scene")
        self._refuse_in_chat("Reading the scene")
        recent = list(self.split().verbatim)[-nodes:]
        prose = render_chunk(recent, self.visible_cast(), texts=self.texts)
        if not prose.strip():
            raise ValueError("there is no story yet to read the scene from")
        request = ChatRequest(
            model=self.scene_model,
            extra_body=self.route_for("scene"),
            messages=build_scene_messages(
                prose,
                cast=self.visible_cast(),
                supporting=self.visible_supporting(),
                texts=self.texts,
            ),
            params=self.side_params(self.scene_model, max_tokens=READ_MAX_TOKENS),
        )
        log_ref = self._log(
            "scene_request",
            {
                "node_ids": [node.id for node in recent],
                "payload": self.provider.build_payload(request),
            },
        )
        text, completed = self.provider.complete(request)
        self._log(
            "scene_response",
            {"request_log_ref": log_ref, "text": text, "usage": completed.raw_usage},
        )
        self.unreported_usage.append(self.priced(completed.usage, self.scene_model))
        return parse_scene(text, cast=self.visible_cast(), supporting=self.visible_supporting())

    def set_scene(
        self, scene: SceneState, *, source: SceneSource = "author", save: bool = True
    ) -> None:
        """Record a scene, as a snapshot on the current leaf.

        The leaf may be a passage or an author turn still waiting for one;
        either way the scene from here on is this one, until the next read.
        An author's scene replaces a read's on the same passage, which is
        what "author edits win" means: the next read starts from it.
        `save=False`: recorded, the story saved by the caller later (the
        Scene page, a moment after the last key typed there).
        """
        # In a private scene the card is frozen: an edit would be stamped on
        # the last public passage, saved even in memory mode, and shape every
        # later prompt to the story's model.
        self._refuse_in_private("Editing the scene")
        scene.source = source
        if source == "author":
            scene.changes = []
        path = self.path()
        scene.set_at_node_id = path[-1].id if path else None
        self.story.scene = scene
        if path:
            path[-1].meta.scene = scene.model_copy(deep=True)
            path[-1].meta.scene_by_hand = None  # this is the author's card now
        elif not self.nodes:
            # Not begun: this is where it will begin (`sync_unstarted_scene`),
            # and whoever is ticked here is pinned present.
            setup = self.story.setup
            setup.starting_scene = scene.model_copy(deep=True)
            setup.absent_at_start = [
                i for i in setup.absent_at_start if i not in scene.present_character_ids
            ]
        if save:
            self.save()

    def _settle_first_scenes(self) -> None:
        """A story that opens with a private scene, saved before `_attach`
        stamped its first public message: the scene card it began with, there
        too. Taking that turn back, or another take of its passage, was told
        the scene of what followed."""
        by_id = {node.id: node for node in self.nodes}
        line = self.path()
        # A memory-only scene's messages are in no file: what followed it
        # stands there with nothing above.
        opened_private = any(s.start_parent_id is None for s in self.story.private_spans)
        for node in self.nodes:
            if node.meta.private_span or node.meta.scene is not None:
                continue
            above = by_id.get(node.parent_id or "")
            if above is None:
                began = self.story.setup.starting_scene if opened_private else None
            elif above.meta.private_span is None:
                continue
            else:
                path = path_to(self.nodes, above.id)
                private = all(n.meta.private_span for n in path)
                began = path[0].meta.scene if private else None
            if began is None:
                continue
            here = next((i for i, n in enumerate(line) if n.id == node.id), None)
            if here is not None and not any(n.meta.scene for n in line[here + 1 :]):
                # Nothing has moved the card since: the live one is it, set by
                # hand before this message, perhaps, and kept nowhere else.
                began = self.story.scene
            node.meta.scene = began.model_copy(deep=True, update={"set_at_node_id": None})

    def _sync_scene(self, path: Sequence[Node] | None = None) -> None:
        """Point the live scene at the one standing at the end of `path`.

        `story.scene` is a copy for the panels and the prompt; the snapshots
        on the nodes are the record. Every move of the leaf calls this.
        """
        nodes = self.path() if path is None else path
        self.story.scene = scene_at(
            nodes, self.story.scene, cast_ids={character.id for character in self.cast}
        )

    # --- where the story stands at another version of a passage ----------------

    def _authors_card(self, path: Sequence[Node]) -> SceneState | None:
        """The scene card the author set at the last message of `path`, or at
        the version of it that message replaced. None when the card there is
        a read's, or only stands there from further up."""
        card = path[-1].meta.scene if path else None
        if card is None or card.source != "author" or card.set_at_node_id is None:
            return None
        return None if card.set_at_node_id in {node.id for node in path[:-1]} else card

    def _carry_corrections(self, old: Node, new: Node) -> None:
        """What the author set by hand at `old` stands at `new`, another
        version of that passage, where that has nothing of its own: the scene
        card, the plot (`carry_plot_correction`), who is shown with which
        picture. No read writes over the card or the plot there. Before, the
        next take put the card back to what a read had said, or, with the
        reads off, to the card before it, for the rest of the story."""
        if new.meta.looks is None and old.meta.looks is not None:
            new.meta.looks = dict(old.meta.looks)
        if old.meta.private_span is not None:
            return  # nothing else is kept in a private scene
        if new.meta.chronicle is None:
            self.carry_plot_correction(old, new)
        card = self._authors_card(path_to(self.nodes, old.id))
        if card is None or new.meta.scene is not None:
            return
        logged = {entry.id for entry in self.story.scene_log}
        if old.meta.scene_by_hand is not None:
            # As the author set it, without what the read found in the part
            # that Continue added, which this version hasn't got.
            card, logged = old.meta.scene_by_hand.card, set(old.meta.scene_by_hand.ended)
        card = card.model_copy(deep=True)
        card.set_at_node_id, card.changes = new.id, []
        new.meta.scene = card
        self._carry_log(old, new, logged)

    def _carry_state(self, old: Node, new: Node, *, same: bool = False, take: bool = False) -> None:
        """The story stands at `new`, which nothing has read, where it stood at
        `old`: a branch begun from a passage, or a take put in the place of
        one the story went on from. Left with nothing, `new` had the story
        one passage behind once it was the last message: whoever had come in
        was gone from the scene, and an event already told was begun again.

        What followed `old` was written from its state, so that is what `new`
        gets, and no model is asked. But its text may say otherwise, so its
        card keeps the id of the message it was set at, by which the next turn
        sent from `new` has it read first (`_read_if_unread`). `same`: the text
        is `old`'s own, and so is all that was read of it. `take`: `new` is
        another take, without what Continue added to `old`, so the author's own
        card stands there as it was set."""
        kept = old.meta.model_copy(deep=True)
        if new.meta.looks is None:
            new.meta.looks = kept.looks
        if new.meta.private_span is not None or self.story.chat:
            return  # no scene or plot is kept there
        if new.meta.lore_picks is None:
            new.meta.lore_picks = kept.lore_picks
        new.meta.chronicle = kept.chronicle
        by_hand = kept.scene_by_hand
        if take and by_hand is not None:
            card = by_hand.card
            card.set_at_node_id, card.changes = old.id, []  # the plot is still to be read
            new.meta.scene = card
            self._carry_log(old, new, set(by_hand.ended))
            return
        if same:
            for name in _READ_OF_THE_TEXT:
                setattr(new.meta, name, getattr(kept, name))
            if new.meta.scene is not None and new.meta.scene.set_at_node_id == old.id:
                new.meta.scene.set_at_node_id = new.id
        else:
            path = path_to(self.nodes, old.id)
            index = snapshot_index(path)
            if index is not None:
                card = path[index].meta.scene.model_copy(deep=True)
                if path[index] is not old:
                    card.set_at_node_id = card.set_at_node_id or path[index].id
                new.meta.scene = card
        ids = self._carry_log(old, new, {entry.id for entry in self.story.scene_log})
        if same and new.meta.scene_by_hand is not None:
            copy = new.meta.scene_by_hand
            copy.ended = [ids[i] for i in copy.ended if i in ids]
            if copy.card.set_at_node_id == old.id:
                copy.card.set_at_node_id = new.id

    def _carry_log(self, old: Node, new: Node, logged: Collection[str]) -> dict[str, str]:
        """The scenes among `logged` that ended at `old` ended at `new` too.
        The id of each one's copy, by its own."""
        log: list[SceneLogEntry] = []
        ids: dict[str, str] = {}
        for entry in self.story.scene_log:
            log.append(entry)
            if entry.closed_at_node_id == old.id and entry.id in logged:
                ids[entry.id] = new_id()
                copied = {"id": ids[entry.id], "closed_at_node_id": new.id}
                log.append(entry.model_copy(update=copied))
        self.story.scene_log = log[-SCENE_LOG_KEPT:]
        return ids

    def _read_if_unread(self, history: Sequence[Node]) -> Iterator[SessionNotice]:
        """Before a turn's own work: the reads of the passage it follows, when
        that has only been given the state of the one it replaced
        (`_carry_state`). Once: the read's card is its own."""
        last = history[-1] if history else None
        if last is None or last.kind != "assistant" or self.story.chat:
            return
        card = last.meta.scene
        if card is None or card.set_at_node_id in (None, last.id):
            return
        before = self.last_result
        self.last_result = GenerationResult(
            node=last,
            text=last.content,
            reasoning=None,
            usage=Usage(),
            finish_reason=None,
            stopped_early=False,
        )
        try:
            for notice in self.read_after_turn():
                # Not a wait a Stop skips: the turn's passage is still to come.
                yield replace(notice, waiting_since=None)
        except Exception as exc:  # noqa: BLE001 - never costs the turn its passage
            why = self._side_failure("read before a turn", exc)
            yield self._failed_notice(
                f"The scene and the plot weren't read again before this turn ({why}).",
                exc,
                node=last,
            )
        finally:
            self.last_result = before

    def hold(self, character_id: str | None) -> bool:
        """Take up a character. Returns whether the scene moved to them.

        Holding someone who is elsewhere cuts the scene to them rather than
        pulling them into it: the author's own character is never teleported.
        That needs a roster that knows who is elsewhere, which one the reads
        are keeping does. A hand-kept roster may just be behind — John can
        have walked in fifty passages ago with nobody ticking him in — so
        there, as before, taking them up puts them in the scene.
        """
        self._refuse_in_private("Changing who you hold")
        story = self.story
        if self.nodes:
            # A story under way with no {{user}} named: whom they played
            # until now, before the change.
            self.settle_placeholder_user()
        story.held_character_id = character_id or None
        if self.nodes:
            # Begun with nobody played: whom they take up first.
            self.settle_placeholder_user()
        character = self._character(character_id)
        if character is None or character.id in story.scene.present_character_ids:
            self.save()
            return False
        path = self.path()
        if not path or not story.scene.tracked:
            scene = story.scene.model_copy(deep=True)
            scene.present_character_ids.append(character.id)
            self.set_scene(scene)
            return False
        cast_by_id = {c.id: c for c in self.cast}
        self._close_scene(story.scene, gist=None, node_id=path[-1].id, cast_by_id=cast_by_id)
        self.set_scene(cut_to(story.scene, character, cast=self.cast))
        return True

    def _close_scene(
        self,
        scene: SceneState,
        *,
        gist: str | None,
        node_id: str,
        cast_by_id: dict[str, Character],
    ) -> None:
        if not (scene.present_character_ids or scene.present_others or scene.location):
            return
        # A record of what was: whom {{user}} names in the card is written in.
        scene = self.placeholder_names().scene(scene)
        self.story.scene_log.append(closed_entry(scene, cast_by_id, gist=gist, node_id=node_id))
        del self.story.scene_log[:-SCENE_LOG_KEPT]

    # --- the scene read, after each passage -----------------------------------

    def _scene_kept_as_set(self) -> bool:
        """Whether the latest passage goes unread because the author's own
        card stands at it."""
        result = self.last_result
        if self.config.scene_reads != "every_turn" or result is None or result.unread:
            return False
        return (
            result.node is not None
            and self._authors_card(self._path_to(result.node.id)) is not None
        )

    def _prepare_scene_read(self) -> _SceneRead | None:
        """The scene read's request for the latest passage, logged; None
        when reads are off or there is nothing to read. Prepared apart from
        the call so the call can go out beside the other reads
        (session_plot.py `_read_after_turn`)."""
        if self.config.scene_reads != "every_turn":
            return None
        result = self.last_result
        if result is None or result.node is None or result.unread:
            return None
        node = result.node
        if not node.content.strip():
            return None
        path = self._path_to(node.id)
        cast_ids = {c.id for c in self.visible_cast(pending=True)}
        author = path[-2] if len(path) > 1 and path[-2].kind == "user" else None
        if self._authors_card(path) is not None:
            # The author's own card for this passage wins over a read of it.
            # What Continue has added since is read as a passage after it.
            if not node.meta.continued_at or result.text == node.content:
                return None
            before = scene_at(path, self.story.scene, cast_ids=cast_ids)
            request, log_ref = self._scene_request(
                before,
                node=node,
                author=author,
                earlier="" if before.tracked else self._seed_context(path[:-2]),
                added=result.text,
            )
            return _SceneRead(
                node=node,
                before=before,
                opening=False,
                request=request,
                log_ref=log_ref,
                added=result.text,
            )
        before = scene_at(path[:-1], self.story.scene, cast_ids=cast_ids)
        opening = not any(earlier_node.kind == "assistant" for earlier_node in path[:-1])
        if opening and before.tracked:
            # Nothing was under way before the first passage: whoever it finds
            # there was there from the start, which is what a seeding read asks.
            before = before.model_copy(update={"tracked": False})
        earlier = ""
        if not before.tracked:
            # The first read of a card that has only ever kept the cast: it
            # needs to see who is already in the room, not just who came in.
            earlier = self._seed_context(path[:-2] if author is not None else path[:-1])

        request, log_ref = self._scene_request(before, node=node, author=author, earlier=earlier)
        return _SceneRead(
            node=node, before=before, opening=opening, request=request, log_ref=log_ref
        )

    def _seed_context(self, prior: Sequence[Node]) -> str:
        """The passages before the one read, for a card that isn't tracked yet."""
        return render_chunk(
            list(self.split(prior).verbatim)[-SEED_CONTEXT_NODES:],
            self.visible_cast(pending=True),
            texts=self.texts,
        )

    def update_scene_after_turn(
        self, pending: _SceneRead | None = None, fetched: dict[str, object] | None = None
    ) -> Iterator[SessionNotice]:
        """Read what the latest passage did to the scene, and follow it.

        `fetched` is the reply (or the error) of a call already made on
        another thread. Never costs the author their turn: a failed read
        leaves the roster as it was and says so.
        """
        pending = pending or self._prepare_scene_read()
        if pending is None:
            return
        node, before = pending.node, pending.before
        yield SessionNotice(
            f"Reading the scene with {self.scene_model}…",
            waiting_since=time.monotonic() if fetched is None else None,
        )
        try:
            if fetched is None:
                text, completed = self.provider.complete(pending.request)
            elif "error" in fetched:
                raise fetched["error"]  # type: ignore[misc]
            else:
                text, completed = fetched["reply"]  # type: ignore[misc]
            delta = self._scene_delta(text, completed, pending.log_ref)
        except (ProviderError, ValueError) as exc:
            yield self._failed_notice(
                f"Couldn't read the scene from this passage ({exc}). The roster is as it "
                "was; set it on the Scene page if the story has moved on.",
                exc,
                node=node,
            )
            return

        if pending.opening:
            self._keep_pinned(delta)
        self._apply_read(node, before, delta, added=pending.added)
        words = describe_changes(node.meta.scene.changes if node.meta.scene else [])
        # No banner: a shortcut the read stands behind is named here, once, and
        # kept on the passage for the settings review.
        shortcuts = "; ".join(
            f"{shortcut.name} {shortcut.kind.replace('_', ' ')}: “{shortcut.quote}”"
            for shortcut in node.meta.scene_shortcuts
        )
        words = "; ".join(
            part for part in (words, f"shortcut — {shortcuts}" if shortcuts else "") if part
        )
        yield SessionNotice(f"Scene: {words}" if words else "Scene: no change")

    def _keep_pinned(self, delta: SceneDelta) -> None:
        """The opening's read keeps whoever the author pinned present.

        A seeding read replaces the roster with who it found, and an opening
        that happens not to mention someone the author put there would lose
        them. Only a departure the read reports takes them out.
        """
        if delta.already_here is None:
            return
        cast_by_id = {character.id: character for character in self.visible_cast(pending=True)}
        found = {person.character_id for person in delta.already_here}
        gone = {person.character_id for person in delta.left}
        for character_id in self.story.setup.starting_scene.present_character_ids:
            character = cast_by_id.get(character_id)
            if character is not None and character_id not in found | gone:
                delta.already_here.append(Resolved(name=character.name, character_id=character_id))

    def _scene_request(
        self,
        before: SceneState,
        *,
        node: Node,
        author: Node | None,
        earlier: str = "",
        added: str = "",
    ) -> tuple[ChatRequest, str]:
        """The scene read's request, logged. `added`: the end of the node's
        text, when only that is read; the turn and the rest are its context."""
        cast = self.visible_cast(pending=True)
        so_far = ""
        if added:
            rest = node.model_copy(update={"content": node.content.removesuffix(added)})
            so_far = render_chunk([n for n in (author, rest) if n], cast, texts=self.texts)
            author = None
        request = ChatRequest(
            model=self.scene_model,
            extra_body=self.route_for("scene"),
            messages=build_read_messages(
                # The names in, as the storyteller is sent the card.
                scene=self.placeholder_names().scene(before),
                cast=cast,
                supporting=self.visible_supporting(),
                held=self._character(node.meta.controlled_character_id),
                author_turn=render_chunk([author], cast, texts=self.texts)
                if author is not None
                else "",
                passage=added or node.content,
                earlier=earlier,
                so_far=so_far,
                perspective=self.story.style.perspective,
                texts=self.texts,
            ),
            params=self.side_params(self.scene_model, max_tokens=READ_MAX_TOKENS),
        )
        log_ref = self._log(
            "scene_request", {"node_id": node.id, "payload": self.provider.build_payload(request)}
        )
        return request, log_ref

    def _scene_delta(self, text: str, completed: StreamCompleted, log_ref: str) -> SceneDelta:
        """A scene read's reply logged, priced and parsed."""
        self._log(
            "scene_response",
            {"request_log_ref": log_ref, "text": text, "usage": completed.raw_usage},
        )
        self.unreported_usage.append(self.priced(completed.usage, self.scene_model))
        return parse_delta(
            text, cast=self.visible_cast(pending=True), supporting=self.visible_supporting()
        )

    def _apply_read(
        self, node: Node, before: SceneState, delta: SceneDelta, *, added: str = ""
    ) -> None:
        """The scene after `node`, as its read found it. `added`: only that, the
        end of its text, was read, against the card the author had set there."""
        cast_by_id = {character.id: character for character in self.visible_cast(pending=True)}
        author = index_nodes(self.nodes).get(node.parent_id or "")
        delta.unnamed_arrivals(
            (node.content, author.content if author is not None else ""),
            people=[*self.visible_cast(pending=True), *self.visible_supporting()],
        )
        after = delta.applied_to(
            before,
            cast=self.visible_cast(pending=True),
            held_id=node.meta.controlled_character_id,
            node_id=node.id,
        )
        earlier = [] if not added else list(node.meta.scene_shortcuts)
        if added:
            # Still the author's card, with what came after it: the next read
            # of this passage starts from it too. Undo goes back to it as set.
            kept = node.meta.scene_by_hand
            if kept is None:
                ended = [e.id for e in self.story.scene_log if e.closed_at_node_id == node.id]
                kept = SceneByHand(card=before.model_copy(deep=True), ended=ended)
            after.source = "author"
            after.changes = diff(kept.card, after, cast_by_id, how=delta.how)
        else:
            kept = None
        node.meta.scene, node.meta.scene_by_hand = after, kept
        node.meta.scene_read = True
        # A read that can't point at the sentence it accuses doesn't get to.
        node.meta.scene_shortcuts = earlier + [
            shortcut
            for shortcut in delta.credible_shortcuts(
                before,
                cast=self.visible_cast(pending=True),
                passage=added or node.content,
                previous=node.content.removesuffix(added)
                if added
                else self._previous_passage(node),
                introduced=self.being_introduced(),
                strict=strict_perspective(
                    self.story.style.perspective, node.meta.controlled_character_id
                ),
            )
            if locate_quote(node.content, shortcut.quote) is not None
        ]
        if not added:
            # A passage read again (carried on by Continue) logs its scene's
            # end once, as it reads now.
            self.story.scene_log = [
                entry for entry in self.story.scene_log if entry.closed_at_node_id != node.id
            ]
        if delta.closed:
            self._close_scene(before, gist=delta.gist, node_id=node.id, cast_by_id=cast_by_id)
        self.story.scene = after.model_copy(deep=True)
        self.save()

    def _previous_passage(self, node: Node) -> str:
        """The storyteller's passage before `node` on its path, or ""."""
        path = self._path_to(node.id)
        earlier = [n for n in path[:-1] if n.kind == "assistant"]
        return earlier[-1].content if earlier else ""

    def scene_changed_here(self) -> bool:
        """Whether the leaf carries a scene the read set, which Undo can take
        back, or the author's with what a read added since."""
        path = self.path()
        card = path[-1].meta.scene if path else None
        if card is None or card.source == "story":
            return card is not None
        return path[-1].meta.scene_by_hand is not None and bool(card.changes)

    def undo_scene_update(self) -> bool:
        """Take back what the read did at the leaf; the scene before it stands
        again, or the author's own card for this passage."""
        self._refuse_in_private("Undoing a scene change")
        if not self.scene_changed_here():
            return False
        leaf = self.path()[-1]
        kept, leaf.meta.scene_by_hand = leaf.meta.scene_by_hand, None
        if kept is not None:
            leaf.meta.scene = kept.card
        elif snapshot_index(self.path()[:-1]) is None:
            # The story's first message, its opening used as written: nothing
            # above it says where the story began. Left with none, the card
            # stayed as the read had it, and whatever was sent again from the
            # start was told the scene the story had reached since.
            leaf.meta.scene = self._scene_at_start(leaf)
        else:
            leaf.meta.scene = None
        logged = kept.ended if kept is not None else ()
        self.story.scene_log = [
            entry
            for entry in self.story.scene_log
            if entry.closed_at_node_id != leaf.id or entry.id in logged
        ]
        self._sync_scene()
        self.save()
        return True

    def _scene_at_start(self, first: Node) -> SceneState:
        """The scene the story began in, as `begin` had it when `first` was
        its first message: Setup's, with whoever is played in it."""
        scene = self.story.setup.starting_scene.model_copy(deep=True)
        scene.source, scene.changes, scene.set_at_node_id = "author", [], None
        held = self._character(first.meta.controlled_character_id)
        if held is not None and held.id not in scene.present_character_ids:
            scene.present_character_ids.append(held.id)
        return scene

    def scene_log_on_path(self) -> list[SceneLogEntry]:
        return log_on_path(self.story.scene_log, self.path())

    # --- the plot's clock and facts ------------------------------------------

    def suggest_characters_after_archive(
        self, chunk: Sequence[Node], *, turn: TurnRequest | None = None
    ) -> Iterator[SessionNotice]:
        """Look for new characters in prose that was just archived; never fails the turn."""
        self._refuse_in_private("Scanning for characters")
        if not self.config.suggest_characters or self.story.chat or not self.scans_have_room():
            return
        try:
            found = self.scan_for_characters(chunk)
        except (ProviderError, ValueError) as exc:
            yield self._failed_notice(
                f"Couldn't check the archived turns for new characters ({exc}).", exc, turn=turn
            )
            return
        if found:
            names = ", ".join(suggestion.name for suggestion in found)
            yield SessionNotice(
                f"New characters to consider, on the Cast board: {names}." + self._left_out_words()
            )

    def scan_recent(self, nodes: int = 20) -> Iterator[SessionNotice]:
        """The on-demand scan: the most recent verbatim prose."""
        self._refuse_in_private("Scanning for characters")
        self._refuse_in_chat("Scanning for characters")
        if not self.scans_have_room():
            raise ValueError(f"{len(self.character_suggestions)} {SUGGESTED_WAITING}")
        recent = list(self.split().verbatim)[-nodes:]
        found = self.scan_for_characters(recent)
        if found:
            names = ", ".join(suggestion.name for suggestion in found)
            yield SessionNotice(
                f"Found {len(found)} new character(s): {names}." + self._left_out_words()
            )
        else:
            yield SessionNotice("No new named characters in the recent story.")

    def _suggestion(self, suggestion_id: str) -> CharacterSuggestion:
        for suggestion in self.character_suggestions:
            if suggestion.id == suggestion_id:
                return suggestion
        raise KeyError(f"unknown suggestion id: {suggestion_id!r}")

    def accept_suggestion(self, suggestion_id: str, *, to_cast: bool = False) -> Character:
        """Turn a suggestion into a card: supporting by default, or straight into the cast.

        Into the cast costs a cache miss on the next turn (the system block
        changes) and puts them under the roster, so it is the author's choice.
        """
        suggestion = self._suggestion(suggestion_id)
        card = card_from_suggestion(suggestion)
        self.forget_review_undo()  # it would take the card, the suggestion used up
        (self.cast if to_cast else self.supporting).append(card)
        self.character_suggestions.remove(suggestion)
        self.save()
        return card

    def card_for(self, name: str, *, to_cast: bool = False) -> tuple[Character, bool]:
        """A card for someone the story has by name alone (the scene's "also
        here"): written from what the story says of them by the scan for new
        characters, else the name alone; a supporting card, or one of the
        cast (`to_cast`: the author may play them). (The card, whether the
        story filled it in.) AfterDark (Oct 18 2026): Suzuka, named in the
        opening, had no card, so no picture of her own to see or change, and
        nothing offered to make one; the Cast page's Scan was the way, and
        nothing pointed to it."""
        self._refuse_in_private("Making a card")
        name = " ".join(name.split())
        found = next((c for c in (*self.cast, *self.supporting) if same_person(name, c)), None)
        if found is not None:
            return found, True
        supporting = self.bundle.supporting
        # Asked for by name: no longer one the author said not to suggest.
        person = Character(id="", name=name)
        supporting.dismissed = [d for d in supporting.dismissed if not same_person(d, person)]
        path = self.path()
        named = [node for node in path if mentions(node.content, person)]
        nodes = (named[:1] + named[1:][-11:]) if named else path[-8:]
        suggestion = next(
            (s for s in self.character_suggestions if same_person(name, _as(s))), None
        )
        if suggestion is None and nodes:
            try:
                found_now = self._characters_found(nodes)
            except (ProviderError, ValueError):
                found_now = []
            suggestion = next((s for s in found_now if same_person(name, _as(s))), None)
            # Whoever was asked for is theirs whatever waits; the others it
            # found are kept as any scan's are.
            self._keep_suggested([s for s in found_now if s is not suggestion])
        if suggestion is not None:
            card = card_from_suggestion(suggestion)
            if suggestion in self.character_suggestions:
                self.character_suggestions.remove(suggestion)
            if card.name != name:
                # The name the story uses; the scan's as an alias.
                if card.name.lower() not in name.lower():
                    card.aliases = [card.name, *card.aliases]
                card.name = name
        else:
            card = Character(name=name, origin="author")
        self.forget_review_undo()
        (self.cast if to_cast else self.supporting).append(card)
        if to_cast:
            for scene in self._all_scenes():
                move_into_cast(scene, card)
        self.save()
        return card, suggestion is not None

    def add_card(self, card: Character, *, to_cast: bool, lore: Sequence[LoreEntry] = ()) -> None:
        """A card brought in from outside (a SillyTavern character card), on
        the cast or among the supporting characters, with any lore it brings.
        On the cast, anyone the rosters already name by it is the card's from
        now on, as when a supporting character joins the cast."""
        self.forget_review_undo()
        (self.cast if to_cast else self.supporting).append(card)
        if to_cast:
            for scene in self._all_scenes():
                move_into_cast(scene, card)
        self.bundle.lore.extend(lore)
        self.story.updated_at = utc_now_iso()
        self.save()

    def add_lore(self, entries: Sequence[LoreEntry]) -> None:
        """Lore brought in from outside (a SillyTavern lorebook), after the rest."""
        self.bundle.lore.extend(entries)
        self.story.updated_at = utc_now_iso()
        self.save()

    def take_lore_people(
        self,
        people: Sequence[tuple[FoundPerson, Placement]],
        rules: Sequence[FoundRules] = (),
    ) -> TakenApart:
        """The people found in the lore (`find_lore_people`) made the cast's
        or supporting cards, their parts out of the entries they were in, and
        the instructions chosen moved into the style's notes (a hand-edited
        style block's own text, where it has one). Refused in a chat and a
        private scene. Entries changed since they were read are left as they
        are, and so is anyone found in one."""
        self._refuse_in_chat("Taking people out of the lore")
        self._refuse_in_private("Taking people out of the lore")
        current = {entry.id: entry for entry in self.bundle.lore}
        people = [
            (person, placement)
            for person, placement in people
            if person.entry_id in current
            and current[person.entry_id].content[person.start : person.end].strip() == person.text
        ]
        # An entry's {{char}} is its card's, or the story's; in the card made
        # from it, or the style's notes, it would be someone else
        # (engine/placeholders.py), so it is written out. {{user}} stays.
        names = self.placeholder_names()

        def theirs(entry_id: str, text: str) -> str:
            return names.char_only(text, names.owner_of(current[entry_id])) or text

        people = [
            (
                replace(
                    person,
                    name=theirs(person.entry_id, person.name),
                    aliases=[theirs(person.entry_id, a) for a in person.aliases],
                    summary=theirs(person.entry_id, person.summary),
                    text=theirs(person.entry_id, person.text),
                ),
                placement,
            )
            for person, placement in people
        ]
        rule_ids = {rule.entry_id for rule in rules}
        lore = [
            entry.model_copy(update={"content": theirs(entry.id, entry.content)})
            if entry.id in rule_ids
            else entry
            for entry in self.bundle.lore
        ]
        took = take_apart(lore, people, [r for r in rules if r.entry_id in current])
        # An earlier review's Undo would put the lore, the cast and the style
        # back as they were before it, and take all of this with it.
        self.forget_review_undo()
        self.bundle.lore = took.lore
        for card in took.cast:
            self.cast.append(card)
            for scene in self._all_scenes():
                move_into_cast(scene, card)
        self.supporting.extend(took.supporting)
        if took.rules:
            style = self.story.style
            if style.detached and style.custom_text:
                style.custom_text = f"{style.custom_text.rstrip()}\n\n{took.rules}"
            else:
                kept = (style.notes or "").rstrip()
                style.notes = f"{kept}\n\n{took.rules}" if kept else took.rules
        self.story.updated_at = utc_now_iso()
        self.save()
        return took

    def dismiss_suggestion(self, suggestion_id: str) -> None:
        suggestion = self._suggestion(suggestion_id)
        self.character_suggestions.remove(suggestion)
        dismissed = self.bundle.supporting.dismissed
        for name in (suggestion.name, *suggestion.aliases):
            if name.lower() not in dismissed:
                dismissed.append(name.lower())
        self.save()

    def promote(self, character_id: str) -> Character:
        """Supporting → cast: on the roster, holdable, in the cached system block."""
        character = next(c for c in self.supporting if c.id == character_id)
        self.forget_review_undo()
        self.supporting.remove(character)
        self.cast.append(character)
        for scene in self._all_scenes():
            move_into_cast(scene, character)
        self.save()
        return character

    def demote(self, character_id: str) -> Character:
        """Cast → supporting: off the roster and out of the system block."""
        if character_id == self.story.held_character_id:
            raise ValueError("the author is holding this character")
        character = next(c for c in self.cast if c.id == character_id)
        self.forget_review_undo()
        self.cast.remove(character)
        # Off the roster as cast, but still in the room if they were: by name.
        for scene in self._all_scenes():
            move_out_of_cast(scene, character)
        self.supporting.append(character)
        self.save()
        return character

    def remove_character(self, character_id: str) -> Character:
        """A card out of the story (the cast board's Remove, in Setup and the
        guide as well): out of the cast or the supporting cards, and their id
        out of whatever begins the story (pinned present or elsewhere, the
        suggested character, a choice between players), out of every
        scene's roster and out of who is played. Removed from the list alone
        they stayed in all of those, and a story begun from Setup began with
        someone who wasn't in it. In a private scene the one played can't be
        taken out: who is played stays as it is until it ends. Nor can one
        the plot names (an event brings them, a condition asks where they
        are): its events would name nobody, as a follow-up's removal says."""
        card = next(c for c in (*self.cast, *self.supporting) if c.id == character_id)
        if plot_uses(self.story.plot, card.id):
            raise ValueError(
                f"The plot brings {card.name} in: change the plot first "
                "(Story → Plot → Open in the plot editor…)."
            )
        if self.in_private and card.id == self.story.held_character_id:
            raise ValueError(
                f"You are playing {card.name} in a private scene: who is played stays as "
                "it is until the scene ends."
            )
        snapshots = [card for node in self.nodes for card in node.meta.scene_cards()]
        self.forget_review_undo()  # it would bring them back
        take_out_character(self.bundle, card, scenes=snapshots)
        # A chat's people, set aside or shown in a look of theirs, by id.
        self.story.chat_away = [i for i in self.story.chat_away if i != card.id]
        self.story.chat_looks.pop(card.id, None)
        self.save()
        return card

    def _all_scenes(self) -> Iterator[SceneState]:
        """Every scene card the story keeps, for what changes them all alike:
        the live one, the one it begins in (`sync_unstarted_scene` puts it over
        the live one at Start, and a Restart goes back to it), each message's."""
        yield self.story.scene
        yield self.story.setup.starting_scene
        for node in self.nodes:
            yield from node.meta.scene_cards()

    # --- competence (§2.3, §4.1) -------------------------------------------

    def infer_competence(self, character_id: str) -> dict[str, CompetenceTier]:
        """Draft tiers for a character from their sheet. Returned, never applied.

        Raises ProviderError or ValueError; the caller shows the draft for the
        author to accept or discard.
        """
        character = next(c for c in (*self.cast, *self.supporting) if c.id == character_id)
        request = ChatRequest(
            model=self.summarization_model,
            extra_body=self.route_for("summarisation"),
            messages=build_inference_messages(
                self.placeholder_names().character(character),
                self.placeholder_names().fill(self.story.world_bible) or "",
            ),
            params=self.side_params(self.summarization_model),
        )
        log_ref = self._log(
            "competence_request",
            {"character_id": character_id, "payload": self.provider.build_payload(request)},
        )
        text, completed = self.provider.complete(request)
        self._log(
            "competence_response",
            {"request_log_ref": log_ref, "text": text, "usage": completed.raw_usage},
        )
        self.unreported_usage.append(self.priced(completed.usage, self.summarization_model))
        return parse_tiers(text)

    # --- cards for a world's characters ---------------------------------------

    def fill_lore_cast(self, lore: str, wanted: str = "") -> LoreCast:
        """Cards for the people of a published world (engine/lore_cast.py),
        added to the cast and supporting cards at once: the author edits,
        moves or removes them like any other. On the authoring model.

        The model is told the names of the cards it may know of, so a second
        call adds others; never a plot-hidden one's, though a card of that
        name is not added twice. Raises ProviderError or ValueError."""
        self._refuse_in_chat("Lore characters")
        self._refuse_in_private("Lore characters")
        hidden = self.hidden_ids()
        everyone = [*self.cast, *self.supporting]
        known = [c.name for c in everyone if c.id not in hidden and c.name.strip()]
        model = self.authoring_model
        request = ChatRequest(
            model=model,
            extra_body=self.route_for("authoring"),
            messages=build_lore_cast_messages(
                lore, wanted=wanted, setting=self.story.world_bible, known=known, texts=self.texts
            ),
            params=self.side_params(model, max_tokens=LORE_CAST_MAX_TOKENS),
        )
        log_ref = self._log(
            "lore_cast_request",
            {"lore": lore, "wanted": wanted, "payload": self.provider.build_payload(request)},
        )
        text, completed = self.provider.complete(request)
        self._log(
            "lore_cast_response",
            {"request_log_ref": log_ref, "text": text, "usage": completed.raw_usage},
        )
        self.unreported_usage.append(self.priced(completed.usage, model))
        cut_off = completed.finish_reason == "length"
        try:
            result = parse_lore_cast(text, everyone)
        except ValueError:
            if cut_off:
                raise ValueError(
                    "the model ran out of room before it finished the cards: ask again, "
                    "or name fewer at a time"
                ) from None
            raise
        if cut_off:
            result.warnings.append("the model ran out of room: ask again for the rest")
        if result.cast or result.supporting:
            self.forget_review_undo()
        self.cast.extend(result.cast)
        self.supporting.extend(result.supporting)
        self.save()
        return result

    def fill_card(
        self, character: Character, *, mode: FillMode, wishes: str = "", world: str = ""
    ) -> CardFill:
        """One character's profile written by the authoring model
        (engine/card_fill.py): what it would have them be, for the author to
        take field by field; nothing on the card changes here. Your
        characters' own session makes it. Raises ProviderError or ValueError."""
        self._refuse_in_private("Writing a character's profile")
        model = self.authoring_model
        request = ChatRequest(
            model=model,
            extra_body=self.route_for("authoring"),
            messages=build_card_fill_messages(
                character, mode=mode, wishes=wishes, world=world, texts=self.texts
            ),
            params=self.side_params(model, max_tokens=CARD_FILL_MAX_TOKENS),
        )
        log_ref = self._log(
            "card_fill_request",
            {
                "character_id": character.id,
                "mode": mode,
                "payload": self.provider.build_payload(request),
            },
        )
        text, completed = self.provider.complete(request)
        self._log(
            "card_fill_response",
            {"request_log_ref": log_ref, "text": text, "usage": completed.raw_usage},
        )
        self.unreported_usage.append(self.priced(completed.usage, model))
        unfit = why_not_whole(completed)
        try:
            fill = parse_card_fill(text)
        except ValueError:
            if unfit:
                raise ValueError(f"the profile wasn't whole: {unfit}; ask again") from None
            raise
        if unfit:
            fill.notes = (fill.notes + "\n\n" if fill.notes else "") + (
                f"The reply wasn't whole ({unfit}): fields it didn't reach are left as they are."
            )
        return fill

    def find_lore_people(
        self, entries: Sequence[LoreEntry], into: LorePeople, world: str = ""
    ) -> Iterator[SessionNotice]:
        """The people and the instructions among `entries` (engine/lore_people.py),
        found by the authoring model into `into`, a batch of entries a call and
        an entry about several people a call of its own; nothing changes here.
        Yields a notice as each call goes. A batch that fails is said in
        `into.warnings` and the rest go on; only a first failure with nothing
        found raises (ProviderError or ValueError). Your characters' session
        makes it for a kept lorebook, the story's for its lore."""
        self._refuse_in_private("Finding the people in the lore")
        self._refuse_in_chat("Finding the people in the lore")
        shown = shown_entries(entries)
        by_id = {item.entry_id: item for item in shown}
        runs = batches(shown)
        model = self.authoring_model
        several: list[Shown] = []
        for index, run in enumerate(runs, start=1):
            yield SessionNotice(
                f"Reading entries {run[0].number}–{run[-1].number} of {len(shown)} "
                f"({index} of {len(runs)})…"
            )
            try:
                text = self._lore_people_call(
                    find_messages(run, world, texts=self.texts), FIND_MAX_TOKENS, model
                )
                findings = parse_find(text, run)
            except (ProviderError, ValueError) as exc:
                if index == 1 and len(runs) == 1:
                    raise
                into.warnings.append(
                    f"entries {run[0].number}–{run[-1].number} couldn't be read ({exc})"
                )
                continue
            numbered = {item.number: item for item in run}
            for finding in findings:
                item = numbered[finding.number]
                if finding.kind == "person":
                    into.people.append(single(item, finding))
                elif finding.kind == "people":
                    several.append(item)
                else:
                    into.instructions.append(
                        FoundRules(
                            entry_id=item.entry_id,
                            title=item.title,
                            words=len(item.content.split()),
                            always_on=item.always_on,
                        )
                    )
        for index, item in enumerate(several, start=1):
            yield SessionNotice(f"Finding everyone in “{item.title}” ({index} of {len(several)})…")
            try:
                text = self._lore_people_call(
                    split_messages(item, world, texts=self.texts), SPLIT_MAX_TOKENS, model
                )
                people, warnings = parse_split(text, by_id[item.entry_id])
            except (ProviderError, ValueError) as exc:
                into.warnings.append(f"the people in “{item.title}” couldn't be read ({exc})")
                continue
            into.people.extend(people)
            into.warnings.extend(warnings)
        # In the lorebook's own order, whatever order the calls came back in.
        order = {item.entry_id: item.number for item in shown}
        into.people.sort(key=lambda person: (order.get(person.entry_id, 0), person.start))

    def _lore_people_call(self, messages: list, most: int, model: str) -> str:
        request = ChatRequest(
            model=model,
            extra_body=self.route_for("authoring"),
            messages=messages,
            params=self.side_params(model, max_tokens=most),
            purpose="lore_people_request",
        )
        payload = self.provider.build_payload(request)
        log_ref = self._log("lore_people_request", {"payload": payload})
        text, completed = self.provider.complete(request)
        self._log(
            "lore_people_response",
            {"request_log_ref": log_ref, "text": text, "usage": completed.raw_usage},
        )
        self.unreported_usage.append(self.priced(completed.usage, model))
        unfit = why_not_whole(completed)
        if unfit:
            # Half a list would read as "nobody else": said, and read no further.
            raise ValueError(f"the reply wasn't whole: {unfit}")
        return text

    # --- settings review ------------------------------------------------------

    @property
    def authoring_model(self) -> str:
        return self.story.defaults.authoring_model or self.config.authoring_model or self.model

    def endpoint_models(self) -> dict[str, ModelInfo] | None:
        """The endpoint's chat models, fetched at most hourly; None if unavailable.

        Network: call off the GUI thread. A failure isn't an error — the review
        just goes without the facts, and can't offer model changes.
        """
        now = datetime.now(UTC)
        if self._models is not None and self._models_at and now - self._models_at < MODELS_MAX_AGE:
            return self._models
        listing = background.fetched_within(
            self.provider.fetch_model_prices, LISTING_WAIT_SECONDS, self.stop_pressed
        )
        if listing is None:
            return self._models
        models = chat_models(listing)
        if not models:
            return self._models
        self._models, self._models_at = models, now
        return models

    def cached_context_length(self, model: str) -> int | None:
        """A model's context length from the list already fetched; never the network."""
        info = self._models.get(model) if self._models else None
        return info.context_length if info else None

    def reads_pictures(
        self, model: str, listing: Mapping[str, ModelInfo] | None = None
    ) -> bool | None:
        """Whether a model reads pictures, from `listing` (the window's, which
        the model pickers fetch) or else the list this session has fetched;
        never the network. None when neither is in or it doesn't say."""
        models = listing if listing is not None else self._models
        info = models.get(model) if models else None
        return info.vision if info else None

    def cached_output_limit(self, model: str) -> int | None:
        """A model's output limit from the list already fetched; never the network."""
        info = self._models.get(model) if self._models else None
        return info.max_output_tokens if info else None

    def cached_price(self, model: str) -> ModelPrice | None:
        """A model's listed price from config, however old; never the network.

        For the request dialog's estimate on the GUI thread: a stale price is a
        fair estimate, and no price is simply no estimate.
        """
        return self.config.model_prices.get(model)

    def system_prompt_text(self) -> str:
        """The system block as the storyteller receives it, for the settings
        review: all of it but the storyteller's notes, which stand as a line
        saying there are some (`prompt.as_shown`).

        Leaves the inspector's kept prompt alone: a review used to replace it
        with this placeholder turn.
        """
        return next((m.text for m in self._next_turn_prompt().messages if m.role == "system"), "")

    @staticmethod
    def _tail_text(prompt: AssembledPrompt) -> str:
        """The per-turn part of a prompt: everything after the story, less the
        placeholder turn itself."""
        return "\n\n".join(
            section.text
            for section in prompt.sections
            if section.name.startswith("tail.") and section.name != "tail.author_turn"
        )

    def mark_for_review(self, node_id: str) -> bool:
        """Toggle a passage as evidence for the next review; True if now marked."""
        if node_id in self.review_marks:
            self.review_marks.remove(node_id)
            return False
        self.review_marks.append(node_id)
        return True

    def _marked_replies(self, path: Sequence[Node]) -> list[Node]:
        """The marked passages that are on this path, oldest first."""
        marks = set(self.review_marks)
        return [node for node in reply_nodes(path) if node.id in marks]

    def _review_material(
        self, replies: int | None, whole_prompt: bool
    ) -> tuple[list[str], str, int, str]:
        """What the review is sent from the story: exchanges, the whole prompt,
        how many of the newest replies that prompt already carries, and the
        per-turn instructions.

        `replies` None is every reply in the story. Passages the author marked
        are sent whether or not they are among the newest. With the whole
        prompt, the replies already in it aren't sent twice.
        """
        path = self.path()
        replies_on_path = reply_nodes(path)
        if replies is None:
            chosen = replies_on_path
        else:
            chosen = replies_on_path[-replies:] if replies > 0 else []
        chosen_ids = {node.id for node in chosen}
        chosen = [n for n in replies_on_path if n.id in chosen_ids or n.id in self.review_marks]
        prompt = self._next_turn_prompt()
        text, in_prompt = "", 0
        if whole_prompt:
            text = render_whole_prompt(prompt.messages)
            in_prompt = self._replies_carried(prompt, path)
        skip = {node.id for node in replies_on_path[len(replies_on_path) - in_prompt :]}
        positions = {node.id: number for number, node in enumerate(path, start=1)}
        evidence = [
            render_exchange(path, node, self.cast, position=positions[node.id], texts=self.texts)
            for node in chosen
            if node.id not in skip
        ]
        return evidence, text, in_prompt, self._tail_text(prompt)

    def _replies_carried(self, prompt: AssembledPrompt, path: Sequence[Node]) -> int:
        """How many of the newest replies `prompt` carries word for word."""
        carried = {node.id for node in self.split(path).verbatim} - set(prompt.excluded_node_ids)
        count = 0
        for node in reversed(reply_nodes(path)):
            if node.id not in carried:
                break
            count += 1
        return count

    def _next_turn_prompt(self) -> AssembledPrompt:
        """The prompt the storyteller would get next, with a placeholder turn,
        for the settings review alone: the storyteller's notes stand in it as
        a line saying there are some (`prompt.as_shown`). The review's words
        reach the author, and it is another model: the notes are the
        storyteller's, and it can't propose changes to them.

        Offline, like the inspector's: assembling never embeds. The inspector's
        kept prompt is put back afterwards.
        """
        held = self.story.held_character_id
        kept = self.last_prompt
        try:
            return as_shown(
                self.assemble(
                    TurnRequest(
                        speaker_id=held or DIRECTOR_SPEAKER_ID,
                        user_text="(The author's next turn goes here.)",
                        controlled_character_id=held,
                        agency_mode=self.story.defaults.agency_mode,
                        npc_scope=self.story.defaults.npc_scope,
                    )
                )
            )
        finally:
            self.last_prompt = kept

    def _alternatives(self, models: Mapping[str, ModelInfo] | None) -> list[ModelInfo]:
        """A few of the endpoint's other models for the reviewer to choose from:
        the current model's own family first, then the rest by id."""
        if not models:
            return []
        current = self.model
        family = current.split("/", 1)[0] if "/" in current else ""
        others = [info for model_id, info in models.items() if model_id != current]
        others.sort(key=lambda info: (not (family and info.id.startswith(family + "/")), info.id))
        return others[:REVIEW_ALTERNATIVES]

    def review_sizes(self) -> ReviewSizes:
        """Token estimates for each thing a review can be sent, for the dialog.

        On the GUI thread: nothing here touches the network.
        """
        estimate = lambda text: self.estimator.estimate(text, self.model)  # noqa: E731
        path = self.path()
        whole = self._next_turn_prompt()
        replies = reply_nodes(path)
        in_prompt = self._replies_carried(whole, path)
        facts = self._models.get(self.model) if self._models else None
        settings = json.dumps(
            settings_view(
                self.bundle,
                model=self.model,
                facts=facts,
                config=self.config,
                alternatives=self._alternatives(self._models),
                hidden_ids=self.hidden_ids(),
                path=path,
                cast_fit=whole.cast_fit,
            ),
            ensure_ascii=False,
        )
        positions = {node.id: number for number, node in enumerate(path, start=1)}
        sizes = {
            node.id: estimate(
                render_exchange(
                    path, node, self.cast, position=positions[node.id], texts=self.texts
                )
            )
            for node in replies
        }
        system = next((m.text for m in whole.messages if m.role == "system"), "")
        shown = system + "\n" + self._tail_text(whole)
        storyteller = self._prompt_catalogue(review_prompt_keys(), shown)
        everything = self._prompt_catalogue(review_prompt_keys(side=True), shown)
        return ReviewSizes(
            prompt_texts=estimate(storyteller),
            side_texts=estimate(everything) - estimate(storyteller),
            settings=estimate(review_system(texts=self.texts)) + estimate(settings),
            system_prompt=estimate(
                next((m.text for m in whole.messages if m.role == "system"), "")
            ),
            tail=estimate(self._tail_text(whole)),
            whole_prompt=estimate(render_whole_prompt(whole.messages)),
            exchanges=tuple(sizes[node.id] for node in reversed(replies)),
            in_prompt=in_prompt,
            marked=tuple(
                (node.id, sizes[node.id]) for node in reversed(self._marked_replies(path))
            ),
        )

    def review_settings(
        self,
        complaint: str,
        *,
        replies: int | None = EVIDENCE_REPLIES,
        whole_prompt: bool = False,
        model: str | None = None,
        side_texts: bool = False,
    ) -> SettingsReview:
        """Proposed changes to the settings that answer the author's complaint.

        Returned, never applied. The reviewer sees the settings, the actual
        system block and the per-turn instructions — many complaints trace to
        a line already in them — or, with `whole_prompt`, everything the
        storyteller receives; and as many exchanges from the story as asked
        (`replies` None for all of them), plus any the author marked.
        The review is kept in `bundle.reviews`.
        Raises ProviderError, or ValueError — including when the request would
        not fit the reviewer's context, or the reviewer ran out of room.
        """
        self._refuse_in_chat("A settings review")
        self._refuse_in_private("A settings review")
        if not complaint.strip():
            raise ValueError("say what you'd like to change first")
        model = model or self.authoring_model
        path = self.path()
        models = self.endpoint_models()
        evidence, whole, in_prompt, tail = self._review_material(replies, whole_prompt)
        system_prompt = self.system_prompt_text()
        prompt_keys = review_prompt_keys(side=side_texts)
        catalogue = self._prompt_catalogue(prompt_keys, whole or f"{system_prompt}\n{tail}")
        messages = build_review_messages(
            self.bundle,
            complaint=complaint,
            system_prompt=system_prompt,
            evidence=evidence,
            messages_so_far=len(path),
            model=self.model,
            facts=models.get(self.model) if models else None,
            whole_prompt=whole,
            in_prompt=in_prompt,
            tail=tail,
            config=self.config,
            alternatives=self._alternatives(models),
            hidden_ids=self.hidden_ids(),
            path=self.path(),
            cast_fit=self._next_turn_prompt().cast_fit,
            texts=self.texts,
            prompt_catalogue=catalogue,
        )
        reviewer = models.get(model) if models else None
        # As much room as the reviewer can write in: the ceiling costs nothing
        # unless used, and a cut-off review is a paid failure.
        answer_tokens = (reviewer.max_output_tokens if reviewer else None) or REVIEW_MAX_TOKENS
        limit = reviewer.context_length if reviewer else None
        if limit:
            size = sum(self.estimator.estimate(m.text, model) for m in messages)
            if size + min(answer_tokens, REVIEW_MAX_TOKENS) > limit:
                raise ValueError(
                    f"that is about {size:,} tokens, and {model} takes {limit:,} including "
                    f"room for its answer. Send fewer exchanges, leave out the whole prompt, "
                    "or pick a model with a longer context"
                )
            answer_tokens = min(answer_tokens, max(limit - size, 1))
        request = ChatRequest(
            model=model,
            extra_body=self.route_for("authoring", model),
            messages=messages,
            params=self.side_params(
                model, max_tokens=answer_tokens, temperature=REVIEW_TEMPERATURE
            ),
        )
        log_ref = self._log(
            "review_request",
            {"complaint": complaint, "payload": self.provider.build_payload(request)},
        )
        text, completed = self.provider.complete(request)
        self._log(
            "review_response",
            {"request_log_ref": log_ref, "text": text, "usage": completed.raw_usage},
        )
        self.unreported_usage.append(self.priced(completed.usage, model))
        if completed.finish_reason == "length":
            raise ValueError(
                f"the reviewer ran out of room at {answer_tokens:,} tokens before finishing "
                "its answer. Try a model with a larger output limit, or a narrower complaint"
            )
        review = parse_review(
            text,
            self.bundle,
            models=models,
            current_model=self.model,
            prompt_keys=prompt_keys,
            texts=self.texts,
            config=self.config,
        )
        self.bundle.reviews.append(ReviewRecord(model=model, complaint=complaint, review=review))
        self.save()
        return review

    def _prompt_catalogue(self, keys: Sequence[str], shown: str) -> str:
        """The prompt texts a review may change, as it is sent them."""
        return render_prompt_catalogue(
            keys,
            self.texts,
            story_edits=self.story.prompt_edits,
            app_edits=self.config.prompt_edits,
            shown=shown,
        )

    @property
    def last_review(self) -> ReviewRecord | None:
        return self.bundle.reviews[-1] if self.bundle.reviews else None

    def apply_review(
        self, changes: Sequence[SettingsChange], *, sent_director_turn: bool = False
    ) -> dict[str, str | None]:
        """Apply the changes the author ticked. Returns, by change id, why each
        one that couldn't be applied wasn't (None for the ones that were).

        Each was checked when the review arrived, but only against the whole
        set: leaving one out can strand another, so each is applied on its
        own, renames last. The settings as they were are kept for
        `undo_review` (in memory; every review is also in reviews.json).
        """
        record = self.last_review
        provider = self.config.active_provider()
        self.review_undo = ReviewSnapshot(
            story=self.story.model_copy(deep=True),
            cast=[c.model_copy(deep=True) for c in self.cast],
            supporting=[c.model_copy(deep=True) for c in self.supporting],
            lore=[e.model_copy(deep=True) for e in self.bundle.lore],
            record_id=record.id if record else None,
            scenes={
                node.id: deepcopy((node.meta.scene, node.meta.scene_by_hand)) for node in self.nodes
            },
            provider_model=provider.model if provider is not None else None,
        )
        results: dict[str, str | None] = {}
        for change in ordered_for_apply(changes):
            if change.kind == "generation":
                # The author's settings for every story: suggested, and made
                # by hand in Settings → Generation, never applied here.
                results[change.id] = "a suggestion, made in Settings → Generation"
                continue
            try:
                apply_change(self.bundle, change)
                results[change.id] = None
            except ValueError as exc:
                results[change.id] = str(exc)
        if record is not None:
            record.applied_ids = [i for i, problem in results.items() if problem is None]
            if sent_director_turn:
                record.applied_ids.append("director")
            record.undone = False
        applied: dict[str, Any] = {
            node.id: deepcopy((node.meta.scene, node.meta.scene_by_hand)) for node in self.nodes
        }
        applied["live"] = deepcopy(self.story.scene)
        applied["start"] = deepcopy(self.story.setup.starting_scene)
        self.review_undo = replace(self.review_undo, applied=applied)
        self.story.updated_at = utc_now_iso()
        self.save()
        return results

    def forget_review_undo(self) -> None:
        """The settings have moved on by hand; the snapshot no longer describes them.

        Undo puts the cast, the supporting cards and the lore back whole, so
        whatever adds, removes or moves one of them forgets it, here in the
        session where no caller can leave it out: a suggested character
        accepted after a review was deleted by its Undo, the suggestion
        already used up (the review, Nov 22 2026).
        """
        self.review_undo = None

    def undo_review(self) -> bool:
        """Put the settings back as they were before the last applied review.
        A scene card changed since it was applied (corrected by hand, or read
        from a passage written after it) stays, with whoever the review
        renamed or moved named there as they are again."""
        snapshot = self.review_undo
        if snapshot is None:
            return False
        live = self.story
        restored = snapshot.story
        # Everything a change can touch; the playthrough (leaf, scene log,
        # held character) stays as it is now.
        live.title = restored.title
        live.picture_style = restored.picture_style
        live.image_style = restored.image_style
        live.world_bible = restored.world_bible
        applied = snapshot.applied
        if live.scene == applied.get("live"):
            live.scene = restored.scene
        else:
            self._as_before_review(live.scene, snapshot)
        if live.setup.starting_scene != applied.get("start"):
            # Set on the Scene page since, before the story began.
            kept, pinned = live.setup.starting_scene, live.setup.absent_at_start
            self._as_before_review(kept, snapshot)
            restored.setup.starting_scene, restored.setup.absent_at_start = kept, pinned
        live.setup = restored.setup
        live.defaults = restored.defaults
        live.style = restored.style
        live.prompt_edits = restored.prompt_edits
        for node in self.nodes:
            if (node.meta.scene, node.meta.scene_by_hand) == applied.get(node.id):
                node.meta.scene, node.meta.scene_by_hand = snapshot.scenes[node.id]
                continue
            for scene in node.meta.scene_cards():
                self._as_before_review(scene, snapshot)
        self.bundle.cast[:] = snapshot.cast
        self.bundle.supporting.characters[:] = snapshot.supporting
        self.bundle.lore[:] = snapshot.lore
        provider = self.config.active_provider()
        if (
            provider is not None
            and snapshot.provider_model is not None
            and provider.model != snapshot.provider_model
        ):
            # A model change had become the provider's default as well.
            provider.model = snapshot.provider_model
            self._save_config()
        for record in self.bundle.reviews:
            if record.id == snapshot.record_id:
                record.undone = True
        self.review_undo = None
        self._sync_scene()
        self.story.updated_at = utc_now_iso()
        self.save()
        return True

    def _as_before_review(self, scene: SceneState, snapshot: ReviewSnapshot) -> None:
        """Everyone on `scene`, a card kept through an Undo, as the cards
        being put back have them: by id for the cast, else by name. Called
        while the review's own cards still stand."""
        cast = {card.id: card for card in snapshot.cast}
        supporting = {card.id: card for card in snapshot.supporting}
        for card in self.cast:
            if card.id not in cast:
                # Moved to the cast by the review, or added by it: someone the
                # card says is there still is, by the name they have again.
                move_out_of_cast(scene, supporting.get(card.id, card))
        names = {card.name.strip().casefold() for card in (*self.cast, *self.supporting)}
        for card in self.supporting:
            if card.id in cast:
                move_into_cast(scene, card)
            elif card.id in supporting and supporting[card.id].name != card.name:
                others = names - {card.name.strip().casefold()}
                rename_in_scene(scene, card, supporting[card.id].name, keep=others)

    def rename_on_rosters(self, character: Character, old_name: str) -> None:
        """A card renamed by hand keeps its place on every roster it was on by
        name, the starting scene's too: once, from the name it had to the one
        it has. Never from or to a blank name, nor onto another card's name,
        and never an entry that is another card's own: renamed a key at a
        time, "Sergeant Hale" retyped through "Sergeant Price" took Sergeant
        Price's place in every scene."""
        new_name = character.name.strip()
        if not old_name.strip() or not new_name or old_name.strip() == new_name:
            return
        others = {
            other.name.strip().casefold()
            for other in (*self.cast, *self.supporting)
            if other.id != character.id and other.name.strip()
        }
        if new_name.casefold() in others:
            return
        before = Character(id=character.id, name=old_name, aliases=list(character.aliases))
        for scene in self._all_scenes():
            rename_in_scene(scene, before, character.name, keep=others)
        self.save()

    def first_appearance(self, character: Character) -> Node | None:
        """The first message on the active path that names the character, or None."""
        return next((node for node in self.path() if mentions(node.content, character)), None)

    # --- asides: questions out of character ---------------------------------

    def asides_at(self, anchor_node_id: str | None) -> list[Aside]:
        return [aside for aside in self.bundle.asides if aside.anchor_node_id == anchor_node_id]

    def _asked_at(self) -> str | None:
        """The message a Question asked now belongs under: the one the page
        ends on. Right after a private scene that left no summary that is the
        scene's last message, which no model is sent: anchored to the last one
        a model reads, the Question stood above the scene."""
        shown = self.full_path()
        return shown[-1].id if shown else None

    def delete_aside(self, aside_id: str) -> None:
        self.bundle.asides[:] = [a for a in self.bundle.asides if a.id != aside_id]
        self.save()

    @staticmethod
    def _question_as_turn(question: str) -> TurnRequest:
        # Only for choosing lore: retrieval keys off the text and recent history.
        return TurnRequest(speaker_id=DIRECTOR_SPEAKER_ID, user_text=question)

    def assemble_question(
        self,
        question: str,
        *,
        lore: Sequence[LoreEntry] | None = None,
        history: Sequence[Node] | None = None,
        options: AssemblyOptions | None = None,
        recall: Sequence[RecallItem] = (),
        span: PrivateSpan | None = None,
        rendered: str | None = None,
    ) -> AssembledPrompt:
        """The prompt for an aside at the current leaf. Like `assemble`, never embeds.

        `history` and `options` are a private scene's (its messages, its budget
        and rules) when the aside is asked in one, and `span` that scene: its
        window then stands for the rest, as for its turns (the handoff, the
        condensed part). `rendered` is a request of the program's own in the
        question's place (Suggest my turn, engine/suggest.py): the earlier
        questions asked here are not sent with it."""
        history = self.path() if history is None else list(history)
        # Earlier asides from a private scene go only to that scene's model.
        span_id = self.open_span.id if self.open_span is not None else None
        if lore is None:
            lore = self.retrieve(
                self._question_as_turn(question), history, allow_network=False
            ).entries
        if span is not None:
            verbatim, summaries = self._private_window(history, span)
        else:
            split = self.split(history)
            verbatim, summaries = list(split.verbatim), list(split.summaries)
        plot = self.plot_in_play()
        options = options or self.assembly_options()
        prompt = assemble_question(
            story=self.story,
            # In a private scene, the cast and the standing lore as the
            # scene's own turns have them (`private_assemble`): with the
            # story's, a lorebook that goes whole at the story's budget and
            # not at the private model's gave the Question another system
            # block than the turns', and none of their cache.
            cast=self.visible_cast(history) if span is not None else self.visible_cast(),
            history_nodes=verbatim,
            question=question,
            # The events the author's character knows of, as a turn is told
            # them, and nothing the character doesn't know (the author, Oct 29
            # 2026: a Question in a plot story was told none).
            story_time=(
                render_story_time_block(
                    plot, chronicle_at(history, plot), texts=self.storyteller_texts()
                )
                if plot is not None
                else ""
            ),
            earlier=[
                (a.question, a.answer)
                for a in self.asides_at(self._asked_at())
                if a.answer and a.private_span in (None, span_id)
            ],
            summaries=summaries,
            lore=lore,
            recall=recall,
            standing_lore=self.lore_layout(
                options.token_budget if span is not None else None
            ).standing,
            supporting=self.supporting_for(question, history),
            on_file=self.visible_supporting(),
            scene_log=log_on_path(self.story.scene_log, history),
            estimator=self.estimator,
            options=options,
            rendered=rendered,
        )
        self.last_prompt = prompt
        return prompt

    def ask(self, question: str) -> Iterator[StreamEvent]:
        """Ask the model something about the story, out of character.

        The answer is saved as an aside anchored at the current leaf. It is
        never part of the story: no node, no archival, no validation, and the
        story's own prompts never include it.
        """
        self._tee_guard()
        self._refuse_in_chat("An out-of-character question")
        # Asked in a private scene, it goes to the private model like the scene.
        span = self.open_span
        provider = self.private_provider if span is not None else self.provider
        if provider is None:
            raise ValueError("the private scene has no model to ask")
        model = span.model if span is not None else self.model
        history = self.private_history(span) if span is not None else self.path()
        anchor = self._asked_at()
        lore = self.retrieve(
            self._question_as_turn(question), history, allow_network=span is None
        ).entries
        # The question itself is what to recall for: "what did she promise him?"
        recall = self._recall_for_turn(question, history, question=True) if span is None else ()
        prompt = self.assemble_question(
            question,
            lore=lore,
            history=history,
            options=self.private_options() if span is not None else None,
            recall=recall,
            span=span,
        )
        request = ChatRequest(
            model=model,
            extra_body=self.route_for("story"),
            messages=prompt.messages,
            params=self.story_params(model),
            use_cache_control=self._cache_control_for(model),
            cache_ttl=self.config.cache_ttl,
        )
        log_ref = self._log_turn(
            "request",
            {"aside": True, "node_id": anchor, "payload": provider.build_payload(request)},
            span,
        )

        text: list[str] = []
        completed: StreamCompleted | None = None
        try:
            # Checked where it is marked, on the aside (below).
            for event in checked_where_marked(provider.stream(request)):
                if isinstance(event, TextDelta):
                    text.append(event.text)
                elif isinstance(event, StreamCompleted):
                    completed = event
                yield event
        finally:
            answer = "".join(text).strip()
            # Kept before it is checked and priced, as a passage is
            # (`_finalize`): both may ask a server, and wait for it.
            stated = completed.usage if completed else Usage()
            usage = self.priced(stated, model, fetch=False)
            aside = Aside(
                anchor_node_id=anchor,
                question=question,
                answer=answer,
                model=model,
                usage=usage,
                request_log_ref=log_ref,
                private_span=span.id if span is not None else None,
                recalled=[item.id for item in recall],
                tee="unchecked" if self._tee_checks(completed, model) else None,
            )
            if answer:
                self.bundle.asides.append(aside)
            self._log_turn(
                "response",
                {
                    "aside": True,
                    "request_log_ref": log_ref,
                    "text": answer,
                    "finish_reason": completed.finish_reason if completed else None,
                    "usage": completed.raw_usage if completed else {},
                    "stopped_early": completed is None,
                },
                span,
            )
            self.save()
            self._update_correction_factor(prompt, usage, span)
            if answer:
                kept = aside.model_copy()
                # A TEE/ model's answer, checked as a passage is.
                aside.tee, aside.tee_upstream = self._tee_check(completed, model, name=True)
                aside.usage = self.priced(stated, model)
                if aside != kept:
                    self.save()

    def prune_shortcuts(self, node: Node) -> None:
        """Drop the scene read's shortcuts whose sentence an edit has removed."""
        node.meta.scene_shortcuts = [
            shortcut
            for shortcut in node.meta.scene_shortcuts
            if locate_quote(node.content, shortcut.quote) is not None
        ]

    def _attach(self, node: Node, *, parent: Node | None) -> None:
        if node.meta.scene is None and (
            parent is None
            or (
                node.meta.private_span is None
                and all(n.meta.private_span for n in path_to(self.nodes, parent.id))
            )
        ):
            # Every path starts from a scene, so no branch ever falls back
            # to another branch's; so does what the models read of one that
            # opens with a private scene, whose messages they never see. Set
            # at no message of this path.
            start = {"set_at_node_id": None}
            node.meta.scene = self.story.scene.model_copy(deep=True, update=start)
        if parent is not None:
            link_child(parent, node)
        self.nodes.append(node)
        self.story.active_leaf_id = node.id
        self.story.updated_at = utc_now_iso()

    def _update_correction_factor(
        self, prompt: AssembledPrompt, usage: Usage, span: PrivateSpan | None = None
    ) -> None:
        """Teach the estimator how far its count for `prompt` was from the
        model's own. A private scene's prompt is the private model's
        (`private_options`), so it never moves the story model's factor."""
        if not self.learn_corrections:
            return
        model = prompt.model or self.model
        if not model or usage.prompt_tokens <= 0 or prompt.budget.total <= 0:
            return
        current = self.estimator.factor_for(model, rough=prompt.rough)
        rolled = updated_correction_factor(current, prompt.budget.total, usage.prompt_tokens)
        if abs(rolled - current) < 1e-6:
            return
        if prompt.rough:
            # Counted by characters, not the vocabulary (not loaded yet, or
            # not to be had): learned for such counts, in this process only.
            # Saved, it skewed every exact count after it.
            self.estimator.rough_factors[model] = rolled
            return
        if self.memory_only or (span is not None and span.keep == "memory"):
            # The estimator learns for this process; the config doesn't: an
            # entry keyed by the chat's model, or the scene's, would reach
            # config.json with the window's next save.
            self.estimator.process_factors[model] = rolled
            return
        self.estimator.process_factors.pop(model, None)
        with CONFIG_LOCK:  # on the worker's thread, the factors the config's: see CONFIG_LOCK
            self.estimator.factors[model] = rolled
            self.config.token_correction_factors[model] = rolled
            self._save_config()

    @property
    def pictures(self) -> PictureStore:
        """Where this story's pictures are kept: its folder, or for a chat
        kept in memory only, memory (`storage.picture_store`)."""
        if not self.memory_only:
            here = weakref.ref(self)

            def open_here() -> bool:
                """Asked by a store that outlives the story's being open (a
                picture still being drawn, one that failed), and must not keep
                a story that has been left in memory, a private scene's words
                with it."""
                session = here()
                return session is not None and not session._closed

            return DiskPictures(self.story.id, self.root, in_use=open_here)
        if self._memory_pictures is None:
            self._memory_pictures = MemoryPictures(self._log)
        return self._memory_pictures

    def restore_memory(self, files: dict[str, bytes], log: list[dict[str, Any]]) -> None:
        """A memory-only chat brought back from its backup, in memory: its
        pictures and its log, as they were exported."""
        self._memory_pictures = MemoryPictures(self._log, files)
        self.memory_log.extend(log)

    def backup_files(self) -> dict[str, bytes]:
        """Everything a backup carries beside the bundle: the pictures and
        their records."""
        return self.pictures.all_files()

    @property
    def memory_only(self) -> bool:
        """A chat kept in memory only: nothing about it reaches the disk, not
        the story, not its log, not what it teaches the config (the author: "a
        full incognito conversation")."""
        return self.story.chat and self.story.chat_keep == "memory"

    def _log(self, kind: str, body: dict[str, Any]) -> str:
        """One API log entry; its id. Nothing is written once the story is
        closed (`close`): a call still out on its own thread (the map's
        painting, Oct 2026) wrote its request into a story being deleted,
        and the folder came back as a ghost (or `rmtree` failed on it)."""
        entry_id = new_id()
        entry = {"id": entry_id, "kind": kind, "at": utc_now_iso(), **body}
        if kind.endswith("request"):
            # What the call about to go is for, in the run's call log
            # (call_log.py): the request is logged on the thread that sends it.
            payload = body.get("payload")
            model = payload.get("model") if isinstance(payload, dict) else body.get("model")
            CALLS.label(kind, model if isinstance(model, str) else "")
        with self._closing:
            if self._closed:
                return entry_id
            if self.memory_only:
                self.memory_log.append(entry)
                return entry_id
            if let_go_here():
                return entry_id  # a job let go of: nothing it does now is kept
            self._unlogged.append(entry)
            # Taken on here, under the lock `close` ends the log under, so that
            # it can't find nobody writing with this entry still to come.
            mine = self._log_idle.is_set()
            self._log_idle.clear()
        if mine:
            self._write_waiting()
        return entry_id

    def _write_log(self) -> None:
        """What waits for the API log, if nobody is writing it already."""
        with self._closing:
            if not self._log_idle.is_set():
                return  # whoever is writing takes these too
            self._log_idle.clear()
        self._write_waiting()

    def _write_waiting(self) -> None:
        """What waits for the API log, written in the order it came, by the one
        thread that has taken it on (`_log_idle`), with what the others bring
        meanwhile: none of them waits for the disk behind it. When the disk has
        no room and somebody is told of it (`on_saving`), it waits for the next
        entry or save: a call that has been paid for, and the turn it was for,
        aren't lost with its record."""
        while True:
            with self._closing:
                if not self._unlogged or self._abandoned:
                    # Seen empty under the lock an entry is added under: none
                    # is left behind.
                    self._log_idle.set()
                    return
                entry = self._unlogged[0]
            try:
                if not self._has_folder:
                    # A call made before the story was ever saved.
                    ensure_story_dir(self.story.id, self.root)
                    self._has_folder = True
                written = append_api_log(
                    self.story.id, entry, root=self.root, still=lambda: not self._abandoned
                )
            except OSError as exc:
                if self._abandoned:
                    # The story was left while this was on its way, and may be
                    # deleted: its folder is never made again for it.
                    self._unlogged.clear()
                    self._log_idle.set()
                    return
                told = self.on_saving is not None
                if not told:
                    self._unlogged.clear()
                self._log_idle.set()
                if not told:
                    raise
                self._not_saved(exc)
                return
            except BaseException:
                self._unlogged.pop(0)  # the entry's own doing: it never can be
                self._log_idle.set()
                raise
            if written is False and let_go_here():
                # This thread was let go of while it wrote (a Stop that the disk
                # held up), so nothing it writes counts, and the others' entries
                # were left to it: another takes them on in its place (never idle
                # in between, or `close` would think it all written).
                BackgroundThread(target=self._write_waiting, name="api log").start()
                return
            if written is not False:
                self._unlogged.pop(0)

    def _learned(self, put: Callable[[], None]) -> None:
        """Something learned of a model (its price, what it does about
        reasoning) put in the config by `put`, and the settings saved, under
        CONFIG_LOCK, on whichever thread learned it.

        The window's thread learns too (it adopts chapters written again and
        condensed cards on its polls, and closes a story), and it never
        waits long: behind another thread's save, which holds the lock
        across the keychain and the disk, it waits WINDOW_SAVE_SECONDS, as
        its own saves do. Past that `put` is made all the same, at a moment
        no save is copying the settings (`changing_config`), and the next
        save has it. It waited with no limit, and the window stood still
        for as long as that save took."""
        if not on_window_thread():
            with CONFIG_LOCK:
                put()
                self._save_config()
            return
        if not CONFIG_LOCK.acquire(timeout=WINDOW_SAVE_SECONDS):
            with changing_config():
                put()
            return
        try:
            put()
            self._save_config()
        finally:
            CONFIG_LOCK.release()

    def _save_config(self) -> None:
        """The settings saved for something the session put in them. On the
        window's thread, not behind another thread's save for longer than
        the window's own saves wait: left to the next save then."""
        if self.memory_only:
            return
        wait = WINDOW_SAVE_SECONDS if on_window_thread() else None
        try:
            save_config(self.config, root=self.root, wait=wait)
        except OSError as exc:
            if self.on_saving is None:
                raise
            self.on_saving(self, "settings", exc)

    def save(self) -> bool:
        """The story as it stands, on disk; whether it is. When it can't be
        written, whoever is told (`on_saving`) is, and nothing is raised: what
        called this goes on with the story in memory (a turn given back to the
        composer, a passage shown), and the next save has all of it."""
        # A memory-only private scene never reaches the disk (session_private);
        # nor does a memory-only chat, at all.
        if self.memory_only:
            return True
        try:
            saved = self.bundle_to_save()
            save_story_bundle(saved, root=self.root)
            self._has_folder = True
            self.bundle.first_turn = saved.first_turn
            self.story.first_turn_answered = saved.story.first_turn_answered
        except (OSError, ValueError, RecursionError) as exc:
            if self.on_saving is None:
                raise
            self._not_saved(exc)
            return False
        self._write_log()
        if self._unlogged and self.unsaved is not None:
            return False
        if self.unsaved is not None:
            self.unsaved = None
            if self.on_saving is not None:
                self.on_saving(self, "story", None)
        return True

    def _not_saved(self, exc: Exception) -> None:
        self.unsaved = exc
        if self.on_saving is not None:
            self.on_saving(self, "story", exc)

    def let_go(self) -> None:
        """The window is going and the job working on this session couldn't
        take its Stop in time (gui/workers.let_go: its writes are dropped).
        The story stands as it was last saved: nothing more is logged for it,
        the calls its background jobs have out are stopped, and nothing is
        waited for, an entry of the log being written least of all (it may be
        what the job is stuck in); the process ends without it (gui/app.py
        `_leave`)."""
        self._closed = self._abandoned = True
        for job in (self._archive_job, self._merge_job, self._rebuild_job, self._condense_job):
            if job is not None:
                background.stop(job.clients)
        vectors = getattr(self, "_vectors_job", None)
        if vectors is not None:
            vectors.stop.set()

    def close(self, *, wait_seconds: float = CLOSE_WAIT_SECONDS) -> None:
        """Before the story is left (another opened, the window closed).

        Chapters and merges written in the background are paid for whether
        or not a turn ever adopts them; without this they were abandoned on
        their daemon threads and the API log, the story's cost record, never
        saw them. The jobs still out share `wait_seconds` to finish (on the
        GUI thread, so switching stories passes 0: a chapter takes ~40s, and
        the wait mostly froze the window), all of them together: it was five
        seconds for each in turn, some 25 at quit. Then every call still out
        is stopped (engine/background.py), and whatever each job has is
        logged as not adopted.
        """
        deadline = time.monotonic() + max(0.0, wait_seconds)

        def left() -> float:
            return max(0.0, deadline - time.monotonic())

        jobs = [self._archive_job, self._merge_job, self._rebuild_job, self._condense_job]
        for waiting in jobs:
            if waiting is not None:
                waiting.done.wait(left())
        for waiting in jobs:
            if waiting is not None and not waiting.done.is_set():
                background.stop(waiting.clients)
        job = self._archive_job
        if job is not None:
            self._archive_job = None
            reason = "not adopted: the story was closed"
            for chapter in job.chapters:
                self._log_dropped("summary", chapter.summary, reason, node_ids=chapter.node_ids)
                if chapter.ledger is not None:
                    self._log_dropped("ledger", chapter.ledger, reason)
            if job.scan is not None:
                self._log_dropped("characters", job.scan, reason)
            if job.suggest is not None:
                # Paid for like the scan beside it: it was in neither the
                # log nor the cost.
                self._log_dropped("story_suggestions", job.suggest, reason)
        merge = self._merge_job
        if merge is not None:
            self._merge_job = None
            log_ref = self._log(
                "merge_request",
                {
                    "summary_ids": merge.run_ids,
                    "payload": self.provider.build_payload(merge.request),
                },
            )
            if merge.reply is None:
                self._log(
                    "merge_response",
                    {
                        "request_log_ref": log_ref,
                        "error": merge.error or "the story was closed before the reply",
                    },
                )
            else:
                text, completed = merge.reply
                self._log(
                    "merge_response",
                    {
                        "request_log_ref": log_ref,
                        "text": text,
                        "usage": completed.raw_usage,
                        "dropped": "not adopted: the story was closed",
                    },
                )
        if self._rebuild_job is not None:
            self._drop_rebuild("not adopted: the story was closed")
        if self._condense_job is not None:
            self._drop_condensing("not adopted: the story was closed")
        # The lore's vectors made ahead: stopped, and what was made kept.
        self._drop_lore_vectors(left())
        if self._memory_pictures is not None:
            # A memory-only chat's pictures go with it.
            self._memory_pictures.close()
        with self._closing:
            self._closed = True
        if not self._log_idle.wait(CLOSE_LOG_SECONDS):
            # Another thread's write of it has stalled: left to it, and nothing
            # follows it into a folder that may be gone by then.
            self._abandoned = True
