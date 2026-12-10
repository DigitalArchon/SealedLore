"""The first-run welcome: what to set up before a story can run.

Shown where the messages would be while no story is open and the endpoint,
its key or the story model is missing (a first run, or a config that broke
and was set aside). Before this the start screen checked only that an
endpoint existed, and offered New story to someone with no key or model.
"""

from __future__ import annotations

from html import escape

from sealedlore.gui import theme
from sealedlore.models.config import KITANI_FREE_BUDGET, Config
from sealedlore.providers.http import is_local

NANO_GPT_URL = "https://nano-gpt.com/"
# The developer's referral link, offered second and said to be one.
REFERRAL_URL = "https://nano-gpt.com/r/cDT4qL3x"
KITANI_URL = "https://kitani.ai/"
# SealedLore's referral link at Kitani: it doubles the free tier's requests a
# day, 200 to 400 (Kitani, Dec 2026).
KITANI_REFERRAL_URL = "https://kitani.ai/signup?ref=sealedlore"


def setup_missing(config: Config) -> list[str]:
    """What the chat endpoint still needs, in words; empty when it can run.
    A local server needs no key."""
    provider = config.active_provider()
    if provider is None:
        return ["an endpoint", "an API key", "a story model"]
    missing = []
    base_url = provider.base_url.strip()
    if not base_url:
        missing.append("an endpoint")
    if not provider.api_key.strip() and not (base_url and is_local(base_url)):
        missing.append("an API key")
    if not provider.model.strip():
        missing.append("a story model")
    return missing


def _listed(items: list[str]) -> str:
    if len(items) == 1:
        return items[0]
    return ", ".join(items[:-1]) + " and " + items[-1]


def welcome_html(missing: list[str], *, partly_set: bool, nothing_saved: bool = True) -> str:
    """The welcome as rich text, links in the theme's accent colour (a
    label's own link colour is the palette's blue, unreadable in High
    contrast). `nothing_saved`: no endpoint saved yet, so the window offers
    Set up NanoGPT… and Set up Kitani…; otherwise Open Settings…."""
    link = theme.colour("accent").name()

    def a(url: str, text: str) -> str:
        return f'<a href="{url}" style="color: {link};">{escape(text)}</a>'

    if nothing_saved:
        nano_start = "Press <b>Set up NanoGPT…</b> below (or File → Settings)."
        kitani_start = (
            "Press <b>Set up Kitani…</b> below. Kitani's address is filled in, and its "
            "free models on the <b>Models</b> page."
        )
    else:
        nano_start = "Open <b>Settings</b> (the button below, or File → Settings)."
        kitani_start = (
            "In <b>Settings</b>, <b>Add Kitani</b> on the <b>Endpoints</b> page fills in "
            "its address; <b>Make default</b> plays on it. On the <b>Models</b> page "
            "choose one of its free models as the <b>Story model</b> (<b>Choose</b> lists "
            "them), and <b>Use recommended models</b> fills in the rest."
        )
    still = f"<p>Still missing: {escape(_listed(missing))}.</p>" if partly_set else ""
    return (
        "<h2>Welcome to SealedLore</h2>"
        "<p>Before you can start playing, you need to configure your AI model "
        "settings. Two services are a good place to start.</p>"
        f"{still}"
        "<p><b>NanoGPT</b> has hundreds of models in one account, including Claude "
        "and the other proprietary ones, and the end-to-end encrypted private models "
        "for private scenes and chats. You pay for what you use. If you don't have an "
        f"account, you can make one at {a(NANO_GPT_URL, 'nano-gpt.com')}. Or sign up "
        f"through the developer's {a(REFERRAL_URL, 'referral link')}. It applies to "
        "most NanoGPT website and API default route usage, including images and "
        "video. You get a 5% discount there, and the developer gets credit worth up "
        "to 10% of it, which helps support SealedLore.</p>"
        "<p><b>Kitani</b> has a generous free tier for new users, with some open "
        "models and no card needed. Signing up through "
        f"SealedLore's {a(KITANI_REFERRAL_URL, 'referral link')} doubles the free "
        "requests from 200 to 400 a day; or sign up at "
        f"{a(KITANI_URL, 'kitani.ai')}. Its models aren't private: the computers "
        "that run them can read what you send, and on the free tier Kitani first sends "
        "each request to OpenAI for a content check, so paying is more private.</p>"
        "<p>With NanoGPT:</p>"
        "<ol>"
        f"<li>{nano_start}</li>"
        "<li>On the <b>Endpoints</b> page the base URL is already NanoGPT's. Paste "
        "the API key from your NanoGPT account into <b>API key</b>.</li>"
        "<li>On the <b>Models</b> page the <b>Story model</b> is already Claude "
        "Sonnet 4.6, which with Opus 5.5 writes best; GLM 5.3 is a good cheaper "
        "one. <b>Choose</b> beside it picks another. The small jobs (the scene, the "
        "plot, picking lore) already have the models that measured best for them.</li>"
        "<li><b>Save</b>, then start a story.</li>"
        "</ol>"
        "<p>With Kitani:</p>"
        "<ol>"
        f"<li>{kitani_start}</li>"
        "<li>Paste the API key from your Kitani account into <b>API key</b>, then "
        "<b>Save</b>.</li>"
        "<li>The free tier takes at most 32,768 tokens a request, so give each "
        f"story a context budget of {KITANI_FREE_BUDGET:,} or less (Settings → "
        "Context, with the story open).</li>"
        "</ol>"
        "<p>If you use neither, set up any other service by hand in <b>Settings</b>, "
        "on the <b>Endpoints</b> page: <b>Add Tinfoil</b> and <b>Add Chutes</b> fill in "
        "their addresses, and any other OpenAI-compatible endpoint (OpenRouter, a local "
        "server) takes its base URL there. So does Anthropic's own API, with an "
        "Anthropic key and <b>https://api.anthropic.com</b> as the base URL. Then choose "
        "its models on the <b>Models</b> page.</p>"
    )
