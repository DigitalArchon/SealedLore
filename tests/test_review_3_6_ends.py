"""What was left standing once what it waited for had ended (the lab round of Dec
29 2026): an attestation a Stop left behind, a search one damaged story ended."""

from __future__ import annotations

import shutil
import threading
from datetime import UTC, datetime, timedelta

import pytest

from sealedlore.models.private import Attestation
from sealedlore.providers.base import ProviderError, StreamCancelled
from sealedlore.providers.sealed_ehbp import MAX_AGE_SECONDS, Enclave, Verified
from sealedlore.storage.paths import stories_dir
from sealedlore.storage.repository import StoryBundle, save_story_bundle
from sealedlore.storage.story_search import search_stories


class _Attested:
    """An enclave whose first attestation ends only once `go` is set, after a
    Stop has ended the wait for it, and whose clocks are the test's."""

    def __init__(self, *, fails: bool = False, holds: timedelta | None = None) -> None:
        self.now, self.wall = 1000.0, datetime(2026, 12, 29, tzinfo=UTC)
        self.calls, self.go = 0, threading.Event()

        def verifier(_relay: str, _secret: str) -> Verified:
            self.calls += 1
            if self.calls == 1:
                self.go.wait(20)
                if fails:
                    raise ProviderError("no network")
            return Verified(
                hpke_public_key=f"key{self.calls}",
                enclave="e",
                tls_public_key="",
                attestation=Attestation(verified=True),
                expires_at=self.wall + holds if holds is not None else None,
            )

        self.enclave = Enclave(
            "https://relay",
            verifier=verifier,
            clock=lambda: self.now,
            wall=lambda: self.wall,
        )

    def stopped_then_done(self) -> None:
        with pytest.raises(StreamCancelled):
            self.enclave.current(stopped=lambda: True)
        attempt = self.enclave._attempt
        self.go.set()
        assert attempt.done.wait(20)

    def later(self, seconds: float) -> str:
        self.now += seconds
        self.wall += timedelta(seconds=seconds)
        return self.enclave.current().hpke_public_key


def test_an_attestation_a_stop_left_behind_is_as_old_as_it_is():
    """Taken up by the next message, whenever that came, as if just made: an
    hour later it was sealed to an hour-old key, and for five minutes more."""
    old = _Attested()
    old.stopped_then_done()
    assert old.later(3600) == "key2" and old.calls == 2

    # Soon after, it is the one attestation; and it ages from when it ended.
    soon = _Attested()
    soon.stopped_then_done()
    assert soon.later(MAX_AGE_SECONDS - 10) == "key1" and soon.calls == 1
    assert soon.later(20) == "key2"


def test_an_attestation_a_stop_left_behind_isnt_taken_past_its_own_end():
    ends = _Attested(holds=timedelta(seconds=60))
    ends.stopped_then_done()
    assert ends.later(90) == "key2"


def test_a_failure_a_stop_left_behind_doesnt_refuse_the_next_message():
    failed = _Attested(fails=True)
    failed.stopped_then_done()
    assert failed.later(5) == "key2" and failed.calls == 2


@pytest.mark.parametrize(
    "lore",
    ['[{"title": "x", "content": "y", "keywords": null}]', "[" * 100_000 + "]" * 100_000],
    ids=["no keywords", "nested deep"],
)
def test_a_damaged_story_doesnt_end_the_search_of_the_others(tmp_path, story, cast, lore):
    story.world_bible = "A harbour town in the north."
    save_story_bundle(StoryBundle(story=story, cast=cast), root=tmp_path)
    for name in ("0damaged", "zdamaged"):
        shutil.copytree(stories_dir(tmp_path) / story.id, stories_dir(tmp_path) / name)
        (stories_dir(tmp_path) / name / "lore.json").write_text(lore, encoding="utf-8")
    assert story.id in {hit.story_id for hit in search_stories("harbour", tmp_path)}
    assert list(search_stories("nothing has this", tmp_path)) == []
