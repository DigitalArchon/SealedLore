"""Sending an approved image request, off the GUI thread and outside the session.

A picture takes from seconds to minutes, and the author goes on playing, so
the job touches nothing the session owns: it reads its reference files,
calls the image model, writes each picture and its API log entries through
its story's picture store (the story's own folder, by story id, so switching
stories meanwhile is fine; or a memory-only chat's memory) and returns the
records. The window then adds them to the store on the GUI thread.

`ImageRequest` is built only from what the author approved in the dialog.
Nothing between here and the wire changes its prompt.

Reference pictures go with their hidden data removed (`storage.image_meta`),
or not at all; pictures that come back are kept with theirs removed.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from functools import partial
from pathlib import Path
from typing import Any

from sealedlore.ids import new_id
from sealedlore.models.image import GeneratedImage, RefUse
from sealedlore.providers.base import ProviderError, StreamCancelled
from sealedlore.providers.images import (
    ImageClient,
    ImageReply,
    Uncollected,
    build_image_payload,
    data_url,
    loggable_payload,
)
from sealedlore.storage.image_meta import MetadataError, picture_kind, strip_metadata
from sealedlore.storage.images import IMAGES_DIR, MEDIA_TYPES
from sealedlore.storage.picture_store import DiskPictures, PictureStore


@dataclass(frozen=True)
class MadeBefore:
    """What an earlier sending of a request left to fetch."""

    uncollected: Uncollected
    # Its entry in the API log, which the pictures belong to.
    log_ref: str
    # Whether its charge is in the log already, and what each picture cost.
    charged: bool = False
    cost: float | None = None
    cost_reported: bool = False


@dataclass(frozen=True)
class ImageRequest:
    story_id: str
    model: str
    # Exactly as approved: never stripped, never edited.
    prompt: str
    size: str
    n: int
    references: tuple[RefUse, ...]
    anchor_node_id: str | None
    direction: str = ""
    # USD per picture from the listing, for when the reply reports no cost.
    listed_price: float | None = None
    # The private scene it was asked for in, if any.
    private_span: str | None = None
    # False in a memory-only scene: the author's direction describes the
    # scene, so it reaches neither images.json nor the API log. The approved
    # prompt is kept either way: it was sent to the image model regardless.
    direction_kept: bool = True
    # A picture for a card (engine/session_portraits.py): the character's or
    # lore entry's id, whether it becomes the card's first picture (a
    # portrait) or an extra one, and its caption there.
    card_id: str | None = None
    card_first: bool = False
    card_caption: str = ""
    # A character's picture's labels once on their card (engine/looks.py).
    card_look: str = ""
    card_expression: str = ""
    # How much of the character a portrait shows (engine/portraits.py FRAMINGS).
    card_framing: str = ""
    # The style it is drawn in (engine/picture_styles.style_key), and a
    # picture on the card it takes the place of (a restyle).
    card_style: str = ""
    card_replaces: str = ""
    # Drawn to be the story's background (`GeneratedImage.background`).
    background: bool = False
    # An earlier sending of this request had its pictures made but not all of
    # them fetched: those are fetched, and nothing is asked for again.
    made: MadeBefore | None = None


class PicturesMissing(ProviderError):
    """Not every picture came: `records` are those that did, kept, and
    `request` is what to send for the rest (its `made` None: only another
    picture can be asked for, and paid for)."""

    def __init__(self, message: str, records: list[GeneratedImage], request: ImageRequest) -> None:
        super().__init__(message)
        self.records = records
        self.request = request


class MissingReference(ValueError):
    """A reference picture's file is gone; nothing was sent."""


class UnstrippableReference(ValueError):
    """A reference picture whose hidden data can't be removed; nothing was sent."""


def run_image_request(
    client: ImageClient,
    request: ImageRequest,
    root: Path | None = None,
    *,
    store: PictureStore | None = None,
) -> list[GeneratedImage]:
    """Send the request and keep what comes back. Raises ProviderError on
    failure, PicturesMissing where some or all were made but didn't come.

    `store` is where the story keeps its pictures; by default its folder."""
    store = store if store is not None else DiskPictures(request.story_id, root)
    direction = request.direction if request.direction_kept else ""
    if request.made is not None:
        log_ref = request.made.log_ref
        ask = partial(client.collect, request.made.uncollected, request.model)
    else:
        payload = _payload(client, request, store)
        names = [f"{use.owner_name}: {use.file}" for use in request.references]
        log_ref = store.log(
            "image_request",
            {
                "node_id": request.anchor_node_id,
                "direction": direction,
                "payload": loggable_payload(payload, names),
            },
        )
        ask = partial(client.generate, payload)
    try:
        reply = ask()
    except Exception as exc:
        store.log_paid(
            # Not a response kind: a failed call isn't counted as an unpriced one.
            "image_error",
            {"request_log_ref": log_ref, "error": str(exc)},
        )
        refused = isinstance(exc, ProviderError) and not isinstance(exc, StreamCancelled)
        if request.made is not None and refused:
            # Made once, the endpoint said, and it has no such picture now.
            raise PicturesMissing(str(exc), [], replace(request, made=None)) from exc
        raise

    if not store.alive():
        # Deleted (or a memory chat closed) while the picture was drawn: don't
        # bring its folder back.
        raise ProviderError("the story was closed or deleted while its picture was being drawn")
    made = _charged(request, reply, log_ref)
    records: list[GeneratedImage] = []
    # Paid for, so kept either way; one that can't be stripped is refused
    # if it is ever sent on.
    unstripped: list[str] = []
    for data in reply.images:
        image_id = new_id()
        relative = f"{IMAGES_DIR}/{image_id}{picture_kind(data) or '.png'}"
        try:
            data = strip_metadata(data)
        except MetadataError:
            unstripped.append(relative)
        store.keep(relative, data)
        records.append(
            GeneratedImage(
                id=image_id,
                anchor_node_id=request.anchor_node_id,
                file=relative,
                prompt=request.prompt,
                direction=direction,
                model=request.model,
                size=request.size,
                references=list(request.references),
                cost=made.cost,
                cost_reported=made.cost_reported,
                request_log_ref=log_ref,
                private_span=request.private_span,
                card_id=request.card_id,
                card_first=request.card_first,
                card_caption=request.card_caption,
                card_look=request.card_look,
                card_expression=request.card_expression,
                card_framing=request.card_framing,
                card_style=request.card_style,
                card_replaces=request.card_replaces,
                background=request.background,
            )
        )
    entry = {
        "request_log_ref": log_ref,
        "files": [record.file for record in records],
        **({"metadata_kept": unstripped} if unstripped else {}),
        **({"error": reply.problem} if reply.problem else {}),
        # What the pictures still to come can be asked for by.
        **({"uncollected": asdict(reply.uncollected)} if reply.uncollected else {}),
    }
    if not made.charged:
        # Asked for, and nothing says yet that it was made: no charge to count.
        store.log_paid("image_error", entry)
    elif request.made is not None and request.made.charged:
        # Not a response kind: the charge was counted when they were made.
        store.log_paid("image_fetched", entry)
    else:
        usage = dict(reply.raw)
        if reply.cost is None and made.cost is not None:
            count = len(reply.images) + reply.missing
            usage = {**usage, "cost": made.cost * count, "cost_estimated": True}
        store.log_paid("image_response", {**entry, "usage": usage})
    if reply.problem:
        # A link that is gone can't be fetched, whoever asks: nothing then
        # stands for the picture but another request.
        left = replace(made, uncollected=reply.uncollected) if reply.uncollected else None
        raise PicturesMissing(reply.problem, records, replace(request, made=left))
    return records


def _charged(request: ImageRequest, reply: ImageReply, log_ref: str) -> MadeBefore:
    """What the reply's pictures cost, each, those that didn't come with the
    others: they were made, and are paid for, all the same."""
    if request.made is not None and request.made.charged:
        return request.made
    count = len(reply.images) + reply.missing
    cost, reported = reply.cost, reply.cost is not None
    each = cost / max(count, 1) if cost is not None else request.listed_price
    return MadeBefore(
        uncollected=reply.uncollected or Uncollected(),
        log_ref=log_ref,
        charged=bool(count) or reported,
        cost=each,
        cost_reported=reported,
    )


def _payload(client: ImageClient, request: ImageRequest, store: PictureStore) -> dict[str, Any]:
    """The request as the endpoint takes it, its reference pictures with their
    hidden data removed; refused when one is missing or can't have it."""
    references: list[str] = []
    for use in request.references:
        data = store.read(use.file)
        if data is None:
            raise MissingReference(f"the picture for {use.owner_name} is missing ({use.file})")
        try:
            data = strip_metadata(data)
        except MetadataError as exc:
            raise UnstrippableReference(
                f"the picture for {use.owner_name} ({use.file}) couldn't have its hidden "
                f"data removed ({exc}), so nothing was sent. Replace it with another copy "
                "of the picture."
            ) from exc
        references.append(data_url(data, MEDIA_TYPES[picture_kind(data)]))
    return build_image_payload(
        request.model, request.prompt, request.size, request.n, references, api=client.api
    )
