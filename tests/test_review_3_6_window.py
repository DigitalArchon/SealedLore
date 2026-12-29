"""What the review of 3.6.0rc2 found in the window: here what its fixes rest on
beneath it (Dec 2026). Each test fails on the code before its fix, unless it
says it holds what a fix must leave as it was. Every key and address is made up."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sealedlore.models.config import (
    Config,
    EmbeddingProviderConfig,
    MediaEndpoint,
    ProviderConfig,
    rebind_keys,
)
from sealedlore.storage import keychain
from sealedlore.storage.repository import (
    copy_config,
    keep_refilled,
    load_config_or_recover,
    refill_keys,
    save_config,
)
from tests.test_keychain_unlock import KEY, ring  # noqa: F401 - a fixture

NANO = "https://nano-gpt.com/api/v1"
ELSEWHERE = "https://api.elsewhere.example/v1"

# --- 1, 3, 4: keys a locked keychain held back ---------------------------------------


def _forget_places(root: Path) -> None:
    """The settings as saved before the place a key is for was recorded."""
    path = root / "config.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    for holder in [*data["providers"], data["image_endpoint"]]:
        holder["key_saved_for"] = ""
    path.write_text(json.dumps(data), encoding="utf-8")


def test_a_key_held_back_since_before_places_were_recorded_is_for_the_address_it_was_saved_with(
    ring,  # noqa: F811
    tmp_path: Path,
):
    """Locked at the start, its place wasn't recorded; its address edited before it
    could be read, it was then taken as saved for the new one."""
    _forget_places(tmp_path)
    config, _notice = load_config_or_recover(root=tmp_path)
    assert config.active_provider().api_key == ""
    after = config.model_copy(deep=True)
    after.providers[0].base_url = ELSEWHERE
    assert rebind_keys(config, after) == []
    save_config(after, root=tmp_path)

    keychain.forget()
    ring.locked = False
    config, notice = load_config_or_recover(root=tmp_path)
    provider = config.active_provider()
    assert provider.api_key == KEY and provider.key_saved_for == "https://nano-gpt.com"
    assert provider.sendable().api_key == "" and "saved for https://nano-gpt.com" in notice


def test_what_the_keychain_has_under_a_name_is_for_whoever_had_the_name():
    """An endpoint taken out while its key couldn't be read, and another with no key
    given its name: what comes back under it is still the first one's."""
    before = Config(
        providers=[
            ProviderConfig(name="A", base_url=NANO, key_saved_for="https://nano-gpt.com"),
            ProviderConfig(name="B", base_url="http://127.0.0.1:11434/v1"),
        ],
        active_provider_name="B",
        keychain_slots=["provider:A"],
    )
    after = Config(
        providers=[ProviderConfig(name="A", base_url="http://127.0.0.1:11434/v1")],
        active_provider_name="A",
    )
    assert rebind_keys(before, after, {"A": "B"}) == []
    assert after.providers[0].key_saved_for == "https://nano-gpt.com"


def test_a_save_while_unlock_reads_the_keys_deletes_none(ring, tmp_path: Path):  # noqa: F811
    """Unlock reads the keys on a thread, and the window puts them in the settings
    after: a save in between took them for keys the author had emptied."""
    save = Config(
        providers=[
            ProviderConfig(name="default", base_url=NANO, api_key=KEY),
            ProviderConfig(
                name="local", base_url="https://bob:hunter2@llm.example/v1", api_key="sk-2"
            ),
        ],
        active_provider_name="default",
        image_endpoint=MediaEndpoint(base_url="https://pictures.example/v1", api_key="sk-3"),
    )
    ring.locked = False
    save_config(save, root=tmp_path)
    stored = dict(ring.inner.store)
    assert len(stored) == 4  # three keys and an address

    keychain.forget()
    ring.locked = True
    config, _notice = load_config_or_recover(root=tmp_path)
    ring.locked = False
    copy, _note = refill_keys(copy_config(config), tmp_path)
    save_config(config, root=tmp_path)  # anything the window saves for
    assert ring.inner.store == stored
    assert len(keep_refilled(config, copy, tmp_path)) == 4
    assert config.image_endpoint.api_key == "sk-3"
    assert config.providers[1].base_url == "https://bob:hunter2@llm.example/v1"

    # In the settings now, one the author empties goes.
    config.providers[0].api_key = ""
    save_config(config, root=tmp_path)
    assert KEY not in ring.inner.store.values() and len(ring.inner.store) == 3


# --- found by the network review: an address dropped as the settings are read ---------

_HOLDERS = {
    "provider:Router": ("providers", 1),
    "embeddings": ("embedding_provider",),
    "images": ("image_endpoint",),
    "videos": ("video_endpoint",),
    "private": ("private_provider",),
}


def _everywhere() -> Config:
    """A key of its own for everything a key can be for, each at a place of its own."""
    return Config(
        providers=[
            ProviderConfig(name="Main", base_url="https://main.example/v1", api_key="sk-main"),
            ProviderConfig(name="Router", base_url="https://a.example/v1", api_key="sk-provider"),
        ],
        active_provider_name="Main",
        embedding_provider=EmbeddingProviderConfig(
            base_url="https://b.example/v1", api_key="sk-embeddings"
        ),
        image_endpoint=MediaEndpoint(base_url="https://c.example/v1", api_key="sk-images"),
        video_endpoint=MediaEndpoint(base_url="https://d.example/v1", api_key="sk-videos"),
        private_provider=ProviderConfig(
            name="private", base_url="https://e.example/v1", api_key="sk-private", model="m"
        ),
    )


def _where_each_goes(config: Config) -> dict[str, str]:
    """Each key a request would carry, and the address it would go to."""
    sending = [p.sendable() for p in config.providers]
    sending += [config.embeddings(), config.images(), config.videos()]
    if (private := config.private()) is not None:
        sending.append(private.sendable())
    return {one.api_key: one.base_url for one in sending if one is not None and one.api_key}


def _keys(config: Config) -> dict[str, str]:
    return {slot: holder.api_key for slot, holder in keychain.slots(config) if holder.api_key}


def _damaged(root: Path, change) -> Config:
    """The settings from before places were recorded, `change`d by hand."""
    path = root / "config.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    others = [data[name] for name in ("embedding_provider", "image_endpoint", "video_endpoint")]
    for holder in [*data["providers"], *others, data["private_provider"]]:
        holder["key_saved_for"] = ""
    change(data)
    path.write_text(json.dumps(data), encoding="utf-8")
    keychain.forget()  # another start
    config, notice = load_config_or_recover(root=root)
    assert "couldn't be read" in notice
    return config


@pytest.mark.parametrize("storage", ("keychain", "file"))
@pytest.mark.parametrize("slot", _HOLDERS)
def test_a_key_whose_address_couldnt_be_read_goes_nowhere_until_it_is_entered_again(
    slot, storage, tmp_path: Path
):
    """Its address dropped as damaged, the key went to the default in its place:
    NanoGPT's, or the chat endpoint's."""
    saved = _everywhere()
    saved.key_storage = storage
    save_config(saved, root=tmp_path)
    every = _keys(saved)
    before = _where_each_goes(saved)
    assert len(before) == 6

    def change(data: dict) -> None:
        holder = data
        for step in _HOLDERS[slot]:
            holder = holder[step]
        holder["base_url"] = holder["base_url"].replace(".example", " .example")

    config = _damaged(tmp_path, change)
    assert _keys(config) == every  # none is lost
    others = {key: address for key, address in before.items() if key != every[slot]}
    assert _where_each_goes(config) == others

    # Nor once the window has saved what it read, and started again.
    save_config(config, root=tmp_path)
    keychain.forget()
    config, notice = load_config_or_recover(root=tmp_path)
    assert _keys(config) == every and _where_each_goes(config) == others
    assert "couldn't be read" in notice and "enter it again in Settings" in notice

    # The address entered again: the key goes there on the author's word alone.
    after = config.model_copy(deep=True)
    holder = dict(keychain.slots(after))[slot]
    holder.base_url = saved_address = dict(keychain.slots(saved))[slot].base_url
    (move,) = rebind_keys(config, after)
    assert (move.slot, move.now) == (slot, saved_address.removesuffix("/v1"))
    assert _where_each_goes(after) == others
    move.allow()
    assert _where_each_goes(after) == before


@pytest.mark.parametrize("slot", [slot for slot in _HOLDERS if slot != "provider:Router"])
def test_nor_does_the_key_of_an_endpoint_that_couldnt_be_read_at_all(slot, tmp_path: Path):
    saved = _everywhere()
    save_config(saved, root=tmp_path)
    config = _damaged(tmp_path, lambda data: data.update({_HOLDERS[slot][0]: "torn"}))
    assert _keys(config) == _keys(saved)
    save_config(config, root=tmp_path)
    keychain.forget()
    config, _notice = load_config_or_recover(root=tmp_path)
    every = _keys(saved)
    assert _keys(config) == every
    assert _where_each_goes(config) == {
        key: address for key, address in _where_each_goes(saved).items() if key != every[slot]
    }


def test_nor_does_one_whose_endpoint_takes_the_chat_endpoints_address(tmp_path: Path):
    """Pictures and embeddings with keys of their own and no address: the chat
    endpoint's, which is the one that couldn't be read."""
    saved = _everywhere()
    saved.embedding_provider.base_url = saved.image_endpoint.base_url = ""
    save_config(saved, root=tmp_path)
    config = _damaged(
        tmp_path, lambda data: data["providers"][0].update(base_url="https://main .example/v1")
    )
    assert set(_where_each_goes(config)) == {"sk-provider", "sk-videos", "sk-private"}
    save_config(config, root=tmp_path)
    config, _notice = load_config_or_recover(root=tmp_path)
    after = config.model_copy(deep=True)
    after.providers[0].base_url = "https://main.example/v1"
    moves = rebind_keys(config, after)
    assert [move.slot for move in moves] == ["provider:Main", "embeddings", "images"]
    assert set(_where_each_goes(after)) == {"sk-provider", "sk-videos", "sk-private"}


def test_a_key_whose_place_couldnt_be_read_isnt_taken_as_saved_for_its_address(tmp_path: Path):
    save_config(_everywhere(), root=tmp_path)
    config = _damaged(tmp_path, lambda data: data["providers"][1].update(key_saved_for=5))
    assert "sk-provider" not in _where_each_goes(config)
    assert _keys(config)["provider:Router"] == "sk-provider"


def test_a_password_in_an_address_that_couldnt_be_read_stays_in_the_keychain(tmp_path: Path):
    saved = _everywhere()
    typed = "https://alice:secret@a.example/v1"
    saved.providers[1].base_url = typed
    save_config(saved, root=tmp_path)
    config = _damaged(
        tmp_path, lambda data: data["providers"][1].update(base_url="https://a .example/v1")
    )
    save_config(config, root=tmp_path)
    after = config.model_copy(deep=True)
    after.providers[1].base_url = "https://a.example/v1"
    save_config(after, root=tmp_path)
    keychain.forget()
    config, _notice = load_config_or_recover(root=tmp_path)
    assert config.providers[1].base_url == typed
