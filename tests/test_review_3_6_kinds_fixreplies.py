"""What a review by kind of fault found (Dec 30 2026), the part about replies
that come in a shape or a size nobody expects: each fails on 80d55912 but
where it says it is a guard."""

from __future__ import annotations

import hashlib
import tracemalloc

import httpx
import pytest

from sealedlore.providers import streaming
from sealedlore.providers.base import ProviderError
from sealedlore.providers.streaming import read_lines
from sealedlore.providers.tee_price import Carried

# --- a reply in tiny pieces ------------------------------------------------------------


def _streamed(pieces) -> httpx.Response:
    client = httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, content=iter(pieces)))
    )
    return client.send(client.build_request("GET", "https://x.test/"), stream=True)


def _in_pieces(data: bytes, size: int) -> list[bytes]:
    return [data[i : i + size] for i in range(0, len(data), size)]


EVENT = b'data: {"choices":[{"delta":{"content":"ab"}}]}\n\n'


def _as_it_comes(data: bytes, size: int):
    """The pieces made as they are read, as a connection makes them."""
    return (data[i : i + size] for i in range(0, len(data), size))


def test_a_reply_sent_two_bytes_at_a_time_isnt_held_at_many_times_its_size():
    """An endpoint chooses the pieces its reply comes in, and each piece of a
    TEE reply was kept as it came: sent two bytes at a time, a reply was held
    at about 28 times its size, 0.9 GB for one of 32 MB."""
    data = EVENT * (160_000 // len(EVENT))
    carried = Carried()
    tracemalloc.start()
    try:
        lines = sum(1 for _line in read_lines(_streamed(_as_it_comes(data, 2)), carried))
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert lines == 2 * (len(data) // len(EVENT))
    assert carried.data == data and carried.hexdigest() == hashlib.sha256(data).hexdigest()
    assert peak < 4 * len(data), f"{peak / len(data):.0f} times the reply was held"


def test_a_long_line_sent_two_bytes_at_a_time_isnt_held_at_many_times_its_size():
    """The line not yet ended was kept as a list of the pieces it came in,
    so one long line sent the same way did the same to any model's reply."""
    data = b"data: " + b"x" * 100_000 + b"\n"
    tracemalloc.start()
    try:
        (line,) = read_lines(_streamed(_as_it_comes(data, 2)))
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert line == data[:-1].decode()
    # A few thousand loose pieces at most, whatever the line's length: a
    # quarter of a megabyte, which is most of this for a line so short.
    assert peak < 8 * len(data), f"{peak / len(data):.0f} times the line was held"


def test_a_very_long_line_in_small_pieces_still_costs_its_length(monkeypatch):
    """A guard: the pieces of a long line are made one a few thousand at a
    time, never the whole line again at each."""
    monkeypatch.setattr(streaming, "LINE_PIECES", 3)
    text = "data: " + "é–x" * 5000
    for size in (1, 2, 5, 64):
        (line,) = read_lines(_streamed(_in_pieces((text + "\r\n").encode(), size)))
        assert line == text


STREAM = (
    "\n\ndata: one\r\ndata: two\rdata: thrée\n\ndata: four\r\n\r\n\r\n\n\r"
    ": comment\n\r\ndata: five\r\r\r" + "data: " + "sïx " * 3000 + "\n\n\n\nlast"
).encode()


@pytest.mark.parametrize("gather", [1, 5, 64, 64 * 1024])
@pytest.mark.parametrize("size", [1, 2, 7, len(STREAM)])
def test_the_lines_and_the_hash_are_the_same_whatever_the_pieces(size, gather, monkeypatch):
    """A guard: gathered or not, joined or not, every line is as it was and
    the bytes hashed and kept are the stream's own, in order."""
    monkeypatch.setattr(streaming, "GATHER_BYTES", gather)
    monkeypatch.setattr(streaming, "LINE_PIECES", 4)
    whole = list(_streamed([STREAM]).iter_lines())
    expected = [line for index, line in enumerate(whole) if line or index == 0 or whole[index - 1]]
    digest, carried = hashlib.sha256(), Carried()
    assert list(read_lines(_streamed(_in_pieces(STREAM, size)), digest)) == expected
    assert list(read_lines(_streamed(_in_pieces(STREAM, size)), carried)) == expected
    assert digest.hexdigest() == carried.hexdigest() == hashlib.sha256(STREAM).hexdigest()
    assert carried.data == STREAM


class _Fed:
    """What a stream's reader was handed, in the order it came."""

    def __init__(self) -> None:
        self.data = b""

    def update(self, piece: bytes) -> None:
        assert isinstance(piece, bytes), "a piece is kept: never one that changes later"
        self.data += piece


class _Pieces:
    """A response of these pieces, which says how far it was read."""

    def __init__(self, pieces, fails_after: int | None = None) -> None:
        self.pieces, self.fails_after, self.taken = pieces, fails_after, 0

    def iter_bytes(self):
        for piece in self.pieces:
            if self.taken == self.fails_after:
                raise httpx.ReadError("the connection was lost")
            self.taken += 1
            yield piece


def test_what_was_gathered_is_handed_over_however_the_reading_ends(monkeypatch):
    """A guard: pieces waiting to be gathered reach the hash when the stream
    ends, when whoever reads it walks away, and when it fails."""
    pieces = _in_pieces(EVENT * 40, 3)
    # Read to its end.
    fed = _Fed()
    list(read_lines(_Pieces(pieces), fed))
    assert fed.data == b"".join(pieces)
    # Walked away from after a line: every piece taken from the stream is there.
    fed, response = _Fed(), _Pieces(pieces)
    lines = read_lines(response, fed)
    assert next(lines) == EVENT.decode().strip()
    lines.close()
    assert 0 < response.taken < len(pieces) and fed.data == b"".join(pieces[: response.taken])
    # The connection lost partway.
    fed, response = _Fed(), _Pieces(pieces, fails_after=50)
    with pytest.raises(httpx.ReadError):
        list(read_lines(response, fed))
    assert fed.data == b"".join(pieces[:50])
    # A line with no end, refused: the piece that was one too many is there too, as before.
    monkeypatch.setattr(streaming, "MAX_LINE_CHARS", 100)
    fed, response = _Fed(), _Pieces(_in_pieces(b"x" * 400, 3))
    with pytest.raises(ProviderError, match="a line of more than"):
        list(read_lines(response, fed))
    assert fed.data == b"x" * 3 * response.taken and response.taken == 34


def test_large_pieces_are_handed_on_as_they_are_and_in_order(monkeypatch):
    """A guard: a piece large enough is never copied, and what waited before
    it goes first."""
    monkeypatch.setattr(streaming, "GATHER_BYTES", 8)
    pieces = [b"ab", b"c" * 8, b"d" * 9, b"e", b"f", b"g" * 6, b"h", b"i" * 20, b"j"]
    carried = Carried()
    list(read_lines(_streamed(pieces), carried))
    assert carried._pieces == [b"ab", b"c" * 8, b"d" * 9, b"ef" + b"g" * 6, b"h", b"i" * 20, b"j"]
    assert carried.data == b"".join(pieces)
