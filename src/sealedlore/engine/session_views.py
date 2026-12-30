"""The session's side of who saw which part of a passage that moves
(engine/reactions.py `passage_views`): at the start of the round, after the
public record, each passage of the newest `VIEW_CATCH_UP` that moves for a
character played by their own model (in the scene at one end only, or cut
away inside) is read once on the scene model, and the paragraphs each was
there for kept on it. An unreadable reply leaves the passage whole for them,
as before, and says so; the passage is asked about once more at the next
round, and after that it is kept whole, so that it isn't asked about again
(a call that fails is: nothing came). Never in a chat or a private scene.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence

from sealedlore.engine.reactions import (
    apply_views,
    content_sha,
    independent_cast,
    passage_views,
    view_prompt,
    views_answer,
)
from sealedlore.messages import ContentPart, PromptMessage
from sealedlore.models.node import Node
from sealedlore.providers.base import ChatRequest, ProviderError


class ViewsRuntime:
    def mark_views(self, history: Sequence[Node]) -> Iterator:
        from sealedlore.engine.session import SessionNotice

        if self.story.chat or self.in_private:
            return
        cast = self.visible_cast(history)
        characters = independent_cast(cast)
        if not characters:
            return
        model = self.scene_model
        for node, before, after, ask in passage_views(
            history, characters, start=self.story.setup.starting_scene
        ):
            yield SessionNotice(f"Working out who saw what with {model}…")
            request = ChatRequest(
                model=model,
                messages=[
                    PromptMessage(
                        role="user",
                        parts=(
                            ContentPart(
                                text=view_prompt(node, before, after, ask, cast, self.texts)
                            ),
                        ),
                    )
                ],
                params=self.side_params(model),
                extra_body=self.route_for("scene", model),
            )
            try:
                payload = self.provider.build_payload(request)
            except (ProviderError, ValueError) as exc:
                yield SessionNotice(f"Couldn't work out who saw which part of a passage ({exc}).")
                return
            log_ref = self._log("views_request", {"node_id": node.id, "payload": payload})
            try:
                text, completed = self.provider.complete(request)
            except ProviderError as exc:
                self._log("views_response", {"request_log_ref": log_ref, "error": str(exc)})
                yield SessionNotice(f"Couldn't work out who saw which part of a passage ({exc}).")
                return
            self._log(
                "views_response",
                {
                    "request_log_ref": log_ref,
                    "node_id": node.id,
                    "text": text,
                    "usage": completed.raw_usage,
                    "finish_reason": completed.finish_reason,
                },
            )
            self.unreported_usage.append(self.priced(completed.usage, model))
            # A reply cut short is read as one that can't be: nothing of it is used.
            reply = "" if completed.finish_reason == "length" else text
            if not views_answer(reply, ask) and self._views_unread_first(node):
                # One reply that says it for nobody asked about (not JSON,
                # out of room, an empty or an error's object, a name with no
                # list of numbers) decided for good that everyone saw all of
                # it: the passages this read is for are those where someone
                # was elsewhere for a part. Asked once more at the next
                # round, then kept whole.
                yield SessionNotice(
                    "Who saw which part of a passage couldn't be read; it counts whole for "
                    "those in it for now, and is asked about once more."
                )
                continue
            if not apply_views(reply, node, ask):
                yield SessionNotice(
                    "Who saw which part of a passage couldn't be read; "
                    "it counts whole for those in it."
                )
            # Paid for, and often the last thing a turn does: kept at once,
            # read or not, so that it isn't asked again.
            self.save()

    def _views_unread_first(self, node: Node) -> bool:
        """Whether this is the first reply about `node`, as it stands, that
        said who saw what for nobody asked about. In memory for the run: a
        story opened again asks once more."""
        unread: set[tuple[str, str]] = self.__dict__.setdefault("_views_unread", set())
        key = (node.id, content_sha(node.content))
        if key in unread:
            return False
        unread.add(key)
        return True
