"""What a story has cost, from the API log (§8.3).

The log is the only complete record: node usage covers turns, but summaries,
asides, character scans, skill suggestions, story drafting and settings
reviews are paid calls too. So totals
are read from every response entry in `api_log.jsonl`, by kind.

nano-gpt reports `cost` on some responses and omits it on others. A missing
cost is estimated from the model's listed prices when those are known (the
request entry names the model), and counted as unpriced otherwise — never as
$0.00 — so a total can say "about" or "at least" honestly.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from sealedlore.engine.pricing import estimate_cost
from sealedlore.models.config import ModelPrice, split_model
from sealedlore.models.node import Usage
from sealedlore.providers.base import parse_usage

# Response entry kinds, and what each call was for.
KIND_LABELS: dict[str, str] = {
    "response": "Story turns",
    "aside": "Questions (asides)",
    "summary_response": "Chapter summaries",
    "ledger_response": "Story ledger",
    "merge_response": "Chapter merges",
    "characters_response": "Character scans",
    "story_suggestions_response": "Lore and card suggestions",
    "scene_response": "Scene reads",
    "look_response": "Looks",
    "lore_pick_response": "Lore picks",
    "record_response": "Public record",
    "views_response": "Who saw what",
    "lore_decision_response": "Lore picks (Jev)",
    # The plot's calls: missing here, a story's total left out every one of them.
    "chronicle_response": "Plot: clock and facts",
    "director_response": "Plot: director",
    "variant_response": "Plot: choosing how events go",
    "gap_response": "Plot: skipped-over events",
    # The map's calls (removed with Visual Stories, Oct 29 2026), kept on
    # purpose: a kind missing here is dropped from the report (`_kind_of`),
    # so an old story's map spending would vanish from its total.
    "world_response": "Map reads",
    "map_art_response": "Map art",
    "competence_response": "Skill suggestions",
    "lore_cast_response": "Lore characters",
    "card_fill_response": "Character profiles",
    "swap_backstory_response": "Swapped characters",
    "swap_make_up_response": "Swapped characters",
    # The check the backstory replaced (Dec 10 2026), for its spending in old logs.
    "swap_review_response": "Swapped characters",
    "lore_people_response": "People in a lorebook",
    "lore_condense_response": "Condensed lore",
    "condense_response": "Condensed cards",
    # The own-model trial: a character's own model's answer to a passage.
    "own_response": "Own-model characters",
    "recollect_response": "Own-model characters' memories",
    "draft_response": "Story drafting",
    "paste_sort_response": "Sorting a pasted story",
    "plot_draft_response": "Plot writing",
    "followup_response": "Changes asked for",
    "review_response": "Settings reviews",
    # Suggest my turn: options offered to the author, outside the story.
    "suggest_response": "Turn suggestions",
    "image_prompt_response": "Image prompts",
    "portrait_prompt_response": "Portrait prompts",
    "style_from_picture_response": "Picture styles",
    # Priced per picture: the reply's cost, or the listed price (marked).
    "image_response": "Images",
    # The map's and the isometric view's, kept as above: an old story's spent.
    "map_picture_response": "Map pictures",
    "map_furnish_response": "Map furnishing",
    "map_tileset_response": "Map tile sets",
    "map_tileset_pick_response": "Map tile sets",
    "map_region_response": "Map regions",
    "isometric_prompt_response": "Isometric view prompts",
    "video_prompt_response": "Video prompts",
    # What the endpoint charged for the video (NanoGPT: on accepting it).
    "video_response": "Videos",
    # A private scene kept in memory only logs what it cost and nothing else;
    # one kept on disk logs as usual, tagged private, and counts here too: its
    # turns, questions and prompts were all listed as story turns.
    "private_response": "Private scenes",
    "handoff_response": "Private scene handoffs",
}


@dataclass
class UsageLine:
    label: str
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cache_read_tokens: int = 0
    cache_creation_tokens: int = 0
    cost: float = 0.0
    # Calls whose cost was worked out from listed prices, and calls with no
    # cost at all (no report, no known price).
    estimated: int = 0
    unpriced: int = 0

    def add(
        self,
        raw: dict[str, Any],
        model: str | None = None,
        price: ModelPrice | None = None,
        *,
        cache_ttl: str = "5m",
    ) -> None:
        try:
            usage = parse_usage(raw)
            cost, how = _cost_of(raw, usage, model, price, cache_ttl)
            if not math.isfinite(cost):
                raise ValueError("a cost that is no number")
        except (ArithmeticError, ValueError):
            # A log is a file like any other, and one from someone's backup
            # may hold a number nothing can add (NaN, an infinity, a whole
            # number of four hundred digits): the call is counted, with no
            # tokens and no price. Raised here, the story opened blank.
            usage, cost, how = Usage(), 0.0, "unpriced"
        self.calls += 1
        self.prompt_tokens += usage.prompt_tokens
        self.completion_tokens += usage.completion_tokens
        self.cache_read_tokens += usage.cache_read_tokens
        self.cache_creation_tokens += usage.cache_creation_tokens
        self.cost += cost
        self.estimated += how == "estimated"
        self.unpriced += how == "unpriced"

    @property
    def cache_hit_rate(self) -> float | None:
        """Share of prompt tokens read from cache; None when nothing was sent."""
        if not self.prompt_tokens:
            return None
        return self.cache_read_tokens / self.prompt_tokens


def _cost_of(
    raw: dict[str, Any], usage: Usage, model: str | None, price: ModelPrice | None, cache_ttl: str
) -> tuple[float, str]:
    """What one call cost, and how that is known: "reported", "estimated"
    (from listed prices, here or when it was logged) or "unpriced"."""
    if raw.get("cost_estimated") and isinstance(raw.get("cost"), (int, float)):
        return float(raw["cost"]), "estimated"
    if usage.cost_reported:
        # Only a cost that is one (`parse_usage`): a logged NaN, credit or
        # `true` is priced below or shown unpriced, never as a charge of $0.
        return usage.cost, "reported"
    if price is not None and model:
        # The same lifetime the session prices with: an hour's cache
        # write costs about twice a five-minute one on nano-gpt, and the
        # two totals used to drift apart on every unpriced Claude turn.
        return estimate_cost(usage, price, model, cache_ttl=cache_ttl), "estimated"
    return 0.0, "unpriced"


@dataclass
class UsageReport:
    lines: list[UsageLine] = field(default_factory=list)
    total: UsageLine = field(default_factory=lambda: UsageLine("Total"))


def _kind_of(entry: dict[str, Any]) -> str | None:
    kind = entry.get("kind")
    if not isinstance(kind, str):
        return None
    if kind == "response" and entry.get("private"):
        return "private_response"
    if kind == "response" and entry.get("aside"):
        return "aside"
    return kind if kind in KIND_LABELS else None


def _text(value: Any) -> str:
    # The log can come from an imported archive, so its fields aren't trusted.
    return value if isinstance(value, str) else ""


def usage_fields(entry: Any) -> dict[str, Any]:
    """A log entry cut down to what `usage_report` reads of it.

    A request entry holds the whole prompt, and the report reads only its
    model: kept whole for the cost in the status bar, a 54 MB log held ~180 MB
    for as long as its story was open. The report over these is the report
    over the entries themselves.
    """
    if not isinstance(entry, dict):
        return {}
    kept = {key: entry[key] for key in ("kind", "id", "request_log_ref", "usage") if key in entry}
    if entry.get("aside"):
        kept["aside"] = True
    if entry.get("private"):
        kept["private"] = True
    payload = entry.get("payload")
    if isinstance(payload, dict) and isinstance(payload.get("model"), str):
        kept["payload"] = {"model": payload["model"]}
    return kept


def price_of(prices: Mapping[str, ModelPrice], model: str) -> ModelPrice | None:
    """The listed price for the model a request entry names.

    The entry holds the payload as sent, so its model is the bare id the
    endpoint knows, while prices are kept by the model's reference, which
    names its endpoint when that isn't the default (models/config.py). The
    reference is tried first; failing that, the first price kept for the
    same bare id on any endpoint. Two endpoints listing one id at different
    prices would be told apart only by the reference, which the payload
    can't carry; the estimate is marked as one either way.
    """
    found = prices.get(model)
    if found is not None:
        return found
    bare = split_model(model)[1]
    return next((price for ref, price in prices.items() if split_model(ref)[1] == bare), None)


def usage_report(
    entries: Iterable[dict[str, Any]],
    prices: Mapping[str, ModelPrice] | None = None,
    *,
    cache_ttl: str = "5m",
) -> UsageReport:
    prices = prices or {}
    # A line of a log edited by hand may be JSON and no entry at all.
    entries = [entry for entry in entries if isinstance(entry, dict)]
    # Responses don't name their model; their request entries do.
    model_of: dict[str, str] = {}
    for entry in entries:
        payload = entry.get("payload")
        if isinstance(payload, dict) and isinstance(payload.get("model"), str):
            model_of[_text(entry.get("id"))] = payload["model"]

    by_kind: dict[str, UsageLine] = {}
    total = UsageLine("Total")
    for entry in entries:
        kind = _kind_of(entry)
        if kind is None:
            continue
        raw = entry.get("usage")
        if not isinstance(raw, dict):
            raw = {}
        model = model_of.get(_text(entry.get("request_log_ref")))
        price = price_of(prices, model) if model else None
        by_kind.setdefault(kind, UsageLine(KIND_LABELS[kind])).add(
            raw, model, price, cache_ttl=cache_ttl
        )
        total.add(raw, model, price, cache_ttl=cache_ttl)
    lines = [by_kind[kind] for kind in KIND_LABELS if kind in by_kind]
    return UsageReport(lines=lines, total=total)
