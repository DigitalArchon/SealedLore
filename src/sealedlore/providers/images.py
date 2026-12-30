"""Clients for picture endpoints: NanoGPT (and other OpenAI-compatible
`/images/generations`), OpenRouter's `/images`, and WaveSpeed.

NanoGPT: one synchronous POST per request: the prompt, a size from the
model's own list, and reference pictures as data URLs in `imageDataUrls`
(nano-gpt's field; a model that takes images switches to editing them). The
reply holds each picture as base64 or a short-lived URL, and usually a
`cost`. `list_image_models` reads its public `/image-models` listing: each
model's sizes, how many pictures it takes and makes, and its price per
picture by size. Measured Sept 2026 against nano-gpt.

OpenRouter: `POST /images` with `aspect_ratio` or `resolution`, references
as `input_references` image parts; base64 back (`b64_json` and its
`media_type`), cost in `usage.cost`. Its public `/images/models` gives each
model's parameters; prices are per endpoint (`/images/models/{id}/endpoints`),
fetched for the chosen model. Run live Nov 15 2026: a picture from words and
an edit with a reference (Gemini 3.1 Flash Lite Image, $0.034 each). Only an
endpoint the account's data policy allows serves a model: with zero data
retention on, most picture models answered 404 ("ZDR violation").

WaveSpeed (`providers/wavespeed.py`): a prediction, polled; references are
uploaded first and sent as URLs. Built from its documentation (Sept 2026)
and not yet checked live.

ComfyUI and AUTOMATIC1111 / Forge (`providers/local_images.py`): a server of
the author's own, its checkpoints listed as models, nothing charged.
"""

from __future__ import annotations

import base64
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, TypeVar

import httpx

from sealedlore.call_log import CALLS, MEDIA_SERVICES, PICTURE, plain_protection
from sealedlore.models.config import LOCAL_IMAGE_APIS, media_api
from sealedlore.providers import wavespeed
from sealedlore.providers.base import (
    ProviderError,
    StreamCancelled,
    stated_cost,
    stated_count,
    stated_list,
)
from sealedlore.providers.http import get_within, make_client, reply_json
from sealedlore.providers.local_images import (
    LocalDrawing,
    LocalSettings,
    auth_headers,
    is_local,
    list_models,
)
from sealedlore.providers.media_http import ConnectionDropped, MediaHttp, MediaTimedOut
from sealedlore.providers.privacy import MEDIA_WAY_OUT, plain_refusal

_T = TypeVar("_T")

# How long a picture is waited for. NanoGPT's endpoint is synchronous and
# sends nothing until the picture is done: Seedream 5.0 Pro took 109-150 s
# live, and once past five minutes, when the old limit gave up and the
# picture was made and charged for anyway (Oct 2026). Stop still ends the
# wait at once (MediaHttp.cancel), so a long limit costs nothing.
IMAGE_TIMEOUT_SECONDS = 1200.0
# How often a WaveSpeed picture is asked after.
POLL_SECONDS = 2.0
# A picture already made is paid for whether or not it comes, so a download
# or a status question that drops is asked again, this often, for so long.
AGAIN_SECONDS = 5.0
PATIENCE_SECONDS = 120.0
# One status question's whole answer, at most.
STATUS_SECONDS = 60.0


# The most pictures of one reply that are fetched and kept, whatever it holds:
# more than any model makes at once (twenty, of those listed), where a reply
# of thousands of links was a fetch for each. Up to it every picture a reply
# brings is kept, whatever number was asked for: what is paid for is kept.
# And how a reply's log entry says that some were left out (the reply says it
# too, `ImageReply.left_out`, for the window to tell the author).
PICTURES_MOST = 32
LEFT_OUT = "pictures_left_out"

# The most digits a side of a listed size has: far past any picture, and held
# there neither `int` nor a division of the sides can fail.
SIZE_DIGITS = 12


def size_of(size: object) -> tuple[int, int] | None:
    """A size a listing writes as "1024x1536" (or "1024*1536"), as its width
    and height, or None when it isn't one: a name ("1k", "16:9", "auto") or
    anything else. The one reader of it. Only ASCII digits are a number ("²"
    is a digit to `str.isdigit` and not to `int`), `SIZE_DIGITS` of them at
    most (`int` refuses thousands, and a side of hundreds overflowed a
    division), and both sides are above zero."""
    if not isinstance(size, str):
        return None
    parts = size.replace("*", "x").split("x")
    if len(parts) != 2:
        return None
    if not all(p.isascii() and p.isdigit() and len(p) <= SIZE_DIGITS for p in parts):
        return None
    width, height = int(parts[0]), int(parts[1])
    return (width, height) if width > 0 and height > 0 else None


@dataclass(frozen=True)
class ImageModelInfo:
    id: str
    name: str
    resolutions: tuple[str, ...] = ()
    max_inputs: int = 0
    max_outputs: int = 1
    # USD per picture, by size ("*": whatever the size).
    per_image: dict[str, float] = field(default_factory=dict)
    description: str = ""

    @property
    def accepts_images(self) -> bool:
        return self.max_inputs > 0

    def price(self, size: str) -> float | None:
        value = self.per_image.get(size)
        if value is None and self.per_image:
            # A size the listing prices under another name: the usual price.
            values = sorted(self.per_image.values())
            value = values[len(values) // 2]
        return value


@dataclass(frozen=True)
class Uncollected:
    """Pictures asked for (and paid for) that haven't come: what asks for them
    again without asking for others. Their links, good for a while, or
    WaveSpeed's own id of the request until it says it is done."""

    links: tuple[str, ...] = ()
    prediction: str = ""


@dataclass(frozen=True)
class ImageReply:
    images: list[bytes]
    raw: dict[str, Any]
    cost: float | None
    # Pictures the endpoint made that aren't in `images`, why, and what asks
    # for them again (None: nothing can, their links are gone).
    missing: int = 0
    problem: str = ""
    uncollected: Uncollected | None = None
    # Pictures the reply brought past `PICTURES_MOST`: neither fetched nor
    # kept, and nothing asks for them again.
    left_out: int = 0


def parse_image_models(body: Any) -> list[ImageModelInfo]:
    """NanoGPT's listing, and the shape the app keeps any listing in."""
    items = body.get("data") if isinstance(body, dict) else None
    if not isinstance(items, list):
        return []
    models: list[ImageModelInfo] = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            continue
        params = item.get("supported_parameters")
        params = params if isinstance(params, dict) else {}
        resolutions = params.get("resolutions")
        if isinstance(resolutions, dict):  # the typed form: {type, values, default}
            resolutions = resolutions.get("values")
        pricing = item.get("pricing")
        per_image = pricing.get("per_image") if isinstance(pricing, dict) else None
        models.append(
            ImageModelInfo(
                id=item["id"],
                name=str(item.get("name") or item["id"]),
                resolutions=tuple(r for r in stated_list(resolutions) if isinstance(r, str)),
                max_inputs=_int(params.get("max_input_images")),
                max_outputs=max(
                    1, _int(params.get("max_output_images") or params.get("max_images"))
                ),
                per_image={
                    str(size): cost
                    for size, price in (per_image if isinstance(per_image, dict) else {}).items()
                    if (cost := stated_cost(price)) is not None
                },
                description=str(item.get("description") or ""),
            )
        )
    return models


def _int(value: Any) -> int:
    return stated_count(value) or 0


def _enum(spec: Any) -> list[str]:
    """The values of an OpenRouter `{type: enum, values}` or a JSON schema enum."""
    if not isinstance(spec, dict):
        return []
    values = spec.get("values") if "values" in spec else spec.get("enum")
    return [str(v) for v in stated_list(values) if isinstance(v, (str, int, float))]


def _range_max(spec: Any) -> int:
    if not isinstance(spec, dict):
        return 0
    return _int(spec.get("max") if "max" in spec else spec.get("maxItems"))


def parse_openrouter_image_models(body: Any) -> list[ImageModelInfo]:
    """OpenRouter's `/images/models`. A size is an aspect ratio or a
    resolution tier, as on NanoGPT: whichever is chosen is sent, the other
    left to the model."""
    items = body.get("data") if isinstance(body, dict) else body
    models: list[ImageModelInfo] = []
    for item in items if isinstance(items, list) else ():
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            continue
        params = item.get("supported_parameters")
        params = params if isinstance(params, dict) else {}
        tiers = _enum(params.get("resolution"))
        sizes = [r for r in _enum(params.get("aspect_ratio")) if r != "auto"] + tiers
        models.append(
            ImageModelInfo(
                id=item["id"],
                name=str(item.get("name") or item["id"]),
                resolutions=tuple(sizes),
                max_inputs=_range_max(params.get("input_references")),
                max_outputs=max(1, _range_max(params.get("n"))),
                per_image=openrouter_image_prices(item, tiers),
                description=str(item.get("description") or ""),
            )
        )
    return models


def openrouter_image_prices(item: dict, tiers: Sequence[str] = ()) -> dict[str, float]:
    """A model's price a picture from its endpoints record (the dearest
    endpoint's, since the router may pick any), by resolution tier where it
    is priced by tier. Live (Nov 15 2026) OpenRouter prices a picture by the
    picture ("image"), by the megapixel or by the image token: only the
    first is a price a picture, so a model priced otherwise has none (Gemini
    3.1 Flash Lite Image lists $0.00003 a token and charged $0.0336 for a
    1:1 picture; read as a picture's price it was a thousand times too low).
    A tier's price is keyed as the model lists the tier ("1K" for "1k")."""
    by_name = {tier.lower(): tier for tier in tiers}
    prices: dict[str, float] = {}
    for endpoint in stated_list(item.get("endpoints")):
        if not isinstance(endpoint, dict):
            continue
        for entry in stated_list(endpoint.get("pricing")):
            if not (
                isinstance(entry, dict)
                and entry.get("billable") == "output_image"
                and entry.get("unit", "image") == "image"
                and (cost := stated_cost(entry.get("cost_usd"))) is not None
            ):
                continue
            variant = entry.get("variant")
            if variant is None:
                size = "*"
            elif isinstance(variant, str) and variant.lower() in by_name:
                size = by_name[variant.lower()]
            else:
                continue  # priced by something no size here names
            prices[size] = max(prices.get(size, 0.0), cost)
    return prices


def parse_wavespeed_image_models(items: list[dict]) -> list[ImageModelInfo]:
    """WaveSpeed's `/models`, its picture models: sizes and reference
    limits from each one's request schema, price from `base_price`."""
    models: list[ImageModelInfo] = []
    for item in items:
        if item.get("type") not in ("text-to-image", "image-to-image"):
            continue
        model_id = item.get("model_id")
        if not isinstance(model_id, str):
            continue
        fields = wavespeed.request_schema(item)
        sizes = _enum(fields.get("size")) or _enum(fields.get("aspect_ratio"))
        refs = fields.get("images") or fields.get("image")
        max_inputs = _range_max(refs) or (1 if isinstance(refs, dict) else 0)
        price = stated_cost(item.get("base_price"))
        models.append(
            ImageModelInfo(
                id=model_id,
                name=str(item.get("name") or model_id),
                resolutions=tuple(sizes),
                max_inputs=max_inputs,
                max_outputs=1,
                per_image={"*": price} if price is not None else {},
                description=str(item.get("description") or ""),
            )
        )
    return models


def data_url(data: bytes, media_type: str) -> str:
    return f"data:{media_type};base64,{base64.b64encode(data).decode('ascii')}"


def build_image_payload(
    model: str,
    prompt: str,
    size: str,
    n: int,
    references: list[str],
    api: str = "nanogpt",
) -> dict[str, Any]:
    """The request body, in the endpoint's own shape. `prompt` goes in
    exactly as given."""
    if api == "openrouter":
        payload: dict[str, Any] = {"model": model, "prompt": prompt, "n": n}
        if size:
            payload["aspect_ratio" if ":" in size else "resolution"] = size
        if references:
            payload["input_references"] = [
                {"type": "image_url", "image_url": {"url": url}} for url in references
            ]
        return payload
    if api == "wavespeed":
        payload = {"model": model, "prompt": prompt}
        if size:
            payload["aspect_ratio" if ":" in size else "size"] = size
        if references:
            payload["images"] = list(references)
        return payload
    if api in LOCAL_IMAGE_APIS:
        # What the request asks for, in the app's own terms: the server's
        # own request is made from it (providers/local_images.py).
        payload = {"model": model, "prompt": prompt, "size": size, "n": n}
        if references:
            payload["images"] = list(references)
        return payload
    payload = {
        "model": model,
        "prompt": prompt,
        "n": n,
        "size": size,
        "response_format": "b64_json",
    }
    if references:
        payload["imageDataUrls"] = list(references)
    return payload


def loggable_payload(payload: dict[str, Any], names: list[str]) -> dict[str, Any]:
    """The payload for the API log: the prompt verbatim, pictures by name."""
    logged = dict(payload)
    for key in ("imageDataUrls", "input_references", "images"):
        if key in logged:
            logged[key] = [f"<{name}>" for name in names]
    return logged


class ImageClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        api: str | None = None,
        timeout_seconds: float = IMAGE_TIMEOUT_SECONDS,
        client: httpx.Client | None = None,
        key_withheld: str = "",
        sealed_api: str = "auto",
        local: LocalSettings | None = None,
    ) -> None:
        self.base_url = base_url
        self.api_key = api_key
        self.api = api or media_api(base_url)
        # A server of the author's own: its workflows and settings.
        self.local = local or LocalSettings()
        self.http = MediaHttp(
            base_url,
            api_key,
            timeout_seconds=timeout_seconds,
            client=client,
            key_withheld=key_withheld,
            sealed_api=sealed_api,
        )
        self._wake = self.http._wake
        # How many pictures the last reply brought that were left out
        # (`ImageReply.left_out`): a client draws for one job, and the window
        # reads it here once the job's pictures are on record.
        self.left_out = 0

    @property
    def endpoint(self) -> str:
        if self.api == "openrouter":
            return self.base_url.rstrip("/") + "/images"
        return self.base_url.rstrip("/") + "/images/generations"

    def cancel(self) -> None:
        """Stop waiting. The provider may already have made (and billed) the picture."""
        self.http.cancel()

    def close(self) -> None:
        self.http.close()

    def generate(self, payload: dict[str, Any]) -> ImageReply:
        """The picture made, kept in the run's call log (call_log.py)."""

        def ask() -> ImageReply:
            if self.api in LOCAL_IMAGE_APIS:
                return self._own_server(payload)
            if self.api == "wavespeed":
                return self._wavespeed(payload)
            return self._made(payload)

        return self._called(str(payload.get("model") or ""), ask)

    def collect(self, uncollected: Uncollected, model: str) -> ImageReply:
        """Pictures an earlier request made, fetched now: nothing is asked
        for that would be paid for. What still doesn't come is in the reply,
        as it was."""

        def ask() -> ImageReply:
            if not uncollected.prediction:
                return self._gathered(list(uncollected.links), {}, None)
            if self.api != "wavespeed":
                return ImageReply(
                    [],
                    {},
                    None,
                    problem="only WaveSpeed can be asked for it, and Settings → Images has "
                    "another picture endpoint now",
                    uncollected=uncollected,
                )
            return self._predicted(wavespeed.Prediction(id=uncollected.prediction, status=""))

        return self._called(model, ask)

    def _called(self, model: str, ask: Callable[[], ImageReply]) -> ImageReply:
        call = CALLS.start(
            PICTURE,
            model,
            endpoint=MEDIA_SERVICES.get(self.api, self.api),
            address=self.base_url,
            protection=plain_protection(self.base_url),
        )
        self.left_out = 0
        try:
            reply = ask()
        except StreamCancelled:
            CALLS.finish(call, "stopped")
            raise
        except Exception as exc:
            CALLS.finish(call, "failed", detail=str(exc).splitlines()[0] if str(exc) else "")
            raise
        self.left_out = reply.left_out
        count = len(reply.images)
        stopped = reply.problem and self.http.cancelled
        came = f"{count} picture{'s' if count != 1 else ''}"
        if reply.left_out:
            came += f", {reply.left_out:,} more left out"
        CALLS.finish(
            call,
            "stopped" if stopped else "failed" if reply.problem else "done",
            detail=reply.problem or came,
            cost=reply.cost,
        )
        return reply

    def _made(self, payload: dict[str, Any]) -> ImageReply:
        response = self.http.request("POST", self.endpoint, json=payload, makes=True)
        try:
            body = reply_json(response)
        except ValueError as exc:
            raise ProviderError(f"{self.endpoint} returned a non-JSON body") from exc
        if not isinstance(body, dict):
            raise ProviderError(f"{self.endpoint} returned {type(body).__name__}")
        # What was charged, read before anything is fetched: it stands whether
        # or not the pictures come.
        cost = stated_cost(body.get("cost"))
        usage = body.get("usage")
        if cost is None and isinstance(usage, dict):
            cost = stated_cost(usage.get("cost"))
        raw = {key: value for key, value in body.items() if key != "data"}
        # Every picture the reply brings, whatever number was asked for: a
        # model that answers a request for one with a set of four charges
        # for four, and held to the number asked for the author was shown
        # one, with nothing said. Past PICTURES_MOST they are only counted,
        # never decoded: an endpoint that answered with thousands had every
        # one of them kept in the story.
        came: list[bytes | str] = []
        over = 0
        for item in stated_list(body.get("data")):
            if not isinstance(item, dict):
                continue
            if len(came) >= PICTURES_MOST:
                over += _holds_picture(item)
            elif found := _picture_or_link(item):
                came.append(found)
        if not came and cost is None:
            raise ProviderError("the image reply held no pictures", body=response.text[:2000])
        return self._gathered(came, raw, cost, over)

    def _own_server(self, payload: dict[str, Any]) -> ImageReply:
        """ComfyUI or AUTOMATIC1111 / Forge: nothing charged on this computer
        or its network; somewhere else, no price known."""
        if self.http.key_withheld:
            raise ProviderError(self.http.key_withheld)
        drawing = LocalDrawing(self.api, self.http, self.base_url, self.api_key, self.local)
        images, kept = drawing.draw(payload)
        return ImageReply(images=images, raw=kept, cost=0.0 if is_local(self.base_url) else None)

    def _wavespeed(self, payload: dict[str, Any]) -> ImageReply:
        body = dict(payload)
        model = str(body.pop("model", ""))
        refs = body.get("images")
        if refs:
            body["images"] = [self._uploaded(url, i) for i, url in enumerate(refs, start=1)]
        return self._predicted(wavespeed.submit(self.http, model, body))

    def _predicted(self, prediction: wavespeed.Prediction) -> ImageReply:
        """A request WaveSpeed has taken, followed until its pictures come.
        Its id is what they can be asked for by, so an answer that doesn't
        come, or a wait that runs out, never loses it."""
        asked = prediction.id
        started = time.monotonic()
        while prediction.status != wavespeed.DONE:
            if prediction.status in wavespeed.FAILED:
                raise ProviderError(
                    f"WaveSpeed: the picture {prediction.status}"
                    + (f": {prediction.error}" if prediction.error else "")
                )
            late = time.monotonic() - started > self.http.timeout_seconds
            problem = "WaveSpeed: no picture after the time allowed" if late else ""
            if not problem:
                self.http.wait(POLL_SECONDS)
                try:
                    prediction = self._again(
                        lambda: wavespeed.result(self.http, asked, seconds=STATUS_SECONDS)
                    )
                except StreamCancelled:
                    raise
                except ProviderError as exc:
                    if exc.status_code in (404, 410):
                        raise  # WaveSpeed has no such request (any more)
                    problem = str(exc)
            if problem:
                return ImageReply(
                    [],
                    {"id": asked},
                    None,
                    problem=problem,
                    uncollected=Uncollected(prediction=asked),
                )
        if not prediction.outputs:
            raise ProviderError("the image reply held no pictures")
        return self._gathered(list(prediction.outputs), {"id": asked}, None)

    def _again(self, ask: Callable[[], _T], ends: float | None = None) -> _T:
        """What `ask` answers, about a picture already paid for: asked again
        when its connection drops or the service falters, until it answers or
        PATIENCE_SECONDS (`ends`) are over. A Stop ends it at once."""
        ends = time.monotonic() + PATIENCE_SECONDS if ends is None else ends
        while True:
            try:
                return ask()
            except StreamCancelled:
                raise
            except ProviderError as exc:
                if not _may_come_yet(exc) or time.monotonic() >= ends:
                    raise
            self.http.wait(AGAIN_SECONDS)

    def _gathered(
        self, came: Sequence[bytes | str], raw: dict[str, Any], cost: float | None, over: int = 0
    ) -> ImageReply:
        """The pictures of a reply, those that are links fetched. One that
        can't be fetched costs neither the others nor what was charged. No
        more of them than `PICTURES_MOST`, whoever answered: `over` are
        those the caller counted past it already, and how many were left out
        in all is in the reply and its log entry."""
        if len(came) > PICTURES_MOST:
            over += len(came) - PICTURES_MOST
            came = came[:PICTURES_MOST]
        if over:
            raw = {**raw, LEFT_OUT: over}
        images: list[bytes] = []
        left: list[str] = []
        missing = 0
        problem = ""
        ends = time.monotonic() + PATIENCE_SECONDS
        for one in came:
            if isinstance(one, bytes):
                images.append(one)
                continue
            try:
                # Once stopped, nothing more is asked for (MediaHttp refuses).
                images.append(self._again(lambda link=one: self._fetch(link), ends))
            except ProviderError as exc:
                missing += 1
                stopped = isinstance(exc, StreamCancelled)
                problem = (
                    "stopped before it was fetched"
                    if stopped
                    else f"couldn't fetch the picture: {exc}"
                )
                if stopped or _may_come_yet(exc):
                    left.append(one)
        if not images and not problem:
            problem = "the image reply held no pictures"
        return ImageReply(
            images=images,
            raw=raw,
            cost=cost,
            missing=missing,
            problem=problem,
            uncollected=Uncollected(links=tuple(left)) if left else None,
            left_out=over,
        )

    def _uploaded(self, url: str, index: int) -> str:
        if not url.startswith("data:"):
            return url
        head, _, encoded = url.partition(",")
        media_type = head[5:].split(";", 1)[0] or "image/png"
        ext = media_type.split("/")[-1]
        return wavespeed.upload(
            self.http, base64.b64decode(encoded), f"reference-{index}.{ext}", media_type
        )

    def _fetch(self, url: str) -> bytes:
        """A picture at a short-lived https link: fetched at once, and never
        handed the key (it is someone's storage)."""
        whole = self.http.timeout_seconds
        return self.http.request("GET", url, authorised=False, seconds=whole).content


def _holds_picture(item: dict[str, Any]) -> bool:
    """Whether one item of a reply holds a picture or a link to one, by the
    look of it: nothing is decoded to say so."""
    encoded, url = item.get("b64_json"), item.get("url")
    return bool(isinstance(encoded, str) and encoded) or (
        isinstance(url, str) and url.startswith("https://")
    )


def _picture_or_link(item: dict[str, Any]) -> bytes | str | None:
    """One picture of a reply: its bytes, or the https link it is at."""
    encoded = item.get("b64_json")
    if isinstance(encoded, str) and encoded:
        if encoded.startswith("data:"):
            encoded = encoded.partition(",")[2]
        try:
            return base64.b64decode(encoded)
        except ValueError:
            return None
    url = item.get("url")
    return url if isinstance(url, str) and url.startswith("https://") else None


def _may_come_yet(error: ProviderError) -> bool:
    """Whether what wasn't fetched may be there still: the connection dropped,
    or the service faltered, not that it said it has no such thing."""
    if isinstance(error, (ConnectionDropped, MediaTimedOut)):
        return True
    code = error.status_code or 0
    return code >= 500 or code in (408, 425, 429)


def list_image_models(
    base_url: str,
    *,
    api: str | None = None,
    api_key: str = "",
    client: httpx.Client | None = None,
    timeout_seconds: float = 30.0,
    sealed_api: str = "auto",
    wanted: str = "",
    local: LocalSettings | None = None,
    key_withheld: str = "",
) -> list[ImageModelInfo]:
    """The endpoint's picture models. Empty if it has none or won't say.
    `wanted`: a model whose prices are fetched too where they are per model
    (OpenRouter). `local`: a server of the author's own's workflows (the
    models a ComfyUI workflow takes are the ones offered). `key_withheld`:
    why the endpoint's key, or the password in its address, isn't sent
    (`ResolvedMedia.key_withheld`): nothing is asked then, as nothing is
    drawn. The address still holds the password, and httpx sends it."""
    if key_withheld:
        raise ProviderError(key_withheld)
    # Never from an end-to-end encrypted endpoint (providers/privacy.py),
    # by its host or what an endpoint at its address speaks (`sealed_api`,
    # `Config.sealed_api_at`): a plain listing would go to it in the clear,
    # WaveSpeed's with the key.
    refusal = plain_refusal(
        base_url, "the picture models' listing", api=sealed_api, way_out=MEDIA_WAY_OUT
    )
    if refusal:
        raise ProviderError(refusal)
    api = api or media_api(base_url)
    owned = client is None
    http = client or make_client(base_url, timeout=httpx.Timeout(timeout_seconds))
    root = base_url.rstrip("/")
    try:
        if api == "nanogpt":
            response = get_within(http, f"{root}/image-models", params={"detailed": "true"})
            return parse_image_models(reply_json(response)) if response.status_code < 400 else []
        if api == "openrouter":
            response = get_within(http, f"{root}/images/models")
            if response.status_code >= 400:
                return []
            body = reply_json(response)
            items = body.get("data") if isinstance(body, dict) else body
            for item in items if isinstance(items, list) else ():
                if isinstance(item, dict) and item.get("id") == wanted:
                    priced = get_within(http, f"{root}/images/models/{wanted}/endpoints")
                    if priced.status_code < 400 and isinstance(reply_json(priced), dict):
                        item["endpoints"] = reply_json(priced).get("endpoints") or []
            return parse_openrouter_image_models(items)
        if api in LOCAL_IMAGE_APIS:
            return list_own_models(base_url, api=api, api_key=api_key, client=http, local=local)
        if api == "wavespeed":
            media = MediaHttp(
                base_url,
                api_key,
                timeout_seconds=timeout_seconds,
                client=http,
                sealed_api=sealed_api,
            )
            return parse_wavespeed_image_models(wavespeed.models(media))
        return []
    except (httpx.HTTPError, ValueError, ProviderError):
        return []
    finally:
        if owned:
            http.close()


def list_own_models(
    base_url: str,
    *,
    api: str,
    api_key: str = "",
    client: httpx.Client | None = None,
    local: LocalSettings | None = None,
    timeout_seconds: float = 30.0,
    key_withheld: str = "",
) -> list[ImageModelInfo]:
    """A server of the author's own's checkpoints, as picture models. Raises
    ProviderError in words when it can't say (Settings → Images' Check),
    where `list_image_models` gives an empty list. `key_withheld`: as
    `list_image_models`; nothing is sent."""
    if key_withheld:
        raise ProviderError(key_withheld)
    owned = client is None
    http = client or make_client(base_url, timeout=httpx.Timeout(timeout_seconds))
    headers = auth_headers(api, api_key, base_url)
    try:
        return list_models(
            api,
            base_url,
            api_key,
            local or LocalSettings(),
            get=lambda url: get_within(http, url, headers=headers),
        )
    except httpx.HTTPError as exc:
        raise ProviderError(f"Nothing answered at {base_url.rstrip('/')} ({exc})") from exc
    finally:
        if owned:
            http.close()
