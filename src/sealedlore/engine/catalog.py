"""The endpoint's model list, read into something the app can show and check.

`ChatProvider.fetch_model_prices` returns the raw `/models?detailed=true`
entries (id → entry). This turns each into a `ModelInfo`: what the model
picker lists and what the settings review is told about the current model.
Pure — the fetch happens elsewhere, off the GUI thread.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from sealedlore.engine.pricing import parse_price
from sealedlore.providers.base import stated_count


@dataclass(frozen=True)
class ModelInfo:
    # The model's reference: its id, named with its endpoint when that isn't
    # the default one ("Anthropic::claude-opus-5-5", models/config.py).
    id: str
    name: str = ""
    owner: str = ""
    description: str = ""
    # The endpoint it is listed by (its name in Settings → Endpoints).
    endpoint: str = ""
    context_length: int | None = None
    max_output_tokens: int | None = None
    reasoning: bool = False
    reasoning_efforts: tuple[str, ...] = field(default_factory=tuple)
    # USD per million tokens, when listed.
    prompt_price: float | None = None
    completion_price: float | None = None
    # NanoGPT's upstream hosts for the model (its detailed listing's
    # `providers`); two or more is a choice of route (engine/routing.py).
    hosts: tuple[str, ...] = field(default_factory=tuple)
    # Whether it reads pictures (the listing's `capabilities.vision`, else an
    # "image" among its input modalities); None when the listing doesn't say.
    vision: bool | None = None

    def facts(self) -> dict[str, Any]:
        """What the settings review is told about the story's model."""
        return {
            "id": self.id,
            "context_length": self.context_length,
            "max_output_tokens": self.max_output_tokens,
            "supports_reasoning": self.reasoning,
            "reasoning_efforts": list(self.reasoning_efforts) or None,
            "usd_per_million_tokens": (
                {"input": self.prompt_price, "output": self.completion_price}
                if self.prompt_price is not None
                else None
            ),
        }


def _int(value: object) -> int | None:
    """A count a listing states (a context length, an output limit), or None
    where what it states can't be one: anything but a whole number above
    zero, and one past what any count is (`stated_count`). An unsigned 64-bit
    "no limit" (18446744073709551615) was taken as the context length, and
    the model list couldn't be opened for it."""
    count = stated_count(value) if isinstance(value, int) else None
    return count or None


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _outputs_text(entry: Mapping[str, Any]) -> bool:
    architecture = entry.get("architecture")
    if not isinstance(architecture, dict):
        return True  # unknown: assume a chat model rather than hide it
    outputs = architecture.get("output_modalities")
    if not isinstance(outputs, list):
        return True
    return "text" in outputs


def _reasoning(entry: Mapping[str, Any], capabilities: Mapping[str, Any]) -> tuple[bool, list]:
    """Whether a model reasons and the efforts it takes: NanoGPT's
    `capabilities.reasoning` and `reasoning_efforts`, or OpenRouter's own
    `reasoning` record and `supported_parameters` (engine/reasoning.py)."""
    stated = entry.get("reasoning")
    if isinstance(stated, dict) or isinstance(entry.get("supported_parameters"), list):
        stated = stated if isinstance(stated, dict) else {}
        params = entry.get("supported_parameters")
        efforts = stated.get("supported_efforts")
        return bool(stated) or (isinstance(params, list) and "reasoning" in params), (
            efforts if isinstance(efforts, list) else []
        )
    efforts = entry.get("reasoning_efforts")
    return capabilities.get("reasoning") is True, efforts if isinstance(efforts, list) else []


def _max_output(entry: Mapping[str, Any]) -> int | None:
    """NanoGPT's `max_output_tokens`, or OpenRouter's
    `top_provider.max_completion_tokens`."""
    top = entry.get("top_provider")
    return _int(entry.get("max_output_tokens")) or (
        _int(top.get("max_completion_tokens")) if isinstance(top, dict) else None
    )


def model_info(model_id: str, entry: Mapping[str, Any]) -> ModelInfo:
    capabilities = entry.get("capabilities")
    capabilities = capabilities if isinstance(capabilities, dict) else {}
    reasons, efforts = _reasoning(entry, capabilities)
    hosts = entry.get("providers")
    price = parse_price(dict(entry))
    return ModelInfo(
        id=model_id,
        name=_text(entry.get("name")),
        owner=_text(entry.get("owned_by")),
        description=_text(entry.get("description")),
        endpoint=_text(entry.get("endpoint")),
        context_length=_int(entry.get("context_length")),
        max_output_tokens=_max_output(entry),
        reasoning=reasons,
        reasoning_efforts=tuple(e for e in efforts if isinstance(e, str)),
        prompt_price=price.prompt if price else None,
        completion_price=price.completion if price else None,
        hosts=tuple(h for h in hosts if isinstance(h, str)) if isinstance(hosts, list) else (),
        vision=_vision(entry, capabilities),
    )


def _vision(entry: Mapping[str, Any], capabilities: Mapping[str, Any]) -> bool | None:
    if isinstance(capabilities.get("vision"), bool):
        return capabilities["vision"]
    architecture = entry.get("architecture")
    inputs = architecture.get("input_modalities") if isinstance(architecture, dict) else None
    if isinstance(inputs, list):
        return "image" in inputs
    return None


def chat_models(listing: Mapping[str, Mapping[str, Any]]) -> dict[str, ModelInfo]:
    """The chat models in a listing: those whose output is text."""
    return {
        model_id: model_info(model_id, entry)
        for model_id, entry in listing.items()
        if isinstance(entry, Mapping) and _outputs_text(entry)
    }


def matches(info: ModelInfo, query: str) -> bool:
    """Every word of the query appears in the id, name, owner or the
    endpoint's name (case-insensitive)."""
    haystack = f"{info.id} {info.name} {info.owner} {info.endpoint}".lower()
    return all(word in haystack for word in query.lower().split())


def short_count(tokens: int | None) -> str:
    """200000 → "200k", 1000000 → "1M"; blank when unknown, and for a number
    that is no count (`stated_count`), whoever made it."""
    tokens = stated_count(tokens)
    if not tokens:
        return ""
    if tokens >= 1_000_000:
        return f"{round(tokens / 1_000_000, 1):g}M"
    if tokens >= 1_000:
        return f"{round(tokens / 1_000):g}k"
    return str(tokens)
