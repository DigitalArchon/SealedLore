"""The call that sorts a pasted text (engine/paste_start.py), and its record.

As a premise draft's: there is no story until the author has checked the
sort, so the call is logged into the new story's own API log once it exists,
and its cost counts toward the story.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from sealedlore.engine.paste_start import (
    MOST_PARAGRAPHS,
    SORT_MAX_TOKENS,
    PasteSort,
    build_sort_messages,
    paragraphs,
    parse_sort,
)
from sealedlore.engine.prompt_texts import DEFAULT_TEXTS, PromptTexts
from sealedlore.ids import new_id, utc_now_iso
from sealedlore.models.generation import GenerationParams, ReasoningConfig
from sealedlore.providers.base import (
    ChatProvider,
    ChatRequest,
    StreamCompleted,
    StreamEvent,
    TextDelta,
    why_not_whole,
)
from sealedlore.storage.repository import append_api_log

REQUEST_KIND = "paste_sort_request"
RESPONSE_KIND = "paste_sort_response"


class PasteSorting:
    def __init__(
        self,
        provider: ChatProvider,
        text: str,
        model: str,
        *,
        texts: PromptTexts = DEFAULT_TEXTS,
        route: dict | None = None,
        reasoning: ReasoningConfig,
    ) -> None:
        """`route`: the authoring role's; `reasoning`: what the author's level
        for other calls asks of `model`. Raises ValueError for an empty text."""
        self.parts = paragraphs(text)
        if not self.parts:
            raise ValueError("paste the text of your story first")
        # Past this many, the rest are the world's unsorted (the window says so).
        self.sorted_parts = self.parts[:MOST_PARAGRAPHS]
        self.provider = provider
        self.model = model
        self.request = ChatRequest(
            model=model,
            extra_body=dict(route or {}),
            messages=build_sort_messages(self.sorted_parts, texts),
            params=GenerationParams(max_tokens=SORT_MAX_TOKENS, reasoning=reasoning),
            purpose=REQUEST_KIND,
        )
        self.text = ""
        self.completed: StreamCompleted | None = None
        self._requested_at = utc_now_iso()

    def stream(self) -> Iterator[StreamEvent]:
        """The call's events, passed through; the reply collects in `text`."""
        chunks: list[str] = []
        self._requested_at = utc_now_iso()
        for event in self.provider.stream(self.request):
            if isinstance(event, TextDelta):
                chunks.append(event.text)
            elif isinstance(event, StreamCompleted):
                self.completed = event
            yield event
        self.text = "".join(chunks)

    def result(self) -> PasteSort:
        """The sort for every paragraph, those past MOST_PARAGRAPHS in the
        world. Raises ValueError for a reply that can't be read, or that
        didn't come whole: what is there reads as a sort that placed little."""
        if self.completed is not None and (why := why_not_whole(self.completed)):
            raise ValueError(why)
        sort = parse_sort(self.text, len(self.sorted_parts))
        sort.places += [("world", "")] * (len(self.parts) - len(self.sorted_parts))
        return sort

    def log(self, story_id: str, *, root: Path | None = None) -> None:
        """The call into the story's API log, now the story exists."""
        request_id = new_id()
        append_api_log(
            story_id,
            {
                "id": request_id,
                "kind": REQUEST_KIND,
                "at": self._requested_at,
                "payload": self.provider.build_payload(self.request),
            },
            root=root,
        )
        append_api_log(
            story_id,
            {
                "id": new_id(),
                "kind": RESPONSE_KIND,
                "at": utc_now_iso(),
                "request_log_ref": request_id,
                "text": self.text,
                "usage": self.completed.raw_usage if self.completed else {},
            },
            root=root,
        )
