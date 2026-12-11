"""A scenario: everything needed to start a story, and nothing from playing it.

Not the story archive of §9, which is a full backup including the node tree,
summaries and API log (Phase 7). A scenario is the shareable base story:
world, opening, starting scene, style, cast and lore — the things an author
writes before the first turn. It leaves out anything a playthrough produces
and anything tied to the author's own setup (model, budget, provider).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from sealedlore.models.character import Character
from sealedlore.models.image import ImageRef
from sealedlore.models.lore import LoreEntry, TavernWorldInfo
from sealedlore.models.node import AgencyMode, NpcScope
from sealedlore.models.placeholders import StoryPlaceholders
from sealedlore.models.plot import Plot
from sealedlore.models.prompt_edit import PromptEdit
from sealedlore.models.scene import SceneState
from sealedlore.models.story import (
    DEFAULT_WORLD_ACTIVITY,
    NotesBy,
    OpeningMode,
    OpeningPicture,
    StoryMode,
    StyleDirectives,
    WorldActivity,
)
from sealedlore.models.swap import Swap

SCENARIO_FORMAT = "sealedlore-scenario"
SCENARIO_VERSION = 1


class Scenario(BaseModel):
    format: Literal["sealedlore-scenario"] = SCENARIO_FORMAT
    version: int = SCENARIO_VERSION
    title: str
    # What the story it came from was made from ("Doomsville"), so a
    # restart or a scenario file still counts as that template; "" for its
    # own title.
    template: str = ""
    description: str | None = None
    world_bible: str | None = None
    # The storyteller's notes and who wrote them (`Story.storyteller_notes`):
    # part of the story as it is set up, so a restart or a shared scenario
    # keeps its secrets, still unread where a model wrote them.
    # A plot file's `# Storyteller's notes` come in as a model's: unread.
    storyteller_notes: str | None = None
    storyteller_notes_by: NotesBy = "author"
    # Characters the player swapped for their own (engine/swap.py): a new
    # playthrough keeps the story as swapped, and what was there before.
    swaps: list[Swap] = Field(default_factory=list)
    # The texts as written with placeholders for swappable parts (Story's).
    part_templates: dict[str, str] = Field(default_factory=dict)
    opening_text: str = ""
    opening_mode: OpeningMode = "generate"
    opening_pictures: list[OpeningPicture] = Field(default_factory=list)
    starting_scene: SceneState = Field(default_factory=SceneState)
    # Cast pinned elsewhere at the start (StorySetup.absent_at_start).
    absent_at_start: list[str] = Field(default_factory=list)
    suggested_character_id: str | None = None
    choose_one_of: list[str] = Field(default_factory=list)
    # Places to begin at, and the one chosen (`StorySetup.start_places`).
    start_places: list[str] = Field(default_factory=list)
    start_place_id: str | None = None
    # Whom {{user}} and {{char}} name (`StorySetup.placeholders`).
    placeholders: StoryPlaceholders = Field(default_factory=StoryPlaceholders)
    style: StyleDirectives = Field(default_factory=StyleDirectives)
    agency_mode: AgencyMode = "contested"
    npc_scope: NpcScope = "all"
    world_activity: WorldActivity = DEFAULT_WORLD_ACTIVITY
    # How the lore fires: SealedLore's own rules, or exactly as SillyTavern's
    # with each entry's own settings and these (engine/tavern_firing.py).
    lore_firing: Literal["sealedlore", "sillytavern"] = "sealedlore"
    tavern_world_info: TavernWorldInfo = Field(default_factory=TavernWorldInfo)
    cast: list[Character] = Field(default_factory=list)
    lore: list[LoreEntry] = Field(default_factory=list)
    # Cards the story built up for people it introduced. Suggestions and
    # refusals belong to a playthrough and stay behind.
    supporting: list[Character] = Field(default_factory=list)
    # Facts and events for a director (sealedlore.models.plot). Only the
    # definition: what has happened belongs to a playthrough.
    plot: Plot | None = None
    # How pictures should look, and the reference pictures on cards and lore
    # (their `file`, relative to the story folder, to the file's bytes as
    # base64), so a shared scenario brings the author's ship with it.
    # `picture_style` is a ready-made style's id (engine/picture_styles.py).
    picture_style: str = ""
    image_style: str = ""
    # The picture its own style was taken from, among `reference_files`.
    style_picture: str = ""
    reference_files: dict[str, str] = Field(default_factory=dict)
    # The picture behind the transcript, its file among `reference_files`
    # (a plot file's `background:`, a sample's: the author, Oct 2026).
    background_image: str | None = None
    # A simple chat (engine/chat.py): its mode, system prompt and own
    # reference pictures.
    mode: StoryMode = "story"
    chat_prompt: str = ""
    chat_tail: str = ""
    reference_images: list[ImageRef] = Field(default_factory=list)
    # The story's own edits to the prompt texts: part of how it is told.
    prompt_edits: dict[str, PromptEdit] = Field(default_factory=dict)
