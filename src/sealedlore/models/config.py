"""App-level config (config.json): providers, API keys, app defaults. See §1, §5.1, §6.2, §7.

Plaintext JSON is intentional per the hard constraints — no keyring, no
encryption at this stage. HTTPS is still required for real endpoints; plain
http is allowed only on loopback, since the embeddings endpoint may be a
local server (§7).
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from ipaddress import ip_address, ip_network
from typing import Any, Literal, NamedTuple
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from sealedlore.models.generation import GenerationParams, ReasoningLevel
from sealedlore.models.private import PrivateKeep
from sealedlore.models.prompt_edit import PromptEdit
from sealedlore.models.route import ModelRoute

DEFAULT_BASE_URL = "https://nano-gpt.com/api/v1"
# The storyteller a new setup starts with (Settings → Models, and the CLI's
# configure): it measured best on price for quality. The same id works on
# nano-gpt and OpenRouter.
DEFAULT_STORY_MODEL = "anthropic/claude-sonnet-4.6"

# The models a new setup on NanoGPT starts with for the small calls made on
# every turn, and what Settings → Models → Use recommended models fills in.
# Left blank, each of these falls back to the story model, which is the most
# expensive place to run a read of a few hundred tokens. The ids are
# NanoGPT's: on any other endpoint the fields stay blank.
RECOMMENDED_HOST = "nano-gpt.com"
RECOMMENDED_MODELS: dict[str, str] = {
    # The scene read is as good as the reasoning behind it: of the models
    # tried on judged reads, only those that reason kept the roster right
    # when someone came or went, and this one was the best of them that the
    # subscription includes (re-checked Oct 2026).
    "scene_model": "z-ai/glm-5.3",
    # The plot's director, which runs before the turn (the author's choice,
    # Oct 17 2026): re-measured, the models tried came out within a few wrong
    # answers of each other, and this one is included in the subscription and
    # waits ~2.5s. The plot's clock read runs on the scene model.
    "plot_model": "deepseek/deepseek-v4.1-flash",
    "lore_model": "deepseek/deepseek-v4.1-flash",
}


class RecommendedModel(BaseModel):
    """One model offered beside a field, with what it is good and bad at."""

    model_config = ConfigDict(frozen=True)

    id: str
    label: str
    note: str
    # Shown after the label in brackets: "default", "recommended", "premium".
    tag: str = ""


# The image models offered under Recommended beside a field (Settings →
# Images, the portraits dialog), the default first. Measured in
# SealedLoreDocs design/images.md and design/map.md (Oct 15 2026).
RECOMMENDED_IMAGE_MODELS: dict[str, tuple[RecommendedModel, ...]] = {
    "portrait_model": (
        # Six characters (three Doomsville, AfterDark's Suzuka, Brasshaven's
        # automaton, the Silverwood's dwarf), two blind Claude judges
        # (SealedLoreDocs design/images.md, Oct 18 2026): FLUX.3 Klein ahead
        # of FLUX.2 klein 9B on five of six. The author: FLUX.3 Klein (not its
        # Base, made for another purpose) the default, Seedream 5.0 Pro the
        # best. Each id is the model's own: a picture sent goes to its edit
        # version (engine/image_variants.py).
        RecommendedModel(
            id="blackforestlabs/flux-3/klein/text-to-image",
            tag="default",
            label="FLUX.3 Klein",
            note="Ahead of FLUX.2 klein on five of six characters for both blind judges, at "
            "about $0.009 a portrait and in 4-7 seconds. Square portraits. Takes up to ten "
            "pictures (its edit version is sent for you when one goes).",
        ),
        RecommendedModel(
            id="bytedance/seedream-v5.0-pro",
            tag="best",
            label="Seedream 5.0 Pro",
            note="The best pictures of those offered, tall portraits and up to ten pictures "
            "(its edit version is sent for you when one goes), at about $0.09 a portrait "
            "($0.045 at 1k): ten times FLUX.3 Klein.",
        ),
        RecommendedModel(
            id="flux-2-klein-9b",
            label="FLUX.2 klein 9B",
            note="The earlier default: tall portraits at about $0.01, but last on five of six "
            "characters against FLUX.3 Klein (people looked older than their cards).",
        ),
        RecommendedModel(
            id="z-image-turbo",
            label="Z Image Turbo",
            note="As good or better for a single portrait (about $0.012), but it can't be "
            "given reference pictures, so it can't keep a character the same from one "
            "picture to the next.",
        ),
        RecommendedModel(
            id="recraft-ai/recraft-v4.1-flash/text-to-image",
            label="Recraft V4.1 Flash",
            note="The most striking portraits of those tried, with cinematic light, at about "
            "$0.008 a portrait. Like Z Image Turbo it can't be given reference pictures, so "
            "it can't keep a character the same from one picture to the next.",
        ),
        RecommendedModel(
            id="bytedance/seedream-v5.0-flash",
            label="Seedream 5.0 Flash",
            note="Very finished portraits and up to ten reference pictures, at about $0.027 a "
            "portrait: between FLUX.3 Klein and Seedream 5.0 Pro.",
        ),
    ),
    # Editing a card's picture (Edit…): given John's portrait and a scar,
    # twenty years older and a suit at dinner. Picked in the Edit dialog;
    # the card's own model is used when it can take the picture.
    "picture_edit": (
        # John's portrait with a scar, twenty years older, a suit at dinner:
        # two blind judges ranked FLUX.3 Klein Edit first on all three, and
        # FLUX.2 klein last (it changed his face twice); Oct 18 2026.
        RecommendedModel(
            id="blackforestlabs/flux-3/klein/text-to-image",
            label="FLUX.3 Klein",
            tag="default",
            note="Its edit version (sent for you, since the picture goes) was first on all "
            "three edits tried (a scar, twenty years older, a suit at dinner) for both blind "
            "judges, keeping the face and everything else, at about $0.009.",
        ),
        RecommendedModel(
            id="bytedance/seedream-v5.0-pro",
            label="Seedream 5.0 Pro",
            tag="best",
            note="The best pictures of those offered, at about $0.09 (its edit version is sent "
            "for you); not measured on these three edits.",
        ),
        RecommendedModel(
            id="qwen-image",
            label="Qwen Image",
            note="Made all three and kept the face, about $0.03 (free within a NanoGPT "
            "subscription's daily allowance); the suit came out as a wider shot.",
        ),
        RecommendedModel(
            id="bytedance/seedream-v5.0-flash",
            label="Seedream 5.0 Flash",
            note="Made all three, the subtlest scar and the most finished suit, about $0.027 "
            "(its edit version, sent for you).",
        ),
        RecommendedModel(
            id="flux-2-klein-9b",
            label="FLUX.2 klein 9B",
            note="The earlier default, about $0.016 with the picture: made the changes, but "
            "changed John's face on two of three against FLUX.3 Klein.",
        ),
    ),
}


# The text models offered under Recommended beside Settings → Models' fields,
# from what was measured on blind-judged replays and live play (re-measured
# for every role on Oct 17 2026). Each note says roughly what was found and
# why the model is offered. DEFAULT_STORY_MODEL and RECOMMENDED_MODELS come
# first.
RECOMMENDED_TEXT_MODELS: dict[str, tuple[RecommendedModel, ...]] = {
    "story": (
        RecommendedModel(
            id=DEFAULT_STORY_MODEL,
            label="Claude Sonnet 4.6",
            tag="default",
            note="Best on price for quality: 2-3¢ a turn on a long story with a warm cache. "
            "It keeps the rules (no held character written and no shortcut in 128 judged "
            "passages), and made a few errors fewer than Opus over whole stories. Third of five "
            "storytellers ranked blind: over many turns it lets a scene stall more than Opus "
            "5.5 or GLM 5.3, and on a long story it repeats its own habits more. The quickest "
            "to start writing, under a second.",
        ),
        RecommendedModel(
            id="anthropic/claude-opus-5.5",
            label="Claude Opus 5.5",
            tag="premium",
            note="The best storyteller of five ranked blind, with the fewest faults, and the "
            "better writer on every blind judge, Claude and not: preferred in about 9 "
            "turns of 10 by the Claude judges and more often than not by DeepSeek, with more "
            "specific detail and fuller answers. About 2.4 times Sonnet's cost (~5¢ a turn "
            "on a long story), longer passages, and no fewer errors over whole stories. It "
            "counts about half as many tokens again as the app estimates.",
        ),
        RecommendedModel(
            id="z-ai/glm-5.3",
            label="GLM 5.3",
            note="Second of five storytellers ranked blind, behind Opus 5.5 and level with "
            "Sonnet 4.6 turn by turn, ahead of it over many turns (a non-Claude judge put it "
            "first), at about a quarter of Sonnet's cost and included in a NanoGPT "
            "subscription. Now and then a slip in where people are, and twice in its test "
            "runs text that wasn't the story. Sent its lowest reasoning level.",
        ),
    ),
    # A character played by their own model (the trial; Played by on their
    # card). Measured on 28 replayed rounds with leading questions, two blind
    # judges (SealedLoreDocs design/own-models.md, Nov 18 2026).
    "character": (
        RecommendedModel(
            id="anthropic/claude-opus-5.5",
            label="Claude Opus 5.5",
            tag="recommended",
            note="Plays a character best on both blind judges: in their own voice, at the "
            "length asked, with the fewest rules broken, and the only model tried that doesn't "
            "invent what it said or did when a question takes it for granted. Passages written "
            "from its answers came first most often. About 2¢ a round on a short story, 9¢ on "
            "a long one, about 4s.",
        ),
        RecommendedModel(
            id="moonshotai/kimi-k3",
            label="Kimi K3",
            note="Second on both judges, but it invents what it said when asked a leading "
            "question, as most models do. Under 1¢ a round; about 6s.",
        ),
        RecommendedModel(
            id="z-ai/glm-5.3",
            label="GLM 5.3",
            note="Close behind Kimi K3 and about twice as quick (3s), included in a NanoGPT "
            "subscription. Given its own wording of the question it answers, which halved its "
            "inventions under leading questions.",
        ),
        RecommendedModel(
            id="deepseek/deepseek-v4.1-flash",
            label="DeepSeek V4.1 Flash",
            tag="budget",
            note="Third or fourth on quality and the cleanest answers after Opus, at about a "
            "hundredth of its cost (0.02-0.06¢ an answer) and the quickest to start (about 1s). "
            "Every instruction tried on top made it worse, so it keeps SealedLore's wording.",
        ),
    ),
    "scene_model": (
        RecommendedModel(
            id=RECOMMENDED_MODELS["scene_model"],
            label="GLM 5.3",
            tag="recommended",
            note="A scene read needs a model that reasons: 89 of 94 rosters right and 31-32 of "
            "36 comings and goings on judged reads, where models that don't reason got 72-78. "
            "About 8s after the passage, now and then 40s; included in a NanoGPT subscription.",
        ),
        RecommendedModel(
            id="moonshotai/kimi-k3",
            label="Kimi K3",
            tag="premium",
            note="As accurate as GLM 5.3 (88 of 94, 32 of 36) and steadier (rarely over 17s), "
            "but outside the subscription: about 0.3¢ a read.",
        ),
        RecommendedModel(
            id="deepseek/deepseek-v4-pro:thinking",
            label="DeepSeek V4 Pro, thinking",
            note="As accurate as GLM 5.3 when it thinks, at two to three times the wait.",
        ),
    ),
    "plot_model": (
        RecommendedModel(
            id=RECOMMENDED_MODELS["plot_model"],
            label="DeepSeek V4.1 Flash",
            tag="recommended",
            note="As sound a director as any tried: on 69 logged plot questions asked twice, "
            "both blind judges found 3 wrong answers in 138, about 2.5s before the turn, and "
            "included in a NanoGPT subscription.",
        ),
        RecommendedModel(
            id="mistralai/mistral-medium-3.1",
            label="Mistral Medium 3.1",
            note="As sound (6 wrong answers in 138) and the quickest, about 1s before the "
            "turn, but priced per call: about 0.05¢.",
        ),
        RecommendedModel(
            id="z-ai/glm-5.3",
            label="GLM 5.3",
            note="As sound (3 wrong in 138) and included in the subscription, but about 6s "
            "before the turn; it used to begin events too readily and now does so less.",
        ),
    ),
    "lore_model": (
        RecommendedModel(
            id=RECOMMENDED_MODELS["lore_model"],
            label="DeepSeek V4.1 Flash",
            tag="recommended",
            note="Picks the lore each turn needs, after the passage: with 100 lore entries it "
            "cut contradictions of the lore from about 10 in 32 passages to a few, tied with "
            "nano-gpt's Jev, and it is included in a NanoGPT subscription.",
        ),
        RecommendedModel(
            id="mistralai/mistral-medium-3.5",
            label="Mistral Medium 3.5",
            tag="premium",
            note="Ranked first most often in live play (13-15 times of 32 against DeepSeek's "
            "7-9), with the fewest contradictions of the lore, but outside the subscription.",
        ),
    ),
    # The public record (engine/public_record.py): five keepers compared on two
    # scripted stories, blind judges (SealedLoreDocs design/own-models.md).
    "record_model": (
        RecommendedModel(
            id="z-ai/glm-5.3",
            label="GLM 5.3",
            tag="recommended",
            note="Kept the most complete record of five compared on two long stories: every "
            "public event a returning character should know, on both, with a few small errors. "
            "Included in a NanoGPT subscription, and the scene model too, so leaving this blank "
            "uses it.",
        ),
        RecommendedModel(
            id="anthropic/claude-opus-5.5",
            label="Claude Opus 5.5",
            tag="premium",
            note="The cleanest record (nothing wrong, nothing private let in) but less complete, "
            "and about 4¢ a passage, some 30 times the cost.",
        ),
    ),
}


def recommended_model(role: str, model: str) -> RecommendedModel | None:
    """The recommendation for `model` in a role (a Config field name, or
    "story"), or None if it isn't one."""
    choices = RECOMMENDED_IMAGE_MODELS.get(role) or RECOMMENDED_TEXT_MODELS.get(role, ())
    return next((r for r in choices if r.id == model), None)


def on_nanogpt(base_url: str) -> bool:
    """The endpoint is NanoGPT's (whose model ids and routes these are)."""
    return _under(host_of(base_url), RECOMMENDED_HOST)


def recommended_models(base_url: str, api: str = "auto") -> dict[str, str]:
    """The recommended model for each of the small calls on this endpoint:
    `Config` field name → model id, the endpoint's own service's
    (`SERVICE_MODELS`). Empty for an endpoint whose ids we don't know."""
    service = endpoint_service(base_url, api)
    if service == "nanogpt":
        return dict(RECOMMENDED_MODELS)
    models = SERVICE_MODELS.get(service, {})
    return {field: model for field, model in models.items() if field != "model"}


def recommended_side_ids() -> set[str]:
    """Every service's recommended model for the small calls."""
    found = set(RECOMMENDED_MODELS.values())
    for service, models in SERVICE_MODELS.items():
        if service != "nanogpt":
            found |= {model for field, model in models.items() if field != "model"}
    return found


def recommended_story_model(base_url: str, api: str = "auto") -> str:
    """The story model a new setup on this endpoint starts with: its
    service's (`SERVICE_MODELS`), else Claude Sonnet 4.6 (the same id on
    NanoGPT and OpenRouter)."""
    return SERVICE_MODELS.get(endpoint_service(base_url, api), {}).get("model", DEFAULT_STORY_MODEL)


CacheControlMode = Literal["auto", "on", "off"]
CastLimit = Literal["share", "tokens"]
LoreLimit = Literal["share", "tokens"]
CacheTtl = Literal["5m", "1h"]
SceneLedger = Literal["every_turn", "manual"]
LoreSelector = Literal["picker", "jev", "similarity"]
# How much the world designer puts in each region of open country
# (engine/regions.py OPEN_COUNTRY): Settings → Models → Open country.

# Where plain http may go (the author, Nov 4 2026: a local server on another
# machine at home, Ollama or LM Studio, must work): this computer, the
# private networks, link-local addresses and mDNS's .local names. Never
# .onion going out: the phones' onion is inbound only.
_LOCAL_NETWORKS = tuple(
    ip_network(network)
    for network in (
        "127.0.0.0/8",
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "169.254.0.0/16",
        "::1/128",
        "fc00::/7",
        "fe80::/10",
    )
)
# A host name as DNS writes it: letters, digits, hyphens (and underscores),
# dot-separated.
_DNS_NAME = re.compile(r"[a-z0-9_-]+(\.[a-z0-9_-]+)*")


def _address_as_a_name(host: str) -> bool:
    """`host` is an address with a dot after it ("192.168.1.50.", "127.0.0.1."):
    the resolver doesn't read that as the address (glibc's AI_NUMERICHOST
    refuses it), so it is a name, which DNS resolves wherever it likes. (DA
    Vibe Manager's netpolicy, Nov 2026.)"""
    if not host.endswith("."):
        return False
    try:
        ip_address(host.rstrip("."))
    except ValueError:
        return False
    return True


def is_local_host(host: str) -> bool:
    """`host` is this computer or on the local network (by its address, or a
    .local or .localhost name: nothing is looked up)."""
    host = host.strip().lower()
    if _address_as_a_name(host):
        return False
    host = host.rstrip(".")
    if host == "localhost" or host.endswith((".localhost", ".local")):
        # Only a name a resolver reads as written: "%", "/" and the like in a
        # name could reach DNS as something else.
        return bool(_DNS_NAME.fullmatch(host))
    try:
        # Whole: an IPv6 zone id ("fe80::1%eth0") is part of the address, and
        # anything else after a "%" ("192.168.1.1%.example.com") makes it a
        # name, which DNS would resolve to wherever it likes.
        address = ip_address(host)
    except ValueError:
        return False
    mapped = getattr(address, "ipv4_mapped", None)
    if mapped is not None:
        address = mapped
    return any(address in network for network in _LOCAL_NETWORKS)


def is_loopback_host(host: str) -> bool:
    """`host` is this computer itself (127.0.0.0/8, ::1, a localhost name):
    what goes there over plain http never leaves it. Any other local host is
    taken for another machine (nothing is looked up), and plain http to it
    can be read by anyone on the network between, a café's or a hotel's
    Wi-Fi included."""
    host = host.strip().lower()
    if _address_as_a_name(host):
        return False
    host = host.rstrip(".")
    if host == "localhost" or host.endswith(".localhost"):
        return is_local_host(host)
    try:
        address = ip_address(host)
    except ValueError:
        return False
    mapped = getattr(address, "ipv4_mapped", None)
    return (mapped or address).is_loopback


def in_the_clear(url: str) -> bool:
    """`url` is plain http to another machine on the local network: allowed
    (`require_https`), but anyone on that network can read what goes, a
    café's or a hotel's Wi-Fi included. To this computer it never leaves."""
    try:
        parsed = urlparse(str(url or "").strip())
        host = parsed.hostname or ""
    except ValueError:
        return False
    return parsed.scheme.lower() == "http" and is_local_host(host) and not is_loopback_host(host)


# Everything of a text up to its last "@" before a query or a fragment, the
# scheme and "//" aside: where an address that can't be read as one may have
# a user name and password.
_UP_TO_AT = re.compile(r"^((?:[^:/?#]+:)?//)?[^?#]*@")
# The user name and password of an address anywhere in a text.
_USERINFO = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*://)[^\s/?#]*@")


def shown(url: str) -> str:
    """`url` as it may be shown, logged or printed: without the user name and
    password an address may carry (https://alice:secret@host/v1 becomes
    https://…@host/v1). For any text, and never raising: one that can't be
    read as an address (half typed, no scheme, a port that isn't a number)
    says nothing certain of where its host begins, so everything up to its
    last "@" goes. (DA Assistant's netguard.shown, Nov 2026.)"""
    text = str(url or "")
    try:
        parsed = urlparse(text)
        _ = parsed.port  # raises on a port that isn't a number
    except ValueError:
        parsed = None
    if parsed is None or not parsed.netloc:
        return _UP_TO_AT.sub(r"\1…@", text, count=1)
    if "@" not in parsed.netloc:
        return text
    return parsed._replace(netloc="…@" + parsed.netloc.rsplit("@", 1)[1]).geturl()


def without_password(url: str) -> str:
    """`url` with the user name and password written into it taken out, as
    `shown` does but leaving an address where they were: what config.json
    keeps of an address whose password is in the keychain
    (storage/repository.py). Text with neither comes back as it is.
    (DA Assistant's netguard.without_password, Nov 2026.)"""
    text = str(url or "")
    if "@" not in text:
        return text
    try:
        parsed = urlparse(text)
        _ = parsed.port  # raises on a port that isn't a number
    except ValueError:
        parsed = None
    if parsed is None or not parsed.netloc:
        return _UP_TO_AT.sub(r"\1", text, count=1)
    if "@" not in parsed.netloc:
        return text
    return parsed._replace(netloc=parsed.netloc.rsplit("@", 1)[1]).geturl()


def credentials(url: str) -> str:
    """The user name and password written into `url`, as written ("" for
    none): sent with every request to it, as Basic credentials, as secret as
    a key. A text that can't be read as an address comes back whole, to be
    compared as it is."""
    text = str(url or "").strip()
    if "@" not in text:
        return ""
    try:
        netloc = urlparse(text).netloc
    except ValueError:
        return text
    return netloc.rpartition("@")[0]


# What no API key has in it, and no HTTP header can carry: whitespace (a line
# break, a space), control characters, a backslash.
_NOT_IN_A_KEY = re.compile(r"[\\\s\x00-\x1f\x7f]")


def key_problem(key: str, whose: str = "this endpoint") -> str | None:
    """Why `key` can't be sent as an API key, or None. One pasted with a line
    break, a zero-width space from a web page or another character beyond
    ASCII was refused by httpx's h11 in words that quoted the header whole,
    key and all, and those were shown. This says what is wrong, and nothing
    of the key. (DA Assistant's netguard.key_problem, Nov 2026.)"""
    if key and (not key.isascii() or _NOT_IN_A_KEY.search(key)):
        return (
            f"The API key for {whose} has a space, a line break or another character no API "
            "key has in it, picked up where it was copied from, perhaps: enter it again in "
            "Settings."
        )
    return None


def addresses_shown(text: str) -> str:
    """`text` with every address in it shown as `shown` shows one: for an
    error that quotes a request's URL, httpx's own included."""
    return _USERINFO.sub(r"\1…@", str(text))


# What no address has in it, and Python's parser and httpx's may read apart:
# whitespace, control characters, a backslash (DA Assistant's netguard.UNSAFE).
_NOT_IN_AN_ADDRESS = re.compile(r"[\\\s\x00-\x1f\x7f]")


def _address_problem(text: str) -> str | None:
    """Why `text` (stripped) can't be read as one address, whatever its
    scheme, or None: a character no address has, a port no address can
    have, or a "%" escape in its host, which a parser may decode into
    another name ("nano%2dgpt.com"). Only an IPv6 address has a "%" of its
    own, its zone ("[fe80::1%25eth0]"). (DA Assistant's and DA Media
    Browser's netguard, Nov 2026.)"""
    if _NOT_IN_AN_ADDRESS.search(text):
        return (
            f"{shown(text)!r} isn't a web address: an address has no spaces, backslashes or "
            "control characters in it"
        )
    try:
        parsed = urlparse(text)
        host = parsed.hostname or ""
        _ = parsed.port  # raises on a port no address can have
    except ValueError:  # "https://[fd00::5", half typed; a port past 65535
        return f"{shown(text)!r} isn't a web address (check its host and port)"
    if parsed.netloc and not host:
        return f"{shown(text)!r} isn't a web address: it names no host"
    if "%" in host and ":" not in host.split("%", 1)[0]:
        return f"{shown(text)!r} isn't a web address: a host has no % escapes in it"
    if ascii_host(host) is None:
        return (
            f"{shown(text)!r} isn't a web address: its host has a character in it that no "
            "host name has"
        )
    return None


def ascii_host(host: str) -> str | None:
    """`host` as a request goes to it, or None when none can: httpx turns one
    written beyond ASCII into its ASCII form on the way, and reads the full
    stop a Chinese or Japanese keyboard types ("。", "．", "｡") as the dot it
    stands for. Whose host an address names is judged by this and never by
    how it was typed: "inference。tinfoil.sh" was taken for nobody's, and the
    key and the text then went to Tinfoil's own host, unsealed."""
    if host.isascii():
        return host
    import httpx  # only for such a host: the models import no client

    try:
        return httpx.URL(f"https://{host}").raw_host.decode("ascii")
    except (httpx.InvalidURL, ValueError):
        return None


def require_https(url: str) -> str:
    """`url` when it is https, or http to this computer or the local network;
    refused in words a person can act on otherwise (the address as `shown`:
    never a password typed into it)."""
    if not url.strip():
        raise ValueError("needs an address (https://…)")
    problem = _address_problem(url.strip())
    if problem:
        raise ValueError(problem)
    parsed = urlparse(url.strip())
    if parsed.scheme == "https" and parsed.hostname:
        return url
    if parsed.scheme == "http" and is_local_host(parsed.hostname or ""):
        return url
    if not parsed.scheme or not parsed.netloc:
        raise ValueError(f"{shown(url)!r} needs to begin with https://")
    if (parsed.hostname or "") in ("0.0.0.0", "::"):
        # The address a server listens on (Ollama prints it), not one to
        # reach it at.
        raise ValueError(
            f"{shown(url)!r} is the address a server listens on, not one to reach it at: use "
            "127.0.0.1 for this computer, or the server's own address on your network"
        )
    raise ValueError(
        f"must use https: {shown(url)!r} isn't (plain http is allowed only for a server on "
        "this computer or your local network)"
    )


def _same_host(first: str, second: str) -> bool:
    a, b = urlparse(first), urlparse(second)
    return (a.scheme, (a.hostname or "").lower(), a.port) == (
        b.scheme,
        (b.hostname or "").lower(),
        b.port,
    )


_DEFAULT_PORTS = {"https": 443, "http": 80}


def key_origin(url: str) -> str:
    """Where a key typed beside `url` is for: its scheme, host and port
    ("https://nano-gpt.com", "http://192.168.1.10:11434"), a port the
    scheme's own left out, never a password written into it. "" for an
    address that names no host."""
    try:
        parsed = urlparse(without_password(str(url or "").strip()))
        host = (parsed.hostname or "").lower()
        port = parsed.port
    except ValueError:
        return ""
    if not parsed.scheme or not host:
        return ""
    if ":" in host:
        host = f"[{host}]"
    scheme = parsed.scheme.lower()
    if port is not None and port != _DEFAULT_PORTS.get(scheme):
        host = f"{host}:{port}"
    return f"{scheme}://{host}"


# What an endpoint has for an address when the one in config.json couldn't be
# read (storage/repository.py `_drop`): a name nothing can ever have
# (RFC 6761). Not the field's own default, NanoGPT's or the chat endpoint's,
# which would have been sent the key, and what is written, in its place.
UNREAD_ADDRESS = "https://address-needed.invalid"
# Where the key beside it was saved for, when that can't be told either.
UNREAD_PLACE = "an address that couldn't be read"


def address_unread(url: str) -> bool:
    """Whether `url` stands in for an address that couldn't be read."""
    return key_origin(url) == UNREAD_ADDRESS


def key_withheld(
    key: str, saved_for: str, address: str, whose: str, clear_for: str | None = ""
) -> str | None:
    """Why `key` isn't sent to `address`, or None when it may be: a key goes
    only to the place it was saved for (`saved_for`, a `key_origin`), so one
    never follows an address edited to another host, by hand in config.json
    or in Settings with No to "Use the saved key with …?". An unrecorded
    place ("", a key not saved yet) holds nothing back. And a key, or a
    password written into the address, that would go over plain http to
    another machine (`in_the_clear`) goes only once that place was confirmed
    (`clear_for`, a `key_origin`: Settings' Yes, or the key typed beside the
    address in `sealedlore configure`): nothing is taken as confirmed, a key
    already going there before this was asked included (the author, Nov 14
    2026). `clear_for` None: that isn't asked (what Settings asks about).
    With a key or none, nothing goes where the address couldn't be read.
    Never the key itself in the words. (The DA apps' design, Nov 2026.)"""
    now = key_origin(address)
    if address_unread(address):
        return (
            f"The address for {whose} couldn't be read from the settings, so nothing is sent "
            "for it: enter it again in Settings."
        )
    if key and saved_for and now != saved_for:
        return (
            f"The key for {whose} was saved for {saved_for}, and its address is now "
            f"{now or shown(address)}, so the key isn't sent there. To send it there, open "
            "Settings, Save, and answer Yes to using the saved key there; or enter the key for "
            "that address (`sealedlore configure --api-key …` from the command line)."
        )
    password = credentials(address)
    if clear_for is None or not (key or password) or not in_the_clear(address):
        return None
    if now == clear_for:
        return None
    what = f"The key for {whose}" if key else f"The password in the address for {whose}"
    return (
        f"{what} would go over plain http, unencrypted, to {now}, another machine on your "
        "network, where anyone on the network can read it, so it isn't sent until you "
        "confirm that once: in Settings → Endpoints, under Keys held back, Confirm…; or "
        "use the server's https:// address. From the command line, give the key again "
        "(`sealedlore configure --base-url … --api-key …`)."
    )


# The protocol the chat endpoint speaks: OpenAI's /chat/completions (NanoGPT,
# OpenRouter, Chutes, a local server), Anthropic's own Messages API
# (providers/anthropic.py; Chutes' claude.chutes.ai speaks it too), or
# Tinfoil's, whose every request is sealed on this computer
# (providers/tinfoil_direct.py). "auto" reads it from the host (`chat_api`).
# Chutes' end-to-end encryption isn't a protocol an endpoint speaks: a Chutes
# endpoint offers all of Chutes' models, and its -TEE ones are sealed by their
# own client whatever it speaks (`chutes_tee`, providers/chutes_provider.py).
ChatApi = Literal["auto", "openai", "anthropic", "tinfoil"]
# The end-to-end encrypted protocols: an endpoint speaking one seals every
# request (`sealed_service`).
SEALED_APIS = frozenset({"tinfoil"})
# What Settings → Endpoints → Speaks offers: only protocols with a client.
CHAT_API_LABELS: dict[str, str] = {
    "auto": "From the address",
    "openai": "OpenAI-compatible",
    "anthropic": "Anthropic",
    "tinfoil": "Tinfoil, end-to-end encrypted",
}
# What this branch's first build saved for a Chutes endpoint, before Chutes
# was an ordinary endpoint too (Nov 15 2026; never released): read as
# "openai" at Chutes' OpenAI-compatible address (`ProviderConfig._settle_chutes`).
_OLD_CHUTES_API = "chutes-e2ee"
ANTHROPIC_HOST = "api.anthropic.com"
# Tinfoil's own API (providers/tinfoil_direct.py).
TINFOIL_BASE_URL = "https://inference.tinfoil.sh/v1"
# Kitani: an OpenAI-compatible API whose free tier (an account with a verified
# email, no card) offers four Qwen models, 32,768 input and 4,096 output tokens
# a request, 200 requests a day, 400 through SealedLore's referral link (Kitani,
# Dec 2026). Not private: its models run on Bittensor miners who can read what
# they serve, and free requests are checked by OpenAI's moderation first.
KITANI_BASE_URL = "https://api.kitani.ai/v1"
# Kitani's free models a new setup there starts with (SERVICE_MODELS), measured
# on NanoGPT's copies of them at a 28k budget (Dec 10 2026, SealedLoreDocs
# design/kitani.md). Of the four free ones, Qwen4 35B A3B Uncensored wrote the
# best passages on both blind judges, twice (still well behind GLM 5.3: about
# twice its faults), and read scenes about as well as the plain one (79 and 80
# rosters of 94, against GLM 5.3's 89), where models that don't reason land.
# The plain Qwen4 35B A3B directs a plot as well as DeepSeek V4.1 Flash (63 of
# 66 agreeing with the reference), and is a quarter of the price when paid for.
KITANI_STORY_MODEL = "qwen/qwen4-35b-a3b-uncensored"
KITANI_SMALL_MODEL = "qwen/qwen4-35b-a3b"
# A story's context budget that keeps every request under the free tier's
# 32,768 input tokens, with room for the turn and Kitani's own count.
KITANI_FREE_BUDGET = 28_000
# Chutes: its OpenAI-compatible API, its own open-source proxy speaking
# Anthropic's Messages API (github.com/chutesai/claude-proxy, which hands each
# request on to the OpenAI-compatible one), and the API its end-to-end
# encryption goes through (providers/chutes_provider.py).
CHUTES_BASE_URL = "https://llm.chutes.ai/v1"
CHUTES_ANTHROPIC_URL = "https://claude.chutes.ai"
CHUTES_E2EE_ORIGIN = "https://api.chutes.ai"
# Chutes' own hosts, a fixed list: a Chutes key saved for one of them goes to
# the endpoint's own address for Chutes' ordinary models and to
# CHUTES_E2EE_ORIGIN for its -TEE ones, over https, and nowhere else. The one
# stated exception to "a key goes only to the origin it was entered for"
# (providers/chutes_provider.py `ChutesE2EEProvider._key`), as NanoGPT's key
# from the environment is bound to NanoGPT's own origin.
CHUTES_KEY_ORIGINS = frozenset(
    {"https://llm.chutes.ai", "https://api.chutes.ai", "https://claude.chutes.ai"}
)
# Chutes' domains: a model on a host under one is judged by Chutes' rule
# (`chutes_tee`).
CHUTES_DOMAINS = ("chutes.ai", "chutes.dev")
# The hosts whose chat endpoints take only end-to-end encrypted requests, by
# domain (any host under it), and the protocol each speaks: Tinfoil's
# inference.tinfoil.sh and its routers. Read from the address whatever `api`
# says (`sealed_service`): a plain request to one would carry the text in the
# clear.
SEALED_HOSTS: dict[str, str] = {
    "tinfoil.sh": "tinfoil",
}
_CHAT_HOSTS = {ANTHROPIC_HOST: "anthropic", "claude.chutes.ai": "anthropic"}


def host_of(base_url: str) -> str:
    """An address's host as a request would reach it: lowercase, in ASCII
    (`ascii_host`), a trailing dot gone ("inference.tinfoil.sh." is the same
    machine)."""
    try:
        host = (urlparse(str(base_url or "").strip()).hostname or "").lower()
    except ValueError:
        return ""
    return (ascii_host(host) or host).rstrip(".")


def _under(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def sealed_service(base_url: str, api: str = "auto") -> str:
    """The end-to-end encrypted protocol an endpoint must be spoken in
    ("tinfoil"), or "": the one `api` names, else the one its host is known
    for, whatever `api` says. When in doubt, sealed: an endpoint set to
    "openai" on Tinfoil's host is still Tinfoil's."""
    if api in SEALED_APIS:
        return api
    host = host_of(base_url)
    for domain, name in SEALED_HOSTS.items():
        if _under(host, domain):
            return name
    return ""


def on_chutes(base_url: str) -> bool:
    """Whether `base_url` is one of Chutes' hosts (chutes.ai, chutes.dev and
    any host under them; a trailing dot is the same machine)."""
    host = host_of(base_url)
    return any(_under(host, domain) for domain in CHUTES_DOMAINS)


def is_tee_id(model: str) -> bool:
    """Whether a model id names one of Chutes' TEE models: it ends "-TEE",
    in any case, whatever stray spaces, less a ":variant" after it
    ("Qwen/Qwen3-32B-TEE:THINKING"). Read generously, every ":" taken as
    where a variant might begin: a TEE model judged ordinary would be sent
    in the clear. The endpoint's name, if the reference names one, is not
    the id."""
    bare = split_model(str(model or ""))[1].strip()
    pieces = [bare]
    pieces += [bare[:at] for at, char in enumerate(bare) if char == ":"]
    return any(piece.strip().upper().endswith("-TEE") for piece in pieces)


def chutes_tee(model: str, base_url: str) -> bool:
    """Whether `model` on the endpoint at `base_url` is one of Chutes' TEE
    models (`is_tee_id` on one of Chutes' hosts, `on_chutes`): always sent
    end-to-end encrypted to an attested Chutes instance
    (providers/chutes_provider.py), never in the clear, whatever the
    endpoint speaks. Chutes lists exactly these as confidential compute (11
    of its 19 models, Nov 15 2026); its other models are ordinary."""
    return on_chutes(base_url) and is_tee_id(model)


# The models a new setup on each service starts with, for the story and the
# small calls (`recommended_models`, `recommended_story_model`): Settings, the
# CLI's configure and Settings → Models → Use recommended models. NanoGPT's are
# the measured ones above (it serves them all). Tinfoil's and Chutes' are their
# private models: on Tinfoil the same as NanoGPT's Private Mode (GLM 5.3 writes
# and reads the scene, DeepSeek V4.1 Flash runs the plot and the lore); Chutes
# serves no GLM 5.3 or V4.1 Flash in a TEE, so its nearest (GLM 5.2, which read
# scenes and plots about as well as GLM 5.3 when measured in Sept 2026, and
# DeepSeek V4 Flash). Kitani's: free models, measured (KITANI_STORY_MODEL).
SERVICE_MODELS: dict[str, dict[str, str]] = {
    "nanogpt": {"model": DEFAULT_STORY_MODEL, **RECOMMENDED_MODELS},
    "tinfoil": {
        "model": "glm-5-3",
        "scene_model": "glm-5-3",
        "plot_model": "deepseek-v4-1-flash",
        "lore_model": "deepseek-v4-1-flash",
    },
    "chutes": {
        "model": "zai-org/GLM-5.2-TEE",
        "scene_model": "zai-org/GLM-5.2-TEE",
        "plot_model": "deepseek-ai/DeepSeek-V4-Flash-0731-TEE",
        "lore_model": "deepseek-ai/DeepSeek-V4-Flash-0731-TEE",
    },
    "kitani": {
        "model": KITANI_STORY_MODEL,
        "scene_model": KITANI_STORY_MODEL,
        "plot_model": KITANI_SMALL_MODEL,
        "lore_model": KITANI_SMALL_MODEL,
    },
}
# How each is named to the author.
SERVICE_LABELS = {
    "nanogpt": "NanoGPT",
    "tinfoil": "Tinfoil",
    "chutes": "Chutes",
    "kitani": "Kitani",
}
KITANI_DOMAIN = "kitani.ai"


def endpoint_service(base_url: str, api: str = "auto") -> str:
    """Whose models an endpoint serves, for the ones a setup there starts
    with: "nanogpt", "tinfoil", "chutes", "kitani", or "" for any other."""
    if on_nanogpt(base_url):
        return "nanogpt"
    if sealed_service(base_url, api) == "tinfoil":
        return "tinfoil"
    if on_chutes(base_url):
        return "chutes"
    if _under(host_of(base_url), KITANI_DOMAIN):
        return "kitani"
    return ""


def chat_api(base_url: str, api: str = "auto") -> str:
    """The protocol a chat endpoint speaks: `api` unless "auto", otherwise
    a sealed service's for its host (`sealed_service`), Anthropic's for its
    own host and Chutes' proxy of it, and OpenAI's for anything else."""
    if api != "auto":
        return api
    sealed = sealed_service(base_url)
    if sealed:
        return sealed
    host = host_of(base_url)
    for known, name in _CHAT_HOSTS.items():
        if _under(host, known):
            return name
    return "openai"


# A model reference may name the endpoint it is reached through:
# "<endpoint name>::<model id>" (the author, Oct 2026: NanoGPT and Anthropic
# both serve Opus 5.5, and a key for each means a choice). A bare id means
# the default endpoint (`Config.active_provider_name`), so every config and
# story from before keeps working unchanged. Endpoint names may hold spaces;
# model ids hold "/", "." and ":" ("anthropic/claude-sonnet-4.6:thinking"),
# never two colons.
ENDPOINT_SEPARATOR = "::"


def split_model(ref: str) -> tuple[str | None, str]:
    """(the endpoint named, or None for the default; the bare model id)."""
    if ENDPOINT_SEPARATOR not in ref:
        return None, ref
    name, model = ref.split(ENDPOINT_SEPARATOR, 1)
    return name.strip() or None, model


def qualify(endpoint_name: str | None, model_id: str, default: str | None = None) -> str:
    """The reference for `model_id` on `endpoint_name`: bare when that is the
    default endpoint (or no endpoint), so a default endpoint's models read as
    they always did. A blank id stays blank."""
    if not model_id or endpoint_name is None or endpoint_name == default:
        return model_id
    return f"{endpoint_name}{ENDPOINT_SEPARATOR}{model_id}"


def recommended_reference(
    model_id: str, providers: Sequence[ProviderConfig], default: str | None
) -> str:
    """A recommended id (NanoGPT's, as the lists hold them) as a field should
    hold it: a Claude model on an endpoint speaking Anthropic's own API when
    there is one ("anthropic/claude-opus-5.5" → "Anthropic::claude-opus-5-5":
    the author's ruling, Claude through Anthropic), else on the NanoGPT
    endpoint, named when that isn't the default."""
    if model_id.startswith("anthropic/claude-"):
        direct = next((p for p in providers if p.speaks() == "anthropic"), None)
        if direct is not None:
            return qualify(direct.name, model_id.split("/", 1)[1].replace(".", "-"), default)
    nano = next((p for p in providers if on_nanogpt(p.base_url)), None)
    return qualify(nano.name, model_id, default) if nano is not None else model_id


def model_label(ref: str) -> str:
    """How a reference reads to the author: "claude-opus-5-5 · Anthropic"
    for a model on a named endpoint, the id alone on the default one."""
    name, model = split_model(ref)
    return f"{model} · {name}" if name else model


class ProviderConfig(BaseModel):
    # A URL assigned later (Settings, the CLI) is checked like one parsed.
    model_config = ConfigDict(validate_assignment=True)

    name: str
    base_url: str = DEFAULT_BASE_URL
    api_key: str = ""
    model: str = ""
    timeout_seconds: float = 300.0
    # Escape hatch for endpoint-specific request fields (e.g. OpenRouter's
    # {"usage": {"include": true}}); merged into the payload last.
    extra_body: dict[str, Any] = Field(default_factory=dict)
    # What the endpoint speaks (Settings → Endpoints → Speaks); "auto" reads
    # it from the address.
    api: ChatApi = "auto"
    # Where `api_key` was saved for (`key_origin`): it is sent nowhere else
    # (`sendable`). "" until a key is saved.
    key_saved_for: str = ""
    # The place its address names that the author said No to sending the
    # saved key to (`KeyMove.decline`): not asked about again at each Save,
    # and Settings says the key is held back there. "" when none.
    key_declined_for: str = ""
    # The place (a `key_origin`) confirmed for sending this key, and any
    # password in the address, over plain http to another machine on the
    # network (Settings' Confirm… or Yes; `sealedlore configure` given the
    # key there): elsewhere in the clear it isn't sent (`key_withheld`).
    key_in_clear_for: str = ""
    # Why this copy carries no key (`sendable`): its requests refuse in these
    # words rather than go without it. Never written.
    key_withheld: str = Field(default="", exclude=True)

    @model_validator(mode="before")
    @classmethod
    def _settle_chutes(cls, data: Any) -> Any:
        """An endpoint this branch's first build saved speaking "chutes-e2ee"
        (never released): Chutes is an ordinary endpoint now, its -TEE models
        sealed whatever it speaks (`chutes_tee`), so it speaks "openai", at
        Chutes' OpenAI-compatible address when it was at the old preset's
        (https://api.chutes.ai). A key saved there moves with it: both are
        Chutes' own hosts (`CHUTES_KEY_ORIGINS`)."""
        if not isinstance(data, dict) or data.get("api") != _OLD_CHUTES_API:
            return data
        data = {**data, "api": "openai"}
        if key_origin(str(data.get("base_url") or "")) == CHUTES_E2EE_ORIGIN:
            data["base_url"] = CHUTES_BASE_URL
            for field in ("key_saved_for", "key_declined_for", "key_in_clear_for"):
                if data.get(field) == CHUTES_E2EE_ORIGIN:
                    data[field] = key_origin(CHUTES_BASE_URL)
        return data

    @field_validator("base_url")
    @classmethod
    def _check_scheme(cls, value: str) -> str:
        return require_https(value)

    def sendable(self, *, as_confirmed: bool = False) -> ProviderConfig:
        """This endpoint as its requests are made: itself, or, when its key
        was saved for another place than its address now names, or would go
        over plain http to another machine not yet confirmed
        (`key_withheld`), a copy without the key that says so (its requests
        refuse in those words). `as_confirmed`: as though plain http there
        were confirmed (what Settings asks about)."""
        why = key_withheld(
            self.api_key,
            self.key_saved_for,
            self.base_url,
            self.name or "it",
            None if as_confirmed else self.key_in_clear_for,
        )
        if why is None:
            return self
        return self.model_copy(update={"api_key": "", "key_withheld": why})

    def speaks(self) -> str:
        """The protocol this endpoint speaks, "openai", "anthropic" or
        "tinfoil" (`chat_api`)."""
        return chat_api(self.base_url, self.api)

    def sealed_service(self) -> str:
        """The end-to-end encrypted protocol this endpoint must be spoken in,
        or "" (`sealed_service`: by its `api`, else its host)."""
        return sealed_service(self.base_url, self.api)


# The protocol a picture or video endpoint speaks. "auto" reads it from the
# host (`media_api`); anything unknown is taken as OpenAI's own shape.
# ComfyUI and AUTOMATIC1111 / Forge draw pictures on a server of the author's
# own (providers/local_images.py), and make no video.
MediaApi = Literal["auto", "nanogpt", "openai", "openrouter", "wavespeed", "comfyui", "a1111"]
MEDIA_API_LABELS: dict[str, str] = {
    "auto": "From the address",
    "nanogpt": "NanoGPT",
    "openai": "OpenAI-compatible",
    "openrouter": "OpenRouter",
    # Built from WaveSpeed's documentation and never yet run with an account.
    "wavespeed": "WaveSpeed (preliminary)",
    "comfyui": "ComfyUI (your own)",
    "a1111": "AUTOMATIC1111 / Forge (your own)",
}
# The services that run on the author's own computer or server: pictures
# only, and where nothing is said an address their own programs start on.
LOCAL_IMAGE_APIS: tuple[str, ...] = ("comfyui", "a1111")
LOCAL_IMAGE_ADDRESSES: dict[str, str] = {
    "comfyui": "http://127.0.0.1:8188",
    "a1111": "http://127.0.0.1:7860",
}
# How far a picture sent with the prompt may change on a server of one's own
# (img2img's denoising strength): enough for a new expression or a change of
# clothes, little enough to keep the face. Settings → Images.
DEFAULT_PICTURE_STRENGTH = 0.6
_MEDIA_HOSTS = {
    "nano-gpt.com": "nanogpt",
    "openrouter.ai": "openrouter",
    "wavespeed.ai": "wavespeed",
}


def media_api(base_url: str, api: str = "auto") -> str:
    """The protocol a picture or video endpoint speaks: `api` unless "auto",
    otherwise the one its host is known for."""
    if api != "auto":
        return api
    host = host_of(base_url)
    for known, name in _MEDIA_HOSTS.items():
        if _under(host, known):
            return name
    return "openai"


class MediaEndpoint(BaseModel):
    """Where pictures or videos are made: an endpoint and key of their own, so
    chat can be on one service, pictures on another and video on a third,
    each with a key whose spending can be capped on its own."""

    model_config = ConfigDict(validate_assignment=True)

    base_url: str = ""
    api_key: str = ""
    api: MediaApi = "auto"
    # Where `api_key` was saved for (`ProviderConfig.key_saved_for`).
    key_saved_for: str = ""
    # The place its address names that the author said No to sending the
    # saved key to (`ProviderConfig.key_declined_for`): not asked about again at each Save,
    # and Settings says the key is held back there. "" when none.
    key_declined_for: str = ""
    # Confirmed for plain http to another machine (`ProviderConfig.key_in_clear_for`).
    key_in_clear_for: str = ""
    # A server of the author's own (LOCAL_IMAGE_APIS), pictures only. ComfyUI:
    # a workflow of the author's, in ComfyUI's API format (Export (API)), to
    # draw from words and to draw from a picture sent with the prompt; blank,
    # the built-in ones (providers/local_images.py). Kept as text, so the
    # settings stand on their own.
    workflow: str = ""
    workflow_edit: str = ""
    # How far a picture sent with the prompt may change (img2img's denoising
    # strength), for AUTOMATIC1111 / Forge and ComfyUI's built-in workflow.
    strength: float = Field(default=DEFAULT_PICTURE_STRENGTH, ge=0.05, le=1.0)
    # AUTOMATIC1111 / Forge: fields put into every request as they are
    # (steps, cfg_scale, sampler_name, scheduler, negative_prompt…). ComfyUI's
    # built-in workflows read steps, cfg, sampler_name, scheduler and
    # negative_prompt from it.
    extra_body: dict[str, Any] = Field(default_factory=dict)

    @field_validator("base_url")
    @classmethod
    def _check_scheme(cls, value: str) -> str:
        return require_https(value) if value else value


class ResolvedMedia(BaseModel):
    """A media endpoint with its blanks filled in and its protocol known."""

    base_url: str
    api_key: str
    api: str
    # The end-to-end encrypted protocol a chat or private endpoint at this
    # address speaks (`Config.sealed_api_at`): a plain request there is refused.
    sealed_api: str = "auto"
    # The video key is the chat's or the pictures' too: every video warns.
    shared_key: bool = False
    # Why no key is sent (`key_withheld`): a request that would carry it
    # refuses in these words.
    key_withheld: str = ""
    # A server of the author's own (`MediaEndpoint`): its workflows, how far
    # a picture may change, and the fields put into each request.
    workflow: str = ""
    workflow_edit: str = ""
    strength: float = DEFAULT_PICTURE_STRENGTH
    extra_body: dict[str, Any] = Field(default_factory=dict)

    @property
    def local(self) -> bool:
        """Drawn on a server of the author's own (ComfyUI, AUTOMATIC1111)."""
        return self.api in LOCAL_IMAGE_APIS


DEFAULT_EMBEDDING_MODEL = "BAAI/bge-m3"
# The embeddings made on this computer (providers/local_embeddings.py): the
# vector cache keeps them under this id, never mixed with an endpoint's.
BUILTIN_EMBEDDING_MODEL = "local/bge-m3-int8"


class EmbeddingProviderConfig(BaseModel):
    """The embeddings endpoint (§7). Separate from chat: it may be a local server.

    An empty `base_url` or `api_key` means "use the chat provider's", which is
    the common case when one endpoint serves both — see `Config.embeddings()`.
    """

    model_config = ConfigDict(validate_assignment=True)

    base_url: str = ""
    api_key: str = ""
    model: str = DEFAULT_EMBEDDING_MODEL
    # Made on this computer by the built-in bge-m3 (Settings → Lore): the
    # address, key and model above are then not used, and nothing is sent.
    builtin: bool = False
    dimensions: int = 0
    timeout_seconds: float = 60.0
    # Some models want the query and the document marked differently. bge-m3
    # does not, which is why it is the default; keep these as data so a model
    # that does need them doesn't mean new code (nomic, E5, Qwen3).
    query_prefix: str = ""
    document_prefix: str = ""
    batch_size: int = 32
    # Where `api_key` was saved for (`ProviderConfig.key_saved_for`), and why
    # a resolved copy carries none (`Config.embeddings`; never written).
    key_saved_for: str = ""
    key_withheld: str = Field(default="", exclude=True)
    # The end-to-end encrypted protocol a chat or private endpoint at this
    # address speaks (`Config.sealed_api_at`), for the embeddings client's
    # refusal; never saved.
    sealed_api: str = Field(default="auto", exclude=True)
    # The place its address names that the author said No to sending the
    # saved key to (`ProviderConfig.key_declined_for`): not asked about again at each Save,
    # and Settings says the key is held back there. "" when none.
    key_declined_for: str = ""
    # Confirmed for plain http to another machine (`ProviderConfig.key_in_clear_for`).
    key_in_clear_for: str = ""

    @field_validator("base_url")
    @classmethod
    def _check_scheme(cls, value: str) -> str:
        return require_https(value) if value else value


# What holds a key typed in Settings: a chat endpoint, the picture or video
# endpoint, the embeddings endpoint (`Config.key_holders`).
KeyHolder = ProviderConfig | MediaEndpoint | EmbeddingProviderConfig


class KeyMove(NamedTuple):
    """A saved key whose address now names another place than the one it
    was saved for (`rebind_keys`): sent there only once the author says so."""

    slot: str  # its keychain slot ("provider:NanoGPT", "images"…)
    holder: KeyHolder
    saved_for: str  # the place it was saved for (a `key_origin`)
    now: str  # the place its address names now
    # The author said No to this place before (`decline`): Save doesn't ask
    # again (a question asked at every Save is soon answered Yes unread).
    declined: bool = False

    def allow(self) -> None:
        """Send the saved key to its new place from now on."""
        self.holder.key_saved_for = self.now
        self.holder.key_declined_for = ""

    def decline(self) -> None:
        """Keep the key for where it was saved, and remember the No for this
        place, so it isn't asked again (Settings can ask again)."""
        self.holder.key_declined_for = self.now


def bind_unbound_keys(config: Config) -> None:
    """Each key with no place recorded takes the place its address names now,
    with no question: a key saved before places were recorded, the first
    time it is loaded (and one saved by code that recorded none). One the
    keychain holds back (locked: listed there, and blank here) too: its
    address edited before the key could be read, it went to the new one."""
    chat = config.active_provider()
    for slot, holder, address in config.key_holders():
        if (holder.api_key or slot in config.keychain_slots) and not holder.key_saved_for:
            if address_unread(address):
                # The chat endpoint's address, left blank to take: the place
                # that key was for is this one's too.
                holder.key_saved_for = (chat and chat.key_saved_for) or UNREAD_PLACE
            else:
                holder.key_saved_for = key_origin(address)


def rebind_keys(
    before: Config, after: Config, renamed: dict[str, str] | None = None
) -> list[KeyMove]:
    """Record in `after` where each of its keys is for, against `before`, the
    config as saved: a key typed anew is for the place its address names; a
    key kept from `before` stays for the place it was saved for. Those whose
    address now names another place are returned, still bound to the old
    one: the key isn't sent until `KeyMove.allow` (Settings asks; the
    command line says so), each `declined` when the author said No to that
    place before (`KeyMove.decline`, kept in `key_declined_for`). A blank key
    keeps the record of its slot: what the keychain couldn't give back may
    still be there under it, and is for whoever had the slot before (an
    endpoint removed since, its name given to another). `renamed`: an
    endpoint's name in `after` → its name in `before`."""
    renamed = renamed or {}
    saved: dict[str, tuple[KeyHolder, str]] = {
        slot: (holder, address) for slot, holder, address in before.key_holders()
    }
    moves: list[KeyMove] = []
    for slot, holder, address in after.key_holders():
        name = slot.removeprefix("provider:")
        renamed_from = renamed.get(name) if slot.startswith("provider:") else None
        was = saved.get(f"provider:{renamed_from}" if renamed_from else slot)
        key = holder.api_key
        # What was confirmed for plain http to another machine stays with the
        # key and the password in the address it was confirmed for: either
        # typed anew is asked about anew.
        holder.key_in_clear_for = ""
        if (
            was is not None
            and was[0].api_key == key
            and credentials(was[1]) == credentials(address)
        ):
            holder.key_in_clear_for = was[0].key_in_clear_for
        if not key:
            kept = saved.get(slot)
            if kept is not None and not kept[0].api_key:
                holder.key_saved_for = kept[0].key_saved_for  # out of reach, never lost
                holder.key_declined_for = kept[0].key_declined_for
            continue
        now = key_origin(address)
        if was is None or was[0].api_key != key:
            holder.key_saved_for = now  # entered for this address
            holder.key_declined_for = ""
            continue
        old_holder, old_address = was
        saved_for = old_holder.key_saved_for or key_origin(old_address)
        # As it was (a key not yet recorded stays so: `bind_unbound_keys`
        # records it as it is saved), so an unchanged Save changes nothing.
        holder.key_saved_for = old_holder.key_saved_for
        # A No is for the place it was said of: back where the key was saved
        # for, or at yet another place, nothing was said yet.
        holder.key_declined_for = ""
        if saved_for != now:
            holder.key_saved_for = saved_for
            if address_unread(address):
                continue  # nowhere to ask about until it is entered again
            declined = old_holder.key_declined_for == now
            if declined:
                holder.key_declined_for = now
            moves.append(KeyMove(slot, holder, saved_for, now, declined))
    return moves


class ModelPrice(BaseModel):
    """Listed prices in USD per million tokens, for estimating unreported costs."""

    prompt: float
    completion: float
    cache_read: float | None = None
    cache_write: float | None = None
    fetched_at: str | None = None


class ModelReasoning(BaseModel):
    """What SealedLore knows about one model's reasoning: what the endpoint
    lists (fetched with its prices, kept a week), and whether it reasoned
    when nothing asked it to (engine/reasoning.py)."""

    # None: not known (not listed, or not fetched yet).
    reasons: bool | None = None
    efforts: list[str] = Field(default_factory=list)
    # What it does when a request says nothing, as NanoGPT's web listing states
    # it (providers/reasoning_defaults.py): reasons or not, and at what effort.
    # None: not stated, which is most models.
    reasons_by_default: bool | None = None
    default_effort: str | None = None
    # The defaults were looked for (an endpoint without them counts): facts
    # from before they were read are fetched again.
    defaults_checked: bool = False
    fetched_at: str | None = None
    # When a reply reasoned though its request asked for nothing. For a week
    # after, "as low as possible" asks this model for its lowest level.
    unasked_at: str | None = None


class BadHost(BaseModel):
    """A host the author marked bad for one model (Help → Model trouble): it
    is never offered as a host to choose, until allowed again."""

    reason: str = ""
    at: str | None = None


class WindowLayout(BaseModel):
    """The main window as the author last left it (gui/window_layout.py).

    The size is the unmaximised one, so leaving full screen gives it back. A
    dock width of 0 has never been set by hand: the window shares its width
    out by proportion instead."""

    width: int = 0
    height: int = 0
    maximized: bool = False
    stories_width: int = 0
    inspector_width: int = 0
    # The composer's height, as the divider above it was last dragged; 0 is
    # its natural height.
    composer_height: int = 0


class PhoneDevice(BaseModel):
    """A phone paired for phone access (sealedlore/phone/): its token is
    never kept, only the token's sha256."""

    id: str
    name: str = "A phone"
    token_sha256: str
    paired_at: str = ""
    # The day it was last seen (YYYY-MM-DD), not the time: enough to tell an
    # old phone to revoke from one in use.
    last_seen_day: str = ""


class OnionKey(BaseModel):
    """The onion service's private key, as tor's ADD_ONION gives it
    ("ED25519-V3:…"). Named `api_key` so the keychain keeps it as it keeps
    the endpoints' keys (storage/keychain.py `slots`)."""

    api_key: str = ""


class PhoneAccess(BaseModel):
    """Playing a shared story from a phone's Tor Browser (gui/window_phone.py).

    Off unless turned on: `start_on_launch` is only whether it starts with the
    app; File → Phone access turns it on or off for one run and writes
    nothing here. Nothing is shared until the author shares it, and which
    stories are shared stays on this machine: a backup, a copy or a scenario
    never carries it."""

    start_on_launch: bool = False
    notify_connect: bool = True
    shared_stories: list[str] = Field(default_factory=list)
    devices: list[PhoneDevice] = Field(default_factory=list)
    onion: OnionKey = Field(default_factory=OnionKey)
    # The onion address's 56 letters, without ".onion": known with the key.
    service_id: str = ""


class SavedPrompt(BaseModel):
    """A system prompt the author keeps for simple chats, with the chat's
    tail beside it, by a name of their own (gui/saved_prompts.py)."""

    name: str
    text: str
    # The tail kept with it, blank included. None: saved before tails were
    # kept, and putting it back leaves the tail box as it is.
    tail: str | None = None


class ModelProfile(BaseModel):
    """A named set of the text models, one for each job (Settings → Models):
    by job (`models/route.py` ROUTE_ROLES), each reference naming its
    endpoint ("NanoGPT::z-ai/glm-5.3"); a job not listed is blank, going
    to the one it falls back to. A route goes with its job's model."""

    name: str
    models: dict[str, str] = Field(default_factory=dict)
    routes: dict[str, ModelRoute] = Field(default_factory=dict)


class Config(BaseModel):
    @field_validator("text_scale")
    @classmethod
    def _text_scale_in_range(cls, value: float) -> float:
        # Clamped, not refused: a hand-edited size must not set the whole
        # config aside.
        return max(0.9, min(2.0, value))

    @field_validator("image_models_source", "video_models_source")
    @classmethod
    def _source_without_password(cls, value: str | None) -> str | None:
        # Which endpoint a listing came from is kept in a file beside
        # config.json, and a password written into that address belongs in
        # the keychain alone (storage/repository.py): one an older file kept
        # goes here, on load.
        return without_password(value) if value else value

    providers: list[ProviderConfig] = Field(default_factory=list)
    active_provider_name: str | None = None
    # Where API keys are kept (storage/keychain.py): "keychain" is the system
    # keychain when the machine has one, else config.json in plain text;
    # "file" is config.json by choice (the CLI, test setups).
    key_storage: Literal["keychain", "file"] = "keychain"
    # The keys config.json leaves blank because the keychain holds them.
    # On the disk one may have "new:" before it, for a moment while a key is
    # being changed (keychain.ASIDE); never here.
    keychain_slots: list[str] = Field(default_factory=list)
    # Lore retrieval (§7). Unconfigured means keyword matching only, silently.
    embedding_provider: EmbeddingProviderConfig | None = None
    # How many of the turn's best matches go (retrieval.turn_ranking: the
    # author's turn, by similarity fused with keyword scoring over each
    # entry's whole text). Three, by a similarity over the recent prose, until
    # Nov 2026: on a 320-entry lorebook the entries a turn needed were in the
    # top three 4-5 times of 23; ranked on the turn, fused, 15, in the top
    # five 18, with about half of the five needed or useful (offline).
    # Configs saved before then with the old 3 are moved to 5 once
    # (storage/repository.py `_settle_older`).
    lore_retrieval_k: int = 5
    # How many turns of the active path join the current message in the query
    # vector. Too few and the query loses the scene; too many and it drifts.
    lore_query_turns: int = 3
    # Measured against bge-m3, not guessed: its cosine scores sit in a narrow
    # band (~0.31–0.60 across relevant and irrelevant alike), so this is a
    # floor against obvious junk rather than a precision instrument. Relevant
    # entries scored 0.48+; 0.45 keeps them while cutting the bottom half.
    # Retune per model — the Lore panel shows the scores to tune against.
    lore_similarity_threshold: float = 0.45
    # The room a turn has for the lore chosen for it (engine/retrieval.py
    # `fit_lore`), as the cast's has (`cast_limit`): "share" is `lore_share`
    # of the story's budget, so it grows and shrinks with it; "tokens" is
    # `lore_token_cap` whatever the budget. A fixed 2,000 was the only limit
    # until Nov 2026: on a 320-entry lorebook of long entries it left out the
    # entries the turn was about with a fifth of a 60k budget used. An entry
    # too long for what is left goes in part, the parts the turn is about.
    lore_limit: LoreLimit = "share"
    lore_share: float = Field(default=0.1, ge=0.01, le=0.5)
    lore_token_cap: int = Field(default=2_000, ge=100)
    # Recall (engine/recall.py): the chapters a merged part stands for, or
    # those and the archived exchanges, brought back into the tail when a
    # Question (or, with recall_in "everywhere", a turn) is about them.
    # "off" sends nothing. Chapters by default: Questions about merged
    # chapters went 0.45-0.50 -> 0.56-0.67 (Oct 2026).
    recall: Literal["off", "chapters", "exchanges"] = "chapters"
    # Where recall is used: an out-of-character Question only, or story turns
    # too. Measured (Oct 2026): it answered Questions about merged chapters
    # far better, and in turns it brought old states back as present.
    recall_in: Literal["questions", "everywhere"] = "questions"
    # A plot story's chapter headings carry the days they span, from the
    # plot's clock ("Chapter 4 · days 12–15"). Never without a plot. On by
    # default (Oct 2026): over three judges, 47 time errors against 57.
    plot_chapter_days: bool = True
    recall_k: int = Field(default=2, ge=1, le=8)
    recall_token_cap: int = Field(default=1_500, ge=100)
    # What a Question recalled rides the next this many author turns on its
    # branch, so play doesn't contradict what the author was just told (the
    # author, Oct 2026). 0 turns it off.
    recall_carry_turns: int = Field(default=3, ge=0, le=20)
    # A lorebook up to this share of the context budget is sent whole, in the
    # cached system block, instead of selected per turn (`lore_layout`). At
    # 25 entries (~3k tokens, 7% of 45k) whole cost less than retrieval; at 50
    # (~6.5k, 14%) the same; at 100 twice as much and a third of the budget.
    lore_whole_share: float = 0.1
    # How a lorebook past that share is selected from, per turn. Live on
    # Sonnet 4.6 at 100 entries both model methods beat
    # "similarity" (today's top-3 + keywords: 10-11 lore contradictions in 32
    # passages against 0-8) and tied with each other; real play decides.
    #   "picker": `lore_model` picks from candidates after each passage, in
    #       the background, and the author's turn adds its keyword hits.
    #   "jev": `lore_decision_model` (TypeSafe Jev, nano-gpt's /decisions)
    #       scores every entry just before the turn, ~0.8s, plus the same
    #       keyword hits.
    #   "similarity": embeddings and keywords, no extra calls.
    lore_selector: LoreSelector = "picker"
    lore_model: str = "deepseek/deepseek-v4.1-flash"
    lore_decision_model: str = "typesafe/jev-1.13"
    # The public record for characters played by their own model
    # (engine/public_record.py): what everyone where the story is set knows by
    # now, kept after each passage while the story has such a character, so
    # one who was away knows what they would have heard. `record_model` keeps
    # it (blank: the scene model).
    public_record: bool = True
    record_model: str | None = None
    # The author's own model profiles (engine/model_profiles.py), in the
    # order kept; Default, Recommended and Private come with the app and are
    # never stored.
    model_profiles: list[ModelProfile] = Field(default_factory=list)

    # Caching (§6.2). "auto" applies cache_control blocks only to models whose
    # ID matches one of the patterns below; "on"/"off" force it either way.
    cache_control_mode: CacheControlMode = "auto"
    # How long Anthropic keeps the cached prefix. Live logs (329 Claude turns):
    # 14% of the gaps between turns passed five minutes, only 2.8% an hour, and
    # the rewrites after them were 80% of what cache writes cost. An hour's
    # write costs ~1.9x base on nano-gpt against ~1x for five minutes.
    cache_ttl: CacheTtl = "1h"
    anthropic_model_patterns: list[str] = Field(
        default_factory=lambda: ["anthropic/", "claude-", "claude/"]
    )
    # Anthropic will not cache a segment below its minimum cacheable length, so
    # a breakpoint on a shorter segment is a wasted marker.
    min_cacheable_tokens: int = 1024
    # How many trailing user+assistant exchanges stay outside the cached prefix
    # so that regenerating a recent take doesn't discard a fresh cache write.
    cache_exchanges_outside_prefix: int = 1
    # How much of the story's context budget the cast's cards may take: sent
    # whole while they fit, and past it the largest are sent condensed
    # (engine/cast_fit.py). "share" is `cast_share` of the budget, so the room
    # grows and shrinks with it; "tokens" is `cast_token_cap` whatever the
    # budget. A fixed 8,000 was the only limit until Nov 2026: half of a 16k
    # budget, and an eighth of a 60k one.
    cast_limit: CastLimit = "share"
    cast_share: float = Field(default=0.15, ge=0.02, le=0.6)
    cast_token_cap: int = Field(default=8_000, ge=0)

    # The model that writes chapters and merges them, for every story that
    # has none of its own (`Story.defaults.summarization_model`). Blank means
    # the story's model. It was per story only, so Settings could not set it
    # with no story open, unlike every other model.
    summarization_model: str | None = None

    # The model that drafts a story from a premise and reviews its settings.
    # Blank means the story's own model; worth setting to a stronger one, since
    # these are occasional calls whose output the whole story then rests on.
    authoring_model: str | None = None

    # The storyteller's sampling settings, for every story (Settings →
    # Generation). They were each story's own, and so could not be set with
    # no story open; the side calls keep their own fixed limits.
    generation: GenerationParams = Field(default_factory=GenerationParams)
    # How much to ask models to reason: the story model's turns (passages,
    # questions, private turns), and every other call. "least" is as little
    # as each model allows, which is also the fastest (engine/reasoning.py).
    reasoning_story: ReasoningLevel = "least"
    reasoning_side: ReasoningLevel = "least"
    # Per model: its listed reasoning levels and whether it reasons unasked.
    model_reasoning: dict[str, ModelReasoning] = Field(default_factory=dict)
    # Per model, the hosts the author marked bad (by NanoGPT's host id). Only
    # manual choice avoids them: nothing is sent to exclude them, since any
    # provider field bills pay-as-you-go even on the subscription.
    bad_hosts: dict[str, dict[str, BadHost]] = Field(default_factory=dict)

    # Listed prices per model, fetched from the endpoint's models list and
    # refreshed weekly. Used only when a response doesn't report its cost.
    model_prices: dict[str, ModelPrice] = Field(default_factory=dict)

    # Rolling per-model estimator corrections, updated from reported usage (§5.1).
    token_correction_factors: dict[str, float] = Field(default_factory=dict)

    # Archival (§5.2). Archival runs when the assembled prompt reaches the
    # budget, and takes whole chunks so the summary block stays byte-stable.
    auto_archive: bool = True
    archive_chunk_turns: int = 10
    summary_target_words: int = 250
    # How far under the budget archival works before it stops. Archiving only
    # until the prompt just fits leaves a few hundred tokens of headroom, so
    # the next few turns cross the budget again and every one of them pays for
    # a summary and a fresh cache write. Halving the prompt instead buys tens
    # of quiet turns for the same number of summaries over the story's life.
    archive_target_ratio: float = Field(default=0.5, ge=0.2, le=0.95)
    # Chapters never shrink on their own: one per ten exchanges, forever, all
    # of them in every prompt. Past this share of the budget the oldest are
    # merged into one shorter part, in the background (never while the author
    # waits), and the part replaces them the next time the summary block
    # changes anyway. The newest `summary_merge_keep` chapters stay as they are.
    summary_merge_ratio: float = Field(default=0.2, ge=0.05, le=0.6)
    summary_merge_keep: int = Field(default=3, ge=1)
    # A part's length as a share of the chapters it replaces. Measured on a
    # real story: a fixed 500 words for six chapters (a quarter) kept 0.42-0.52
    # of the facts still in play against the chapters' 0.80; half kept 0.65-0.77.
    summary_merge_share: float = Field(default=0.5, ge=0.2, le=0.9)
    # Keep the story ledger: point-form facts beside the chapters, updated at
    # each archival alongside the summary call (engine/ledger.py). Off by
    # default: it lifted the record's fact retention from 0.80 to 0.88 (three
    # judges), but Sonnet 4.6's recall of archived facts in play didn't move
    # (0.77 vs 0.80, and 0.74 vs 0.70 over a merged part; n=33, within noise),
    # for 1.2k more prompt tokens and a call per chapter.
    story_ledger: bool = False
    # Look for newly named characters in each archived chunk: the moment their
    # prose is about to be compressed away is when a card is worth having.
    suggest_characters: bool = True
    # Suggest new lore entries, changes to entries and additions to cards from
    # each archived stretch (engine/story_suggestions.py): one more call on the
    # summarisation model a run, beside the character scan.
    suggest_story_changes: bool = True
    # Dice (§4.2): the roll chip in the transcript. Rolls are logged either way.
    show_dice_rolls: bool = True
    # View → Text size: every piece of text in the window, as a share of the
    # designed size (gui/text_size.py). For poor eyesight above all.
    text_scale: float = 1.0
    # View → Theme (gui/theme.py): "dark", the app's own look, or
    # "high_contrast". An unknown name is read as dark, never refused.
    theme: str = "dark"
    # View → Fonts…: families for the window, the story's text and the
    # Prompt tab's monospace. "" is the app's own.
    ui_font: str = ""
    story_font: str = ""
    mono_font: str = ""
    # The window's size and dock widths at the last close; None until then.
    window: WindowLayout | None = None
    # Whether the Stories list shows while a story is open: put away by
    # default, for the story's room (the author, Oct 15 2026); Stories above
    # the transcript or View → Stories list brings it back, and that sticks.
    stories_list: bool = False
    # The order of the Stories list: "played" (last played first) or "title".
    stories_sort: str = "played"
    # Whether the composer's second row (More: model voices, outcome, a
    # private scene, an OOC note) is open. Put away by default (Oct 18 2026):
    # eight controls before the first turn confused a new player.
    composer_more: bool = False
    # System prompts kept for simple chats, to choose from where one is
    # written (New simple chat, Chat with them…, Setup).
    chat_prompts: list[SavedPrompt] = Field(default_factory=list)
    # Who the author is in a chat with one of their characters (Chat with
    # them…: You are, About you), offered again the next time rather than
    # typed for every card. Never learnt from a memory-only chat.
    chat_user_name: str = ""
    chat_user_about: str = ""
    # Whether the Inspector shows the Prompt page (View → Prompt page): what
    # the storyteller was sent, for checking the model's work. Off by default.
    prompt_page: bool = False
    # Most supporting cards sent in one turn's tail.
    supporting_limit: int = 8
    # How far back a supporting character counts as still around. Sharing the
    # lore query's three turns made this a feedback loop: a character went
    # unmentioned for a turn, their card left the prompt, so the model was less
    # likely to use them, so they stayed gone — and the room emptied out.
    supporting_recall_turns: int = 10

    # The scene card keeps itself (engine/scene_update.py). After each passage
    # a small model reads what changed — who came in, who left, where the
    # scene moved, whether it is private — and the card follows; the Scene
    # panel shows the change with an Undo. A hand-kept roster was right three
    # times in 299 logged turns. "manual" leaves it to the Scene panel.
    scene_reads: SceneLedger = "every_turn"
    # After each passage, which of their labelled pictures each character in
    # it is shown with (engine/look_pick.py), on the scene model. Only for
    # someone with more than one picture: a story without looks pays nothing.
    look_picks: SceneLedger = "every_turn"
    # Prose reminders on every turn's last line (the author's for every
    # story, Settings → Generation): what a passage is made of, and the habits
    # of phrasing the recent passages share, counted in code and named so the
    # next passage does without them (engine/habits.py).
    prose_reminders: bool = True
    # A turn that waits, says next to nothing or lets time pass hands the next
    # move to the storyteller, which then makes something happen instead of
    # reacting to nothing (engine/initiative.py). Never in a story whose world
    # is set to quiet.
    storyteller_moves: bool = True
    # View → Characters above the box you type in (the stage) and Characters
    # on each passage (gui/window_looks.py): off unless chosen.
    looks_stage: bool = False
    looks_passages: bool = False
    # The model for that read: an easy task, made on every turn, so a small
    # fast one is right. Blank means the story's summarisation model.
    scene_model: str | None = None

    # Stories with a plot (models/plot.py) keep a clock and a set of facts.
    # After each passage a small model reads how much time passed and which
    # facts the passage changed; the Plot panel shows it with an Undo. Off,
    # the clock and facts stand still unless the author sets them.
    plot_reads: bool = True
    # The model for the director that runs events (the read above runs on the
    # scene model). Blank means the scene model, then the story's
    # summarisation model.
    plot_model: str | None = None
    # Whether the Plot tab and the notices name upcoming events. Off, the
    # author sees the clock and what has happened, nothing still to come.
    show_plot_spoilers: bool = False

    # A picture of the place the scene is at, kept on its lore entry (the
    # author, Oct 24 2026), shown behind the story's text while the scene is
    # there, in place of the story's own background; the story's own comes
    # back where the place has none. Settings → Images.
    location_backgrounds: bool = True

    # Pictures (engine/image_prompt.py, providers/images.py). The image model
    # takes reference pictures: Seedream 5.0 Pro was the author's pick for
    # keeping characters and ships as drawn. A prompt is written by
    # `image_prompt_model` (blank: the story's own model, on the story's
    # cached prefix) and always shown to the author before anything is sent.
    image_model: str = "bytedance/seedream-v5.0-pro"
    # A portrait of each character (engine/portraits.py), offered at a
    # story's start and on the Cast page, every prompt shown first. FLUX.3
    # Klein beat FLUX.2 klein 9B on five of six characters for two blind
    # judges at $0.009 (Oct 18 2026); with a picture to work from its edit
    # version is sent (engine/image_variants.py). RECOMMENDED_IMAGE_MODELS:
    # the others, with what each is good at.
    portrait_model: str = "blackforestlabs/flux-3/klein/text-to-image"
    image_prompt_model: str | None = None
    # NanoGPT's host for each role's model (models/route.py), keyed by
    # `ROUTE_ROLES`; missing means the subscription's routing.
    model_routes: dict[str, ModelRoute] = Field(default_factory=dict)
    image_size: str = "16:9"
    image_count: int = Field(default=1, ge=1, le=4)
    # The endpoint's image listing (sizes, reference limits, prices), fetched
    # when Settings or the image dialog first needs it and kept a day. A
    # cache, not a setting: kept in a file of its own beside config.json
    # (storage/repository.py `LISTINGS`), never in config.json, where it was
    # most of the file (135 KB of 203) and of every save's time.
    # One an older config.json holds is read once and moved there.
    image_models: list[dict] = Field(default_factory=list, exclude=True)
    image_models_fetched_at: str | None = Field(default=None, exclude=True)
    # Which endpoint that listing came from: another endpoint's is stale.
    # Always without a password written into the address (`without_password`):
    # the listing is compared by the address without it.
    image_models_source: str | None = Field(default=None, exclude=True)
    # Where pictures are made. Blank address and key are the chat
    # endpoint's (the key only on the chat's own host), as before this
    # setting existed.
    image_endpoint: MediaEndpoint = Field(default_factory=MediaEndpoint)

    # Video (engine/videos.py). Far dearer than pictures, so it is off until
    # a key is entered here, and that key is never taken from the chat's:
    # a key of its own can have its own daily spending cap. A key that is
    # the chat's or the pictures' too may be entered by hand, and then
    # every video warns before it is sent (`ResolvedMedia.shared_key`).
    video_endpoint: MediaEndpoint = Field(
        default_factory=lambda: MediaEndpoint(base_url=DEFAULT_BASE_URL)
    )
    video_model: str = "bytedance/seedance-2.5"
    # The last settings chosen in the video dialog, by the model's own
    # parameter names ("resolution", "duration"…): the next video starts
    # from them where the model has them.
    video_params: dict[str, Any] = Field(
        default_factory=lambda: {"resolution": "480p", "duration": "5"}
    )
    # The video endpoint's listing, kept as the pictures' is (a day, in a
    # file of its own beside config.json, `LISTINGS`), and its source
    # without a password, as theirs.
    video_models: list[dict] = Field(default_factory=list, exclude=True)
    video_models_fetched_at: str | None = Field(default=None, exclude=True)
    video_models_source: str | None = Field(default=None, exclude=True)

    # Private scenes (engine/session_private.py): a separate endpoint and model
    # the main provider never hears about — a local server (Ollama, LM Studio,
    # llama.cpp, http on loopback only) or a nano-gpt TEE model. A blank key
    # is taken from the chat provider only when the host is the same.
    private_provider: ProviderConfig | None = None
    # The private model's context budget. Small local models often run with
    # a 4-8k context (Ollama's default depends on VRAM), so this is its own.
    private_budget: int = 16_000
    # The last choice beside the Private button: keep the scene's messages on
    # disk, or in memory only until the app closes.
    private_keep: PrivateKeep = "memory"
    # In a private scene, the model that chooses looks after a passage, on the
    # scene's own private endpoint; blank is the scene's own model. Only one
    # the scene could move to is used (providers/tee.py `move_refusal`).
    private_look_model: str = ""
    # Check a TEE model's attestation when a scene begins, and each reply's
    # signature against it.
    private_verify_tee: bool = True
    # After a TEE/ reply whose receipt holds, name the provider that ran the
    # model, from RedPill's public record of its gateway's session
    # (providers/tee.py `served_by`). Off by default: it connects to
    # api.redpill.ai directly, not through nano-gpt, so RedPill sees this
    # computer's address (the author, Nov 11 2026: a clear choice in Settings).
    tee_name_upstreams: bool = False
    # "Don't show this again" on the note of what a private scene pauses.
    private_intro_seen: bool = False
    # The author's edits to the program's prompt texts for every story, by
    # key (engine/prompt_texts.py). A story's own edits win over these.
    prompt_edits: dict[str, PromptEdit] = Field(default_factory=dict)
    # Phone access through Tor (sealedlore/phone/, gui/window_phone.py).
    phone: PhoneAccess = Field(default_factory=PhoneAccess)

    def private(self) -> ProviderConfig | None:
        """The private endpoint, with a blank key filled from the chat
        provider when both are on the same host."""
        settings = self.private_provider
        if settings is None or not settings.model:
            return None
        if settings.api_key:
            return settings
        chat = self.active_provider()
        if chat is not None and _same_host(settings.base_url, chat.base_url):
            # Where the chat's key was saved for goes with it (`sendable`).
            return settings.model_copy(
                update={
                    "api_key": chat.api_key,
                    "key_saved_for": chat.key_saved_for,
                    "key_in_clear_for": chat.key_in_clear_for,
                }
            )
        return settings

    def images(self, *, as_confirmed: bool = False) -> ResolvedMedia | None:
        """Where pictures are made, blanks filled from the chat endpoint.
        None when there is nowhere to send them. `as_confirmed`: as
        `ProviderConfig.sendable`."""
        settings = self.image_endpoint
        if settings.api in LOCAL_IMAGE_APIS:
            return self._own_images(settings, as_confirmed=as_confirmed)
        chat = self._chat_to_inherit()
        base_url = settings.base_url or (chat.base_url if chat is not None else "")
        if not base_url:
            return None
        key, saved_for, clear_for = (
            settings.api_key,
            settings.key_saved_for,
            settings.key_in_clear_for,
        )
        # The chat key only goes to the chat provider's own host.
        if not key and chat is not None and _same_host(base_url, chat.base_url):
            key, saved_for, clear_for = chat.api_key, chat.key_saved_for, chat.key_in_clear_for
        withheld = (
            key_withheld(key, saved_for, base_url, "pictures", None if as_confirmed else clear_for)
            or ""
        )
        return ResolvedMedia(
            base_url=base_url,
            api_key="" if withheld else key,
            api=media_api(base_url, settings.api),
            key_withheld=withheld,
            sealed_api=self.sealed_api_at(base_url),
        )

    def _own_images(self, settings: MediaEndpoint, *, as_confirmed: bool) -> ResolvedMedia:
        """A server of the author's own: its address, or where its program
        starts by default; nothing inherited from the chat endpoint, which is
        somewhere else (its key above all)."""
        base_url = settings.base_url or LOCAL_IMAGE_ADDRESSES[settings.api]
        withheld = (
            key_withheld(
                settings.api_key,
                settings.key_saved_for,
                base_url,
                "pictures",
                None if as_confirmed else settings.key_in_clear_for,
            )
            or ""
        )
        return ResolvedMedia(
            base_url=base_url,
            api_key="" if withheld else settings.api_key,
            api=settings.api,
            key_withheld=withheld,
            sealed_api=self.sealed_api_at(base_url),
            workflow=settings.workflow,
            workflow_edit=settings.workflow_edit,
            strength=settings.strength,
            extra_body=dict(settings.extra_body),
        )

    def videos(self, *, as_confirmed: bool = False) -> ResolvedMedia | None:
        """Where videos are made. None until a video key is entered: nothing
        is inherited, so video spend is never on a key that wasn't meant
        for it. `as_confirmed`: as `ProviderConfig.sendable`."""
        settings = self.video_endpoint
        if not settings.base_url or not settings.api_key.strip():
            return None
        # Every other key the author has entered, not the default chat
        # endpoint's alone: with several chat endpoints the video key may be
        # any one's, and its spending is then that endpoint's too.
        others = {provider.api_key for provider in self.providers}
        others.add(self.image_endpoint.api_key)
        for holder in (self.embedding_provider, self.private_provider):
            if holder is not None:
                others.add(holder.api_key)
        withheld = (
            key_withheld(
                settings.api_key,
                settings.key_saved_for,
                settings.base_url,
                "video",
                None if as_confirmed else settings.key_in_clear_for,
            )
            or ""
        )
        return ResolvedMedia(
            base_url=settings.base_url,
            api_key="" if withheld else settings.api_key,
            api=media_api(settings.base_url, settings.api),
            sealed_api=self.sealed_api_at(settings.base_url),
            shared_key=settings.api_key in (others - {""}),
            key_withheld=withheld,
        )

    def cast_cap(self, budget: int) -> int:
        """The most tokens the cast's cards may take in a story with this
        context budget."""
        if self.cast_limit == "tokens":
            return self.cast_token_cap
        return round(budget * self.cast_share)

    def lore_cap(self, budget: int) -> int:
        """The most tokens a turn's chosen lore may take in a story with this
        context budget."""
        if self.lore_limit == "tokens":
            return self.lore_token_cap
        return max(100, round(budget * self.lore_share))

    def active_provider(self) -> ProviderConfig | None:
        """The default endpoint: where a bare model id is sent."""
        if self.active_provider_name is None:
            return None
        return self.endpoint_named(self.active_provider_name)

    def endpoint_named(self, name: str) -> ProviderConfig | None:
        return next((p for p in self.providers if p.name == name), None)

    def endpoint_for(self, ref: str) -> ProviderConfig | None:
        """The endpoint a model reference is reached through: the one it
        names, else the default. None when it names one that isn't set up
        (never the default in its place: the id and the key would be
        another endpoint's) or there is no default."""
        name, _model = split_model(ref)
        return self.active_provider() if name is None else self.endpoint_named(name)

    def bare_model(self, ref: str) -> str:
        """The model id without its endpoint, as the endpoint knows it."""
        return split_model(ref)[1]

    def qualify(self, endpoint_name: str | None, model_id: str) -> str:
        """`qualify` against this config's default endpoint."""
        return qualify(endpoint_name, model_id, self.active_provider_name)

    def _chat_to_inherit(self) -> ProviderConfig | None:
        """The chat endpoint, for pictures and embeddings to take a blank
        address or key from; none when it is Anthropic's own API, which
        makes no pictures and no vectors, or an end-to-end encrypted one
        (`sealed_service`): a lore entry's text sent to its /embeddings, or
        a picture's prompt, would go in the clear."""
        chat = self.active_provider()
        if chat is None or chat.speaks() == "anthropic" or chat.sealed_service():
            return None
        return chat

    def embeddings(self, *, as_confirmed: bool = False) -> EmbeddingProviderConfig | None:
        """The embeddings endpoint with blanks filled from the chat provider
        (`as_confirmed`: as `ProviderConfig.sendable`).

        Returns None when embeddings aren't configured at all, which is the
        signal to fall back to keyword matching (§7).
        """
        settings = self.embedding_provider
        if settings is not None and settings.builtin:
            # Nothing inherited: nothing is sent anywhere.
            return EmbeddingProviderConfig(
                builtin=True, model=BUILTIN_EMBEDDING_MODEL, batch_size=settings.batch_size
            )
        if settings is None or not settings.model:
            return None
        chat = self._chat_to_inherit()
        resolved = settings.model_copy()
        if not resolved.base_url:
            if chat is None:
                return None
            resolved.base_url = chat.base_url
        # The chat key only goes to the chat provider's own host: a blank key
        # beside a local or third-party embeddings server must not hand it over.
        if (
            not resolved.api_key
            and chat is not None
            and _same_host(resolved.base_url, chat.base_url)
        ):
            resolved.api_key = chat.api_key
            resolved.key_saved_for = chat.key_saved_for
            resolved.key_in_clear_for = chat.key_in_clear_for
        withheld = key_withheld(
            resolved.api_key,
            resolved.key_saved_for,
            resolved.base_url,
            "embeddings",
            None if as_confirmed else resolved.key_in_clear_for,
        )
        if withheld:
            resolved.api_key, resolved.key_withheld = "", withheld
        resolved.sealed_api = self.sealed_api_at(resolved.base_url)
        return resolved

    def embeddings_stay_here(self) -> bool:
        """Lore embedded without leaving this computer: by the built-in model,
        or by a server on this computer itself (not another machine of the
        network: what goes there over plain http can be read on the way)."""
        settings = self.embeddings()
        if settings is None:
            return False
        if settings.builtin:
            return True
        return is_loopback_host(urlparse(settings.base_url).hostname or "")

    def sealed_api_at(self, url: str) -> str:
        """The end-to-end encrypted protocol (`SEALED_APIS`) a chat endpoint
        or the private endpoint at `url`'s address speaks, else "auto": an
        endpoint sealed by what it speaks alone, on a host no list names, is
        sealed for the embeddings, picture, video and decision clients too,
        which have no `api` of their own and send in the clear."""
        origin = key_origin(url)
        if not origin:
            return "auto"
        holders = [*self.providers]
        if self.private_provider is not None:
            holders.append(self.private_provider)
        for endpoint in holders:
            if key_origin(endpoint.base_url) == origin and endpoint.sealed_service():
                return endpoint.sealed_service()
        return "auto"

    def key_holders(self) -> Iterator[tuple[str, KeyHolder, str]]:
        """Every API key the config holds, by the slot the keychain keeps it
        under (storage/keychain.py), with the address it is sent to: a blank
        picture or embeddings address is the chat endpoint's."""
        chat = self._chat_to_inherit()
        inherited = chat.base_url if chat is not None else ""
        for provider in self.providers:
            yield f"provider:{provider.name}", provider, provider.base_url
        if self.embedding_provider is not None:
            embeddings = self.embedding_provider
            yield "embeddings", embeddings, embeddings.base_url or inherited
        images = self.image_endpoint
        # A server of the author's own left with no address is at its
        # program's own (`_own_images`), never the chat endpoint's: taken for
        # that, its key (AUTOMATIC1111's user:password) was recorded for the
        # chat's host and then withheld from the server it was typed for.
        own = LOCAL_IMAGE_ADDRESSES.get(images.api)
        yield "images", images, images.base_url or (own if own is not None else inherited)
        yield "videos", self.video_endpoint, self.video_endpoint.base_url
        if self.private_provider is not None:
            yield "private", self.private_provider, self.private_provider.base_url
