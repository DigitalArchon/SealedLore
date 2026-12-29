"""Story metadata, defaults, and style directives (story.json). See §2.1, §2.5, §8.2.

Generation-parameter and provider-selection fields are deliberately minimal here:
Phase 1 introduces the provider interface and Phase 8's full generation-control
surface, and extending a small model then beats guessing its shape now.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

from sealedlore.ids import new_id, utc_now_iso
from sealedlore.models.character import Character
from sealedlore.models.image import ImageRef
from sealedlore.models.lore import TavernWorldInfo
from sealedlore.models.node import AgencyMode, NpcScope, ResponseStyle
from sealedlore.models.placeholders import StoryPlaceholders
from sealedlore.models.plot import Plot
from sealedlore.models.private import Attestation, PrivacyRecord, PrivatePrompt, PrivateSpan
from sealedlore.models.prompt_edit import PromptEdit
from sealedlore.models.route import ModelRoute
from sealedlore.models.scene import SceneLogEntry, SceneState
from sealedlore.models.story_suggestion import StorySuggestion
from sealedlore.models.swap import Swap

# The most a story's context budget is read as: fifty times any model's
# window. A backup may say anything, and a budget of four hundred digits can't
# be multiplied by a share (the cast's room, lore's): the story opened blank.
BUDGET_MOST = 100_000_000

NarrativePerson = Literal["first", "second", "third"]
NarrativeTense = Literal["past", "present"]
# How dark the story may go (StyleDirectives.tone; engine/rules.py). None is
# the model's own judgement, with nothing said: the tone of a new story and of
# every story made before tones (the author, Dec 2026). A middle wording,
# "Balanced", let a player's dark plan land less fully than saying nothing.
Tone = Literal["gritty", "light"]
TONES: tuple[str, ...] = ("gritty", "light")
TONE_LABELS: dict[str, str] = {
    "gritty": "Gritty and realistic",
    "light": "Light-hearted",
}
TONE_TIPS: dict[str, str] = {
    "gritty": "Nothing shied away from: people are hurt, sicken and die as they would.",
    "light": "Real stakes, but setbacks rather than tragedies, and room for humour.",
}
MODEL_DEFAULT_TONE = "Model default"
MODEL_DEFAULT_TONE_TIP = "Nothing said about tone: the story goes as dark as the model takes it."
# Human testing wanted both: some roleplays should show only what the author's
# character perceives; others want the wider story too, cutting to the
# command centre while the author's character hides in a maintenance corridor.
Perspective = Literal["whole_story", "with_character"]

# How much the world does on its own. Human testing found the prompt had no
# statement that it does anything at all: 847 words of rules, all constraint,
# and the one positive instruction about other characters was "show how those
# present react". So the model wrote well-behaved reactions and the story
# stopped moving between the author's turns.
WorldActivity = Literal["quiet", "normal", "eventful"]
DEFAULT_WORLD_ACTIVITY: WorldActivity = "normal"
# Keeps what the model was already doing: cutting away to the world's people.
DEFAULT_PERSPECTIVE: Perspective = "whole_story"

# Human testing: with no length instruction at all, a 29-word turn got a
# 363-word reply. Scaling to the author's turn is the default that fixes that
# without clipping the moments that deserve room.
DEFAULT_RESPONSE_STYLE: ResponseStyle = "adaptive"


# How a story made new is told unless its author chooses otherwise (the guide,
# a draft from an idea, a plot file or sample, a character card, a lorebook):
# to the player, as it happens. Played over sixteen turns against a story with
# neither set, which most models tell in the third person from inside the
# other characters' heads, blind judges ranked the second person first or
# second and the unset story last, on two models, two scenarios and two kinds
# of player (Dec 2026). A story with neither set (every story made before
# this, and a copy of one) keeps what it has: `StyleDirectives()` is still
# "not set", the storyteller's choice.
NEW_STORY_PERSON: NarrativePerson = "second"
NEW_STORY_TENSE: NarrativeTense = "present"
# And two short paragraphs a passage, numbers stated (the author, Dec 2026:
# "Match my turn seems to consistently be worse"). Over sixteen turns, second
# person with two paragraphs led on momentum and Match my turn on flow and
# errors; the stated numbers held every model to about 175-200 words. A story
# made before keeps the length it has.
NEW_STORY_LENGTH: ResponseStyle = "two_paragraphs"


class StyleDirectives(BaseModel):
    response_style: ResponseStyle = DEFAULT_RESPONSE_STYLE
    perspective: Perspective = DEFAULT_PERSPECTIVE
    # The author's own length wording, used when response_style is "custom".
    length_target: str | None = None
    person: NarrativePerson | None = None
    tense: NarrativeTense | None = None
    # How dark the story may go: its own section of the system block
    # (engine/rules.py `render_tone_block`), so a hand-edited style block
    # keeps it. None: the model default, nothing said.
    tone: Tone | None = None
    prose_density: str | None = None
    dialogue_narration_balance: str | None = None
    pacing: str | None = None
    content_rating: str | None = None
    content_limits: str | None = None
    forbidden_phrases: list[str] = Field(default_factory=list)
    # Anything else about how passages should read that no field above covers
    # ("let the narration dip into other characters' thoughts"). The settings
    # review needed somewhere to put such requests short of detaching the block.
    notes: str | None = None
    # Hand-edited override of the assembled style block; once set it takes
    # precedence over the structured fields above until the user resets it.
    custom_text: str | None = None
    detached: bool = False


# Each role's own model on `StoryDefaults`, by the roles of `models/route.py`.
STORY_MODEL_FIELDS = {
    "story": "main_model",
    "summarisation": "summarization_model",
    "authoring": "authoring_model",
    "scene": "scene_model",
    "plot": "plot_model",
    "lore": "lore_model",
    "image_prompt": "image_prompt_model",
    "record": "record_model",
}


def new_story_style() -> StyleDirectives:
    """The style a story made new starts with: second person, present tense, two paragraphs a
    passage, the model's own tone, everything else as a bare `StyleDirectives()`. The author
    changes it in Setup before the story begins."""
    return StyleDirectives(
        person=NEW_STORY_PERSON, tense=NEW_STORY_TENSE, response_style=NEW_STORY_LENGTH
    )


class StoryDefaults(BaseModel):
    agency_mode: AgencyMode = "contested"
    npc_scope: NpcScope = "all"
    world_activity: WorldActivity = DEFAULT_WORLD_ACTIVITY
    # When characters played by their own model answer (the trial,
    # engine/reactions.py): "after", once the author has sent, having seen
    # their turn, before the storyteller writes (the author, Nov 18 2026: as
    # another human player would); "together", each passage, at the same
    # time as the author and blind to their turn (faster: nobody waits).
    # "after" is the default since Nov 22 2026 (the author, after the
    # round_order kit: blind answers run a beat behind the author's turn and
    # the storyteller works them in anyway; answered after it, the fewest
    # errors on both judges). story.json stores the field, so a story saved
    # since it came keeps its "together"; only older ones take the default.
    round_order: Literal["together", "after"] = "after"
    # A few things the author's character might do next, fetched after each
    # passage and shown over the box to take with a click (Setup → About;
    # gui/choices_row.py). For players who write a word or two a turn: in the
    # published logs of real players' scenario play, half of the setups ask
    # the model to offer options (Dec 2026). Off by default: it is one more
    # short call a turn on the story model, the author's to try.
    offer_choices: bool = False
    # How the lore's entries are chosen each turn: SealedLore's own ways
    # (Settings → Lore), or exactly as SillyTavern fires a lorebook's, with
    # its own settings (engine/tavern_firing.py; the Lore page).
    lore_firing: Literal["sealedlore", "sillytavern"] = "sealedlore"
    tavern_world_info: TavernWorldInfo = Field(default_factory=TavernWorldInfo)
    # Always-on entries more than the lore budget holds: sent condensed where
    # they have a condensed version, the fewest needed, least important
    # first (engine/lore_condense.py). Off, they are always sent whole.
    condense_lore: bool = True
    # The author's testing (Sept 2026): Sonnet 4.5/4.6 storytelling degrades
    # quickly past ~60k tokens of context, so 60k is the ceiling as well as
    # the default. Existing stories keep what they were saved with.
    context_token_budget: int = 60_000

    # Held in a validator, not the field's own bounds: those are part of the
    # saved file's shape (tests/test_file_formats.py), and a file an older
    # version wrote must still load.
    @field_validator("context_token_budget")
    @classmethod
    def _budget_within_reason(cls, value: int) -> int:
        return min(value, BUDGET_MOST)

    # This story's own models, chosen in Story → Setup → Models (the author,
    # Oct 31 2026). Blank goes with Settings → Models, and follows it there.
    # A chat always has its own `main_model`: moved by nothing but its owner.
    main_model: str | None = None
    # A simple chat's own route for its model, chosen with it (New chat).
    main_route: ModelRoute | None = None
    summarization_model: str | None = None
    authoring_model: str | None = None
    scene_model: str | None = None
    plot_model: str | None = None
    lore_model: str | None = None
    image_prompt_model: str | None = None
    record_model: str | None = None
    # The route of each role with its own model here, by role: a route belongs
    # to its model, and a role following Settings takes Settings' route.
    model_routes: dict[str, ModelRoute] = Field(default_factory=dict)
    # Every story used to be given the default model when it was made. Once
    # opened, one still on the default follows it (`StorySession` on opening);
    # False for a story not opened since stories could.
    models_settled: bool = False
    # Generation settings (temperature, max tokens, reasoning) are the
    # author's for every story (`Config.generation`); an older story.json's
    # own `generation` is ignored on load.

    def own_model(self, role: str) -> str | None:
        return getattr(self, STORY_MODEL_FIELDS[role])

    def own_models(self) -> dict[str, str]:
        """The roles with a model of this story's own, and those models."""
        models = {role: self.own_model(role) for role in STORY_MODEL_FIELDS}
        return {role: model for role, model in models.items() if model}


OpeningMode = Literal["generate", "as_written"]
# Who wrote the storyteller's notes as they stand: the author, who has then
# read them, or a model (a draft, a follow-up, a plot's writer), whose text
# Setup keeps out of sight until the author asks to see it. A plot file's
# notes are imported as a model's: whoever imports a file has not read them.
NotesBy = Literal["author", "model"]
StoryMode = Literal["story", "chat"]
ChatKeep = Literal["disk", "memory"]


class OpeningPicture(BaseModel):
    """A picture an as-written opening shows: one of a character card's own
    (storage/card_files.py), shown under the opening as the card had it."""

    file: str
    from_card: str = ""
    card_file: str = ""


class StorySetup(BaseModel):
    """How a playthrough begins — what a scenario file carries besides cast and lore.

    Human testing put the whole premise into the first Director turn, where it
    would eventually be archived like any other message. The opening still
    becomes the first message, but it is kept here too, so the story can be
    restarted or exported without digging it out of the transcript.
    """

    description: str | None = None
    # "generate": the model writes the opening from these notes, sent as a
    # Director turn, so Regenerate gives a different one. "as_written": the
    # text is the opening passage itself, and no call is made.
    opening_text: str = ""
    opening_mode: OpeningMode = "generate"
    # Pictures an as-written opening shows (a card's greeting's): put under
    # it when the story begins, copies of these files.
    opening_pictures: list[OpeningPicture] = Field(default_factory=list)
    # Where a new playthrough starts. The live scene is `Story.scene`, which
    # moves on as the story does. Its cast roster is who the author pinned as
    # present; `absent_at_start` who they pinned as elsewhere. Every other
    # cast member is the opening's to place (the author's call, Sept 2026):
    # until the first passage the roster lists them as not placed yet.
    starting_scene: SceneState = Field(default_factory=SceneState)
    absent_at_start: list[str] = Field(default_factory=list)
    suggested_character_id: str | None = None
    # Play one of these; the others never enter the story ("John or Jane").
    # Whoever isn't picked is dropped from the cast when the story begins.
    choose_one_of: list[str] = Field(default_factory=list)
    # The ones not picked, off the cast but kept, so a restart or a scenario
    # export can offer the choice again.
    set_aside: list[Character] = Field(default_factory=list)
    # Begin at one of these places (lore ids; a plot file's Opening
    # `location: one of …`; the author, Dec 11 2026: a camp, a cabin or a
    # farmhouse, the player's choice). The one chosen at Start, else the
    # first, is the starting location; the others are kept from every model
    # for good, "irrelevant to later gameplay" (`hidden_ids`). Kept, so a
    # Restart offers the choice again.
    start_places: list[str] = Field(default_factory=list)
    start_place_id: str | None = None
    # The plot file or scenario the story was made from, by its title
    # ("Doomsville"): pictures the author kept for it are offered when a
    # story starts from it again (storage/template_pictures.py).
    template: str = ""
    # Whom {{user}} and {{char}} name in its cards and lore, filled as each
    # request goes out (engine/placeholders.py).
    placeholders: StoryPlaceholders = Field(default_factory=StoryPlaceholders)

    def starts_set_aside(self) -> set[str]:
        starts = self.start_places
        if len(starts) < 2:
            return set()
        chosen = self.start_place_id if self.start_place_id in starts else starts[0]
        return set(starts) - {chosen}


class Story(BaseModel):
    id: str = Field(default_factory=new_id)
    title: str
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)
    # Stable setting/world material for the system block (§6.1); never
    # turn-specific, or it would invalidate the cache prefix every turn.
    world_bible: str | None = None
    # The storyteller's notes: the truth behind what the story hasn't shown
    # yet, and what its people want and hide. Sent to the storyteller alone,
    # in the system block after the setting (`rules.render_storyteller_notes`)
    # and so as stable as the setting; never to a read, a summariser, the
    # review or any other model in play. The one other reader writes them: a
    # follow-up on a story not yet begun (engine/followup.py), as the draft
    # did. Kept from the author's eyes on the Prompt page, and in Setup while
    # `storyteller_notes_by` says a model wrote them.
    storyteller_notes: str | None = None
    storyteller_notes_by: NotesBy = "author"
    # Characters the player put their own in place of at the start
    # (engine/swap.py), in the order swapped.
    swaps: list[Swap] = Field(default_factory=list)
    # The plot's texts as written with placeholders for the parts a player
    # may swap (`{Elena}`, `{Elena:they}`: engine/part_words.py), by the
    # text's key (engine/swap.py `story_texts`); the texts themselves are
    # filled for whoever plays each part, and filled again from these at a
    # swap. One the story has changed since it was filled is no longer used.
    part_templates: dict[str, str] = Field(default_factory=dict)
    setup: StorySetup = Field(default_factory=StorySetup)
    defaults: StoryDefaults = Field(default_factory=StoryDefaults)
    style: StyleDirectives = Field(default_factory=StyleDirectives)
    # The scene at the active leaf: a copy of the nearest snapshot on the path
    # (NodeMeta.scene), kept here for the panels and the prompt.
    scene: SceneState = Field(default_factory=SceneState)
    # Scenes that have ended, oldest first (see SceneLogEntry).
    scene_log: list[SceneLogEntry] = Field(default_factory=list)
    # What the story suggests for its lore and cards, waiting for the author
    # (engine/story_suggestions.py), and what was turned down, by
    # `decline_key`, so it isn't offered again.
    story_suggestions: list[StorySuggestion] = Field(default_factory=list)
    suggestions_declined: list[str] = Field(default_factory=list)
    active_leaf_id: str | None = None
    # The story has been answered once, whatever became of the answer since: an
    # opening turn that waited to be sent (storage/first_turn.py) is done with,
    # even where its file couldn't be taken away.
    first_turn_answered: bool = False
    # The story's first line of branches (the rest are named on their first
    # message, NodeMeta.branch_name).
    main_branch_name: str = "Main"
    # Which character the author currently inhabits. Switchable at any point,
    # which is the whole thesis; kept here so it survives reopening the story.
    held_character_id: str | None = None
    # Facts and events a director runs (sealedlore.models.plot). None for a
    # story without one, which then behaves exactly as before.
    plot: Plot | None = None
    # The day each timed event falls on in this playthrough, drawn once from
    # its window (engine/chronicle.schedule). Shared by every branch; a
    # restart is a new story and draws again.
    plot_schedule: dict[str, int] = Field(default_factory=dict)
    # How pictures of this story should look: a ready-made style's id
    # (engine/picture_styles.py, "gritty", "anime"), else the author's own
    # words ("painterly sci-fi concept art"), else the defaults. Given to
    # whoever writes an image prompt. Never reaches the storyteller.
    picture_style: str = ""
    image_style: str = ""
    # The picture the author's own style was taken from (From a picture…),
    # relative to the story folder: sent with each new picture drawn in that
    # style as a style reference (engine/picture_styles.py). Blank: none.
    style_picture: str = ""
    # A picture shown behind the transcript, relative to the story folder.
    background_image: str | None = None
    # The as-written opening whose card pictures went under it
    # (`ImageRuntime.show_opening_pictures`): once each.
    opening_pictures_at: str = ""
    # The picture drawn for this story the background is a copy of
    # (GeneratedImage id), if it is one: the Media tab shows the background
    # in its place, not twice, and Draw a new background… starts from it.
    background_drawn_as: str = ""
    # Pictures drawn to be the background that have been put behind the
    # story: each is taken once, so one the author replaces stays replaced.
    backgrounds_taken: list[str] = Field(default_factory=list)
    # The pictures in the story's folder have had their hidden data removed
    # (storage.images.clean_story_images). False for a story made before
    # that was done on the way in, which is cleaned once when it next opens.
    images_cleaned: bool = False
    # Pictures drawn for this story's cards (GeneratedImage ids, `card_id`)
    # that have been put on their character or lore entry: each is taken
    # once, so one the author removes from the card stays removed.
    card_pictures_taken: list[str] = Field(default_factory=list)
    # Private scenes played in this story, oldest first (models/private.py),
    # and how the private model is told to write.
    private_spans: list[PrivateSpan] = Field(default_factory=list)
    private_prompt: PrivatePrompt = Field(default_factory=PrivatePrompt)
    # A simple chat (engine/chat.py): the author's own system prompt and a
    # plain conversation, none of the storytelling around it. Chosen when the
    # story is made and fixed.
    mode: StoryMode = "story"
    chat_prompt: str = ""
    # Fixed text after the user's message in every request, never in the
    # history: a style reminder, say (engine/chat.py). Recency is its point.
    chat_tail: str = ""
    # A chat on a TEE model: "memory" keeps it off the disk entirely, the log
    # included (the author: "a full incognito conversation"). Fixed at start.
    chat_keep: ChatKeep = "disk"
    # What the TEE check found when the chat was last opened.
    chat_attestation: Attestation | None = None
    # How private the chat was made, or last moved on purpose (its model
    # button, Settings): an endpoint edited or removed under it never makes
    # it less private, nor another service's (providers/privacy.py `holds`).
    # None for a chat from before Nov 14 2026, taken from what it is on load.
    chat_privacy: PrivacyRecord | None = None
    # A chat's own reference pictures, added from disk (a story's are on its
    # cards and lore entries).
    reference_images: list[ImageRef] = Field(default_factory=list)
    # A chat's characters are for their pictures alone (the author, Nov 7
    # 2026): brought in by hand, nothing of them sent to the chat's model,
    # their pictures offered to pictures asked for. Who of them is set aside
    # (not here now: everyone brought in is here until then), and which of
    # their pictures each is shown with (character id → picture id), both
    # the author's, by hand, for the whole chat.
    chat_away: list[str] = Field(default_factory=list)
    chat_looks: dict[str, str] = Field(default_factory=dict)
    # The author's edits to the program's prompt texts for this story, by key
    # (engine/prompt_texts.py); over the config's edits for every story.
    prompt_edits: dict[str, PromptEdit] = Field(default_factory=dict)

    @property
    def chat(self) -> bool:
        return self.mode == "chat"
