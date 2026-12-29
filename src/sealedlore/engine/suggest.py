"""Suggest my turn: a few things the author's character might do next,
offered to the author outside the story.

Pure: the request's words and reading the reply.
`StorySession.suggest_turns` makes the call (engine/session_suggest.py).

The storyteller never writes the author's character inside the story, and
this changes nothing of that: the options are shown to the author, who may
take one into the box they write in, change it and send it as their own
turn, or take none. Nothing is stored in the story, and no later request
carries what was offered.
"""

from __future__ import annotations

import json
import re

from sealedlore.engine.jsonreply import extract_json
from sealedlore.engine.prompt_texts import DEFAULT_TEXTS, PromptTexts
from sealedlore.storage.atomic import outside_json

DEFAULT_COUNT = 3
MAX_COUNT = 6

# One option of a list of strings: whole, and followed by the next or the end
# (a code fence's among them).
_OPTION = re.compile(r'[\s,]*("(?:[^"\\]|\\.)*")\s*(?=[,\]`]|$)', re.DOTALL)

NOBODY_HELD = "Suggestions are for the character you play: choose one under Playing first."


def how_many(count: int) -> int:
    """The number of options asked for, held to what a menu can show."""
    return max(1, min(int(count), MAX_COUNT))


def suggest_request(
    texts: PromptTexts = DEFAULT_TEXTS, *, held: str = "", count: int = DEFAULT_COUNT, chat: bool
) -> str:
    """What is asked, in place of a turn's tail (a story) or as the last
    message (a chat)."""
    number = str(how_many(count))
    if chat:
        return texts.fill("chat.suggest", count=number)
    return texts.fill("suggest.rules", held=held, count=number)


def parse_suggestions(text: str, count: int = DEFAULT_COUNT) -> list[str]:
    """The options in the reply, in its order, each once, `count` at most.

    The reply is asked for as a JSON array of strings. An object per option
    with its words under one key is read too (a model that labels its
    options), and so are the whole options of a list that was never closed;
    anything else is a ValueError in plain words.
    """
    try:
        data = extract_json(text, list, "list of suggestions")
    except ValueError as exc:
        data = _whole_options(text)
        if not data:
            raise ValueError(f"The suggestions couldn't be read: {exc}. Ask again.") from exc
    options: list[str] = []
    for item in data:
        if isinstance(item, dict):
            words = [value for value in item.values() if isinstance(value, str)]
            item = max(words, key=len) if words else None
        if not isinstance(item, str):
            continue
        option = item.strip()
        if option and option not in options:
            options.append(option)
    if not options:
        raise ValueError("The reply held no suggestions. Ask again.")
    return options[: how_many(count)]


def _whole_options(text: str) -> list[str]:
    """The options of a list without its closing bracket, as far as they are
    whole. `extract_json` refuses such a reply, which could be half a read;
    here each option stands on its own (GLM 5.3 forgot the bracket after
    three good ones, and all three were thrown away)."""
    options: list[str] = []
    at = text.find("[") + 1
    while at and (found := _OPTION.match(text, at)):
        try:
            options.append(outside_json(found[1].replace("\n", "\\n")))
        except json.JSONDecodeError:
            break
        at = found.end()
    return options
