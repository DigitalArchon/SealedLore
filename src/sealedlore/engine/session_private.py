"""Private scenes: the session's side. A mixin for `StorySession`.

A private scene is a span of the story played on a private model — local, or
a nano-gpt TEE model — that nothing else hears about. The rules, in order of
how much they matter:

1. **Nothing from the scene reaches any other model.** Its messages carry
   `meta.private_span`; `path()`, `_path_to` and `render_chunk` leave them out,
   and every model-facing read goes through those. The approved summary stands
   in for the scene from then on. `tests/test_private.py` plays a scene with a
   marker in it and then every side call, and checks no payload but the
   private model's ever holds the marker.
2. **While the scene is open, nothing else is called.** No director, archival,
   network lore retrieval (keywords only), scene or plot reads, lore picks,
   merges or scans. Afterwards the scene and plot reads run on the summary.
3. **A memory-only scene never reaches the disk** (`bundle_to_save`): its
   messages are dropped from what is written and its calls are logged without
   content, so the story's cost still adds up.

A simple chat has private scenes on the same terms (a beta tester asked to
switch mid-chat, as a story can): the same span, the same three rules, with a
conversation's prompts in place of a story's (`engine/chat.py`). A chat on a
TEE model is private throughout and has none.
"""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
from typing import Any
from urllib.parse import urlparse

from sealedlore.engine.archival import render_chunk, split_path
from sealedlore.engine.chat import CONDENSED_LEAD as CHAT_CONDENSED_LEAD
from sealedlore.engine.chat import (
    build_chat_handoff_messages,
    build_chat_private_condense_messages,
    build_chat_private_summary_messages,
    render_chat_chunk,
)
from sealedlore.engine.private_prompt import (
    build_handoff_messages,
    build_private_condense_messages,
    build_private_summary_messages,
    private_rules_sections,
)
from sealedlore.engine.prompt import (
    AssembledPrompt,
    assemble_chat,
    assemble_prompt,
    story_rules_sections,
)
from sealedlore.engine.scene_state import log_on_path
from sealedlore.ids import utc_now_iso
from sealedlore.models.config import ModelPrice, ProviderConfig, key_origin, split_model
from sealedlore.models.node import NARRATOR_SPEAKER_ID, Node, NodeMeta, Usage
from sealedlore.models.private import PrivateKeep, PrivateSpan, TeeUpstream
from sealedlore.models.route import ROUTE_ROLES
from sealedlore.models.summary import Summary
from sealedlore.providers.base import (
    ChatProvider,
    ChatRequest,
    ProviderError,
    StreamCancelled,
    why_not_whole,
)
from sealedlore.providers.privacy import (
    NANOGPT_PRIVATE,
    NONE,
    SERVICE_NAMES,
    Judge,
    NotBuiltProvider,
    Privacy,
    held,
    held_back,
    held_judge,
    holds,
    move_refusal,
    privacy_for,
    privacy_of,
    rank,
    record_of,
)
from sealedlore.providers.tinfoil_v3 import X25519
from sealedlore.threads import BackgroundThread
from sealedlore.tree import path_to

# Fewer than this many recent messages left in a private prompt, and the
# story is too big for the private model: offer the handoff. Live, a 16k
# budget on the 126k-token test story kept 8 of 118 (six was too lenient).
FIT_MIN_MESSAGES = 20
# The handoff's share of the private budget.
HANDOFF_SHARE = 0.3
# Room for a reasoning model (GLM thinks first); a cap costs nothing unused.
PRIVATE_SUMMARY_MAX_TOKENS = 4000
HANDOFF_MAX_TOKENS = 6000
# A scene that outgrows the private budget is condensed by the private model
# (`_condense`): once the next prompt would drop one of the scene's own
# messages, or pass CONDENSE_AT of the budget, the oldest whole exchanges are
# rolled into `span.scene_summary` until the prompt is at or below the target.
PRIVATE_CONDENSE_AT = 0.9
PRIVATE_CONDENSE_TARGET = 0.6
# The most of the budget one condensing request takes of the scene's messages: a
# scene whose condensed part no longer stands (a message of it edited) is all
# to be condensed again, and in one request it was more than the model takes.
PRIVATE_CONDENSE_MOST = 0.5
# And how many are made before one turn; what is left falls out of its window,
# and the next turn goes on from there.
PRIVATE_CONDENSE_ROUNDS = 12
PRIVATE_CONDENSE_MAX_TOKENS = 4000
PRIVATE_CONDENSE_WORDS = 600
# How the condensed part reads where it stands in the history.
CONDENSED_LEAD = "Earlier in this scene (condensed):"
# A reply's TEE marks (NodeMeta.tee), the most proven first.
_MARK_ORDER = ("encrypted", "verified", "signed", "unchecked", "failed")
# Held while a job decides whether it attests a TEE/ model again
# (`_attest_again`), so that two never do it at once.
_REATTESTING = threading.Lock()
# Set on a thread while it makes a call whose reply is checked where it is
# marked (a passage, an aside, the scene's summary: `_checked_where_marked`),
# so the watch every other reply goes through (`_watch_tee`) leaves it.
_MARKED_HERE = threading.local()
# How often a request waiting for its TEE/ model's attestation looks whether
# it was stopped (`_attest_again`).
STOP_POLL_SECONDS = 0.1


def _always() -> bool:
    """A Stop that stays (`TeeClient.stopped` of an attestation let go of)."""
    return True


# In the words that say a scene's server changed: a scene saved before its
# place was kept, and a scene with nowhere to go now.
UNRECORDED_PLACE = "a server SealedLore kept no record of"
NO_PLACE = "an endpoint that isn't set up"


def _host_of(origin: str) -> str:
    return (urlparse(origin).hostname or "").lower()


@contextmanager
def _checked_where_marked() -> Iterator[None]:
    before = getattr(_MARKED_HERE, "active", False)
    _MARKED_HERE.active = True
    try:
        yield
    finally:
        _MARKED_HERE.active = before


def checked_where_marked(events: Iterator[Any]) -> Iterator[Any]:
    """A stream whose reply is checked where it is marked: the watch leaves it
    (`_checked_where_marked`), only while the provider runs, never while the
    caller holds an event."""
    iterator = iter(events)
    while True:
        with _checked_where_marked():
            try:
                event = next(iterator)
            except StopIteration:
                return
        yield event


@dataclass(frozen=True)
class PrivateFit:
    """How the story fits the private model's budget."""

    budget: int
    total: int  # what the whole story would take
    kept_messages: int  # recent messages that still fit
    dropped_messages: int

    @property
    def fits(self) -> bool:
        return self.dropped_messages == 0 or self.kept_messages >= FIT_MIN_MESSAGES


class PrivateRuntime:
    # Set by the window when a scene opens; never the story's own provider.
    _private_provider: ChatProvider | None = None
    # A reply of the attested TEE/ model that failed its check where nothing
    # shows a mark (a chapter, a condensed part, a picture's prompt): said by
    # the window once the job is done (`take_tee_notices`).
    _tee_notices: list[str] | None = None
    _tee_notices_lock = threading.Lock()

    @property
    def private_provider(self) -> ChatProvider | None:
        return self._private_provider

    @private_provider.setter
    def private_provider(self, provider: ChatProvider | None) -> None:
        """The scene's provider reports every reply for its TEE check, as the
        story's does (`_watch_tee`)."""
        from sealedlore.engine.session import _weak_watch

        self._private_provider = provider
        if provider is not None:
            try:
                provider.tee_watch = _weak_watch(self._watch_tee)
            except AttributeError:  # a stand-in that takes no attributes
                pass

    # Checks each reply's signature on a TEE model (providers/tee.py); None
    # when the model isn't one or checking is off.
    private_tee: Any = None
    # Set by the window while a TEE/ model is being attested, or with the
    # reason it was refused: every call that would reach that model refuses
    # before sending (_tee_guard). None when there's nothing to wait for.
    # The session sets it too while it attests the model again (_attest_again).
    _tee_block: str | None = None

    @property
    def tee_block(self) -> str | None:
        """Why nothing goes to the chat's or the scene's model now: what the
        window or the session set (its attestation out or refused), or a chat
        or scene whose endpoint no longer keeps the privacy it was made with
        (`privacy_held`), which no attestation clears. Every check of it (the
        guard, the background chapters, merges and rebuilds) sees both."""
        return self._tee_block or self.privacy_held()

    @tee_block.setter
    def tee_block(self, value: str | None) -> None:
        self._tee_block = value

    # True while the session attests a TEE/ model again.
    tee_attesting: bool = False
    # What that last found, for the window once the job is done
    # (`take_reattestation`): ("attested", the attestation) or ("refused", why).
    _reattested: tuple[str, Any] | None = None
    # What happened to a scene the app closed in the middle of, for a notice.
    private_notice: str | None = None

    def _tee_guard(self) -> None:
        """Nothing goes to a TEE/ model whose enclave is still being attested,
        or was refused (providers/tee.TeeClient.attest); and one whose
        attestation is REATTEST_SECONDS old (providers/tee.py), or a reply of
        which has failed its check since, is attested again first. Every
        request that reaches the model comes here just before it goes, on its
        job's thread: a job may send several (a scene condensed, then its
        turn, then its looks), and any reply may fail. What a background job
        sends is refused instead (`_tee_waits`)."""
        from sealedlore.providers.tee import TeeClient, TeeRefused

        if reason := self.privacy_held():
            raise ProviderError(reason)
        if self.tee_block:
            raise TeeRefused(f"{self.tee_block}; nothing was sent")
        tee = self.private_tee
        if not isinstance(tee, TeeClient):
            return
        asked = self._tee_model()
        if asked and tee.model != asked:
            # Never on another model's word: each is attested for itself.
            raise TeeRefused(f"{asked}'s enclave hasn't been attested; nothing was sent")
        if tee.due():
            self._attest_again(tee)

    def _tee_model(self) -> str:
        """The TEE/ model an open private scene, or a chat, sends to, as its
        attestation names it (without the endpoint's name)."""
        span = self.open_span
        model = span.model if span is not None else self.model
        return split_model(model)[1] if model else ""

    def _tee_waits(self) -> bool:
        """Whether nothing may go to the TEE/ model until it is attested: it
        is being, or was refused, or it is due it. A background job doesn't
        attest it (the author's next turn would wait on that, or be refused):
        it isn't begun, or goes no further, and is begun again after the turn
        that does."""
        from sealedlore.providers.tee import TeeClient

        tee = self.private_tee
        if self.tee_block:
            return True
        return isinstance(tee, TeeClient) and (tee.due() or tee.model != self._tee_model())

    def _attest_again(self, tee: Any) -> None:
        """Attest a TEE/ model again before the request that found its
        attestation old, for that request (a job's, never the window's), as
        the window attested it first: everything else that would reach the
        model refuses meanwhile (`tee_block`), and a refusal stands until the
        window attests it anew (Try again). Without this a TEE/ model was
        attested only as a scene or chat began or its model changed: an
        instance Chutes started later, whose replies are signed by none, was
        never checked, nor a revocation seen.

        It runs on a thread of its own, and a Stop ends the request's wait for
        it at once (`stop_pressed`): it used to be up to ATTEMPT_SECONDS that
        Stop couldn't reach. Let go of so, the attestation ends at its next
        step (`TeeClient.stopped`) and nothing it found is kept; until it has
        ended, nothing goes to the model. One that timed out, or couldn't
        reach what it needed, is said as that, not as a refusal."""
        from sealedlore.providers.tee import TeeRefused, failure_words, unreached

        with _REATTESTING:
            if self.tee_block:
                raise TeeRefused(f"{self.tee_block}; nothing was sent")
            if self.private_tee is not tee or not tee.due():
                return  # attested again, or replaced, meanwhile
            attesting = f"{tee.model}'s enclave is still being attested"
            self.tee_block = attesting
            self.tee_attesting = True
        stopped = self.stop_pressed
        outcome: dict[str, Any] = {}
        done = threading.Event()
        waiting = [True]

        def attest() -> None:
            try:
                outcome["attestation"] = tee.attest()
            except BaseException as exc:  # noqa: BLE001 - handed to whoever waits
                outcome["error"] = exc
            finally:
                with _REATTESTING:
                    done.set()
                    if not waiting[0]:
                        # Let go of by a Stop: what it found isn't used.
                        tee.stopped = None
                        if self.private_tee is tee and self.tee_block == attesting:
                            self.tee_block = None
                        self.tee_attesting = False

        tee.stopped = stopped
        BackgroundThread(target=attest, name="tee-reattest").start()
        while not done.wait(STOP_POLL_SECONDS):
            if not stopped():
                continue
            with _REATTESTING:
                if not done.is_set():
                    waiting[0] = False
                    tee.stopped = _always  # stays stopped, whatever the next job resets
                    raise StreamCancelled()
            break
        tee.stopped = None
        try:
            if "error" in outcome:
                exc = outcome["error"]
                if isinstance(exc, StreamCancelled) or stopped():
                    # Whatever it raised once Stop was pressed is the Stop's
                    # doing, not a word on the enclave: nothing is blocked,
                    # and the next request attests it (it is still `due`).
                    self.tee_block = None if self.tee_block == attesting else self.tee_block
                    if isinstance(exc, StreamCancelled):
                        raise exc
                    raise StreamCancelled() from exc
                reason = failure_words(exc)
                kind = unreached(exc)
                if kind == "timed out":
                    self.tee_block = f"The attestation timed out: {reason}"
                elif kind is not None:
                    self.tee_block = f"The attestation couldn't be done: {reason}"
                else:
                    self.tee_block = f"The attestation was refused: {reason}"
                self._reattested = (kind or "refused", reason)
                raise TeeRefused(f"{self.tee_block}; nothing was sent") from exc
        finally:
            self.tee_attesting = False
        attestation = outcome["attestation"]
        span = self.open_span
        if span is not None:
            span.attestation = attestation
        else:
            self.story.chat_attestation = attestation
            self.settle_chat_privacy()
        self._reattested = ("attested", attestation)
        self.tee_block = None

    def stop_pressed(self) -> bool:
        """Whether Stop was pressed for the job under way: a cancel standing on
        the provider it talks to (the story's, or a private scene's), which
        stays until the next job begins."""
        providers = (self.provider, getattr(self, "private_provider", None))
        return any(bool(getattr(p, "_cancelled", False)) for p in providers if p is not None)

    def take_reattestation(self) -> tuple[str, Any] | None:
        """What attesting a TEE/ model again last found, once: ("attested",
        the attestation) or ("refused", why); None when it hasn't since."""
        found, self._reattested = self._reattested, None
        return found

    # --- every reply of the attested TEE/ model -------------------------------------

    def _tee_mark(self, completed: Any, model: str | None = None) -> str | None:
        """How a TEE/ model's reply checks out against the record its attested
        key signs (providers/tee.py `check_reply`): "verified", "signed",
        "failed", or "unchecked" when no record could be read. None when there
        is nothing attested to check it with: no TEE/ model attested (or Check
        TEE models off), the reply of a `model` other than the attested one,
        or a private/ model's, sealed and so proved by its seal. A failed one
        makes the model attested again before its next request (`_tee_guard`:
        TeeClient.doubt)."""
        return self._tee_check(completed, model)[0]

    def _tee_checks(self, completed: Any, model: str | None = None) -> bool:
        """Whether a reply is one to check: the attested TEE/ model's, not
        sealed (an end-to-end encrypted model's is proved by its seal)."""
        tee = self.private_tee
        if tee is None or completed is None or getattr(completed, "sealed", False):
            return False
        return model is None or split_model(model)[1] == getattr(tee, "model", None)

    def _tee_check(
        self, completed: Any, model: str | None = None, *, name: bool = False
    ) -> tuple[str | None, TeeUpstream | None]:
        """`_tee_mark`, and with `name` (where the reply shows its mark, and
        Settings → Private asks for it: `Config.tee_name_upstreams`) who ran
        its model, by RedPill's record (providers/tee.py `served_by`)."""
        tee = self.private_tee
        if not self._tee_checks(completed, model):
            return None, None
        named = name and self.config.tee_name_upstreams and callable(getattr(tee, "check", None))
        upstream = None
        record = _reply_record(completed)
        try:
            if record.get("carried") is not None:
                # What the model is listed at, tried first of the prices RedPill
                # may have charged. Never fetched for this.
                price = self.price_for(model or tee.model, fetch=False)
                record["carried"].rates = _in_thousandths(price)
            if named:
                found = tee.check(
                    getattr(completed, "response_id", None),
                    **record,
                    name_upstream=True,
                )
                mark, upstream = found.mark, found.upstream
            else:
                mark = tee.check_reply(getattr(completed, "response_id", None), **record)
        except Exception:  # noqa: BLE001 - an unreachable check is not a failed one
            mark = "unchecked"
        if mark == "failed":
            doubt = getattr(tee, "doubt", None)
            if callable(doubt):
                doubt()
        return mark, upstream

    def _watch_tee(self, request: ChatRequest, completed: Any) -> None:
        """Every reply comes here, on the thread it came back on and before
        its caller has it (the providers' `tee_watch`). One the attested TEE/
        model wrote that isn't checked where it is marked (a passage, an aside,
        the scene's summary) is checked as those are: a chapter or a merge, a
        card condensed, the condensed part of a scene, a picture's or a
        video's prompt, the looks, the handoff, whatever else reaches the
        model. Its mark goes into the API log (`tee_check`; never in a scene
        kept in memory only, whose log holds nothing but its calls'), and a
        failure is said once the job is done (`take_tee_notices`)."""
        if getattr(_MARKED_HERE, "active", False):
            return
        mark = self._tee_mark(completed, request.model)
        if mark is None:
            return
        span = self.open_span
        if span is None or span.keep == "disk":
            entry: dict[str, Any] = {"model": request.model, "mark": mark}
            if span is not None:
                entry["private"] = True
            self._log("tee_check", entry)
        if mark == "failed":
            with self._tee_notices_lock:
                if self._tee_notices is None:
                    self._tee_notices = []
                self._tee_notices.append(
                    f"A reply from {request.model} failed its TEE check: it doesn't match "
                    "the record the attested key signed. The model is attested again before "
                    "anything more is sent to it."
                )

    def take_tee_notices(self) -> list[str]:
        """What the TEE checks of replies with no mark of their own found
        wrong since this was last asked, once."""
        with self._tee_notices_lock:
            found, self._tee_notices = list(self._tee_notices or []), None
        return found

    # --- the span ------------------------------------------------------------

    @property
    def open_span(self) -> PrivateSpan | None:
        return next((s for s in reversed(self.story.private_spans) if s.status == "open"), None)

    @property
    def in_private(self) -> bool:
        return self.open_span is not None

    def private_endpoint(self) -> ProviderConfig | None:
        """The endpoint a private scene's calls go to: its own client's (a
        scene moved to another model keeps it), else Settings → Private's."""
        own = getattr(self.private_provider, "config", None)
        return own if isinstance(own, ProviderConfig) else self.config.private_provider

    def privacy(self, model: str) -> Privacy:
        """How private `model` is where its calls go (providers/privacy.py):
        the open private scene's model (and its looks' model) on the scene's
        own endpoint, any other on the endpoint its reference names. Every
        decision about a model's privacy in the session asks this."""
        span = self.open_span
        if (
            span is not None
            and model
            and model
            in (
                span.model,
                self.config.private_look_model.strip(),
            )
        ):
            return privacy_for(model, self.private_endpoint())
        return privacy_of(model, self.config)

    def _tee_service(self, model: str) -> str | None:
        """Who sealed an end-to-end encrypted message, for its mark, when that
        isn't NanoGPT's Private Mode (the mark always meant NanoGPT's)."""
        privacy = self.privacy(model)
        return privacy.service if privacy.sealed and privacy.service != NANOGPT_PRIVATE else None

    def span_nodes(self, span: PrivateSpan) -> list[Node]:
        """The scene's messages on the active path, in order."""
        return [node for node in self.full_path() if node.meta.private_span == span.id]

    def enter_private(
        self, *, keep: PrivateKeep, provider: ChatProvider, model: str, base_url: str = ""
    ) -> PrivateSpan:
        if self.in_private:
            raise ValueError("a private scene is already open")
        if self.tee_chat:
            raise ValueError(
                "this chat is on a TEE model, so all of it is private already: there is "
                "no other model to keep a part of it from"
            )
        full = self.full_path()
        span = PrivateSpan(
            # After the last message the author sees, an ended scene's
            # included: its messages stay in the story as read (a memory
            # scene's are saved under the nearest written one, `bundle_to_save`).
            start_parent_id=full[-1].id if full else None,
            model=model,
            host=urlparse(base_url).hostname or "",
            keep=keep,
        )
        self.story.private_spans.append(span)
        self.private_provider = provider
        span.privacy = record_of(self.privacy(model), self._span_origin(base_url))
        # Nothing else is called while it is open: lore's vectors being made
        # ahead stop once the request out has come back.
        self.stop_lore_vectors()
        self.save()
        return span

    def resume_private(self, provider: ChatProvider) -> None:
        """Back into a scene kept on disk, after the app was closed in it, on
        `provider` (built from Settings → Private as it is now). A scene that
        began more private than that, or end-to-end encrypted by another
        service (`privacy_held`), gets a client that sends nothing, saying
        why, until it moves to a model as private or ends: a Tinfoil or
        Chutes model's id carries no prefix, so the scene would otherwise go
        on wherever Settings → Private points now. So does one whose server
        is another than the one it began on, however private either is,
        until the author says to carry it on there (`carry_scene_on`): a
        scene begun on a server on this computer went, whole, to whatever
        Settings → Private named when the story was next opened. A scene
        from before the record is taken as private as it is now, and at the
        place it is now only when that is the host it names (`span.host`):
        any other is asked about, once."""
        self.private_provider = provider
        span = self.open_span
        if span is None:
            return
        if span.privacy is None:
            now = self._span_origin()
            same_host = bool(span.host) and span.host.lower() == _host_of(key_origin(now))
            span.privacy = record_of(self.privacy(span.model), now if same_host else "")
        reason = self.privacy_held()
        if reason:
            endpoint = self.private_endpoint() or ProviderConfig(name="Private", base_url="")
            close = getattr(provider, "close", None)
            if callable(close):
                close()
            self.private_provider = NotBuiltProvider(endpoint, reason)

    def _span_origin(self, base_url: str = "") -> str:
        endpoint = self.private_endpoint()
        return endpoint.base_url if endpoint is not None else base_url

    # --- what the chat or the scene was made, and must stay ------------------------

    def chat_held(self) -> Privacy:
        """How private the chat was recorded (`Story.chat_privacy`); NONE for
        a story, or a chat with none recorded."""
        return held(self.story.chat_privacy) if self.story.chat else NONE

    def settle_chat_privacy(self) -> None:
        """Record the chat's privacy where it is now when it has none (made
        just now, or before Nov 14 2026), or where it is now more private
        (attested, moved up): never less private, never another service."""
        if not self.story.chat:
            return
        found = self.privacy(self.model)
        record = self.story.chat_privacy
        if record is None or rank(found) > rank(held(record)):
            self.story.chat_privacy = record_of(found, self._chat_origin())

    def adopt_chat_privacy(self) -> None:
        """After the chat's model was moved on purpose (its model button,
        Settings, Setup), each move checked first (`check_chat_model`): the
        record follows it where it is at least as private, a sealed chat's
        move to another service's sealed model (D8) among them."""
        if not self.story.chat:
            return
        found = self.privacy(self.model)
        record = self.story.chat_privacy
        if record is None or rank(found) >= rank(held(record)):
            self.story.chat_privacy = record_of(found, self._chat_origin())

    def _chat_origin(self) -> str:
        endpoint = self.config.endpoint_for(self.model)
        return endpoint.base_url if endpoint is not None else ""

    def chat_move_judge(self) -> Judge:
        """How a move of the chat's model is judged: the chat's own model at
        least as private as it was recorded, whatever its endpoint says now."""
        return held_judge(self.privacy, self.model, self.chat_held())

    def scene_move_judge(self) -> Judge:
        """The same for the open scene's model, on the scene's own endpoint."""
        span = self.open_span
        endpoint = self.private_endpoint()

        def judge(model: str) -> Privacy:
            return privacy_for(model, endpoint)

        if span is None:
            return judge
        return held_judge(judge, span.model, held(span.privacy))

    def privacy_held(self) -> str | None:
        """Why nothing of the chat, or of the open scene, may be sent where its
        model's calls would go now, or None: recorded end-to-end encrypted by
        one service (or TEE), its endpoint edited or removed since so that it
        is less private there, or another service's; or, a scene of any
        kind, on another server than the one it began on (`scene_moved`).
        Every call it would make refuses in these words (`tee_block`,
        `_tee_guard`, and the routing client's lock, `_privacy_lock`)."""
        span = self.open_span
        if span is not None:
            if span.privacy is None:
                return None
            return self._scene_less_private(span) or self._scene_moved_words(span)
        if not self.story.chat or self.story.chat_privacy is None:
            return None
        kept = held(self.story.chat_privacy)
        if not kept.private:
            return None
        return self._chat_held_back(kept, self.privacy(self.model))

    def _scene_less_private(self, span: PrivateSpan) -> str | None:
        """Why the scene's model is less private where it would go now than
        the scene was recorded, or another service's, or None."""
        kept = held(span.privacy)
        endpoint = self.private_endpoint()
        name = SERVICE_NAMES.get(kept.service, kept.service)
        return held_back(
            kept,
            self.privacy(span.model),
            span.model,
            origin=span.privacy.origin if span.privacy is not None else "",
            now=endpoint.base_url if endpoint is not None else "",
            what="This private scene",
            way_out=(
                "Carry it on with another model as private, or end the scene; to go on "
                f"with it on {name}, close the story, set Settings → Private back to "
                f"{name}'s address, and open the story again."
            ),
        )

    def _scene_places(self, span: PrivateSpan) -> tuple[str, str] | None:
        """Where `span` began (or was last carried on to on purpose) and where
        its model's calls would go now, when those are two places; None when
        they are one, when there is no client to send anything (each sender
        says so), or when nothing says where its client sends (a stand-in
        with no endpoint of its own and no Settings → Private at all: every
        client the app makes carries its endpoint). An origin each
        (scheme://host[:port]): another path on one server is the same
        place. A scene recorded with no origin (one from before the record,
        resumed elsewhere than the host it names) is told by that host, ""
        for one that names none."""
        if span.privacy is None or self.private_provider is None:
            return None
        endpoint = self.private_endpoint()
        if endpoint is None:
            return None
        now = key_origin(endpoint.base_url)
        began = span.privacy.origin
        if began:
            return None if began == now else (began, now)
        return None if span.host.lower() == _host_of(now) else (span.host.lower(), now)

    def scene_moved(self) -> tuple[str, str] | None:
        """Where the open scene began and where its messages would go now,
        when that is another server and nothing else holds the scene back
        (it is as private there): the one hold the author's own word lifts
        (`carry_scene_on`). None otherwise."""
        span = self.open_span
        if span is None or span.privacy is None or self._scene_less_private(span):
            return None
        return self._scene_places(span)

    def _scene_moved_words(self, span: PrivateSpan) -> str | None:
        places = self._scene_places(span)
        if places is None:
            return None
        began, now = places
        back = f"set Settings → Private back to {began}" if began else "set Settings → Private back"
        return (
            f"This private scene began on {began or UNRECORDED_PLACE}, and its model "
            f"{span.model} would now go to {now or NO_PLACE}, so nothing was sent. It is "
            "carried on there only once you say so (the window asks); otherwise end the "
            f"scene, or close the story, {back}, and open the story again."
        )

    def carry_scene_on(self, provider: ChatProvider) -> None:
        """The author's yes to the open scene going on where its messages
        would go now (`scene_moved`), on `provider`, a client for that place:
        recorded on the scene, so it is asked once. Only ever to another
        place: a scene that would be less private there stays held
        (`privacy_held`), whatever was answered."""
        span = self.open_span
        if span is None:
            raise ValueError("no private scene is open")
        old = self.private_provider
        self.private_provider = provider
        reason = None if span.privacy is None else self._scene_less_private(span)
        if reason:
            self.private_provider = old
            raise ValueError(reason)
        close = getattr(old, "close", None)
        if callable(close) and old is not provider:
            try:
                close()
            except Exception:  # noqa: BLE001 - a socket already gone
                pass
        endpoint = self.private_endpoint()
        now = key_origin(endpoint.base_url) if endpoint is not None else ""
        if span.privacy is None:
            span.privacy = record_of(self.privacy(span.model), now)
        else:
            span.privacy = span.privacy.model_copy(update={"origin": now})
        span.host = _host_of(now)
        self.save()

    def _chat_held_back(self, kept: Privacy, found: Privacy) -> str | None:
        endpoint = self.config.endpoint_for(self.model)
        name = SERVICE_NAMES.get(kept.service, kept.service)
        return held_back(
            kept,
            found,
            self.model,
            origin=self.story.chat_privacy.origin if self.story.chat_privacy else "",
            now=endpoint.base_url if endpoint is not None else "",
            way_out=(
                f"Set its endpoint back to {name}'s address under Settings → Endpoints, or "
                "close the chat (File → Close story)."
            ),
        )

    def _privacy_lock(self, model: str, found: Privacy) -> str | None:
        """For the routing client (providers/endpoints.py): why a request for
        `model`, about to go where it is `found`, must not, or None. Only the
        chat's own model is held: a chat's every call is its model's."""
        if not self.story.chat or model != self.model:
            return None
        if self.story.chat_privacy is not None:
            kept = held(self.story.chat_privacy)
            if kept.private and not holds(kept, found):
                return self._chat_held_back(kept, found)
        if self._tee_waits():
            # A background job's next request: the author's own come here
            # attested (`_tee_guard`).
            return self.tee_block or (
                f"{model} is attested again before anything more is sent to it; nothing was sent"
            )
        return None

    def switch_private_model(self, *, provider: ChatProvider, model: str) -> None:
        """Carry the open scene on, and write its summary, with another model:
        nano-gpt retired the one it began on (Oct 2026), and without this a
        scene with messages could only end with nothing carried over. Only to a
        model as private as the scene's (`privacy.move_refusal`, both on the
        scene's own endpoint): the scene's text goes to it. Earlier messages
        keep their own `meta.model`."""
        span = self.open_span
        if span is None:
            raise ValueError("no private scene is open")
        if move_refusal(span.model, model, privacy=self.scene_move_judge()):
            raise ValueError(f"{model} isn't as private as {span.model}, the scene's model")
        old, old_tee = self.private_provider, self.private_tee
        for client in (old, old_tee):
            close = getattr(client, "close", None)
            if callable(close) and client is not provider:
                try:
                    close()
                except Exception:  # noqa: BLE001 - a socket already gone
                    pass
        span.model = model
        # The old model's enclave proved nothing about the new one's.
        span.attestation = None
        self.private_provider = provider
        # Moved on purpose, to a model as private (checked above): the record
        # follows it, another service's sealed model among them (D8); never
        # less private, whatever the new client's endpoint says.
        found = self.privacy(model)
        if span.privacy is None or rank(found) >= rank(held(span.privacy)):
            span.privacy = record_of(found, self._span_origin())
        self.private_tee = None
        self.tee_block = None
        self.save()

    def recover_private_spans(self) -> None:
        """On load: a memory-only scene still open was never written down.

        Its messages are gone with the app that held them; the story goes on
        from where the scene began."""
        for span in self.story.private_spans:
            if span.status == "open" and span.keep == "memory":
                span.status = "discarded"
                span.ended_at = span.ended_at or utc_now_iso()
                self.private_notice = (
                    "A private scene wasn't kept: the app closed before it ended, and it "
                    "was held in memory only. The story goes on from where it began."
                )
                if span.start_parent_id is not None and not any(
                    node.id == self.story.active_leaf_id for node in self.nodes
                ):
                    self.story.active_leaf_id = span.start_parent_id
            elif span.status == "open" and span.scene_summary and span.scene_summary_of is None:
                # Condensed by a version that didn't record what it was written
                # from: what those messages say now is the best there is.
                # Thrown away instead, a long scene had to be condensed again
                # from its first message.
                with suppress(KeyError, ValueError):
                    span.scene_summary_of = _as_condensed(
                        self._scene_through(span, span.scene_summary_through or "")
                    )

    def _scene_through(self, span: PrivateSpan, node_id: str) -> list[Node]:
        """The scene's own messages down to this one."""
        return [n for n in path_to(self.nodes, node_id) if n.meta.private_span == span.id]

    def _refuse_in_private(self, what: str) -> None:
        """For calls that would send the story to another model."""
        if self.in_private:
            raise ValueError(
                f"{what} waits until the private scene ends: it would send the scene's "
                "story to another model."
            )

    # --- the scene's prompt ------------------------------------------------------

    def private_model(self) -> str | None:
        """The model a private scene's prompts go to: the open scene's, else
        the one Settings → Private names (before the scene has begun)."""
        span = self.open_span
        if span is not None and span.model:
            return span.model
        settings = self.config.private_provider
        return settings.model if settings is not None and settings.model else None

    def private_options(self):
        # Counted for the private model, and what its replies teach the
        # estimator is its own (`_update_correction_factor`): with the story
        # model's, a private model that counts differently moved the story's.
        model = self.private_model()
        if self.story.chat:
            # A chat has no rules to replace: its own system prompt goes, at
            # the private model's budget.
            return replace(
                self.assembly_options(), token_budget=self.config.private_budget, model=model
            )
        # The private model's own wording, where SealedLore adjusts for it, and
        # the names in: rendered here, these sections go out as they are
        # (`rules_override`), past where the story's own text gets its names.
        texts = self.storyteller_texts(model)
        story = self.placeholder_names().story(self.story)
        full = story_rules_sections(story, texts=texts)
        return replace(
            self.assembly_options(),
            model=model,
            texts=texts,
            token_budget=self.config.private_budget,
            rules_override=tuple(private_rules_sections(story, full, texts=texts)),
            # The cast's room at the private budget; a card with no condensed
            # text yet goes short, since nothing is written while a scene is
            # open (CastRuntime condenses for this room beforehand).
            cast_token_cap=self.config.cast_cap(self.config.private_budget),
            cast_waiting_form="short",
        )

    def private_history(self, span: PrivateSpan) -> list[Node]:
        return self.model_nodes(self.full_path(), include_span=span.id)

    def _private_text(self, nodes: Sequence[Node]) -> str:
        """Messages as the private model is given them outside a prompt (to
        summarise, to condense, to count), the scene's own included."""
        if self.story.chat:
            return render_chat_chunk(nodes, include_private=True, texts=self.texts)
        return render_chunk(nodes, self.cast, include_private=True, texts=self.texts)

    def private_assemble(self, turn, history: Sequence[Node], span: PrivateSpan) -> AssembledPrompt:
        """The story's prompt, fitted to the private model: its budget, its
        rules, the handoff in place of the chapters when there is one, and
        lore by keywords only (no embeddings or Jev: they would hear the scene)."""
        options = self.private_options()
        if self.story.chat:
            return self._private_assemble_chat(turn, history, span, options)
        # The layout the scene's lore is chosen from (`retrieve`), and its
        # Questions' and picture prompts': under SillyTavern's rules the
        # story's own two lists, where SealedLore's were used here and an
        # always-on entry with a chance went twice, or not at all.
        layout = self.lore_layout(options.token_budget)
        lore = () if layout.mode == "whole" else self._keyword_lore(turn, history)
        verbatim, summaries = self._private_window(history, span)
        prompt = assemble_prompt(
            story=self.story,
            cast=self.visible_cast(history),
            history_nodes=verbatim,
            turn=turn,
            summaries=summaries,
            lore=lore,
            standing_lore=layout.standing,
            supporting=self.supporting_for(turn.user_text, history),
            on_file=self.visible_supporting(),
            scene_log=log_on_path(self.story.scene_log, history),
            estimator=self.estimator,
            options=options,
        )
        self.last_prompt = prompt
        return prompt

    def _private_window(
        self, history: Sequence[Node], span: PrivateSpan
    ) -> tuple[list[Node], list[Summary]]:
        """What the private model reads word for word, and what stands for the
        rest: the handoff in place of the chapters when there is one, and the
        scene's own condensed part where its messages stood."""
        if span.handoff:
            ids = [node.id for node in history]
            start = ids.index(span.handoff_through) + 1 if span.handoff_through in ids else 0
            verbatim = list(history[start:])
            summaries = [Summary(content=span.handoff, covered_node_ids=ids[:start])]
        else:
            split = split_path(self.bundle.summaries, history)
            verbatim, summaries = list(split.verbatim), list(split.summaries)
        covered = set(self._condensed_ids(span, history))
        if covered:
            # The scene's own oldest messages, condensed by the private model,
            # stand where they stood: after whatever led into the scene. Up
            # with the chapters (the system block) the scene's start read
            # before its own lead-in, and every condense cost a cache write.
            first = next((i for i, node in enumerate(verbatim) if node.id in covered), None)
            verbatim = [node for node in verbatim if node.id not in covered]
            if first is not None:
                verbatim.insert(first, self._condensed_node(span))
        return verbatim, summaries

    def _private_assemble_chat(
        self, turn, history: Sequence[Node], span: PrivateSpan, options
    ) -> AssembledPrompt:
        """A chat's request, fitted to the private model: the same system
        prompt and conversation, at the private budget. Nothing else of the
        app is in a chat's prompt to begin with."""
        verbatim, summaries = self._private_window(history, span)
        prompt = assemble_chat(
            story=self.story,
            history_nodes=verbatim,
            tail=turn.user_text,
            summaries=summaries,
            nodes_by_id={node.id: node for node in self.nodes},
            estimator=self.estimator,
            options=options,
            retake_note=turn.retake_note,
        )
        self.last_prompt = prompt
        return prompt

    def _keyword_lore(self, turn, history: Sequence[Node]):
        report = self.retrieve(turn, history, allow_network=False)
        self.last_retrieval = report
        return report.entries

    # --- a scene that outgrows the private model ---------------------------------

    def _condensed_node(self, span: PrivateSpan) -> Node:
        """The condensed part as one narrator message, for the prompt only:
        never attached to the story."""
        lead = CHAT_CONDENSED_LEAD if self.story.chat else CONDENSED_LEAD
        return Node(
            id=f"condensed-{span.id}",
            kind="assistant",
            speaker_id=NARRATOR_SPEAKER_ID,
            content=f"{lead}\n\n{span.scene_summary or ''}",
            meta=NodeMeta(private_span=span.id),
        )

    @staticmethod
    def _condensed_ids(span: PrivateSpan, history: Sequence[Node]) -> list[str]:
        """The scene's messages `span.scene_summary` stands in for, in order:
        none once they aren't the ones it was written from."""
        if not span.scene_summary or not span.scene_summary_through:
            return []
        covered: list[Node] = []
        for node in history:
            if node.meta.private_span == span.id:
                covered.append(node)
            if node.id == span.scene_summary_through:
                # Another take of one, or one edited since: the summary went
                # on saying what the author had taken out, to the private
                # model and in what it wrote for the story (the review, Dec
                # 29 2026). They are condensed again from what they say now.
                if _as_condensed(covered) != span.scene_summary_of:
                    return []
                return [node.id for node in covered]
        # The covered messages aren't on this path (taken back): the summary
        # describes messages that are gone.
        return []

    def _condense_if_needed(self, turn, history: Sequence[Node], span: PrivateSpan) -> Iterator:
        """Before a private turn: if the scene's own messages no longer fit the
        private budget, the oldest whole exchanges are condensed, on the
        private model, until the prompt is at or below the target."""
        budget = self.config.private_budget
        for _round in range(PRIVATE_CONDENSE_ROUNDS):
            prompt = self.private_assemble(turn, history, span)
            covered = set(self._condensed_ids(span, history))
            scene = [n for n in history if n.meta.private_span == span.id and n.id not in covered]
            # Only a summary of messages still on the path carries on.
            previous = span.scene_summary if covered else None
            dropped = set(prompt.excluded_node_ids)
            over = prompt.full_total > PRIVATE_CONDENSE_AT * budget
            if not (over or any(n.id in dropped for n in scene)):
                return
            excess = max(prompt.full_total - int(PRIVATE_CONDENSE_TARGET * budget), 1)
            chunk = self._oldest_exchanges(scene, excess, span.model)
            if not chunk:
                return  # one exchange left: it stays verbatim, whatever the budget
            if not (yield from self._condense(span, chunk, previous)):
                return  # not kept: this turn's window drops the oldest instead

    def _oldest_exchanges(self, scene: Sequence[Node], excess: int, model: str) -> list[Node]:
        """The oldest whole exchanges worth at least `excess` tokens, always
        leaving the newest exchange as it is; no more than one request can
        hold (`PRIVATE_CONDENSE_MOST`), but at least one exchange."""
        excess = min(excess, max(int(self.config.private_budget * PRIVATE_CONDENSE_MOST), 1))
        chunk: list[Node] = []
        taken = 0
        last_reply = max(
            (i for i, node in enumerate(scene) if node.kind == "assistant"), default=-1
        )
        for index, node in enumerate(scene):
            if index >= last_reply:
                break  # the newest exchange stays
            chunk.append(node)
            taken += self.estimator.estimate(self._private_text([node]), model)
            if node.kind == "assistant" and taken >= excess:
                break
        while chunk and chunk[-1].kind != "assistant":
            chunk.pop()  # end on a reply, so the window opens on an author turn
        return chunk

    def _condense(self, span: PrivateSpan, chunk: Sequence[Node], previous: str | None) -> Iterator:
        """Roll `chunk` into `previous`, the summary of the scene's messages
        before it on this path (None: it starts the summary). The private
        model only.

        A reply cut off by its token limit, or empty, is not kept (live, GLM
        5.3 Flash spent its 2,000 on reasoning and a summary stopped
        mid-sentence, standing in for the messages it had lost): the scene
        stays as it was, and its oldest messages fall out of this turn's
        window instead. Nor does a request that fails cost the turn, which
        says for itself what is wrong if it can't be sent either. Returns
        whether the summary was kept."""
        if self.private_provider is None:
            raise ValueError("the private scene has no model to condense with")
        self._tee_guard()
        request = ChatRequest(
            model=span.model,
            messages=self._condense_messages(previous, self._private_text(chunk)),
            params=self.side_params(span.model, max_tokens=PRIVATE_CONDENSE_MAX_TOKENS),
        )
        log_ref = self._log_turn(
            "request",
            {"condense": True, "payload": self.private_provider.build_payload(request)},
            span,
        )
        try:
            text, completed = self.private_provider.complete(request)
        except StreamCancelled:
            raise
        except ProviderError as exc:
            yield self._kept_notice(
                "The private scene outgrew the private model's context, and its oldest "
                f"messages couldn't be condensed ({exc}): they fall out of this turn's window."
            )
            return False
        self._log_turn(
            "response",
            {"request_log_ref": log_ref, "text": text, "usage": completed.raw_usage},
            span,
        )
        self.unreported_usage.append(self.priced(completed.usage, span.model))
        text = text.strip()
        from sealedlore.engine.session import SessionNotice

        unfit = why_not_whole(completed)
        if not text or unfit is not None:
            # Kept under the scene's own latest message (`_kept_notice`): a
            # memory scene's never reaches the disk.
            yield self._kept_notice(
                "The private scene outgrew the private model's context, but its summary of "
                "the oldest messages came back "
                + (f"not whole: {unfit}" if text else "empty")
                + ", so it wasn't kept: those messages fall out of this turn's window."
            )
            return False
        span.scene_summary = text
        span.scene_summary_through = chunk[-1].id
        span.scene_summary_of = _as_condensed(self._scene_through(span, chunk[-1].id))
        self.save()
        yield SessionNotice(
            f"The private scene outgrew the private model's context: its oldest "
            f"{len(chunk)} messages were condensed by the private model."
        )
        return True

    def _condense_messages(self, previous: str | None, text: str):
        if self.story.chat:
            return build_chat_private_condense_messages(
                previous, text, words=PRIVATE_CONDENSE_WORDS, texts=self.texts
            )
        names = [c.name for c in self.visible_cast()] + [c.name for c in self.visible_supporting()]
        held = self._character(self.story.held_character_id)
        return build_private_condense_messages(
            previous,
            text,
            names,
            self.story.style.person or "third",
            held=held.name if held else None,
            words=PRIVATE_CONDENSE_WORDS,
            tense=self.story.style.tense,
            texts=self.texts,
        )

    def _summary_messages(self, text: str):
        if self.story.chat:
            return build_chat_private_summary_messages(text, texts=self.texts)
        names = [c.name for c in self.visible_cast()] + [c.name for c in self.visible_supporting()]
        held = self._character(self.story.held_character_id)
        return build_private_summary_messages(
            text,
            names,
            self.story.style.person or "third",
            held=held.name if held else None,
            tense=self.story.style.tense,
            texts=self.texts,
        )

    def private_fit(self, turn) -> PrivateFit:
        """How much of the story the private model can take, before the scene."""
        span = self.open_span or PrivateSpan(model="", keep="memory")
        history = self.path()
        prompt = self.private_assemble(turn, history, span)
        messages = len(
            [node for node in split_path(self.bundle.summaries, history).verbatim if node.content]
        )
        dropped = len(prompt.excluded_node_ids)
        return PrivateFit(
            budget=self.config.private_budget,
            total=prompt.full_total,
            kept_messages=max(messages - dropped, 0),
            dropped_messages=dropped,
        )

    def write_handoff(self) -> str:
        """The story so far, condensed by the story's own model to fit the
        private one. Pre-scene material only: this runs before the scene has
        a single message, and reads `path()`, which never holds one."""
        span = self.open_span
        if span is None:
            raise ValueError("no private scene is open")
        history = self.path()
        split = split_path(self.bundle.summaries, history)
        chat = self.story.chat
        label = "Part" if chat else "Chapter"
        parts = [f"{label} {i}: {s.content}" for i, s in enumerate(split.summaries, 1)]
        parts.append(
            render_chat_chunk(list(split.verbatim), texts=self.texts)
            if chat
            else render_chunk(list(split.verbatim), self.cast, texts=self.texts)
        )
        words = max(150, int(self.config.private_budget * HANDOFF_SHARE / 1.35))
        build = build_chat_handoff_messages if chat else build_handoff_messages
        request = ChatRequest(
            model=self.model,
            extra_body=self.route_for("story"),
            messages=build("\n\n".join(p for p in parts if p), words, texts=self.texts),
            params=self.side_params(self.model, max_tokens=HANDOFF_MAX_TOKENS),
        )
        log_ref = self._log("handoff_request", {"payload": self.provider.build_payload(request)})
        text, completed = self.provider.complete(request)
        self._log(
            "handoff_response",
            {"request_log_ref": log_ref, "text": text, "usage": completed.raw_usage},
        )
        self.unreported_usage.append(self.priced(completed.usage, self.model))
        text = text.strip()
        if not text:
            raise ProviderError("the summary for the private model came back empty")
        span.handoff = text
        span.handoff_through = history[-1].id if history else None
        self.save()
        return text

    # --- turns in the scene ---------------------------------------------------------

    def _private_turn(
        self, turn, user_node: Node, *, history: Sequence[Node] | None = None
    ) -> Iterator:
        span = self.open_span
        if span is None or self.private_provider is None:
            raise ValueError("the private scene has no model to send to")
        user_node.meta.private_span = span.id
        new_turn = history is None
        if history is None:
            history = [node for node in self.private_history(span) if node.id != user_node.id]
        yield from self._condense_if_needed(turn, history, span)
        prompt = self.private_assemble(turn, history, span)
        if new_turn and self.fires_like_tavern and self.last_retrieval is not None:
            # Lore fired as SillyTavern fires it keeps its sticky and cooldown
            # in a scene as in the story: what fired, on the scene's own
            # message (no other model's history has it). Another take of a
            # scene's passage leaves its turn's record as it is.
            self.record_tavern(replace(turn, turn_node_id=user_node.id), self.last_retrieval)
        yield from self._generate(
            prompt,
            turn,
            parent=user_node,
            provider=self.private_provider,
            model=span.model,
            span=span,
        )
        yield self._passage_done()
        self._check_tee(self.last_result.node if self.last_result else None)
        self.save()
        # The one read a scene keeps: its looks, chosen on a private model
        # (session_looks.py), the scene's own messages only.
        yield from self.update_looks_after_turn()

    @staticmethod
    def _passage_done():
        from sealedlore.engine.session import PassageDone

        return PassageDone()

    def _written_mark(self, model: str, span: PrivateSpan | None) -> str | None:
        """The TEE mark a private scene's or a chat's passage carries from the
        moment it is written, before its reply is checked (`_check_tee`). The
        check runs once the passage is in, and a Stop on its last chunk, or a
        reply cut off partway, closed the turn first: a TEE model's passage was
        left with no mark, drawn as any other model's. An end-to-end encrypted
        model's is "encrypted": every request for one goes sealed, and its
        reply is read only once the attested enclave's seal has opened it
        (providers/private_mode.py `_accept`), so what came is proved however
        much of it came. A TEE/ model whose replies are checked is "unchecked"
        until its check says otherwise. A TEE/ model with "Check TEE models"
        off is just a model, and its passages unmarked, as before."""
        if span is None and not self.story.chat:
            # A story's passage is marked only while everything the story
            # sends goes end-to-end encrypted (`story_sealed`): the mark says
            # the text was sealed, and a passage written on a sealed model
            # then read by a plain scene model wasn't.
            return "encrypted" if self.story_sealed(model) else None
        if self.privacy(model).sealed:
            return "encrypted"
        return "unchecked" if self.private_tee is not None else None

    def story_sealed(self, model: str | None = None) -> bool:
        """Whether everything this story sends to a model goes end-to-end
        encrypted (the author, Nov 19 2026: a story's passages are marked
        "only when ALL models are end to end encrypted"): the storyteller
        (`model`, else the story's), every job's model as it resolves (the
        plot's only with a plot, the public record's only with someone to
        keep it for), every character's own model, and no lore sent for
        embeddings or to Jev. As the Private profile sets them
        (engine/model_profiles.py). Pictures and videos are each approved,
        their endpoint said, and aren't counted. Never a chat's or a private
        scene's question: theirs is their one model's."""
        if self.story.chat:
            return False
        own = [(c.own_model or "").strip() for c in self.bundle.cast]
        own = [m for m in own if m]
        models = {model or self.model, *own}
        for role in ROUTE_ROLES:
            if role == "story":
                continue
            if role == "plot" and self.story.plot is None:
                continue
            if role == "record" and not (own and self.config.public_record):
                continue
            models.add(self.role_model(role))
        if not all(m and self.privacy(m).sealed for m in models):
            return False
        # Lore embedded on this computer (the built-in model, a server here)
        # goes nowhere.
        embedded_here = self.embeddings is None or self.config.embeddings_stay_here()
        return embedded_here and self.config.lore_selector != "jev"

    def _is_story_passage(self, node: Node) -> bool:
        """A passage of the story itself: no chat's, no private scene's."""
        return not self.story.chat and node.meta.private_span is None

    def _check_tee(self, node: Node | None) -> None:
        """A TEE model's reply: was it signed by the enclave that was attested?
        An end-to-end encrypted one needs no check: only the attested enclave's
        key could have sealed it (providers/private_mode.py)."""
        if node is not None and getattr(self, "_last_sealed", False):
            carried = getattr(self, "_carried_mark", None)
            continued = carried is not None and carried[0] == node.id
            node.meta.tee = self._with_carried(node, "encrypted")
            node.meta.tee_service = self._tee_service(node.meta.model or "")
            completed = getattr(self, "_last_completed", None)
            sealed_to = getattr(completed, "sealed_to", None)
            node.meta.tee_instance = sealed_to[:8] if isinstance(sealed_to, str) else None
            # Which suite sealed it (post-quantum or not), where EHBP did; a
            # passage continued under another suite says the weaker, and one
            # whose earlier part's suite isn't known (saved before suites
            # were kept) says none: its whole isn't known to be post-quantum.
            sealing = getattr(completed, "sealing", None)
            sealing = sealing if isinstance(sealing, str) else None
            before = node.meta.tee_sealing
            if continued and before is None:
                sealing = None
            elif before and sealing and before != sealing:
                sealing = X25519
            node.meta.tee_sealing = sealing
            if node.meta.tee == "encrypted":
                # Only with a passage wholly sealed: one carried on from a
                # part with no mark was sent with its turn in the clear once.
                self._mark_sent(node, "encrypted")
            return
        # The reply's bytes, text and all, are kept no longer than its check.
        completed, self._last_completed = getattr(self, "_last_completed", None), None
        if node is None or self.private_tee is None:
            return
        mark, upstream = self._tee_check(completed, node.meta.model, name=True)
        mark = mark or "unchecked"
        node.meta.tee = self._with_carried(node, mark)
        node.meta.tee_upstream = self._upstream_carried(node, upstream)
        # The author's message is marked too, or it looked less protected than
        # the reply (the author, Sept 2026), and only as far as the reply shows
        # (the author, Nov 11 2026: "always make clear to the user what is
        # actually happening"): the guard sent it only while the model was
        # attested, but nano-gpt routes it, and only a record the attested key
        # signed shows that enclave received it. Chutes signs none, and a model
        # may be served elsewhere (TEE/gemma4-31b falls back to Tinfoil).
        # Never "signed": that is the reply's. Once shown received, a take
        # that shows nothing doesn't take it back: the same text was received.
        received = mark in ("verified", "signed")
        self._mark_sent(node, "received" if received else "unproven", keep_received=True)

    def _upstream_carried(self, node: Node, upstream: TeeUpstream | None) -> TeeUpstream | None:
        """Who ran a passage just carried on: named only when both parts
        name the same provider, or the first named none."""
        carried = getattr(self, "_carried_upstream", None)
        self._carried_upstream = None
        if carried is None or carried[0] != node.id or carried[1] is None:
            return upstream
        before = carried[1]
        if upstream is None or not before.name:
            return upstream
        if before.name != upstream.name:
            return TeeUpstream(note="its parts were run by different providers")
        return upstream

    def _with_carried(self, node: Node, mark: str) -> str | None:
        """A passage just carried on (Continue) is only as proven as its less
        proven part: what it was before and what the continuation's check
        found. A first part with no mark proves nothing, nor does the whole."""
        carried = getattr(self, "_carried_mark", None)
        self._carried_mark = None
        if carried is None or carried[0] != node.id:
            return mark
        before = carried[1]
        if before not in _MARK_ORDER or mark not in _MARK_ORDER:
            return None
        return max(before, mark, key=_MARK_ORDER.index)

    def _unmark_sent(self, reply: Node) -> None:
        """The author's message a reply answers, its mark taken off: it has
        just gone again somewhere the mark doesn't hold for."""
        parent = next((n for n in self.nodes if n.id == reply.parent_id), None)
        if parent is not None and parent.kind == "user":
            parent.meta.tee = None
            parent.meta.tee_service = None
            parent.meta.tee_sealing = None

    def _mark_sent(self, reply: Node, how: str, *, keep_received: bool = False) -> None:
        """Mark the author's message a reply answers with how it was sent."""
        parent = next((n for n in self.nodes if n.id == reply.parent_id), None)
        if parent is None or parent.kind != "user":
            return
        if keep_received and parent.meta.tee == "received":
            return
        parent.meta.tee = how
        parent.meta.tee_service = reply.meta.tee_service if how == "encrypted" else None
        parent.meta.tee_sealing = reply.meta.tee_sealing if how == "encrypted" else None

    def _log_turn(self, kind: str, body: dict[str, Any], span: PrivateSpan | None) -> str:
        """The API log for a turn: as usual, but a memory-only scene's calls
        leave only what they cost."""
        if span is None:
            return self._log(kind, body)
        if span.keep == "disk":
            return self._log(kind, {**body, "private": True})
        if kind == "request":
            model = (body.get("payload") or {}).get("model")
            return self._log("private_request", {"payload": {"model": model}})
        return self._log(
            "private_response",
            {"request_log_ref": body.get("request_log_ref"), "usage": body.get("usage") or {}},
        )

    # --- leaving -------------------------------------------------------------------

    def summarise_private(self) -> str:
        """The private model's summary of the scene's own messages, and only them."""
        span = self.open_span
        if span is None or self.private_provider is None:
            raise ValueError("no private scene is open")
        self._tee_guard()
        nodes = self.span_nodes(span)
        if not nodes:
            return ""
        scene_text = self._scene_text_for_summary(span, nodes)
        self._tee_guard()  # again: condensing it asked the model for more
        request = ChatRequest(
            model=span.model,
            messages=self._summary_messages(scene_text),
            params=self.side_params(span.model, max_tokens=PRIVATE_SUMMARY_MAX_TOKENS),
        )
        log_ref = self._log_turn(
            "request",
            {"summary": True, "payload": self.private_provider.build_payload(request)},
            span,
        )
        with _checked_where_marked():  # span.summary_tee, below
            text, completed = self.private_provider.complete(request)
        self._log_turn(
            "response",
            {"request_log_ref": log_ref, "text": text, "usage": completed.raw_usage},
            span,
        )
        self.unreported_usage.append(self.priced(completed.usage, span.model))
        text = text.strip()
        if not text:
            raise ProviderError("the private model returned an empty summary")
        unfit = why_not_whole(completed)
        if unfit is not None:
            # As on every summary path: half a summary never passes as whole.
            raise ProviderError(
                f"the private model's summary wasn't whole: {unfit}; end the scene again to "
                "ask for another"
            )
        if completed.sealed:
            span.summary_tee = "encrypted"
        elif self.private_tee is not None:
            # The summary is the one reply that goes back into the story: was
            # it signed by the enclave that was attested?
            span.summary_tee = self._tee_mark(completed, span.model) or "unchecked"
        return text

    def _scene_text_for_summary(self, span: PrivateSpan, nodes: Sequence[Node]) -> str:
        """The scene as the exit summary reads it: the condensed part, then
        the rest verbatim. A scene too long even for that is condensed
        further first, as many times as it takes, so the summary request fits
        the private model."""
        limit = int(self.config.private_budget * PRIVATE_CONDENSE_AT)
        while True:
            covered = set(self._condensed_ids(span, nodes))
            rest = [node for node in nodes if node.id not in covered]
            text = self._private_text(rest)
            previous = span.scene_summary if covered else None
            if previous:
                earlier = "IN THIS PART" if self.story.chat else "IN THE SCENE"
                text = f"WHAT CAME EARLIER {earlier} (condensed):\n{previous}\n\n{text}"
            if self.estimator.estimate(text, span.model) <= limit:
                return text
            chunk = self._oldest_exchanges(rest, max(len(rest) // 2, 1) * 400, span.model)
            if not chunk:
                return text
            before = span.scene_summary_of
            for _event in self._condense(span, chunk, previous):
                pass
            if span.scene_summary_of == before:
                return text  # not kept: the summary reads the scene as it is

    def close_private(self, summary: str) -> Iterator:
        """End the scene with the author's approved summary.

        The summary joins the story after the scene's last message; from here
        on it is all any other model knows of the scene. The scene and plot
        reads then run on it, so the roster and the clock catch up.
        """
        span = self.open_span
        if span is None:
            raise ValueError("no private scene is open")
        nodes = self.span_nodes(span)
        full = self.full_path()
        parent = nodes[-1] if nodes else (full[-1] if full else None)
        span.status, span.ended_at = "closed", utc_now_iso()
        self._release_private()
        # The last real turn was the scene's; nothing after it may read it
        # (as `discard_private`). With a summary, the summary is what is read.
        self.last_result = None
        if summary.strip() and nodes:
            node = Node(
                kind="assistant",
                speaker_id=NARRATOR_SPEAKER_ID,
                content=summary.strip(),
                meta=NodeMeta(
                    model=span.model,
                    private_summary_of=span.id,
                    controlled_character_id=self.story.held_character_id,
                ),
            )
            self._attach(node, parent=parent)
            self._sync_scene()
            from sealedlore.engine.session import GenerationResult

            self.last_result = GenerationResult(
                node=node,
                text=node.content,
                reasoning=None,
                usage=Usage(),
                finish_reason="stop",
                stopped_early=False,
            )
            self.save()
            yield from self.read_after_turn()
        self.save()

    def discard_private(self) -> None:
        """End the scene with nothing carried over; the story goes on from
        where it began. On disk its messages stay as a side branch that no
        model is ever sent; in memory they go."""
        span = self.open_span
        if span is None:
            return
        doomed = {node.id for node in self.nodes if node.meta.private_span == span.id}
        if span.keep == "memory" and doomed:
            for node in self.nodes:
                node.children = [child for child in node.children if child not in doomed]
            self.bundle.nodes[:] = [node for node in self.nodes if node.id not in doomed]
        if span.keep == "memory":
            self.bundle.asides[:] = [
                aside
                for aside in self.bundle.asides
                if aside.anchor_node_id not in doomed and aside.private_span != span.id
            ]
        span.status, span.ended_at = "discarded", utc_now_iso()
        self.story.active_leaf_id = span.start_parent_id
        self._release_private()
        # The last real turn was the scene's; nothing after it may read it.
        self.last_result = None
        self._sync_scene()
        self.save()

    def _release_private(self) -> None:
        """Close the scene's clients, and forget what was worked out from
        the scene: the lore selection made from its keywords would otherwise
        serve the next image prompt, and its last prompt be shown or sent."""
        for client in (self.private_provider, self.private_tee):
            close = getattr(client, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:  # noqa: BLE001 - a socket already gone
                    pass
        self.private_provider = None
        self.private_tee = None
        self.tee_block = None
        self.last_retrieval = None
        # The scene's last prompt is scene text: nothing after the scene may
        # read it (the inspector, Help → Model trouble's "the story's prompt").
        self.last_prompt = None
        self._last_completed = None

    # --- what reaches the disk ----------------------------------------------------------

    def bundle_to_save(self):
        """The bundle as it may be written: a memory-only scene's messages,
        and the Questions asked in it, left out. Whatever hung from them (the
        summary; a branch rewritten from it; a scene begun after one ended
        with no summary) hangs from the nearest message above them that is
        written, as do the leaf and a scene's start: the path as it stands,
        so a take swapped in under the scene's start since is the one saved.

        Worked out from one look at the story's lists, and nothing of a
        message attached after that look is in what is handed back (the
        messages kept are the story's own objects, but for their lists of
        children): the lists are written a moment later, and a turn of the
        scene attached in between (a save from the window's thread while
        the job's thread plays the scene's first turn) went to nodes.json in
        clear, then to nodes.json.bak, where it stayed after the scene.

        A message attached while the look itself is under way (linked to
        its parent before it, appended after) can still leave its id, and
        no more than its id, among its parent's children or as the leaf: the
        file loads all the same (`tree.mend`, `_repair_leaf`). No save runs
        beside a job that attaches messages (the window's wait: Ctrl+S, a
        route chosen, the settings), so this is the guard behind that one."""
        bundle = self.bundle
        story = bundle.story
        memory = {span.id: span for span in story.private_spans if span.keep == "memory"}
        listed = list(bundle.nodes)
        asides = list(bundle.asides)
        doomed = (
            {node.id for node in listed if node.meta.private_span in memory} if memory else set()
        )
        private_asides = any(a.private_span in memory for a in asides)
        condensed = any(span.scene_summary for span in memory.values())
        # While one is open anything may join it before the lists are written.
        open_now = any(span.status == "open" for span in memory.values())
        if not doomed and not private_asides and not condensed and not open_now:
            return self.bundle
        known = {node.id for node in listed}
        index = {node.id: node for node in bundle.nodes}

        def unwritten(node_id: str | None) -> bool:
            """A memory-only scene's message, or one attached since the look
            (it isn't in what is written, whoever's it is)."""
            return node_id in doomed or (node_id not in known and node_id in index)

        def kept_above(node_id: str | None) -> str | None:
            """`node_id`, or its nearest ancestor that is written."""
            seen: set[str] = set()
            while node_id is not None and unwritten(node_id) and node_id not in seen:
                seen.add(node_id)
                above = index.get(node_id)
                node_id = above.parent_id if above is not None else None
            return None if unwritten(node_id) else node_id

        moved = {
            node.id: kept_above(node.parent_id)
            for node in listed
            if node.id not in doomed and unwritten(node.parent_id)
        }
        nodes: list[Node] = []
        for node in listed:
            if node.id in doomed:
                continue
            changed: dict[str, Any] = {}
            children = [child for child in list(node.children) if not unwritten(child)]
            children += [
                child
                for child, parent in moved.items()
                if parent == node.id and child not in children
            ]
            if open_now or children != node.children:
                # While a scene is open, always a list of its own: the
                # story's is added to as a turn is attached, and written a
                # moment later it named a message that isn't in the file.
                changed["children"] = children
            if node.id in moved:
                changed["parent_id"] = moved[node.id]
            nodes.append(node.model_copy(update=changed) if changed else node)
        story_update: dict[str, Any] = {}
        leaf = story.active_leaf_id  # read once: it moves as a turn is attached
        if unwritten(leaf):
            # Whether its scene is still open or was closed with the messages
            # left in memory: a leaf that isn't in the file can't be opened.
            story_update["active_leaf_id"] = kept_above(leaf)
        elif open_now:
            story_update["active_leaf_id"] = leaf
        log = list(story.scene_log)
        kept_log = [entry for entry in log if not unwritten(entry.closed_at_node_id)]
        if len(kept_log) != len(log) or open_now:
            story_update["scene_log"] = kept_log
        spans: list[PrivateSpan] = []
        for span in list(story.private_spans):
            update = self._span_as_saved(span, memory, unwritten, kept_above)
            spans.append(span.model_copy(update=update) if update else span)
        if open_now or any(
            saved is not span for saved, span in zip(spans, story.private_spans, strict=False)
        ):
            story_update["private_spans"] = spans
        if story_update:
            story = story.model_copy(update=story_update)
        return bundle.model_copy(
            update={
                "nodes": nodes,
                "story": story,
                # A Question asked after such a scene, not in it, stands under
                # its last message on the page: in the file, under the nearest
                # one above that is written.
                "asides": [
                    a.model_copy(update={"anchor_node_id": kept_above(a.anchor_node_id)})
                    if unwritten(a.anchor_node_id)
                    else a
                    for a in asides
                    if a.private_span not in memory
                ],
            }
        )

    @staticmethod
    def _span_as_saved(
        span: PrivateSpan, memory: dict[str, PrivateSpan], unwritten, kept_above
    ) -> dict[str, Any]:
        """What changes in a span as it is written: a memory span's rolling
        summary goes (it is scene text), and a start among messages that
        aren't written moves to the nearest one above them that is. An open
        memory span is always written as a copy of itself: its summary may
        be made between this look and the write."""
        update: dict[str, Any] = {}
        if span.id in memory and (
            span.status == "open" or span.scene_summary or span.scene_summary_through
        ):
            update.update(scene_summary=None, scene_summary_through=None, scene_summary_of=None)
        if unwritten(span.start_parent_id):
            update["start_parent_id"] = kept_above(span.start_parent_id)
        return update


def _as_condensed(nodes: Sequence[Node]) -> str:
    """A scene's messages as a summary of them was written: which, and what
    each says."""
    said = hashlib.sha256()
    for node in nodes:
        words = hashlib.sha256(f"{node.id}\0{node.content}\0{node.ooc or ''}".encode())
        said.update(words.digest())
    return said.hexdigest()


def _in_thousandths(price: ModelPrice | None) -> tuple[int, int, int | None] | None:
    """A listed price as providers/tee_price.py counts them, in thousandths of
    a dollar per million tokens: sent, answered, and sent and cached."""
    if price is None:
        return None
    kept = price.cache_read
    return (
        round(price.prompt * 1000),
        round(price.completion * 1000),
        None if kept is None else round(kept * 1000),
    )


def _reply_record(completed: Any) -> dict[str, Any]:
    """What a TEE reply's check needs of its stream (providers/tee.py
    `check`): its receipt id, the hash of its bytes, nano-gpt's route, when
    its request was sent, whether nano-gpt says it changed it and the bytes
    themselves, and the Stop of its client, which ends the wait for its
    receipt."""
    if completed is None:
        return {}
    return {
        "receipt_id": getattr(completed, "receipt_id", None),
        "body_hash": getattr(completed, "body_hash", None),
        "route": getattr(completed, "tee_route", None),
        "sent_at": getattr(completed, "sent_at", None),
        "altered": getattr(completed, "tee_altered", False),
        "carried": getattr(completed, "carried", None),
        "stop": getattr(completed, "stop", None),
    }
