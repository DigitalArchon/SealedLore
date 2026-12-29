"""What the review of 3.6.0rc2 found in the window: here what its fixes rest on
beneath it (Dec 2026). Each test fails on the code before its fix, unless it
says it holds what a fix must leave as it was. Every key and address is made up."""

from __future__ import annotations

import json
from pathlib import Path

from sealedlore.models.config import Config, MediaEndpoint, ProviderConfig, rebind_keys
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
