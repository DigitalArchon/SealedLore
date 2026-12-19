"""A tiny OpenAI-compatible endpoint for driving SealedLore without a real model.

usage: fake_server.py PORT TAG   (TAG is written into every prose reply)
Logs one line per request to stdout so a test can see what was called.
"""

import base64
import json
import re
import struct
import sys
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT, TAG = int(sys.argv[1]), sys.argv[2]


def png() -> bytes:
    raw = b"".join(b"\x00" + bytes([200, 60, 40]) * 64 for _ in range(48))

    def chunk(kind, data):
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 64, 48, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


# A turn holding this is refused as Kitani's free tier refuses one.
FREE_TIER_TEST = "KITANI-FREE-TIER-TEST"


def text_of(messages) -> str:
    out = []
    for m in messages:
        c = m.get("content")
        if isinstance(c, str):
            out.append(c)
        elif isinstance(c, list):
            out.extend(b.get("text", "") for b in c if isinstance(b, dict))
    return "\n".join(out)


def looks_for(text: str) -> list[dict]:
    """The look pick (engine/look_pick.py): everyone in their second picture,
    so a walk sees a look change."""
    block = text.split("THE PEOPLE AND THEIR PICTURES:", 1)[-1]
    block = block.split("THE AUTHOR'S TURN:", 1)[0].split("THE LATEST PASSAGE:", 1)[0]
    rows = []
    for person in block.strip().split("\n\n"):
        lines = person.strip().splitlines()
        if not lines:
            continue
        name = lines[0].split(" (shown now as", 1)[0].strip()
        handles = [line[2:].split(":", 1)[0].strip() for line in lines[1:] if line.startswith("- ")]
        if name and handles:
            rows.append({"name": name, "picture": handles[min(1, len(handles) - 1)], "missing": ""})
    return rows


def draft_for(text: str) -> dict:
    """A story drafted from a premise (engine/authoring.py): a small setup,
    with the author's own characters (each under a "## Name" heading in the
    request) in its cast, each with what this story changes of them."""
    own = [name.strip() for name in re.findall(r"^## (.+)$", text, re.M)]
    cast = [{"name": "Wren", "summary": "A courier who carries medicine.", "playable": True}]
    cast += [
        {"name": name, "playable": False, "in_this_story": f"{name} runs the clinic. ({TAG})"}
        for name in own
    ]
    return {
        "title": f"A drafted story ({TAG})",
        "description": "Medicine through the snow.",
        "world": "A frozen county, four winters after the end of the world.",
        "cast": cast,
        "supporting": [],
        "lore": [],
        "play_as": "Wren",
        "opening": "Snow at the clinic door, and a knock.",
        "starting_scene": {"location": "The clinic", "present": [c["name"] for c in cast]},
        "style": {},
        "agency_mode": "contested",
    }


def sort_for(text: str) -> dict:
    """Start from your own text (engine/paste_start.py): each numbered
    paragraph placed by how it reads, and the people of the lab walk's paste."""
    places = []
    for number, para in re.findall(r"^\[(\d+)\] (.*)$", text, re.M):
        para = para.strip()
        if para.startswith("I "):
            places.append({"n": int(number), "place": "opening"})
        elif para.endswith(":") and len(para) < 40:
            places.append({"n": int(number), "place": "heading"})
        elif para.startswith("Tom"):
            places.append({"n": int(number), "place": "character", "who": "Tom"})
        else:
            places.append({"n": int(number), "place": "world"})
    people = [
        ("Mara", "A survivor who keeps her brother alive."),
        ("Tom", "Mara's brother, nineteen."),
    ]
    return {
        "paragraphs": places,
        "player": "Mara",
        "characters": [
            {"name": name, "known_as": [], "one_line": line, "from_an_existing_work": None}
            for name, line in people
        ],
        "starting_scene": {
            "location": "The pharmacy on Mill Street",
            "situation": f"The dead are at the door. ({TAG})",
            "present": ["Mara", "Tom"],
        },
        "title": f"A pasted story ({TAG})",
    }


def reply_for(body) -> str:
    text = text_of(body.get("messages", []))
    if '{"paragraphs": [{"n": 1, "place": "world"}' in text:
        return json.dumps(sort_for(text))
    wanted = re.search(r"Reply with a JSON array of (\d+) strings and nothing else", text)
    if wanted:
        # Suggest… and the choices after each passage (suggest.rules): what
        # the author's character might do next.
        options = ["I bar the back door.", "I look at Tom's arm.", "I listen at the window."]
        return json.dumps([f"{o} ({TAG})" for o in options[: int(wanted.group(1))]])
    if '{"entries": [' in text and '"kind": "person"' in text:
        # Find the people (engine/lore_people.py): an entry whose title names
        # a sheriff is a person's, the rest are left as lore.
        found = re.search(r"^\[(\d+)\] [^\n]*Sheriff", text, re.M)
        entries = []
        if found:
            entries.append(
                {
                    "n": int(found.group(1)),
                    "kind": "person",
                    "name": "Ada Hale",
                    "aliases": ["the sheriff"],
                    "summary": f"Hellsville's sheriff. ({TAG})",
                }
            )
        return json.dumps({"entries": entries})
    if '{"name": "their full name", "gender": "male" or "female"' in text:
        # Someone made up for a part the player left to the story
        # (swap.make_up): the first of these names the story hasn't taken.
        taken = re.search(r"^Names already in the story: (.*)$", text, re.M)
        taken = taken.group(1).casefold() if taken else ""
        name = next(
            (n for n in ("Wren Calder", "Ash Morrow", "Tamsin Vale") if n.casefold() not in taken),
            "Tamsin Vale",
        )
        return json.dumps(
            {
                "name": name,
                "gender": "female",
                "summary": f"A drover caught on the wrong side of the pass. ({TAG})",
                "description": "Weathered, quick with a knife, slow to trust.",
                "personality": "Patient until she isn't.",
                "voice": "Few words, all of them plain.",
            }
        )
    if '{"people": [' in text and '"starts"' in text:
        return json.dumps({"people": []})
    if '"lore_new": [{"title"' in text:
        # Suggestions from the story (engine/story_suggestions.py): one new
        # entry, nothing changed.
        return json.dumps(
            {
                "lore_new": [
                    {
                        "title": "The dry water tower",
                        "keywords": ["water tower"],
                        "content": f"The town's water tower has stood dry since the second winter. ({TAG})",
                        "why": "The story keeps coming back to it.",
                    }
                ],
                "lore_change": [],
                "card_change": [],
            }
        )
    if '"scene_closed"' in text:
        return json.dumps(
            {
                "location": None,
                "time_of_day": None,
                "situation": None,
                "privacy": None,
                "arrived": [],
                "left": [],
                "scene_closed": None,
                "shortcuts": [],
            }
        )
    if '"happened"' in text and '"elapsed"' in text:
        return json.dumps(
            {
                "elapsed": {"amount": 10, "unit": "minutes", "quote": None},
                "ends_at": None,
                "day": None,
                "place": None,
                "facts": [],
                "happened": [],
            }
        )
    if '"greeting": "their first message in such a chat' in text:
        # Expand / Generate character profile (engine/card_fill.py).
        return json.dumps(
            {
                "summary": f"A gate guard who keeps her own counsel. ({TAG})",
                "personality": "Hard, patient.",
                "voice": "Flat and clipped.",
                "tags": ["guard", "lab"],
                "notes": None,
            }
        )
    if '"directions"' in text:
        return json.dumps({"directions": []})
    if '"play_as": "a cast member\'s name"' in text:
        return json.dumps(draft_for(text))
    if '{"references": [' in text and '"prompt"' in text:
        # A picture's prompt writer (engine/image_prompt.py): none of the
        # pictures offered, a prompt of its own.
        return json.dumps(
            {"references": [], "prompt": f"A farmhouse porch at dusk, snow on the rail. ({TAG})"}
        )
    if 'Reply with JSON only: {"prompt"' in text:
        # A video's prompt writer (engine/video_prompt.py).
        return json.dumps({"prompt": f"Snow drifts past the porch light. ({TAG})"})
    if '{"looks": [{"name"' in text:
        return json.dumps({"looks": looks_for(text)})
    if '"pick"' in text:
        return json.dumps({"pick": []})
    if "JSON array" in text or "JSON list" in text:
        return "[]"
    if "Carry it on from exactly there" in text:
        # Continue (turn.continue): more of the passage, never the passage
        # again, which Continue rightly drops as a repeat.
        return f"Somewhere up the street a shutter bangs twice in the wind. ({TAG}-MORE)"
    if "summar" in text.lower() and "scene" in text.lower() and TAG.startswith("PRIVATE"):
        return (
            f"In private they spoke of the town's debts and agreed to meet at dawn. ({TAG}-SUMMARY)"
        )
    return (
        "The dust settles over the main street of Doomsville as the saloon doors swing. "
        f"John eases back on his heels and lets the silence do the talking. ({TAG})"
    )


def log(line: str) -> None:
    sys.stdout.write(f"[{PORT}] {line}\n")
    sys.stdout.flush()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        log(f"{self.command} {self.path}")

    def _json(self, status, obj):
        data = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.startswith("/v1/models"):

            def model(mid):
                return {
                    "id": mid,
                    "name": mid,
                    "context_length": 128000,
                    "owned_by": "fake",
                    "architecture": {"modality": "text->text", "output_modalities": ["text"]},
                    "pricing": {"prompt": "0.000001", "completion": "0.000003"},
                }

            return self._json(
                200,
                {"data": [model("fake/storyteller"), model("fake/private"), model("fake/small")]},
            )
        if self.path.startswith("/sdapi/v1/sd-models"):
            # AUTOMATIC1111 / Forge (providers/local_images.py): one checkpoint,
            # titled with its hash as a hashed one is.
            return self._json(
                200,
                [
                    {
                        "title": "lab-sd15.safetensors [0123456789]",
                        "model_name": "lab-sd15",
                        "filename": "/models/Stable-diffusion/lab-sd15.safetensors",
                    }
                ],
            )
        if self.path.startswith("/v1/image-models"):
            return self._json(
                200,
                {
                    "data": [
                        {
                            "id": "fake/painter",
                            "name": "Fake Painter",
                            "supported_parameters": {
                                "resolutions": ["1k", "2k"],
                                "max_input_images": 4,
                                "max_images": 2,
                            },
                            "pricing": {"per_image": {"1k": 0.03, "2k": 0.06}},
                        }
                    ]
                },
            )
        return self._json(404, {"error": "no such route"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        if self.path.startswith("/v1/chat/completions"):
            if FREE_TIER_TEST in text_of(body.get("messages", [])[-1:]):
                # Kitani's free tier refusing a request (providers/streaming.py
                # FINAL_REFUSALS), for a turn that asks for it.
                return self._json(
                    429,
                    {
                        "error": {
                            "message": "Free tier limit reached",
                            "type": "free_tier_limit",
                            "code": "free_tier_limit",
                        }
                    },
                )
            text = reply_for(body)
            kind = "json" if text[:1] in "{[" else "prose"
            tail = text_of(body.get("messages", []))[-90:]
            log(f"  -> {kind}: {tail!r}")
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()

            def send(obj):
                self.wfile.write(b"data: " + json.dumps(obj).encode() + b"\n\n")
                self.wfile.flush()

            words = text.split(" ")
            try:
                for i in range(0, len(words), 6):
                    piece = " ".join(words[i : i + 6]) + (" " if i + 6 < len(words) else "")
                    send({"id": f"chatcmpl-{PORT}-{i}", "choices": [{"delta": {"content": piece}}]})
                send(
                    {
                        "id": f"chatcmpl-{PORT}",
                        "choices": [{"delta": {}, "finish_reason": "stop"}],
                        "usage": {
                            "prompt_tokens": 1200,
                            "completion_tokens": len(words),
                            "cost": 0.0012,
                        },
                    }
                )
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                log("  client closed the stream early")
            return
        if self.path.startswith("/v1/embeddings"):
            inputs = body.get("input") or []
            rows = [
                {"index": i, "embedding": [((hash(t) >> k) % 7) / 7.0 for k in range(1024)]}
                for i, t in enumerate(inputs)
            ]
            return self._json(200, {"data": rows, "usage": {"prompt_tokens": 10 * len(inputs)}})
        if self.path.startswith(("/sdapi/v1/txt2img", "/sdapi/v1/img2img")):
            count = int(body.get("batch_size") or 1)
            log(f"  -> {count} picture(s) for {body.get('override_settings', {})}")
            picture = base64.b64encode(png()).decode()
            info = json.dumps({"all_seeds": list(range(1, count + 1))})
            return self._json(200, {"images": [picture] * count, "info": info})
        if self.path.startswith("/sdapi/v1/interrupt"):
            return self._json(200, {})
        if self.path.startswith("/v1/images/generations"):
            picture = {"b64_json": base64.b64encode(png()).decode()}
            return self._json(200, {"data": [picture] * int(body.get("n") or 1), "cost": 0.03})
        return self._json(404, {"error": "no such route"})


ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
