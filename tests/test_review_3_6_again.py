"""What a second review found in the fixes of the first (tests named
test_review_3_6_*): each fails on 05309433 but where it says it is a guard."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from sealedlore.engine import session as session_module
from sealedlore.engine.plot_md import PLOT_FILE_MOST
from sealedlore.engine.session import StorySession
from sealedlore.models.config import Config, ProviderConfig
from sealedlore.models.lore import LoreEntry
from sealedlore.models.node import Node
from sealedlore.models.story import Story
from sealedlore.providers.mock import MockChatProvider
from sealedlore.storage import disk, keychain
from sealedlore.storage.first_turn import first_turn
from sealedlore.storage.paths import story_dir
from sealedlore.storage.repository import (
    StoryBundle,
    copy_story,
    delete_story,
    load_config,
    load_story_bundle,
    read_api_log,
    save_config,
    save_story_bundle,
)
from sealedlore.storage.scenario import (
    bundle_from_scenario,
    read_scenario,
    scenario_bytes,
    scenario_from_bundle,
)
from tests.test_review_3_6_engine import CALLED, CELLAR, asked_for_a_picture, by_hand, gate, say
from tests.test_review_3_6_plots import story, swap
from tests.test_review_3_6_storage import _full

# --- 1: words the author took out, in the templates a swap keeps -----------------------

FARM = """---
title: The Farm
---
# World
John keeps REMOVE-ME in the barn.

# Characters
## John Reed
- role: player

John mends fences.
## Elena Ruiz
- role: player

A medic who trusts John.

# Opening
- location: The barn
- mode: as written

John waits for Elena.
"""


def shared(bundle) -> tuple[str, StoryBundle]:
    """The scenario file made of the story, and a story made from it."""
    raw = scenario_bytes(scenario_from_bundle(bundle))
    return raw.decode(), bundle_from_scenario(read_scenario(Path("f.json"), raw))


def test_words_taken_out_of_a_text_arent_shared_in_its_template():
    from sealedlore.models.character import Character

    bundle = story(FARM)
    swap(bundle, "John Reed", Character(name="Mae Hollis"))
    assert bundle.story.world_bible == "Mae keeps REMOVE-ME in the barn."
    bundle.story.world_bible = "A farm."
    raw, theirs = shared(bundle)
    assert "REMOVE-ME" not in raw
    # A text left as it was still follows whoever plays the part next.
    swap(theirs, "Mae Hollis", Character(name="Tom Vale"))
    assert theirs.story.setup.opening_text == "Tom waits for Elena."
    assert theirs.story.world_bible == "A farm."


@pytest.mark.parametrize("after", ["edited", "as it was"])
def test_a_shared_entry_brought_from_sillytavern_says_only_what_it_says_now(after: str):
    from sealedlore.models.character import Character
    from sealedlore.models.lore import lore_fingerprint
    from sealedlore.storage.tavern_lore import lore_from_book

    raw_entry = {
        "uid": 0,
        "key": ["REMOVE-KEY", "mill", "/mil+s/i"],
        "comment": "REMOVE-TITLE",
        "content": "REMOVE-TEXT",
        "order": 7,
    }
    (entry,) = lore_from_book({"entries": {"0": raw_entry}}).entries
    entry.condensed, entry.condensed_from = "REMOVE-SHORT", lore_fingerprint(entry.content)
    card = Character(name="Ada", summary="A miller.", condensed="REMOVE-CARD", condensed_from="old")
    before = entry.model_dump()
    if after == "edited":
        entry.content, entry.title, entry.keywords = "A mill.", "The mill", ["mill"]
    bundle = StoryBundle(story=Story(title="The Farm"), lore=[entry], cast=[card])
    raw, theirs = shared(bundle)
    assert "REMOVE-CARD" not in raw and card.condensed == "REMOVE-CARD"  # the story's own stays
    if after == "edited":
        assert "REMOVE" not in raw
        assert theirs.lore[0].tavern.fields == {
            **before["tavern"]["fields"],
            "key": ["mill", "/mil+s/i"],
            "comment": "The mill",
            "content": "A mill.",
        }
    else:
        assert {**theirs.lore[0].model_dump(), "embedding_hash": None} == before


def test_a_template_kept_by_an_edited_text_still_follows_the_part():
    """A guard: the words the author wrote since name whoever plays it now."""
    from sealedlore.models.character import Character

    bundle = story(FARM)
    swap(bundle, "John Reed", Character(name="Mae Hollis"))
    bundle.story.world_bible = "Mae sweeps the barn."
    _raw, theirs = shared(bundle)
    swap(theirs, "Mae Hollis", Character(name="Tom Vale"))
    assert theirs.story.world_bible == "Tom sweeps the barn."


# --- 2: a new key, the keychain locked at the start and the save failing ----------------


def test_a_new_key_never_goes_to_the_old_address_though_the_old_key_wasnt_read(
    tmp_path, monkeypatch, memory_keychain
):
    old, new = "https://models.example.org/v1", "https://other.example.net/v1"
    save_config(
        Config(providers=[ProviderConfig(name="farm", base_url=old, api_key="sk-old")]), tmp_path
    )
    keychain.forget()
    # Locked as the app starts: the key isn't read.
    with monkeypatch.context() as locked:

        def no(*_args) -> None:
            raise keychain.Locked()

        locked.setattr(keychain, "_get", no)
        config = load_config(tmp_path)
    assert config.providers[0].api_key == ""
    farm = config.providers[0]
    farm.base_url, farm.api_key = new, "sk-new"
    farm.key_saved_for = "https://other.example.net"
    with monkeypatch.context() as full:
        _full(full)
        with pytest.raises(OSError):
            save_config(config, tmp_path)
    keychain.forget()
    after = load_config(tmp_path).providers[0]
    assert (after.base_url, after.api_key) == (old, "sk-old")
    # With room, the pair as the author gave it.
    keychain.forget()
    save_config(config, tmp_path)
    keychain.forget()
    after = load_config(tmp_path).providers[0].sendable()
    assert (after.base_url, after.api_key, after.key_withheld) == (new, "sk-new", "")


OLD, NEW = "https://models.example.org", "https://other.example.net"


class Crash(BaseException):
    """The process ended here."""


def _crash_at(monkeypatch, step: int) -> list[str]:
    """The app ending just before the `step`th thing a save does: a file put
    in place, or an entry of the keychain changed."""
    from sealedlore.storage import atomic

    done: list[str] = []

    def stopping(name: str, real):
        def tried(*args, **kwargs):
            if len(done) == step:
                raise Crash()
            done.append(name)
            return real(*args, **kwargs)

        return tried

    monkeypatch.setattr(atomic, "replace", stopping("file", atomic.replace))
    monkeypatch.setattr(keychain, "_set", stopping("set", keychain._set))
    monkeypatch.setattr(keychain, "_delete", stopping("delete", keychain._delete))
    return done


@pytest.mark.parametrize("known", [True, False])
@pytest.mark.parametrize("change", ["moved", "swapped", "renamed", "password"])
@pytest.mark.parametrize("step", range(8))
def test_a_save_stopped_anywhere_leaves_no_key_beside_anothers_address(
    tmp_path, monkeypatch, memory_keychain, change: str, known: bool, step: int
):
    """Each key goes only to the place it was entered for, whatever was on the
    disk and in the keychain when the app ended."""
    password = "farm:hay@" if change == "password" else ""
    farm = ProviderConfig(
        name="farm", base_url=f"https://{password}models.example.org/v1", api_key="sk-old"
    )
    mill = ProviderConfig(name="mill", base_url=f"{NEW}/v1", api_key="sk-new")
    given = [farm, mill] if change == "swapped" else [farm]
    save_config(Config(providers=given), tmp_path)
    keychain.forget()
    config = load_config(tmp_path)
    if change == "swapped":
        config.providers[0].name, config.providers[1].name = "mill", "farm"
    else:
        moved = config.providers[0]
        moved.name = "barn" if change == "renamed" else "farm"
        moved.base_url = f"https://{password.replace('hay', 'oats')}other.example.net/v1"
        moved.api_key, moved.key_saved_for = "sk-new", NEW
    if not known:
        keychain.forget()  # locked as the app started: what it holds isn't known
    with monkeypatch.context() as crashing:
        done = _crash_at(crashing, step)
        try:
            save_config(config, tmp_path)
        except Crash:
            assert len(done) == step
    keychain.forget()
    for provider in load_config(tmp_path).providers:
        sent = provider.sendable()
        assert (sent.api_key, sent.key_saved_for) in {
            ("sk-old", OLD),
            ("sk-new", NEW),
            ("", OLD),
            ("", NEW),
        }
        if sent.api_key:
            assert sent.key_saved_for in sent.base_url.replace("farm:hay@", "").replace(
                "farm:oats@", ""
            )
        assert "oats" not in sent.base_url or "other.example.net" in sent.base_url
        assert "hay" not in sent.base_url or "models.example.org" in sent.base_url
    # Saved again, all of it is as the author gave it.
    keychain.forget()
    save_config(config, tmp_path)
    keychain.forget()
    after = {p.name: p.sendable() for p in load_config(tmp_path).providers}
    assert {name: p.base_url for name, p in after.items()} == {
        p.name: p.base_url for p in config.providers
    }
    assert {name: p.api_key for name, p in after.items()} == {
        p.name: p.api_key for p in config.providers
    }
    assert all(value in {"sk-old", "sk-new"} for value in map(lambda p: p.api_key, after.values()))


# --- 3: lore changed since the turn it was chosen for ------------------------------------


@pytest.mark.parametrize("replaced", [False, True])
@pytest.mark.parametrize("words", ["{{user}} knows STRIKE-THIS", "Ada knows STRIKE-THIS"])
def test_the_picture_writer_reads_lore_as_it_stands_now(tmp_path: Path, words: str, replaced: bool):
    session, provider, _ = gate(tmp_path, lore_whole_share=0.0)
    well = LoreEntry(title="The old well", content=words, keywords=["well"], priority=1)
    session.bundle.lore.append(well)
    say(session, "I look down the well.")
    assert "Ada knows STRIKE-THIS" in asked_for_a_picture(session, provider)
    if replaced:
        changed = well.model_copy(update={"content": "KEEP-THIS"})
        session.bundle.lore[session.bundle.lore.index(well)] = changed
    else:
        well.content = "KEEP-THIS"
    session.save()
    sent = asked_for_a_picture(session, provider)
    assert "STRIKE-THIS" not in sent and "KEEP-THIS" in sent


def test_the_picture_writer_reads_a_part_of_an_entry_as_the_turn_was_sent_it(tmp_path: Path):
    """A guard: an entry too long for its room goes as it went with the turn,
    and once changed, as much of it as has room."""
    session, provider, _ = gate(tmp_path, lore_whole_share=0.0, lore_limit="tokens")
    session.config.lore_token_cap = 600
    long = "\n\n".join(f"Stone {n} of the well has moss on it, and a mark." for n in range(200))
    well = LoreEntry(title="The old well", content=f"FIRST-WORDS.\n\n{long}", keywords=["well"])
    session.bundle.lore.append(well)
    say(session, "I look down the well.")
    (sent,) = session.last_retrieval.entries
    assert len(sent.content) < len(well.content)
    assert sent.content.strip() in asked_for_a_picture(session, provider)
    well.content = f"OTHER-WORDS.\n\n{long}"
    after = asked_for_a_picture(session, provider)
    assert "OTHER-WORDS" in after and "FIRST-WORDS" not in after
    assert long not in after


# --- 4: a log write that has stalled, and quitting ----------------------------------------


@pytest.mark.parametrize("way", ["let_go", "close"])
def test_a_stalled_log_write_never_holds_the_story_from_being_left(
    tmp_path: Path, monkeypatch, way: str
):
    """Quitting, and opening another story, waited for it as long as it took;
    and what came after it was written into a story that could be deleted by
    then."""
    monkeypatch.setattr(session_module, "CLOSE_LOG_SECONDS", 0.2, raising=False)
    bundle = StoryBundle(story=Story(title="The Farm"))
    save_story_bundle(bundle, root=tmp_path)
    session = StorySession(bundle, Config(), MockChatProvider([""]), root=tmp_path)
    began, release, wrote = threading.Event(), threading.Event(), []
    real = session_module.append_api_log

    def stalled(story_id, entry, **how):
        wrote.append(entry["kind"])
        began.set()
        release.wait(20)
        real(story_id, entry, **how)

    monkeypatch.setattr(session_module, "append_api_log", stalled)
    worker = threading.Thread(target=lambda: session._log("first_request", {}), daemon=True)
    worker.start()
    assert began.wait(5)
    # Another call's entry waits its turn, and its thread for nothing.
    other = threading.Thread(target=lambda: session._log("second_request", {}), daemon=True)
    other.start()
    other.join(5)
    waited_for = not other.is_alive()
    leaving = threading.Thread(target=getattr(session, way), daemon=True)
    leaving.start()
    leaving.join(5)
    left = not leaving.is_alive()
    delete_story(bundle.story.id, root=tmp_path)
    release.set()
    for thread in (leaving, other, worker):
        thread.join(5)
    assert left and waited_for
    # Nothing more is written for it, by whoever is late, and it stays deleted.
    session._log("late_request", {})
    assert wrote == ["first_request"]
    assert not story_dir(bundle.story.id, tmp_path).exists()


def test_entries_from_many_threads_are_all_in_the_log_once_each(tmp_path: Path):
    bundle = StoryBundle(story=Story(title="The Farm"))
    save_story_bundle(bundle, root=tmp_path)
    session = StorySession(bundle, Config(), MockChatProvider([""]), root=tmp_path)
    given: list[str] = []

    def log(lane: int) -> None:
        for number in range(60):
            given.append(session._log("scene_request", {"n": [lane, number]}))

    threads = [threading.Thread(target=log, args=(lane,)) for lane in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(20)
    session.close()
    entries = read_api_log(bundle.story.id, tmp_path)
    assert sorted(entry["id"] for entry in entries) == sorted(given)
    for lane in range(8):  # each thread's own in the order it gave them
        assert [e["n"][1] for e in entries if e["n"][0] == lane] == list(range(60))


# --- 8: a file larger than it may be ------------------------------------------------------


def test_a_file_past_its_limit_isnt_read_to_the_end(tmp_path: Path, monkeypatch):
    path, right = tmp_path / "huge.md", tmp_path / "right.md"
    path.write_bytes(b"x" * (4 * PLOT_FILE_MOST))
    right.write_bytes(b"x" * PLOT_FILE_MOST)
    read: list[int] = []
    opened = Path.open

    class Counted:
        def __init__(self, handle) -> None:
            self.handle = handle

        def read(self, size: int = -1) -> bytes:
            data = self.handle.read(size)
            read.append(len(data))
            return data

        def __enter__(self):
            return self

        def __exit__(self, *_exc) -> None:
            self.handle.close()

    with monkeypatch.context() as counted:
        counted.setattr(Path, "open", lambda self, *a, **k: Counted(opened(self, *a, **k)))
        counted.setattr(Path, "read_bytes", lambda self: Counted(opened(self, "rb")).read())
        with pytest.raises(OSError, match="larger than any file of its kind"):
            disk.read_bytes(path, limit=PLOT_FILE_MOST)
    assert read and sum(read) <= PLOT_FILE_MOST + 1
    assert len(disk.read_bytes(path)) == 4 * PLOT_FILE_MOST  # with no limit, all of it
    assert len(disk.read_bytes(right, limit=PLOT_FILE_MOST)) == PLOT_FILE_MOST


# --- 9: the card the author set, after the story is opened again -----------------------------


def reopened(session: StorySession, provider, root: Path) -> StorySession:
    session.save()
    return StorySession(
        load_story_bundle(session.story.id, root=root),
        session.config,
        provider,
        root=root,
        estimator=session.estimator,
        learn_corrections=False,
    )


@pytest.mark.parametrize("again", [False, True])
@pytest.mark.parametrize("way", ["undo", "regenerate", "change"])
def test_what_continue_moved_is_put_back_after_a_reload_too(tmp_path: Path, way: str, again: bool):
    session, provider, script = gate(tmp_path, plot=CALLED)
    say(session, "I walk up the road.")
    by_hand(session)
    script.scene = {"scene_closed": True, "gist": "Ada waited.", "location": "The road"}
    list(session.continue_passage())
    script.scene = {"location": "The road again"}
    list(session.continue_passage())
    assert session.story.scene.location == "The road again"
    assert [entry.location for entry in session.scene_log_on_path()] == [CELLAR]
    if again:
        session = reopened(session, provider, tmp_path)
    script.scene = {}
    assert session.scene_changed_here()
    if way == "undo":
        assert session.undo_scene_update()
    elif way == "regenerate":
        list(session.regenerate())
    else:
        list(session.revise_passage(session.path()[-1].id, "shorter"))
    assert session.story.scene.location == CELLAR
    assert session.scene_log_on_path() == []
    assert not session.scene_changed_here()


def moved_on(tmp_path: Path):
    """A passage whose card the author set, then carried on to another place
    and past the end of a scene."""
    session, provider, script = gate(tmp_path, plot=CALLED)
    say(session, "I walk up the road.")
    by_hand(session)
    script.scene = {"scene_closed": True, "gist": "Ada waited.", "location": "The road"}
    list(session.continue_passage())
    script.scene = {}
    return session, provider


def test_the_card_as_set_follows_what_changes_every_card(tmp_path: Path):
    session, _ = moved_on(tmp_path)
    session.path()[-1].meta.scene_by_hand.card.present_others = ["Bram Hollis"]
    ada = session.cast[0]
    session.remove_character(ada.id)
    assert session.undo_scene_update()
    assert session.story.scene.location == CELLAR
    assert ada.id not in session.path()[-1].meta.scene.present_character_ids


def test_another_take_with_the_story_gone_on_stands_where_the_author_set_it(tmp_path: Path):
    session, provider = moved_on(tmp_path)
    passage = session.path()[-1]
    say(session, "I wait.")
    list(session.regenerate(passage.id))
    session = reopened(session, provider, tmp_path)
    taken = session.path()[-3]
    assert taken.id != passage.id and taken.meta.scene.location == CELLAR
    session.delete_from(session.path()[-2].id)
    assert session.story.scene.location == CELLAR
    assert session.scene_log_on_path() == []
    # The first take is as it was, with what was added to it.
    session.switch_take(taken.id, -1)
    assert session.story.scene.location == "The road"
    assert session.undo_scene_update() and session.story.scene.location == CELLAR


def test_a_branch_begun_with_the_same_words_can_be_undone_too(tmp_path: Path):
    session, provider = moved_on(tmp_path)
    passage = session.path()[-1]
    list(session.rewrite_from(passage.id, passage.content, name="The same"))
    session = reopened(session, provider, tmp_path)
    assert session.path()[-1].id != passage.id
    assert [entry.location for entry in session.scene_log_on_path()] == [CELLAR]
    assert session.undo_scene_update()
    assert session.story.scene.location == CELLAR and session.scene_log_on_path() == []


# --- 10: the opening turn that waits to be sent ------------------------------------------------


def waiting_story(root: Path) -> StoryBundle:
    bundle = StoryBundle(story=Story(title="My own"))
    bundle.story.defaults.main_model = "m-story"
    bundle.first_turn = "I knock."
    save_story_bundle(bundle, root=root)
    return load_story_bundle(bundle.story.id, root=root)


def test_a_copy_of_a_story_not_begun_has_its_opening_turn(tmp_path: Path):
    bundle = waiting_story(tmp_path)
    copy = copy_story(bundle.story.id, title="Copy", root=tmp_path)
    assert first_turn(copy.story.id, tmp_path) == "I knock."


def test_a_backup_of_a_story_not_begun_has_its_opening_turn(tmp_path: Path):
    from sealedlore.storage.archive import import_archive, write_archive

    bundle = waiting_story(tmp_path)
    path = tmp_path / "b.json"
    write_archive(path, bundle, [])
    assert "I knock." in path.read_text(encoding="utf-8")
    other = tmp_path / "other"
    restored = import_archive(path, root=other)
    assert first_turn(restored.story.id, other) == "I knock."
    # Never in what is made to be shared.
    assert b"I knock." not in scenario_bytes(scenario_from_bundle(bundle))


def test_an_opening_turn_is_gone_once_it_has_been_answered_and_not_before(tmp_path: Path):
    bundle = waiting_story(tmp_path)
    story_id = bundle.story.id
    turn = Node(id="u1", kind="user", speaker_id="ada", content="I knock, twice.")
    bundle.nodes.append(turn)
    bundle.story.active_leaf_id = "u1"
    save_story_bundle(bundle, root=tmp_path)  # sent, and no answer yet
    assert first_turn(story_id, tmp_path) == "I knock."
    answer = Node(id="a1", kind="assistant", speaker_id="", parent_id="u1", content="Nobody.")
    bundle.nodes.append(answer)
    bundle.story.active_leaf_id = "a1"
    save_story_bundle(bundle, root=tmp_path)
    assert first_turn(story_id, tmp_path) == ""
    assert not (story_dir(story_id, tmp_path) / "first_turn.json").exists()
