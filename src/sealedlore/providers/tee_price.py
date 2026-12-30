"""The one thing nano-gpt takes out of a TEE/ reply, put back: what RedPill charged.
DA Assistant's tee_price.py (Dec 26 2026), line for line but for this docstring
(tests/test_shared_code.py).

RedPill's gateway signs the hash of the exact bytes it returns, and ends a reply with
what it cost, in `usage`: "cost":0.0001938. Since Dec 2026 nano-gpt takes that field out
on the way, streams included, and says only that it changed the reply
(X-NanoGPT-TEE-Response: sanitized), so the bytes that come are not those signed. Live,
that field was all it took out, for every model RedPill serves but the one whose replies
it rewrites (providers/tee.py, REBUILT_STREAMS): with it put back, every reply had the
very hash that was signed.

So a reply whose hash is not the one signed is tried again with a price put back
(restored). Finding one that fits is proof, not a guess: the hash is SHA-256's, of every
byte, so that a reply it fits differs from the one signed by a number called "cost" in
its `usage`, and by nothing else. Nobody is asked for the price: it is looked for, first
as the tokens times the rates RedPill has listed, then as every price there could be.

A rate here is in thousandths of a dollar per million tokens, and a price in billionths
of a dollar, which makes a price a whole number: tokens times rate.
"""

import hashlib
import json
import re
import time

# What a reply may be kept whole for: more than the longest reply a model may send.
MAX_KEPT_BYTES = 32 * 1024 * 1024
# How long prices are tried for. A listed rate fits at once; only a reply that was
# changed in some other way, or priced by a rate not listed here, comes near it.
SEARCH_SECONDS = 3
_LOOK_AT_THE_CLOCK = 2048
# A usage is read with the rest of its line, and what follows a lone one is hashed again
# for each price tried, neither of which anything could end partway. An honest usage ends
# its line, and a lone one the reply: with more than this after one, or more of them than
# this in all, no price is looked for. (SealedLore's limits, Dec 29 2026: 32 MB of usages
# on one line was hours of copying.)
AFTER_USAGE_MOST_BYTES = 64 * 1024
USAGES_MOST_BYTES = 16 * 1024 * 1024

# RedPill's rates for the models nano-gpt offers of it (its public list, Dec 26 2026):
# what is sent, what is answered, and what is sent and cached - None where it lists none,
# and charges the first. Only the order prices are tried in: one that has changed since
# is found all the same, but for a reply that has a price in each piece.
LISTED = ((1400, 4400, 260), (150, 500, 30), (200, 2500, 50), (150, 600, None),
          (1260, 3000, 220), (300, 1200, 6), (300, 1200, 10), (150, 700, 50),
          (200, 1270, 56), (200, 700, 30), (320, 3250, 30), (60, 360, 3),
          (3000, 15000, 300), (2000, 10000, 200))
# The dearest rates looked for, and the step between them: every one RedPill lists for
# what is sent or answered is a whole number of cents per million.
DEAREST_SENT, DEAREST_ANSWERED, CENT = 5000, 25000, 10

# What came of it, beside a price: MORE, that no price makes the reply the one signed,
# so that something else was changed; UNTOLD, that not every price could be tried.
MORE, UNTOLD = "more", "untold"

# `"usage":{` as it can only stand between a JSON object's keys: in a string its quotes
# would be escaped.
_USAGE = re.compile(rb'"usage":(?=\{)')


class Carried:
    """The bytes a stream carried, hashed as they come (streams.read_lines' `digest`)
    and kept, up to MAX_KEPT_BYTES, for a price to be put back in."""

    def __init__(self, rates=None):
        self.rates = rates              # nano-gpt's own for the model, often RedPill's
        self._digest = hashlib.sha256()
        self._pieces, self._length = [], 0

    def update(self, piece):
        self._digest.update(piece)
        self._length += len(piece)
        if self._length > MAX_KEPT_BYTES:
            self._pieces = []
        else:
            self._pieces.append(piece)

    def hexdigest(self):
        return self._digest.hexdigest()

    @property
    def data(self):
        """Every byte, or None where they were too many to keep."""
        return b"".join(self._pieces) if self._length <= MAX_KEPT_BYTES else None


def _count(value):
    return value if type(value) is int and 0 <= value <= 10 ** 8 else None


def _too_much(data):
    """Whether what is to be read, or hashed over and over, would take past the time there
    is for it (AFTER_USAGE_MOST_BYTES), however the reply was written."""
    first, usages, read = None, 0, 0
    for match in _USAGE.finditer(data):
        end = data.find(b"\n", match.end())
        rest = (len(data) if end < 0 else end) - match.start()
        first, usages, read = first if usages else match.start(), usages + 1, read + rest
        if rest > AFTER_USAGE_MOST_BYTES or read > USAGES_MOST_BYTES:
            return True
    return usages == 1 and len(data) - first > AFTER_USAGE_MOST_BYTES


def _places(data):
    """Where a price goes in each `usage` of the reply, and the tokens it is for:
    [(offset, sent, answered, cached)]. None where one cannot be read or has a price."""
    decoder, places = json.JSONDecoder(), []
    for match in _USAGE.finditer(data):
        start = match.end()
        end = data.find(b"\n", start)
        try:
            line = data[start:len(data) if end < 0 else end].decode("utf-8")
            usage, length = decoder.raw_decode(line)
        except (ValueError, RecursionError):
            return None
        details = usage.get("prompt_tokens_details")
        sent, answered = _count(usage.get("prompt_tokens")), _count(
            usage.get("completion_tokens"))
        cached = _count((details if isinstance(details, dict) else {}).get(
            "cached_tokens") or 0)
        if None in (sent, answered, cached) or cached > sent or "cost" in usage:
            return None
        places.append((start + len(line[:length].encode("utf-8")) - 1, sent, answered,
                       cached))
    return places


def written(price):
    """A price as the gateway writes it, which is as Rust writes a number: 0.00001135,
    but 4.05e-6 for one below a hundred-thousandth of a dollar, a short reply's."""
    if 0 < price < 10 ** 4:
        digits = str(price)
        first, rest = digits[0], digits[1:].rstrip("0")
        return f"{first}{'.' if rest else ''}{rest}e{len(digits) - 10}"
    whole, rest = divmod(price, 10 ** 9)
    return f"{whole}.{rest:09d}".rstrip("0").rstrip(".")


def _price(place, rates):
    _offset, sent, answered, cached = place
    in_, out, kept = rates
    return (sent - cached) * in_ + cached * (in_ if kept is None else kept) + answered * out


def restored(carried, signed, clock=time.monotonic, stop=None):
    """The price which, put back in the reply `carried` (a Carried, or None where its bytes
    were not kept), makes its hash the one `signed` (hexadecimal), as the gateway writes it
    - or MORE or UNTOLD. `stop`, a threading.Event, ends the search once it is set."""
    data = carried.data if carried is not None else None
    if data is None or _too_much(data):
        return UNTOLD
    places = _places(data)
    if not places:
        return MORE
    try:
        wanted = bytes.fromhex(signed)
    except ValueError:
        return MORE
    until = clock() + SEARCH_SECONDS

    def over():
        return clock() > until or (stop is not None and stop.is_set())

    listed = [rates for rates in (carried.rates, *LISTED) if rates]
    # The dearer of the two for what was cached is where a model lists no other.
    listed += [(in_, out, None) for in_, out, kept in listed if kept is not None]
    if len(places) > 1:
        return _in_each(data, places, listed, wanted, over)
    return _in_one(data, places[0], listed, wanted, over)


def _in_each(data, places, listed, wanted, over):
    """A reply with its `usage` so far in every piece has a price in every one: only the
    listed rates are tried, since each try hashes the whole reply."""
    offsets = [0, *(place[0] for place in places), len(data)]
    parts = [data[a:b] for a, b in zip(offsets, offsets[1:])]
    for rates in dict.fromkeys(listed):
        if over():
            break
        digest = hashlib.sha256(parts[0])
        for place, part in zip(places, parts[1:]):
            digest.update(b',"cost":' + written(_price(place, rates)).encode() + part)
        if digest.digest() == wanted:
            return written(_price(places[-1], rates))
    return UNTOLD


def _in_one(data, place, listed, wanted, over):
    """A reply with one `usage`, at its end: what is before the price is hashed once, and
    each price tried is a few bytes more, a million of them in about a second."""
    offset, sent, answered, cached = place
    before, after = hashlib.sha256(data[:offset] + b',"cost":'), data[offset:]

    def every_price():
        yield from (_price(place, rates) for rates in listed)
        if cached:
            # Three rates, the cached one finer than a cent: each price in turn.
            yield from range(sent * DEAREST_SENT + answered * DEAREST_ANSWERED + 1)
            return
        dearest = sent * DEAREST_SENT + answered * DEAREST_ANSWERED
        rates = (DEAREST_SENT // CENT + 1) * (DEAREST_ANSWERED // CENT + 1)
        if dearest // CENT <= rates:
            yield from range(0, dearest + 1, CENT)
            return
        for out in range(0, DEAREST_ANSWERED + 1, CENT):
            for in_ in range(0, DEAREST_SENT + 1, CENT):
                yield sent * in_ + answered * out

    for tried, price in enumerate(every_price(), 1):
        digest = before.copy()
        text = written(price)
        digest.update(text.encode() + after)
        if digest.digest() == wanted:
            return text
        if not tried % _LOOK_AT_THE_CLOCK and over():
            return UNTOLD
    return MORE
