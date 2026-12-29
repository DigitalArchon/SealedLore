"""nano-gpt's Private Mode models in the model list (providers/private_mode.py).

The relay lists them (`/api/v1/private/tinfoil/models`) by id alone, with no
prices or context lengths. Each is the same model nano-gpt sells as `TEE/…`
(its billing model), plus a Private Mode markup, so a `private/` entry is
made from its `TEE/` counterpart's: the id with dots as dashes
(`TEE/glm-5.3` ↔ `private/glm-5-3`), its prices times `MARKUP`.

NanoGPT's code only: the twins are its names for one model, read from the
prefixes. Whether a model is private at all is decided on its endpoint
(providers/privacy.py), and only then are its NanoGPT twins looked for.
"""

from __future__ import annotations

import copy
from collections.abc import Callable, Iterable, Mapping
from typing import Any
from urllib.parse import urlparse

import httpx

from sealedlore.models.config import split_model, without_password
from sealedlore.providers.base import stated_list
from sealedlore.providers.http import get_within, make_client, reply_json
from sealedlore.providers.privacy import privacy_at
from sealedlore.providers.tee import is_private_mode, is_tee

RELAY_MODELS_PATH = "/api/v1/private/tinfoil/models"
# nano-gpt's published Private Mode markup (the proxy's README, Sept 2026).
MARKUP = 1.05
# NanoGPT's API answers at both: its own proxy's default is api.nano-gpt.com
# since 0.2.33 (Dec 2026), and nano-gpt.com is the one for IPv6-only networks.
PRIVATE_HOSTS = frozenset({"nano-gpt.com", "api.nano-gpt.com"})
_PRICE_FIELDS = (
    "prompt",
    "completion",
    "cacheReadInputPer1kTokens",
    "input_cache_read",
    "input_cache_write",
)


def offers_private_mode(base_url: str) -> bool:
    return (urlparse(base_url).hostname or "").lower() in PRIVATE_HOSTS


def _key(model_id: str) -> str:
    return split_model(model_id)[1].split("/", 1)[-1].lower().replace(".", "-")


def _kind(model_id: str) -> str:
    """ "TEE", "private" or "" for a model reference, as providers/tee.py
    reads it (its capitals and stray spaces never make it less private)."""
    if is_private_mode(model_id):
        return "private"
    return "TEE" if is_tee(model_id) else ""


def _twin(model_id: str, ids: Iterable[str], kind: str) -> str | None:
    """The `kind` model among `ids` that is the same model as `model_id` on
    the same endpoint: a reference names its endpoint (models/config.py),
    and a twin on another endpoint is another key and another bill."""
    endpoint, key = split_model(model_id)[0], _key(model_id)
    return next(
        (i for i in ids if _kind(i) == kind and _key(i) == key and split_model(i)[0] == endpoint),
        None,
    )


def tee_counterpart(model_id: str, ids: Iterable[str]) -> str | None:
    """The `TEE/` model among `ids` that a `private/` model is."""
    return _twin(model_id, ids, "TEE") if _kind(model_id) == "private" else None


def private_entries(
    private_ids: list[str], listing: Mapping[str, dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    """An entry for each Private Mode model, from its TEE/ counterpart's when
    the listing has one (else bare: listed, unpriced)."""
    counterparts = {
        _key(model_id): entry for model_id, entry in listing.items() if model_id.startswith("TEE/")
    }
    entries: dict[str, dict[str, Any]] = {}
    for model_id in private_ids:
        source = counterparts.get(_key(model_id))
        entry = copy.deepcopy(source) if source is not None else {}
        entry["id"] = model_id
        name = entry.get("name") or model_id.split("/", 1)[-1]
        entry["name"] = f"{name} (end-to-end encrypted)"
        pricing = entry.get("pricing")
        if isinstance(pricing, dict):
            for field in _PRICE_FIELDS:
                value = pricing.get(field)
                try:
                    number = float(value)
                except (TypeError, ValueError, OverflowError):
                    continue
                scaled = number * MARKUP
                pricing[field] = str(scaled) if isinstance(value, str) else scaled
        entries[model_id] = entry
    return entries


def fetch_private_ids(
    base_url: str,
    *,
    timeout: float = 30.0,
    client: httpx.Client | None = None,
    stopped: Callable[[], bool] | None = None,
) -> list[str]:
    """The relay's list of Private Mode models (public; no key sent, nor a
    password written into the address). Empty when it can't be read;
    StreamCancelled on a Stop (`stopped`)."""
    parsed = urlparse(without_password(base_url))
    url = f"{parsed.scheme}://{parsed.netloc}{RELAY_MODELS_PATH}"
    own = client is None
    client = client or make_client(url)
    try:
        response = get_within(client, url, stopped=stopped, timeout=timeout)
        data = reply_json(response) if response.status_code < 400 else {}
    except (httpx.HTTPError, ValueError):
        return []
    finally:
        if own:
            client.close()
    items = data.get("data") if isinstance(data, dict) else None
    return [
        item["id"]
        for item in stated_list(items)
        if isinstance(item, dict)
        and isinstance(item.get("id"), str)
        and item["id"].startswith("private/")
    ]


def offered(model_id: str, ids: Iterable[str]) -> bool | None:
    """Whether the relay's list (`fetch_private_ids`) still has `model_id`:
    nano-gpt retires Private Mode models (private/glm-5-3-flash, Oct 2026).
    None when the list is empty, which is a list that couldn't be read."""
    ids = list(ids)
    if not ids:
        return None
    key = _key(model_id)
    return any(_key(i) == key for i in ids)


def encrypted_counterpart(model_id: str, ids) -> str | None:
    """The private/ model that is this TEE/ model end-to-end encrypted, if any."""
    return _twin(model_id, ids, "private") if _kind(model_id) == "TEE" else None


def private_alternatives(model_id: str, ids) -> list[str]:
    """The other TEE and end-to-end encrypted versions of the same model on
    its endpoint: what a private model can move to when its one host is slow
    (Help → Model trouble). The encrypted twin first."""
    if not _kind(model_id):
        return []
    endpoint, key = split_model(model_id)[0], _key(model_id)
    same = [
        i
        for i in ids
        if i != model_id and _kind(i) and _key(i) == key and split_model(i)[0] == endpoint
    ]
    return sorted(dict.fromkeys(same), key=lambda i: (_kind(i) != "private", i))


def privacy_label(model_id: str) -> tuple[str, str]:
    """(short label, explanation) for a model's privacy judged by its id
    alone, or ("", ""). The app labels a model on its endpoint
    (providers/privacy.py `Privacy.label`)."""
    return privacy_at(model_id).label()
