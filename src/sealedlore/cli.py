"""Terminal client for SealedLore's engine.

Creates, lists, exports, imports and duplicates stories, drafts one from a
premise, and plays one in the terminal (`chat`), through the same engine the
desktop app uses. Handy for scripting and for checking the engine without a
window; run with --mock to try it without an endpoint.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from sealedlore import __version__, no_telemetry
from sealedlore.core_dumps import no_core_dumps
from sealedlore.engine.archival import chapter_number, turns_in
from sealedlore.engine.authoring import current_value, describe, format_value
from sealedlore.engine.dice import DIFFICULTY_ORDER, chance_for, chip_text, tier_for
from sealedlore.engine.drafting import StoryDraft
from sealedlore.engine.export import CHAT_USER_NAME, markdown_user_name, render_markdown
from sealedlore.engine.prompt import TurnRequest, as_shown
from sealedlore.engine.prompt_edits import texts_in_force
from sealedlore.engine.reasoning import config_params, config_reasoning
from sealedlore.engine.response_style import PRESETS, label_for
from sealedlore.engine.routing import config_route
from sealedlore.engine.session import SessionNotice, StorySession
from sealedlore.models.character import Character
from sealedlore.models.config import (
    DEFAULT_BASE_URL,
    DEFAULT_STORY_MODEL,
    ENDPOINT_SEPARATOR,
    Config,
    ProviderConfig,
    _same_host,
    credentials,
    endpoint_service,
    in_the_clear,
    key_origin,
    key_problem,
    rebind_keys,
    recommended_models,
    recommended_reference,
    recommended_story_model,
    require_https,
    shown,
)
from sealedlore.models.lore import LoreEntry
from sealedlore.models.node import (
    CHAT_USER_ID,
    DIRECTOR_SPEAKER_ID,
    NARRATOR_SPEAKER_ID,
    AgencyMode,
    Difficulty,
    NpcScope,
    ResponseStyle,
)
from sealedlore.models.story import Story, new_story_style
from sealedlore.providers import make_session_provider
from sealedlore.providers.base import ChatProvider, ChatRequest, ProviderError, TextDelta
from sealedlore.providers.embeddings import EmbeddingBackend
from sealedlore.providers.local_embeddings import make_embeddings
from sealedlore.providers.mock import MockChatProvider
from sealedlore.storage import folder_lock, keychain
from sealedlore.storage.archive import ArchiveError, import_archive, write_archive
from sealedlore.storage.atomic import is_the_disks, read_json, save_problem
from sealedlore.storage.formats import NewerStory
from sealedlore.storage.images import all_image_files, reference_files
from sealedlore.storage.paths import (
    config_file,
    data_home,
    hidden_by_store_python,
    is_safe_story_id,
    stories_dir,
)
from sealedlore.storage.repository import (
    StoryBundle,
    config_newer,
    copy_story,
    delete_story,
    iter_api_log,
    load_config,
    load_story_bundle,
    save_config,
    save_new_story,
)
from sealedlore.storage.scenario import (
    ScenarioError,
    bundle_from_scenario,
    fresh_playthrough,
    read_scenario,
    scenario_from_bundle,
    write_scenario,
)
from sealedlore.tree import active_path, sibling_position

AGENCY_MODES: tuple[AgencyMode, ...] = ("fiat", "plausible", "contested", "dice")

HELP = """\
Commands
  /help                  this list
  /quit                  leave (everything is already saved)
  /cast                  list the cast
  /cast add <name> | <summary>
  /hold <name>           play a character (the model may not write them)
  /present <name,...>    set who is in the scene (cast or anyone else)
  /scene <situation>     set the scene's situation line
  /where <location>      set the location
  /privacy on|off        who can know what happens here: only those present, or everyone
  /undo-scene            take back the scene change the last read made
  /speaker <name|narrator|director>
  /ooc <text>            attach an out-of-character addendum to the next turn
  /mode <fiat|plausible|contested|dice>
  /dice [skill|general] [trivial|easy|standard|hard|desperate]
                         what the next dice roll uses (skill = one of the tiers of
                         the character you play)
  /reroll                roll again for the last dice turn and write a new take
  /npc <all|choice|name,...>
                         who the model voices: everyone here, its choice, or these
  /len <preset|text>     length for the next turn: adaptive, brief, standard,
                         two_paragraphs, descriptive, literary — or your own wording
  /style <preset|text>   the story's default length (same choices)
  /regen                 another take on the last passage (kept beside it, not over it)
  /begin [name]          start an unplayed story from its opening, playing <name>
  /undo                  delete the last exchange (your turn and its reply)
  /ask <question>        a Question: ask the model something out of character
  /review <complaint>    have the model propose changes to the story's settings
                         (shown only; to apply, run the review in the app)
  /path                  the active path
  /inspect               the assembled prompt, section by section
  /budget                token budget breakdown
  /summaries             the chapter summaries standing in for archived turns
  /archive               archive the oldest chunk now, without waiting for the budget
  /lore                  list the lorebook
  /lore add <title> | <content> | <kw1,kw2>
  /retrieval             what lore the last turn injected, and why

Anything else is your turn, spoken by the current speaker."""


def saved_settings(root: Path | None) -> Config:
    """config.json, or why it can't be used, in words. Never the defaults in
    its place: a command that saves would put them over it."""
    try:
        return load_config(root=root)
    except (OSError, ValueError, RecursionError) as exc:
        why = save_problem(exc, writing=False).splitlines()[0]
        damaged = (
            ""
            if isinstance(exc, OSError)
            else " Open SealedLore's window: it keeps the file as it is beside a new one, and "
            "carries on with what can be read."
        )
        raise SystemExit(
            f"The settings can't be read ({config_file(root)}: {why}). Nothing was changed."
            + damaged
        ) from exc


def build_provider(config: Config, *, mock: bool) -> ChatProvider:
    """The one provider every call goes through: it sends each request to
    the endpoint its model names (providers/endpoints.py)."""
    if mock:
        return MockChatProvider()
    if config.active_provider() is None:
        raise SystemExit(
            "No provider configured. Run `sealedlore configure --api-key ...`, or pass --mock."
        )
    return make_session_provider(config)


def cmd_configure(args: argparse.Namespace) -> int:
    """Save an endpoint. `--name` (the default endpoint, where a model named
    without an endpoint goes) or `--endpoint-name` (another endpoint beside
    it: "Anthropic", reached as "Anthropic::claude-opus-5-5", and made the
    default only with `--make-default` or when it is the first)."""
    root: Path | None = args.data_dir
    config = saved_settings(root)
    if (found := config_newer(root)) is not None:
        raise SystemExit(
            f"These settings were saved by a newer SealedLore (format {found}): configure "
            "them there, or in the app's Settings, which asks before saving over them."
        )
    if args.endpoint_name is not None and args.name is not None:
        raise SystemExit("Give --name (the default endpoint) or --endpoint-name, not both.")
    name = args.endpoint_name if args.endpoint_name is not None else (args.name or "default")
    if ENDPOINT_SEPARATOR in name:
        raise SystemExit(f"An endpoint's name can't hold '{ENDPOINT_SEPARATOR}'.")
    if args.base_url is not None:
        try:
            # Assignment below skips the model's validator; check here so the
            # answer comes now and not at the next start.
            require_https(args.base_url)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
    # A key no header can carry: said, never echoed (models/config.py).
    if args.api_key is not None and (problem := key_problem(args.api_key, name)):
        raise SystemExit(problem)
    existing = next((p for p in config.providers if p.name == name), None)
    # Where each saved key goes before this changes any (`warn_if_plain`),
    # and the config as saved, for where each key is for (`rebind_keys`).
    before = [(p.base_url, p.api_key) for p in config.providers]
    saved = config.model_copy(deep=True)
    # A new endpoint starts at nano-gpt's address; one already saved keeps
    # its own unless --base-url gives another (`--make-default`, or a key
    # alone, used to point it at nano-gpt, and send the key given there).
    provider = existing or ProviderConfig(name=name, base_url=DEFAULT_BASE_URL)
    if args.base_url is not None:
        provider.base_url = args.base_url
    if args.api_key is not None:
        provider.api_key = args.api_key
    if args.api is not None:
        provider.api = args.api
    if args.model is not None:
        provider.model = args.model
    elif existing is None:
        # The default storyteller as this endpoint names it: Anthropic's own
        # API knows Sonnet 4.6 as claude-sonnet-4-6, not NanoGPT's id; Tinfoil,
        # Chutes and Kitani start on their own (models/config.py SERVICE_MODELS).
        if endpoint_service(provider.base_url, provider.api) not in ("", "nanogpt"):
            provider.model = recommended_story_model(provider.base_url, provider.api)
        else:
            provider.model = recommended_reference(DEFAULT_STORY_MODEL, [provider], name)
    first = not config.providers
    if existing is None:
        if first:
            # A first setup starts with the recommended models for the small
            # per-turn calls, as Settings does; a blank one already saved stays.
            # (The lore model's default is NanoGPT's id, which another service's
            # own replaces.)
            for field, model in recommended_models(provider.base_url, provider.api).items():
                if getattr(config, field) in (None, "", Config.model_fields[field].default):
                    setattr(config, field, model)
        config.providers.append(provider)
    if args.endpoint_name is None or args.make_default or first:
        config.active_provider_name = name
    if args.key_storage is not None:
        config.key_storage = args.key_storage
    # A key given now is for this address; one kept from before stays for the
    # place it was saved for, and goes nowhere else (no question here).
    moves = rebind_keys(saved, config)
    if args.api_key:
        # Given again as it was, it is for this address all the same: told from
        # a kept one by its text alone, it was held back for good.
        for move in moves:
            if move.holder is provider:
                move.allow()
        moves = [move for move in moves if move.holder is not provider]
    # A key, or a password in the address, given now beside a plain http
    # address on another machine is confirmed for it (`warn_if_plain` says
    # so); one kept from before is sent there only once confirmed.
    typed = args.api_key is not None or bool(credentials(args.base_url))
    if typed and in_the_clear(provider.base_url):
        provider.key_in_clear_for = key_origin(provider.base_url)
    save_config(config, root=root)
    default = " (the default endpoint)" if config.active_provider_name == name else ""
    print(
        f"Saved endpoint {name!r}{default} -> {shown(provider.base_url)} "
        f"(model: {provider.model or 'unset'})"
    )
    if not default:
        print(f"Its models are named {name}::<model id> in Settings and stories.")
    if provider.api_key:
        print(f"API key: {key_place(config, f'provider:{name}', root)}")
    for move in moves:
        mine = move.slot == f"provider:{name}"
        print(
            f"The API key saved for {move.slot.removeprefix('provider:')} was saved for "
            f"{move.saved_for}, so it isn't sent to {move.now}. "
            + (
                'Give it again with --api-key to use it there, or --api-key "" if that '
                "server needs none."
                if mine
                else "Enter its key for the new address in Settings to use one there."
            ),
            file=sys.stderr,
        )
    warn_if_plain(provider, before, typed=typed)
    return 0


def warn_if_plain(provider: ProviderConfig, before: list[tuple[str, str]], *, typed: bool) -> None:
    """Said when the endpoint's key would go over plain http to another
    machine on the local network, where anyone on that network can read it.
    `typed`: the key, or the password in the address, was given now, beside
    the address: that confirms it for there (`key_in_clear_for`), and the
    warning says so, once (not again for what went there already). Kept from
    before and never confirmed: it is held back, nothing sent, and said with
    the way out (nothing is taken as confirmed: the author, Nov 14 2026).
    This endpoint is the one place configure can send a key somewhere new:
    pictures, embeddings and private scenes take the chat endpoint's key
    only to its own host (Config.images() and the rest)."""
    password = credentials(provider.base_url)
    if not in_the_clear(provider.base_url) or not (provider.api_key.strip() or password):
        return
    if not typed:
        held = provider.sendable().key_withheld
        if held:
            print(held, file=sys.stderr)
        return
    if any(
        key == provider.api_key
        and credentials(url) == password
        and _same_host(url, provider.base_url)
        for url, key in before
    ):
        return  # said when it was first given
    what = (
        "the API key goes"
        if provider.api_key.strip()
        else ("the password written into the address goes")
    )
    print(
        f"Warning: {shown(provider.base_url)} is plain http to another machine on your "
        f"network: {what} unencrypted, and anyone on that network can read it (a café's or a "
        "hotel's Wi-Fi too). Given here, it is sent there; use the server's https:// address "
        "if it has one.",
        file=sys.stderr,
    )


def key_place(config: Config, slot: str, root: Path | None) -> str:
    """Where a saved key went, for the author to know."""
    if slot in config.keychain_slots:
        return f"kept in {keychain.where()}"
    why = (
        "by choice (--key-storage file)"
        if config.key_storage == "file"
        else (keychain.last_problem or keychain.problem() or "")
    )
    return f"kept in plain text in {config_file(root)}" + (f": {why}" if why else "")


def cmd_new(args: argparse.Namespace) -> int:
    root: Path | None = args.data_dir
    story = Story(title=args.title, style=new_story_style())
    if args.model:
        story.defaults.main_model = args.model
    save_new_story(StoryBundle(story=story), root=root)
    print(f"Created story {story.title!r}\n  id: {story.id}")
    return 0


def cmd_generate(args: argparse.Namespace) -> int:
    root: Path | None = args.data_dir
    config = saved_settings(root)
    provider = build_provider(config, mock=args.mock)
    active = config.active_provider()
    chat_model = active.model if active else None
    model = args.model or config.authoring_model or chat_model or ""
    draft = StoryDraft(
        provider,
        args.premise,
        model,
        texts=texts_in_force(config.prompt_edits),
        route=config_route(config, "authoring", model),
        reasoning=config_reasoning(config, "side", model),
    )
    print(f"Drafting with {draft.model}…", flush=True)
    try:
        for _ in draft.stream():
            pass
        bundle, warnings = draft.build(root=root)
    except (ProviderError, ValueError) as exc:
        print(f"Could not draft the story: {exc}", file=sys.stderr)
        return 1
    print(f"Created story {bundle.story.title!r}\n  id: {bundle.story.id}")
    print(f"  cast: {', '.join(c.name for c in bundle.cast)}")
    for warning in warnings:
        print(f"  left out: {warning}")
    print("  run `sealedlore chat <id>` and /begin <name> to start from the opening")
    return 0


def cmd_scenario_export(args: argparse.Namespace) -> int:
    root: Path | None = args.data_dir
    try:
        bundle = load_story_bundle(args.story_id, root=root)
    except (FileNotFoundError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1
    try:
        write_scenario(args.file, scenario_from_bundle(bundle, reference_files(bundle, root)))
    except ScenarioError as exc:
        print(exc, file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"Couldn't write {args.file}: {exc.strerror or exc}", file=sys.stderr)
        return 1
    print(f"Exported {bundle.story.title!r} to {args.file}")
    return 0


def cmd_scenario_import(args: argparse.Namespace) -> int:
    root: Path | None = args.data_dir
    try:
        scenario = read_scenario(args.file)
    except ScenarioError as exc:
        print(exc, file=sys.stderr)
        return 1
    # Without any picture whose hidden data can't be removed here: the
    # window draws such a one again (a GIF, a BMP), which takes its Qt.
    bundle = bundle_from_scenario(scenario, only_clean=True)
    save_new_story(bundle, root=root)
    print(f"Created story {bundle.story.title!r}\n  id: {bundle.story.id}")
    for notice in bundle.notices:
        print(f"  {notice}")
    print("  run `sealedlore chat <id>` and /begin <name> to start from the opening")
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    root: Path | None = args.data_dir
    try:
        bundle = load_story_bundle(args.story_id, root=root)
        # As the app exports it: a private scene's messages left out, its
        # approved summary standing in for them.
        path = StorySession.model_nodes(active_path(bundle.nodes, bundle.story.active_leaf_id))
    except (FileNotFoundError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1
    try:
        if args.markdown:
            args.file.write_text(
                render_markdown(
                    bundle.story.title,
                    path,
                    bundle.cast,
                    user_name=markdown_user_name(bundle.story, bundle.cast),
                ),
                encoding="utf-8",
            )
        else:
            write_archive(
                args.file,
                bundle,
                iter_api_log(bundle.story.id, root=root),
                all_image_files(bundle.story.id, root),
            )
    except OSError as exc:
        print(f"Couldn't write {args.file}: {exc.strerror or exc}", file=sys.stderr)
        return 1
    if args.markdown:
        print(f"Wrote {len(path)} messages of {bundle.story.title!r} to {args.file}")
    else:
        print(f"Archived {bundle.story.title!r} ({len(bundle.nodes)} messages) to {args.file}")
    return 0


def cmd_import(args: argparse.Namespace) -> int:
    root: Path | None = args.data_dir
    try:
        # As `scenario import`: no picture comes in that can't be cleaned here.
        bundle = import_archive(args.file, root=root, only_clean=True)
    except ArchiveError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(f"Imported {bundle.story.title!r}\n  id: {bundle.story.id}")
    for notice in bundle.notices:
        print(f"  {notice}")
    return 0


def cmd_duplicate(args: argparse.Namespace) -> int:
    root: Path | None = args.data_dir
    try:
        source = load_story_bundle(args.story_id, root=root)
    except (FileNotFoundError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1
    title = f"{source.story.title} (copy)"
    try:
        if args.settings_only:
            bundle = fresh_playthrough(source, title, reference_files(source, root))
            save_new_story(bundle, root=root)
        else:
            bundle = copy_story(args.story_id, title=title, root=root)
    except OSError as exc:
        print(
            f"Couldn't copy {source.story.title!r}: {save_problem(exc)}. Nothing of the copy "
            "was kept.",
            file=sys.stderr,
        )
        return 1
    print(f"Created {bundle.story.title!r}\n  id: {bundle.story.id}")
    return 0


def cmd_delete(args: argparse.Namespace) -> int:
    root: Path | None = args.data_dir
    try:
        bundle = load_story_bundle(args.story_id, root=root)
    except (FileNotFoundError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1
    if not args.yes:
        # No desktop trash from a terminal, so this one is for good.
        answer = input(
            f"Permanently delete {bundle.story.title!r} ({len(bundle.nodes)} messages)? [y/N] "
        )
        if answer.strip().lower() not in ("y", "yes"):
            print("Kept.")
            return 1
    delete_story(args.story_id, root=root)
    print(f"Deleted {bundle.story.title!r}")
    return 0


def cmd_check_telemetry(args: argparse.Namespace) -> int:
    """What, if anything, could send telemetry from SealedLore as it runs
    (no_telemetry.problems), once what it sends with is loaded: 0 for nothing."""
    import importlib.util

    import sealedlore.providers.sealed_ehbp  # noqa: F401 - httpx and EHBP, as the app runs with them

    for sdk in ("tinfoil", "sigstore"):  # the relay's attestation, as it loads them
        if importlib.util.find_spec(sdk) is not None:
            __import__(sdk)
    found = no_telemetry.problems()
    if found:
        print("SealedLore found what could send telemetry:", *(f"- {p}" for p in found), sep="\n")
        return 1
    print(
        "SealedLore found nothing that would send telemetry: no switch for it is set, every "
        "off switch is, no known telemetry code is loaded, and OpenTelemetry's providers, "
        "where it is installed, are its no-op ones; this checks only this copy as it runs."
    )
    return 0


def _title_as_saved(folder: Path) -> str:
    """The title in a story folder's story.json, read as it is: for a story
    this version doesn't open."""
    try:
        saved = read_json(folder / "story.json", remember=False)
    except (OSError, ValueError):
        saved = None
    title = saved.get("title") if isinstance(saved, dict) else None
    return title.strip() if isinstance(title, str) and title.strip() else "(no title)"


def cmd_list(args: argparse.Namespace) -> int:
    root: Path | None = args.data_dir
    directory = stories_dir(root)
    if not directory.exists():
        print("No stories yet.")
        return 0
    for entry in sorted(directory.iterdir()):
        try:
            bundle = load_story_bundle(entry.name, root=root)
        except NewerStory as exc:
            # Listed, with why `chat` won't open it: left out, it looked lost.
            print(
                f"{entry.name}  {_title_as_saved(entry)}  (saved by a newer SealedLore, story "
                f"format {exc.found}: open it in that version)"
            )
            continue
        except (FileNotFoundError, ValueError):
            # Not a story, one that can't be read, or a Visual Story, which
            # is played in its own app and never listed here.
            continue
        story = bundle.story
        what = f"{'chat, ' if story.chat else ''}{len(bundle.nodes)} messages"
        print(f"{story.id}  {story.title}  ({what})")
    return 0


# What the terminal offers a simple chat: its messages, nothing of a story's.
CHAT_COMMANDS = frozenset(
    {
        "quit",
        "exit",
        "q",
        "help",
        "regen",
        "undo",
        "path",
        "inspect",
        "budget",
        "summaries",
        "archive",
    }
)


# How much of a request `/inspect` prints from its start and from its end.
INSPECT_HEAD = 1_500
INSPECT_TAIL = 3_000


def _both_ends(text: str) -> str:
    """A long request's start and its end: the first 4,000 characters alone
    never got past the standing rules, and what changes from turn to turn
    (the scene, the directives, the author's turn) is at the end."""
    if len(text) <= INSPECT_HEAD + INSPECT_TAIL:
        return text
    left_out = len(text) - INSPECT_HEAD - INSPECT_TAIL
    return f"{text[:INSPECT_HEAD]}\n  … {left_out:,} characters left out …\n{text[-INSPECT_TAIL:]}"


class Repl:
    def __init__(self, session: StorySession) -> None:
        self.session = session
        # A chat's messages are the user's: as Narrator the app labelled them so.
        self.speaker_id: str = CHAT_USER_ID if session.story.chat else NARRATOR_SPEAKER_ID
        self.controlled_id: str | None = None
        self.pending_ooc: str | None = None
        self.npc_scope: NpcScope = session.story.defaults.npc_scope
        self.npc_scope_ids: tuple[str, ...] = ()
        self.agency_mode: AgencyMode = session.story.defaults.agency_mode
        self.length_hint: str | None = None
        self.response_style: ResponseStyle | None = None
        self.dice_domain: str | None = None
        self.difficulty: Difficulty = "standard"

    # --- helpers -----------------------------------------------------------

    def speaker_label(self) -> str:
        if self.speaker_id == NARRATOR_SPEAKER_ID:
            return "Narrator"
        if self.speaker_id == CHAT_USER_ID:
            return CHAT_USER_NAME
        if self.speaker_id == DIRECTOR_SPEAKER_ID:
            return "Director"
        character = next((c for c in self.session.cast if c.id == self.speaker_id), None)
        return character.name if character else "Unknown"

    def prompt_label(self) -> str:
        if self.session.story.chat:
            # A chat's messages are its user's: nobody is held, and it has no
            # outcome mode (it read "[Unknown · contested]").
            return f"[{self.speaker_label()}] "
        held = ""
        if self.controlled_id:
            character = next((c for c in self.session.cast if c.id == self.controlled_id), None)
            if character:
                held = f" holding {character.name}"
        return f"[{self.speaker_label()}{held} · {self.agency_mode}] "

    def turn_request(self, text: str) -> TurnRequest:
        return TurnRequest(
            speaker_id=self.speaker_id,
            user_text=text,
            controlled_character_id=self.controlled_id,
            ooc=self.pending_ooc,
            npc_scope=self.npc_scope,
            npc_scope_ids=self.npc_scope_ids,
            agency_mode=self.agency_mode,
            length_hint=self.length_hint,
            response_style=self.response_style,
            dice_domain=self.dice_domain,
            difficulty=self.difficulty,
        )

    def hidden(self) -> set[str]:
        """The cards and lore a plot still keeps out of the story, which the
        terminal neither lists nor takes by name, as the window's pages don't:
        nothing with Show plot on (the app's setting)."""
        if self.session.config.show_plot_spoilers:
            return set()
        return self.session.hidden_ids()

    def character(self, name: str) -> Character | None:
        """Whoever in the cast goes by this name or alias, of those the story
        shows: a name the plot is hiding is one nobody has."""
        hidden = self.hidden()
        lowered = name.strip().lower()
        for character in self.session.cast:
            if character.id in hidden:
                continue
            if character.name.lower() == lowered:
                return character
            if any(alias.lower() == lowered for alias in character.aliases):
                return character
        return None

    def resolve(self, name: str) -> Character | None:
        character = self.character(name)
        if character is None:
            print(f"  no character named {name!r}")
        return character

    # --- main loop ---------------------------------------------------------

    def run(self) -> int:
        story = self.session.story
        print(f"{story.title}  ({len(self.session.nodes)} messages) — /help for commands")
        while True:
            try:
                line = input(self.prompt_label())
            except (EOFError, KeyboardInterrupt):
                print()
                return 0
            line = line.strip()
            if not line:
                continue
            if line.startswith("/"):
                if self.command(line) is False:
                    return 0
                continue
            if self.session.in_private:
                # The terminal has no private model to send to, and a turn
                # attached here would sit under the scene unsent.
                print("  this story is in a private scene; end it in the app first")
                continue
            self.stream(self.session.send(self.turn_request(line)))
            self.pending_ooc = None
            self.length_hint = None
            self.response_style = None
            self.difficulty = "standard"
            self.report_roll()

    def stream(self, events, *, report: bool = True) -> None:
        print()
        try:
            for event in events:
                if isinstance(event, SessionNotice):
                    print(f"  · {event.text}\n")
                elif isinstance(event, TextDelta):
                    sys.stdout.write(event.text)
                    sys.stdout.flush()
        except ProviderError as exc:
            print(f"\n  provider error: {exc}")
            if exc.body:
                print(f"  {exc.body[:500]}")
            return
        except KeyboardInterrupt:
            print("\n  stopped — partial text kept")
        print("\n")
        if not report:
            return
        result = self.session.last_result
        prompt = self.session.last_prompt
        if result and prompt:
            usage = result.usage
            print(
                f"  ~{prompt.budget.total} prompt tokens estimated, "
                f"{usage.prompt_tokens} reported "
                f"(cache: {usage.cache_read_tokens} read / "
                f"{usage.cache_creation_tokens} written), "
                f"{usage.completion_tokens} out, ${usage.cost:.4f}"
            )
            if prompt.needs_archival:
                print(
                    f"  budget: {len(prompt.excluded_node_ids)} oldest messages did not fit "
                    "and were left out of this prompt — /archive, or raise the budget"
                )

    def command(self, line: str) -> bool:
        parts = line[1:].split(maxsplit=1)
        name = parts[0].lower()
        rest = parts[1].strip() if len(parts) > 1 else ""
        session = self.session
        story = session.story

        if name in {"quit", "exit", "q"}:
            return False
        if story.chat and name not in CHAT_COMMANDS:
            # Held characters, scenes, notes and dice are a story's: in a chat
            # they were stored on its messages and never sent.
            print(f"  /{name} is for stories; a chat has only its messages")
            return True
        try:
            self.run_command(name, rest)
        except ValueError as exc:
            # Refused by the story as it stands (a private scene left open
            # in the app, above all): said, and the terminal goes on, as the
            # window says it and stays open.
            print(f"  {exc}")
        session.save()
        return True

    def run_command(self, name: str, rest: str) -> None:
        session = self.session
        story = session.story
        if name == "help":
            print(HELP)
        elif name == "cast":
            self.command_cast(rest)
        elif name == "hold":
            character = self.resolve(rest)
            if character:
                # First: refused (in a private scene), nobody is taken up.
                moved = session.hold(character.id)
                self.controlled_id = character.id
                self.speaker_id = character.id
                print(
                    f"  holding {character.name}" + ("; the scene moves to them" if moved else "")
                )
        elif name == "present":
            names = [item for item in (n.strip() for n in rest.split(",")) if item]
            scene = story.scene.model_copy(deep=True)
            scene.present_character_ids = []
            scene.present_others = []
            for item in names:
                character = self.character(item)
                if character is not None:
                    scene.present_character_ids.append(character.id)
                else:
                    # Anyone else named is in the room too, as written.
                    scene.present_others.append(item)
            scene.tracked = True
            session.set_scene(scene)
            print(f"  present: {', '.join(n for n in names) or '(nobody named)'}")
        elif name == "scene":
            scene = story.scene.model_copy(deep=True)
            scene.situation = rest or None
            session.set_scene(scene)
            print("  scene updated")
        elif name == "where":
            scene = story.scene.model_copy(deep=True)
            scene.location = rest or None
            session.set_scene(scene)
            print("  location updated")
        elif name in ("privacy", "private"):
            scene = story.scene.model_copy(deep=True)
            scene.privacy = {"on": "private", "off": "public"}.get(rest.lower())
            session.set_scene(scene)
            print(f"  privacy: {scene.privacy or 'not recorded'}")
        elif name == "undo-scene":
            print("  scene change undone" if session.undo_scene_update() else "  nothing to undo")
        elif name == "speaker":
            self.command_speaker(rest)
        elif name == "ooc":
            self.pending_ooc = rest or None
            print("  OOC attached to your next turn" if rest else "  OOC cleared")
        elif name == "dice":
            self.command_dice(rest)
        elif name == "reroll":
            try:
                self.stream(session.regenerate(reroll=True))
            except ValueError as exc:
                print(f"  {exc}")
            else:
                self.report_roll()
        elif name == "mode":
            if rest in AGENCY_MODES:
                self.agency_mode = rest  # type: ignore[assignment]
                print(f"  agency mode: {rest}")
            else:
                print(f"  modes: {', '.join(AGENCY_MODES)}")
        elif name == "npc":
            self.command_npc(rest)
        elif name == "len":
            self.command_length(rest)
        elif name == "style":
            self.command_style(rest)
        elif name == "regen":
            try:
                self.stream(session.regenerate())
            except ValueError as exc:
                print(f"  {exc}")
            else:
                leaf = story.active_leaf_id
                if leaf:
                    position, count = sibling_position(session.nodes, leaf)
                    print(f"  take {position} of {count}")
        elif name == "begin":
            self.command_begin(rest)
        elif name == "undo":
            self.command_undo()
        elif name == "ask":
            if rest:
                self.stream(session.ask(rest), report=False)
            else:
                print("  /ask <question>")
        elif name == "review":
            self.command_review(rest)
        elif name == "path":
            self.command_path()
        elif name == "inspect":
            self.command_inspect()
        elif name == "budget":
            self.command_budget()
        elif name == "summaries":
            self.command_summaries()
        elif name == "archive":
            self.command_archive()
        elif name == "lore":
            self.command_lore(rest)
        elif name == "retrieval":
            self.command_retrieval()
        else:
            print(f"  unknown command {name!r} — /help")

    def command_review(self, rest: str) -> None:
        if not rest:
            print("  /review <what you'd like to be different>")
            return
        session = self.session
        try:
            review = session.review_settings(rest)
        except (ProviderError, ValueError) as exc:
            print(f"  review failed: {exc}")
            return
        if review.summary:
            print(f"  {review.summary}")
        for change in review.changes:
            print(f"\n  • {describe(change)}")
            if change.reason:
                print(f"    why: {change.reason}")
            if change.warning:
                print(f"    warning: {change.warning}")
            print(f"    now: {format_value(current_value(session.bundle, change))[:300]}")
            print(f"    proposed: {format_value(change.value)[:300]}")
        if review.director_turn:
            print(f"\n  Director turn to send: {review.director_turn}")
        if review.history_bound:
            print("  (the reviewer thinks the story so far is part of the cause)")
        for note in review.cannot_fix:
            print(f"\n  can't fix with settings: {note}")
        for finding in review.app_findings:
            print(f"\n  finding about SealedLore: {finding.problem}")
            if finding.where:
                print(f"    where: {finding.where[:300]}")
            if finding.suggestion:
                print(f"    suggestion: {finding.suggestion}")
        if review.changes:
            print(
                "\n  Shown only: this review can't be applied from the terminal. Run the "
                "review in the app (Story → Review settings…) to pick changes and apply them."
            )

    def command_begin(self, rest: str) -> None:
        held: Character | None = None
        if rest:
            held = self.resolve(rest)
            if held is None:
                return
        try:
            self.stream(self.session.begin(held.id if held else None))
        except ValueError as exc:
            print(f"  {exc}")
            return
        self.controlled_id = held.id if held else None
        self.speaker_id = held.id if held else NARRATOR_SPEAKER_ID
        if not self.session.nodes:
            print("  no opening set — write the first turn")
        elif self.session.nodes[-1].meta.model is None:
            print(self.session.nodes[-1].content + "\n")

    def command_dice(self, rest: str) -> None:
        for word in rest.lower().split():
            if word in DIFFICULTY_ORDER:
                self.difficulty = word  # type: ignore[assignment]
            elif word == "general":
                self.dice_domain = None
            else:
                self.dice_domain = word
        held = next((c for c in self.session.cast if c.id == self.controlled_id), None)
        tier = tier_for(held, self.dice_domain)
        skill = self.dice_domain or "general"
        print(
            f"  next roll: {skill} ({tier}), {self.difficulty} — "
            f"{chance_for(tier, self.difficulty)}% to succeed"
        )
        if held and held.competence.tiers:
            print(f"  skills: {', '.join(f'{d} ({t})' for d, t in held.competence.tiers.items())}")

    def report_roll(self) -> None:
        path = self.session.path()
        roll = path[-1].meta.roll if path else None
        if roll is not None:
            print(f"  {chip_text(roll)}")

    def command_undo(self) -> None:
        # In a private scene, its own last exchange: `path()` leaves the
        # scene out, and took the exchange before it, the scene with it.
        session = self.session
        path = session.full_path() if session.in_private else session.path()
        if not path:
            print("  nothing to undo")
            return
        # The whole exchange: the reply and the turn that asked for it.
        start = path[-2] if len(path) > 1 and path[-1].kind == "assistant" else path[-1]
        if start.kind != "user":
            start = path[-1]
        deletion = self.session.delete_from(start.id)
        print(f"  deleted {len(deletion.node_ids)} message(s)")

    def command_cast(self, rest: str) -> None:
        session = self.session
        if rest.startswith("add "):
            payload = rest[4:]
            name, _, summary = payload.partition("|")
            character = Character(name=name.strip(), summary=summary.strip() or None)
            session.cast.append(character)
            print(f"  added {character.name}")
            return
        # Less whoever the plot hasn't brought in yet (`hidden`).
        hidden = self.hidden()
        cast = [character for character in session.cast if character.id not in hidden]
        if not cast:
            print("  (no cast yet — /cast add <name> | <summary>)")
            return
        present = set(session.story.scene.present_character_ids)
        for character in cast:
            flags = []
            if character.id in present:
                flags.append("present")
            if character.id == self.controlled_id:
                flags.append("held by you")
            suffix = f"  [{', '.join(flags)}]" if flags else ""
            print(f"  {character.name}{suffix}")

    def command_length(self, rest: str) -> None:
        """One-off length for the next turn: a preset name, or your own words."""
        key = rest.strip().lower()
        self.response_style, self.length_hint = None, None
        if not key:
            print("  length: story default")
        elif key in PRESETS and key != "custom":
            self.response_style = key  # type: ignore[assignment]
            print(f"  length for the next turn: {PRESETS[key].label}")
        else:
            self.length_hint = rest.strip()
            print(f"  length for the next turn: {self.length_hint}")

    def command_style(self, rest: str) -> None:
        """The story's standing default. Changes the system block: one cache miss."""
        style = self.session.story.style
        key = rest.strip().lower()
        if not key:
            current = label_for(style.response_style)
            extra = f" ({style.length_target})" if style.response_style == "custom" else ""
            print(f"  story default length: {current}{extra}")
            return
        if key in PRESETS and key != "custom":
            style.response_style = key  # type: ignore[assignment]
        else:
            style.response_style = "custom"
            style.length_target = rest.strip()
        print(f"  story default length: {label_for(style.response_style)}")

    def command_speaker(self, rest: str) -> None:
        lowered = rest.lower()
        if lowered in {"narrator", "n"}:
            self.speaker_id = NARRATOR_SPEAKER_ID
        elif lowered in {"director", "d"}:
            self.speaker_id = DIRECTOR_SPEAKER_ID
        else:
            character = self.resolve(rest)
            if character is None:
                return
            self.speaker_id = character.id
        print(f"  speaker: {self.speaker_label()}")

    def command_npc(self, rest: str) -> None:
        lowered = rest.lower()
        if lowered in {"all", ""}:
            self.npc_scope, self.npc_scope_ids = "all", ()
        elif lowered in {"choice", "model", "model_choice"}:
            self.npc_scope, self.npc_scope_ids = "model_choice", ()
        else:
            names = [item for item in (n.strip() for n in rest.split(",")) if item]
            resolved = [self.resolve(item) for item in names]
            ids = tuple(c.id for c in resolved if c is not None)
            if not ids:
                return
            self.npc_scope, self.npc_scope_ids = "selected", ids
        print(f"  npc scope: {self.npc_scope}")

    def command_path(self) -> None:
        nodes = self.session.nodes
        for node in self.session.path():
            position, count = sibling_position(nodes, node.id)
            variant = f" ({position}/{count})" if count > 1 else ""
            preview = node.content.strip().replace("\n", " ")
            if len(preview) > 70:
                preview = preview[:67] + "..."
            print(f"  {node.kind[:6]:<6}{variant:<8} {preview}")

    def command_inspect(self) -> None:
        prompt = self.session.last_prompt or self.session.assemble(
            self.turn_request("(nothing typed yet)")
        )
        if not self.session.config.show_plot_spoilers:
            # As the Prompt page shows it: the storyteller's notes kept.
            prompt = as_shown(prompt)
        uses_cache = self.session.uses_cache_control()
        print(f"  model: {prompt.model or '(unset)'}  cache_control: {uses_cache}")
        for section in prompt.sections:
            print(f"  {section.name:<24} ~{section.tokens:>6} tokens")
        for marker in prompt.breakpoints:
            print(
                f"  breakpoint {marker.label:<10} message {marker.message_index} "
                f"part {marker.part_index}  "
                f"segment ~{marker.segment_tokens} / prefix ~{marker.prefix_tokens}"
            )
        payload = self.session.provider.build_payload(
            ChatRequest(
                model=self.session.model,
                messages=prompt.messages,
                params=config_params(self.session.config, "story", self.session.model),
                use_cache_control=uses_cache,
            )
        )
        print(_both_ends(json.dumps(payload, indent=2, ensure_ascii=False)))

    def command_budget(self) -> None:
        prompt = self.session.last_prompt
        if prompt is None:
            print("  nothing assembled yet — send a turn or /inspect")
            return
        report = prompt.budget
        for section, tokens in report.by_section.items():
            print(f"  {section:<12} ~{tokens:>6}")
        print(f"  total        ~{report.total} / {report.budget} ({report.utilization:.0%})")
        if report.warning:
            print("  warning: at or past 90% of the budget")
        if prompt.needs_archival:
            print(f"  {len(prompt.excluded_node_ids)} oldest messages excluded to fit")

    def command_summaries(self) -> None:
        session = self.session
        split = session.split()
        on_path = {summary.id for summary in split.summaries}
        if not session.summaries:
            print("  nothing archived yet")
        for summary in session.summaries:
            badges = []
            if summary.stale:
                badges.append("stale")
            if summary.hand_edited:
                badges.append("hand-edited")
            if summary.id not in on_path:
                badges.append("other branch")
            suffix = f"  [{', '.join(badges)}]" if badges else ""
            print(
                f"  chapter {chapter_number(session.summaries, summary)} "
                f"({len(summary.covered_node_ids)} messages){suffix}"
            )
            print(f"    {summary.content.strip()[:400]}")
        remaining = len(split.verbatim)
        print(f"  {remaining} messages still verbatim")

    def command_lore(self, rest: str) -> None:
        session = self.session
        if rest.startswith("add "):
            title, _, remainder = rest[4:].partition("|")
            content, _, keywords = remainder.partition("|")
            entry = LoreEntry(
                title=title.strip(),
                content=content.strip(),
                keywords=[word.strip() for word in keywords.split(",") if word.strip()],
            )
            session.bundle.lore.append(entry)
            print(f"  added {entry.title!r}")
            return
        # Less what the plot hasn't revealed yet, and the places the story
        # could have begun at and didn't (`hidden`).
        hidden = self.hidden()
        lore = [entry for entry in session.bundle.lore if entry.id not in hidden]
        if not lore:
            print("  (no lore yet — /lore add <title> | <content> | <kw1,kw2>)")
            return
        for entry in lore:
            marks = []
            if entry.always_on:
                marks.append("always on")
            if not entry.enabled:
                marks.append("disabled")
            if entry.keywords:
                marks.append("kw: " + ", ".join(entry.keywords))
            suffix = f"  [{'; '.join(marks)}]" if marks else ""
            print(f"  {entry.title}{suffix}")

    def command_retrieval(self) -> None:
        report = self.session.last_retrieval
        if report is None:
            print("  nothing retrieved yet — send a turn")
            return
        how = "semantic + keyword" if report.used_embeddings else "keyword matching"
        if report.fallback_reason:
            how = f"keyword matching (embeddings unavailable: {report.fallback_reason})"
        print(f"  {how}, ~{report.tokens} tokens")
        for injection in report.injected:
            print(f"    {injection.name:<30} {injection.describe()}")
        for injection in report.dropped:
            print(f"    {injection.entry.title:<30} left out: no room left this turn")
        if report.in_full_note:
            print(f"    lore from the full entries: {report.in_full_note}")

    def command_archive(self) -> None:
        session = self.session
        chunk = session.next_chunk(allow_partial=True)
        if not chunk:
            print("  not enough history to archive — the recent turns stay verbatim")
            return
        print(f"  summarising {turns_in(chunk)} turns with {session.summarization_model}…")
        try:
            summary = session.archive(chunk)
        except ProviderError as exc:
            print(f"  provider error: {exc}")
            return
        print(f"  chapter {chapter_number(session.summaries, summary)}:")
        print(f"    {summary.content.strip()}")


def build_embeddings(config: Config, root: Path | None = None) -> EmbeddingBackend | None:
    settings = config.embeddings()
    return None if settings is None else make_embeddings(settings, root)


def cmd_chat(args: argparse.Namespace) -> int:
    root: Path | None = args.data_dir
    config = saved_settings(root)
    provider = build_provider(config, mock=args.mock)
    try:
        session = StorySession.load(
            args.story_id,
            config,
            provider,
            root=root,
            learn_corrections=not args.mock,
            embeddings=build_embeddings(config, root),
        )
    except (FileNotFoundError, ValueError) as exc:
        print(f"{args.story_id}: {exc}", file=sys.stderr)
        return 1
    story = session.story
    refusal = session.privacy_held()
    if refusal is None and session.tee_chat and session.privacy(session.model).kind == "tee":
        # The app attests a TEE chat each time it opens; the terminal can't.
        refusal = "a TEE chat is attested by the app each time it opens: play it there"
    if refusal is not None:
        session.close(wait_seconds=0)
        print(f"{story.title}: {refusal}.")
        return 1
    return Repl(session).run()


# The commands that write to the data folder: each holds its lock while it
# runs, so none runs beside the app, or another, on the same folder
# (storage/folder_lock.py). Reading (list, export) goes ahead.
WRITERS = frozenset(
    {
        cmd_configure,
        cmd_new,
        cmd_generate,
        cmd_scenario_import,
        cmd_import,
        cmd_duplicate,
        cmd_delete,
        cmd_chat,
    }
)


def run_command(args: argparse.Namespace) -> int:
    # A command typed in a terminal is the author's own doing: a locked keychain
    # is asked for its password, once (keychain.users_own).
    with keychain.users_own():
        if args.func not in WRITERS:
            return int(args.func(args))
        try:
            lock = folder_lock.hold(args.data_dir)
        except folder_lock.FolderInUse as exc:
            print(exc, file=sys.stderr)
            return 1
        try:
            return int(args.func(args))
        except OSError as exc:
            if not is_the_disks(exc):
                raise
            print(f"Stopped: something couldn't be saved ({save_problem(exc)}).", file=sys.stderr)
            return 1
        finally:
            lock.release()


def not_a_folder(home: Path) -> str | None:
    """Why `home` can't be the data folder, when it or something on the way
    to it is a file: said once, for every command (`new` ended in a
    FileExistsError traceback, and `list` said there were no stories yet).
    A folder that isn't there yet is made by whichever command first saves."""
    for place in (home, *home.parents):
        try:
            if place.is_dir():
                return None
            there = place.exists() or place.is_symlink()
        except OSError:
            return None  # can't be looked at: the command says what the disk does
        if there:
            where = "" if place == home else f", so {home} can't be made"
            return (
                f"{place} is a file, not a folder{where}. SealedLore keeps its stories and "
                "settings in a folder: give --data-dir one (it is made if it isn't there yet)."
            )
    return None


def print_what_can_be_shown() -> None:
    """A character the terminal can't show is printed as "?", never raised.
    Where output isn't UTF-8 (piped or redirected on Windows, a Latin-1
    locale) the first such character in a model's text ended `chat` in a
    traceback mid-reply, the passage cut off there and paid for, and `list`
    stopped at the first title it couldn't print. Only a stream that would
    raise is touched: a UTF-8 terminal's output is as it was, and standard
    error already writes what it can't encode as an escape."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None or getattr(stream, "errors", None) != "strict":
            continue
        try:
            reconfigure(errors="replace")
        except (OSError, ValueError):  # closed, or not a stream that can change
            pass


def main(argv: Sequence[str] | None = None) -> int:
    # Before anything else, as the window does: a chat or story played here
    # is in this process's memory, and a crash must dump it nowhere.
    no_core_dumps()
    print_what_can_be_shown()
    parser = argparse.ArgumentParser(prog="sealedlore", description=__doc__)
    parser.add_argument("--version", action="version", version=f"sealedlore {__version__}")
    parser.add_argument("--data-dir", type=Path, default=None, help="override the data directory")
    subparsers = parser.add_subparsers(dest="command", required=True)

    configure = subparsers.add_parser("configure", help="save an endpoint's settings")
    configure.add_argument(
        "--name",
        default=None,
        help='the default endpoint\'s name (default: "default"): a model named without '
        "an endpoint goes there",
    )
    configure.add_argument(
        "--endpoint-name",
        default=None,
        help="another endpoint beside the default, e.g. Anthropic with its own key; its "
        "models are then chosen as NAME::model (Settings → Endpoints). Kept as the "
        "default only with --make-default, or when it is the first endpoint",
    )
    configure.add_argument(
        "--make-default",
        action="store_true",
        help="with --endpoint-name: make that endpoint the default one",
    )
    configure.add_argument(
        "--base-url",
        default=None,
        help=f"the endpoint's address (a new endpoint's default: {DEFAULT_BASE_URL}; one "
        "already saved keeps its own unless this is given)",
    )
    configure.add_argument("--api-key")
    configure.add_argument("--model")
    configure.add_argument(
        "--api",
        choices=["auto", "openai", "anthropic", "tinfoil"],
        help="what the endpoint speaks: OpenAI's /chat/completions, Anthropic's own API, or "
        "Tinfoil's, end-to-end encrypted (the default, auto, reads it from the address). "
        "Chutes speaks openai at https://llm.chutes.ai/v1, or anthropic at "
        "https://claude.chutes.ai; either way its -TEE models are always sent end-to-end "
        "encrypted (partial privacy), its others in the clear",
    )
    configure.add_argument(
        "--key-storage",
        choices=["keychain", "file"],
        help="where every API key is kept: the system keychain (the default, when "
        "there is one) or config.json in plain text",
    )
    configure.set_defaults(func=cmd_configure)

    new = subparsers.add_parser("new", help="create a story")
    new.add_argument("title")
    new.add_argument("--model")
    new.set_defaults(func=cmd_new)

    generate = subparsers.add_parser(
        "generate", help="draft a whole story (world, cast, lore, opening) from a premise"
    )
    generate.add_argument("premise")
    generate.add_argument("--model", help="the drafting model (default: the authoring model)")
    generate.add_argument("--mock", action="store_true", help="use the scripted mock provider")
    generate.set_defaults(func=cmd_generate)

    listing = subparsers.add_parser("list", help="list stories")
    listing.set_defaults(func=cmd_list)

    scenario = subparsers.add_parser("scenario", help="export or import a base story")
    scenario_commands = scenario.add_subparsers(dest="scenario_command", required=True)
    export = scenario_commands.add_parser("export", help="write a story's setup to a file")
    export.add_argument("story_id")
    export.add_argument("file", type=Path)
    export.set_defaults(func=cmd_scenario_export)
    load = scenario_commands.add_parser("import", help="create a new story from a file")
    load.add_argument("file", type=Path)
    load.set_defaults(func=cmd_scenario_import)

    export_story = subparsers.add_parser(
        "export", help="write a story backup (everything), or Markdown with --markdown"
    )
    export_story.add_argument("story_id")
    export_story.add_argument("file", type=Path)
    export_story.add_argument(
        "--markdown", action="store_true", help="readable prose of the active branch only"
    )
    export_story.set_defaults(func=cmd_export)
    import_story = subparsers.add_parser("import", help="restore a story backup")
    import_story.add_argument("file", type=Path)
    import_story.set_defaults(func=cmd_import)

    duplicate = subparsers.add_parser("duplicate", help="copy a story (everything, by default)")
    duplicate.add_argument("story_id")
    duplicate.add_argument(
        "--settings-only", action="store_true", help="the same setup as a new, unplayed story"
    )
    duplicate.set_defaults(func=cmd_duplicate)
    delete = subparsers.add_parser("delete", help="delete a story permanently")
    delete.add_argument("story_id")
    delete.add_argument("--yes", action="store_true", help="don't ask for confirmation")
    delete.set_defaults(func=cmd_delete)

    check = subparsers.add_parser(
        "check-telemetry",
        help="say whether anything here could send telemetry (README, Your data and privacy)",
    )
    check.set_defaults(func=cmd_check_telemetry)

    chat = subparsers.add_parser("chat", help="run a conversation in the terminal")
    chat.add_argument("story_id")
    chat.add_argument("--mock", action="store_true", help="use the scripted mock provider")
    chat.set_defaults(func=cmd_chat)

    args = parser.parse_args(argv)
    if not is_safe_story_id(getattr(args, "story_id", None) or "_"):
        # The author's own characters are kept in a folder laid out as a
        # story's, under an id of their own: never a story to open, copy,
        # export or delete from here (storage/collection.py).
        print(f"{args.story_id!r} is not a story's id", file=sys.stderr)
        return 1
    home = args.data_dir or data_home()
    if (problem := not_a_folder(home)) is not None:
        print(problem, file=sys.stderr)
        return 1
    hidden = hidden_by_store_python(home)
    if hidden is not None:
        print(
            f"Warning: this is the Microsoft Store's Python, which keeps {home} inside its "
            f"own package, in {hidden}: uninstalling it deletes your stories. Use Python "
            "from python.org (the manual's Windows section).",
            file=sys.stderr,
        )
    return run_command(args)


if __name__ == "__main__":
    raise SystemExit(main())
