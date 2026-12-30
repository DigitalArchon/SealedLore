"""Scenario files: converting a story to and from its shareable base, and disk I/O.

Conversions are pure; only `write_scenario` and `read_scenario` touch disk.
"""

from __future__ import annotations

import base64
import binascii
import json
from collections.abc import Collection, Mapping, Sequence
from pathlib import Path

from pydantic import ValidationError

from sealedlore.models.character import Character
from sealedlore.models.lore import LoreEntry
from sealedlore.models.scenario import SCENARIO_FORMAT, SCENARIO_VERSION, Scenario
from sealedlore.models.scene import SceneState
from sealedlore.models.story import Story, StorySetup
from sealedlore.models.supporting import SupportingCast
from sealedlore.models.swap import Swap
from sealedlore.storage.atomic import (
    CONTAINERS_USUAL,
    VALUES_USUAL,
    NumberTooLong,
    TooManyItems,
    atomic_write_bytes,
    loads,
    nests_deeper,
    utf8,
    whole_characters,
)
from sealedlore.storage.image_meta import (
    PIXELS_MOST,
    MetadataError,
    pixels_claimed,
    raster_kind,
    strip_metadata,
    stripped_or_same,
)
from sealedlore.storage.images import RECORD_FILES, VIDEOS_FILE, is_safe_relative
from sealedlore.storage.repository import StoryBundle
from sealedlore.storage.tavern_lore import clean_title, is_pattern, split_keys, their_lorebook
from sealedlore.storage.video_meta import is_mp4

SCENARIO_SUFFIX = ".sealedlore-scenario.json"


class ScenarioError(ValueError):
    """A file that isn't a scenario this version can read, said in plain words."""


def _is_empty(scene: SceneState) -> bool:
    return scene == SceneState()


def scenario_from_bundle(
    bundle: StoryBundle,
    files: Mapping[str, bytes] | None = None,
) -> Scenario:
    """`files` are the reference pictures' bytes (`storage.images.reference_files`),
    carried in the scenario so the pictures travel with it."""
    story = bundle.story
    setup = story.setup
    # A story whose starting scene was never set: the one it is in now is
    # the best guess at where it began.
    starting = setup.starting_scene if not _is_empty(setup.starting_scene) else story.scene
    # The story's own rule for it, which is built on this package.
    from sealedlore.engine.swap import set_aside_now  # noqa: PLC0415

    # Whoever wasn't picked from a "play one of these" choice is back in the
    # cast, so the next playthrough gets the choice again.
    cast = [*(card.model_copy(deep=True) for card in bundle.cast), *set_aside_now(bundle)]
    # Vectors are cached per endpoint and model, so the importer re-embeds.
    lore = [entry.model_copy(update={"embedding_hash": None}, deep=True) for entry in bundle.lore]
    supporting = [character.model_copy(deep=True) for character in bundle.supporting.characters]
    return Scenario(
        title=story.title,
        template=setup.template,
        description=setup.description,
        world_bible=story.world_bible,
        storyteller_notes=story.storyteller_notes,
        storyteller_notes_by=story.storyteller_notes_by,
        swaps=[swap.model_copy(deep=True) for swap in story.swaps],
        part_templates=dict(story.part_templates),
        opening_text=setup.opening_text,
        opening_mode=setup.opening_mode,
        opening_pictures=[p.model_copy() for p in setup.opening_pictures],
        # A fresh card: who set it, what changed and where are this
        # playthrough's, and the ids they name don't exist in another one.
        starting_scene=starting.model_copy(
            deep=True, update={"source": "author", "changes": [], "set_at_node_id": None}
        ),
        absent_at_start=list(setup.absent_at_start),
        suggested_character_id=setup.suggested_character_id,
        choose_one_of=list(setup.choose_one_of),
        start_places=list(setup.start_places),
        start_place_id=setup.start_place_id,
        placeholders=setup.placeholders.model_copy(),
        style=story.style.model_copy(deep=True),
        agency_mode=story.defaults.agency_mode,
        npc_scope=story.defaults.npc_scope,
        world_activity=story.defaults.world_activity,
        lore_firing=story.defaults.lore_firing,
        tavern_world_info=story.defaults.tavern_world_info.model_copy(),
        cast=cast,
        lore=lore,
        supporting=supporting,
        plot=story.plot.model_copy(deep=True) if story.plot is not None else None,
        picture_style=story.picture_style,
        image_style=story.image_style,
        style_picture=story.style_picture,
        background_image=story.background_image,
        mode=story.mode,
        chat_prompt=story.chat_prompt,
        chat_tail=story.chat_tail,
        reference_images=[ref.model_copy() for ref in story.reference_images],
        prompt_edits={key: edit.model_copy() for key, edit in story.prompt_edits.items()},
        reference_files={
            relative: base64.b64encode(data).decode("ascii")
            for relative, data in (files or {}).items()
        },
    )


def _decoded_files(encoded: Mapping[str, str]) -> dict[str, bytes]:
    """Reference pictures from a file, dropping any that aren't safe or
    readable, their hidden data removed where it can be."""
    files: dict[str, bytes] = {}
    for relative, text in encoded.items():
        if not is_safe_relative(relative):
            continue
        try:
            files[relative] = stripped_or_same(base64.b64decode(text, validate=True))
        except (binascii.Error, ValueError):
            continue
    return files


def leave_out_uncleaned(bundle: StoryBundle) -> list[str]:
    """For an import with nothing to draw a picture again with (the command
    line's; the window's has Qt, gui/ref_images.py `clean_incoming`): every
    picture waiting in `bundle.pending_files` whose hidden data storage can't
    remove is left out, with whatever pointed at it (`forget_pictures`). A
    GIF, BMP or TIFF (its comment, its XMP, whatever follows the picture), a
    HEIC, a JPEG the stripper can't follow: kept as it came, the story's next
    backup carried it all out again, and nothing was said. What isn't a
    picture, a video and the records stay as they are. A line for each left
    out, to be said, and one on how to keep them."""
    left: dict[str, str] = {}
    large: list[str] = []
    for relative, data in bundle.pending_files.items():
        if relative in RECORD_FILES or is_mp4(data):
            continue
        try:
            strip_metadata(data)  # stripped already where it could be: can it be?
        except MetadataError as exc:
            if raster_kind(data) is not None:
                left[relative] = str(exc)
            continue
        if pixels_claimed(data) > PIXELS_MOST:
            # The window makes such a picture smaller as it comes in: kept as
            # it came here, it held the window each time its message was built.
            large.append(relative)
    if not left and not large:
        return []
    forget_pictures(bundle, [*left, *large])
    most = PIXELS_MOST // 1_000_000
    return [
        *(
            f"Left out the picture {relative}: its hidden data couldn't be removed here ({why})."
            for relative, why in left.items()
        ),
        *(
            f"Left out the picture {relative}: it has more than {most} million pixels, more "
            "than any SealedLore shows."
            for relative in large
        ),
        "To keep such a picture, import the file in the app (File → Import…): it draws the "
        "picture again, smaller or without its hidden data, where it can.",
    ]


def forget_pictures(bundle: StoryBundle, left: Collection[str]) -> None:
    """A bundle not yet saved without these files (by their paths in the
    story's folder), and without what pointed at them, so that nothing points
    at a file that isn't there: the cards', the lore's and the story's own
    pictures, the background, the style's picture, the opening's, a drawn
    picture's record in images.json, and in videos.json a video's own record
    or its poster."""
    files = bundle.pending_files
    bundle.pending_files = {name: data for name, data in files.items() if name not in left}
    story = bundle.story
    owners = (
        *bundle.cast,
        *story.setup.set_aside,
        *bundle.supporting.characters,
        *bundle.lore,
        *(swap.original for swap in story.swaps),
        story,
    )
    for owner in owners:
        owner.reference_images = [ref for ref in owner.reference_images if ref.file not in left]
    if story.background_image in left:
        story.background_image = None
    if story.style_picture in left:
        story.style_picture = None
    story.setup.opening_pictures = [
        picture for picture in story.setup.opening_pictures if picture.file not in left
    ]
    for name in RECORD_FILES:
        if name in bundle.pending_files:
            bundle.pending_files[name] = _records_without(name, bundle.pending_files[name], left)


def _records_without(name: str, data: bytes, left: Collection[str]) -> bytes:
    """A backup's images.json or videos.json without what names a file left
    out: a drawn picture's record, a video's whose own file it is, and a
    video's poster or last frame. As it was when nothing in it does, or when
    it isn't the list of records it should be (which is said when it is read)."""
    try:
        records = loads(data.decode("utf-8")) if data else []
    except (UnicodeDecodeError, ValueError, RecursionError):
        return data
    if not isinstance(records, list) or not all(isinstance(record, dict) for record in records):
        return data

    def gone(file: object) -> bool:
        return isinstance(file, str) and file in left

    kept = [record for record in records if not gone(record.get("file"))]
    changed = len(kept) != len(records)
    if name == VIDEOS_FILE:
        for record in kept:
            for field in ("poster", "last_frame"):
                if gone(record.get(field)):
                    record[field] = ""
                    changed = True
    return utf8(json.dumps(kept, indent=2, ensure_ascii=False)) if changed else data


def bundle_from_scenario(
    scenario: Scenario,
    *,
    main_model: str | None = None,
    title: str | None = None,
    only_clean: bool = False,
) -> StoryBundle:
    """A new, unplayed story: fresh id, no messages, the scene at its start.
    `only_clean`: without any picture whose hidden data can't be removed
    here, each said in the bundle's notices (`leave_out_uncleaned`)."""
    cast_ids = {character.id for character in scenario.cast}
    # Hand-edited files can name characters that aren't in them; drop those
    # rather than put an unknown id on the roster.
    starting = scenario.starting_scene.model_copy(deep=True)
    starting.present_character_ids = [
        character_id for character_id in starting.present_character_ids if character_id in cast_ids
    ]
    starting.offstage_but_nearby = [
        entry for entry in starting.offstage_but_nearby if entry.character_id in cast_ids
    ]
    suggested = scenario.suggested_character_id
    if suggested not in cast_ids:
        suggested = None
    # Whom {{user}} and {{char}} name: a card or a supporting card of its own.
    known_ids = cast_ids | {character.id for character in scenario.supporting}
    places = {entry.id: entry for entry in scenario.lore if not entry.plot_hidden}
    starts = list(dict.fromkeys(i for i in scenario.start_places if i in places))
    chosen = (
        scenario.start_place_id if scenario.start_place_id in starts else next(iter(starts), None)
    )
    plot = scenario.plot.model_copy(deep=True) if scenario.plot is not None else None
    if chosen is not None:
        # The author's own words for the place it begins at stand.
        if chosen != scenario.start_place_id or not (starting.location or "").strip():
            starting.location = places[chosen].title
        if plot is not None:
            plot.start_place = next((p.name for p in plot.places if p.lore_id == chosen), None)

    story = Story(
        title=title or scenario.title,
        world_bible=scenario.world_bible,
        storyteller_notes=scenario.storyteller_notes,
        storyteller_notes_by=scenario.storyteller_notes_by,
        swaps=[swap.model_copy(deep=True) for swap in scenario.swaps],
        part_templates=dict(scenario.part_templates),
        setup=StorySetup(
            description=scenario.description,
            opening_text=scenario.opening_text,
            opening_mode=scenario.opening_mode,
            opening_pictures=[
                p.model_copy()
                for p in scenario.opening_pictures
                if is_safe_relative(p.file) and p.file in scenario.reference_files
            ],
            starting_scene=starting,
            absent_at_start=[
                character_id
                for character_id in scenario.absent_at_start
                if character_id in cast_ids and character_id not in starting.present_character_ids
            ],
            suggested_character_id=suggested,
            choose_one_of=[
                character_id for character_id in scenario.choose_one_of if character_id in cast_ids
            ],
            start_places=starts if len(starts) > 1 else [],
            start_place_id=chosen if len(starts) > 1 else None,
            template=scenario.template or scenario.title,
            placeholders=scenario.placeholders.model_copy(
                update={
                    "user_id": scenario.placeholders.user_id
                    if scenario.placeholders.user_id in known_ids
                    else None,
                    "char_id": scenario.placeholders.char_id
                    if scenario.placeholders.char_id in known_ids
                    else None,
                }
            ),
        ),
        style=scenario.style.model_copy(deep=True),
        scene=starting.model_copy(deep=True),
        plot=plot,
        picture_style=scenario.picture_style,
        image_style=scenario.image_style,
        style_picture=scenario.style_picture,
        mode=scenario.mode,
        chat_prompt=scenario.chat_prompt,
        chat_tail=scenario.chat_tail,
        reference_images=[ref.model_copy() for ref in scenario.reference_images],
        prompt_edits={key: edit.model_copy() for key, edit in scenario.prompt_edits.items()},
    )
    story.defaults.agency_mode = scenario.agency_mode
    story.defaults.npc_scope = scenario.npc_scope
    story.defaults.world_activity = scenario.world_activity
    story.defaults.lore_firing = scenario.lore_firing
    story.defaults.tavern_world_info = scenario.tavern_world_info.model_copy()
    story.defaults.main_model = main_model
    bundle = StoryBundle(
        story=story,
        cast=[character.model_copy(deep=True) for character in scenario.cast],
        lore=[entry.model_copy(deep=True) for entry in scenario.lore],
        supporting=SupportingCast(
            characters=[character.model_copy(deep=True) for character in scenario.supporting]
        ),
        pending_files=_decoded_files(scenario.reference_files),
    )
    if scenario.background_image in bundle.pending_files:
        # Only with its file: a missing one is no background.
        story.background_image = scenario.background_image
    if only_clean:
        bundle.notices += leave_out_uncleaned(bundle)
    return bundle


def fresh_playthrough(
    source: StoryBundle,
    title: str,
    files: Mapping[str, bytes] | None = None,
) -> StoryBundle:
    """The same setup as `source`, unplayed: a new story with a fresh id.

    Restart and "Duplicate settings" both come through here. Everything a
    scenario carries comes along, and so do the model and budget a scenario
    file deliberately leaves out: same machine, same author. Reviewed
    settings are in one of those two places, so a review's changes survive a
    restart. `files` are the reference pictures, which come along; other
    pictures generated in play don't.
    """
    bundle = bundle_from_scenario(scenario_from_bundle(source, files), title=title)
    bundle.story.defaults = source.story.defaults.model_copy(deep=True)
    # The author's own rules for private scenes too: a file for others goes
    # without them, and a scene here was played by the usual ones unsaid.
    bundle.story.private_prompt = source.story.private_prompt.model_copy(deep=True)
    return bundle


def _cards(scenario: Scenario) -> list[Character]:
    """Every card in a scenario, the parts' own that someone else now plays
    included."""
    return [*scenario.cast, *scenario.supporting, *(swap.original for swap in scenario.swaps)]


def _first_swaps(swaps: Sequence[Swap]) -> list[Swap]:
    """Each swapped part as the story was written with it, and no more: a
    story from before 3.6.0rc3 also kept each of the player's own characters
    a later swap took out of the part, whole and shown nowhere, with their
    name among the names changed. The name the story's words last had for the
    part stays (`by_names_now`); a file says the one they have in it."""
    first: dict[str, Swap] = {}
    for swap in swaps:
        whole = swap.original.name.strip()
        part = first.setdefault(swap.original.id, Swap(original=swap.original))
        said = dict(swap.renamed).get(whole)
        part.renamed = [(part.original.name.strip(), said)] if said else []
    return list(first.values())


def _as_it_reads(entry: LoreEntry) -> None:
    """An entry about to be shared, without the words it had before the author
    changed it: a condensed version of them, and the text, title and keywords
    it was brought in with (`LoreEntry.tavern`), which nothing reads or shows
    once they have been changed. A key that is a pattern stays: it is still
    what the entry fires by."""
    if entry.condensed and entry.condensed_now() is None:
        entry.condensed = entry.condensed_from = None
    if entry.tavern is None:
        return
    fields = entry.tavern.fields
    if "content" in fields:
        fields["content"] = entry.content
    for name in ("comment", "name"):
        if isinstance(fields.get(name), str) and clean_title(fields[name]) != entry.title:
            fields[name] = entry.title
    for name in ("key", "keys"):
        brought = fields.get(name)
        if not isinstance(brought, (list, str)):
            continue
        keys = [str(key) for key in (split_keys(brought) if isinstance(brought, str) else brought)]
        now = [key for key in keys if key.strip() in entry.keywords or is_pattern(key.strip())]
        if len(now) != len(keys):
            fields[name] = ", ".join(now) if isinstance(brought, str) else now


def _from_whom_now(entry: LoreEntry, names: Mapping[str, str]) -> None:
    """An entry about to be shared that came in a character's own lorebook says
    so by the name they have now (`names`, by card), not one the author has
    changed since; of someone no longer in the story, nothing, and so of
    whoever isn't known (one brought in before 3.1.0b16 says nobody's)."""
    if entry.came_from.startswith("the lorebook ") or not entry.came_from.endswith(
        their_lorebook("")
    ):
        return
    if entry.came_from not in {their_lorebook(name) for name in names.values()}:
        name = names.get(entry.of_character or "", "").strip()
        entry.came_from = their_lorebook(name) if name else ""


def write_scenario(path: Path, scenario: Scenario) -> None:
    """A scenario is made to be shared: every picture goes with its hidden
    data removed, and one that can't have it removed stops the export.
    Raises ScenarioError."""
    atomic_write_bytes(path, scenario_bytes(scenario))


def scenario_bytes(scenario: Scenario) -> bytes:
    """The file `write_scenario` writes, as bytes: for a folder on a network
    share, written there off the window's thread (gui/user_files.py)."""
    # The story's own rules for both, which are built on this package.
    from sealedlore.engine.cast_fit import has_condensed  # noqa: PLC0415
    from sealedlore.engine.swap import make_shareable  # noqa: PLC0415

    files: dict[str, str] = {}
    for relative, text in scenario.reference_files.items():
        try:
            clean = strip_metadata(base64.b64decode(text, validate=True))
        except (MetadataError, binascii.Error, ValueError) as exc:
            raise ScenarioError(
                f"The picture {relative} couldn't have its hidden data removed ({exc}), "
                "so nothing was written. Replace it with another copy of the picture."
            ) from exc
        files[relative] = base64.b64encode(clean).decode("ascii")
    shared = scenario.model_copy(deep=True)
    shared.swaps = _first_swaps(shared.swaps)
    for character in _cards(shared):
        # A scenario carries no models (they are a computer's own): nor the
        # one that plays a character (`Character.forget_own_model`).
        character.forget_own_model()
        # Nor the author's own card it was brought in from, held beside the
        # story's copy as it last was: words taken out of the story's copy
        # before it was shared went along in it.
        character.linked = None
        if character.condensed and not has_condensed(character):
            character.condensed = character.condensed_from = None  # of the words before
    names = {card.id: card.name for card in (*shared.cast, *shared.supporting)}
    for entry in shared.lore:
        _as_it_reads(entry)
        _from_whom_now(entry, names)
    told = bundle_from_scenario(shared.model_copy(update={"reference_files": {}}))
    make_shareable(told)
    shared.part_templates, shared.swaps = told.story.part_templates, told.story.swaps
    if shared.plot is not None and told.story.plot is not None:
        # (Where it begins is the scenario's own to say.)
        begins = {"start_place": shared.plot.start_place}
        shared.plot = told.story.plot.model_copy(update=begins)
    parts = {card.id: card.part for card in (*told.cast, *told.supporting.characters)}
    for card in (*shared.cast, *shared.supporting):
        card.part = parts[card.id]
    data = shared.model_dump()
    data["reference_files"] = files
    return utf8(json.dumps(data, indent=2, ensure_ascii=False))


def read_scenario(path: Path, raw: bytes | None = None) -> Scenario:
    """The scenario at `path`; `raw`, its bytes read already."""
    # File → Import… sends here whatever else it is given (a photo, a
    # document), so every way a file fails to be read is said in words.
    try:
        text = Path(path).read_text(encoding="utf-8") if raw is None else raw.decode("utf-8")
        # A lone surrogate as U+FFFD: nothing holding one can be saved.
        # At no more lists, objects and values than any scenario holds (its
        # pictures are text without a comma): at a whole backup's, a file
        # of 32 MB was read to 0.9 GB.
        data = whole_characters(loads(text, CONTAINERS_USUAL, 4 * VALUES_USUAL))
    except OSError as exc:
        raise ScenarioError(f"Couldn't read {path}: {exc.strerror or exc}") from exc
    except NumberTooLong as exc:
        raise ScenarioError(
            f"{Path(path).name} holds a whole number of thousands of digits, which no scenario "
            "has, so it can't be read."
        ) from exc
    except TooManyItems as exc:
        raise ScenarioError(
            f"{Path(path).name} holds far more lists, objects or values than any scenario, so it "
            "can't be read."
        ) from exc
    except json.JSONDecodeError as exc:
        raise ScenarioError(f"{Path(path).name} isn't valid JSON (line {exc.lineno}).") from exc
    except UnicodeDecodeError as exc:
        raise ScenarioError(
            f"{Path(path).name} isn't a file SealedLore can import: it isn't text in UTF-8, as "
            "a scenario, a story backup or a plot file is."
        ) from exc
    except RecursionError as exc:
        raise ScenarioError(
            f"{Path(path).name} is nested far deeper than any scenario, so it can't be read."
        ) from exc

    if not isinstance(data, dict) or data.get("format") != SCENARIO_FORMAT:
        raise ScenarioError(f"{Path(path).name} isn't a SealedLore scenario file.")
    if nests_deeper(data):
        # Read, it couldn't be saved or copied: refused as it is read.
        raise ScenarioError(
            f"{Path(path).name} is nested far deeper than any scenario, so it can't be read."
        )
    version = data.get("version")
    if not isinstance(version, int) or version > SCENARIO_VERSION:
        raise ScenarioError(
            f"{Path(path).name} is scenario format version {version}; this SealedLore "
            f"reads up to version {SCENARIO_VERSION}."
        )
    try:
        scenario = Scenario.model_validate(data)
        # Whoever made the file, the models are this computer's to choose.
        for character in _cards(scenario):
            character.forget_own_model()
        scenario.swaps = _first_swaps(scenario.swaps)
        return scenario
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
            for error in exc.errors()[:3]
        )
        raise ScenarioError(f"{Path(path).name} has invalid content — {problems}") from exc
