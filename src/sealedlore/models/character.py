"""Characters.

The user never enters numeric stats: competence is either freeform prose or a
small set of user-named domains mapped to a coarse tier.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from sealedlore.ids import new_id
from sealedlore.models.collection import CardLink, CollectionInfo
from sealedlore.models.image import ImageRef
from sealedlore.models.route import ModelRoute
from sealedlore.models.tavern import TavernFields

CompetenceTier = Literal["none", "poor", "competent", "skilled", "expert", "legendary"]
# Who wrote the card: the author, or the model from what the story established.
CharacterOrigin = Literal["author", "model"]


class Competence(BaseModel):
    notes: str = ""
    tiers: dict[str, CompetenceTier] = Field(default_factory=dict)


class Character(BaseModel):
    id: str = Field(default_factory=new_id)
    name: str
    aliases: list[str] = Field(default_factory=list)
    summary: str | None = None
    full_description: str | None = None
    # A SillyTavern card's own personality field: told with the description
    # (engine/rules.py), as "Personality: …" after it.
    personality: str | None = None
    voice_notes: str | None = None
    competence: Competence = Field(default_factory=Competence)
    # Who voices this character, and what the storyteller is told about them.
    # `is_player_available` off means the author never plays them, so the
    # storyteller voices them outright — being told so is the point: a hundred
    # turns of the author writing someone teaches the model they are the
    # author's, and nothing in the prompt used to say otherwise.
    # `author_only` is the opposite end: never voiced by the storyteller, even
    # on turns the author is holding someone else.
    is_player_available: bool = True
    author_only: bool = False
    # Pictures sent with an image prompt so they look the same every time.
    reference_images: list[ImageRef] = Field(default_factory=list)
    # Their pictures as a sheet on the cast board (engine/look_sheet.py): its
    # rows, and the expressions across (none: the usual few). Before
    # `sheet_ordered` the rows are only the looks the author planned that no
    # picture had yet, after the pictures' own; once it is set (the first
    # change made on the sheet) they are every row in the author's order.
    # The board's alone; no model sees them.
    sheet_looks: list[str] = Field(default_factory=list)
    sheet_expressions: list[str] = Field(default_factory=list)
    sheet_ordered: bool = False
    # How a row or a column is drawn (label key → words), where the card has
    # its own words for it: sent to the image model in place of the label
    # (engine/look_sheet.py `wording`).
    look_wording: dict[str, str] = Field(default_factory=dict)
    expression_wording: dict[str, str] = Field(default_factory=dict)
    origin: CharacterOrigin = "author"
    # The work a canonical character comes from ("Night of the Living Dead (1968)").
    # The model already knows them; the card only records what this story changed.
    canon: str | None = None
    # In a story with a plot: kept from every model and the author's panels
    # until an event brings it in (models/plot.py).
    plot_hidden: bool = False
    # Whether the player may put a character of their own in this one's place
    # when the story starts (the author, Dec 10 2026: a plot's best friend or
    # its main character, played by "their own personal favorite character"):
    # None goes by the role (`swaps`), as a plot file's `swap:` left out does.
    swappable: bool | None = None
    # The part is the player's to fill at the start (a plot file's `swap:
    # ask`; the author, Dec 11 2026: a plot's player or partner left for the
    # player's own character, chosen, described there, or, left to the
    # story, made up by the authoring model). Implies `swappable`. Kept by
    # whoever fills it, so a Restart asks again.
    player_fills: bool = False
    # The part they play, said without spoilers, shown to the player when
    # choosing ("your best friend", "the love interest"); None says nothing.
    part: str | None = None
    # Whose pronouns a plot's placeholders take for them, "male" or "female"
    # (engine/part_words.py): a swappable character's, from the plot file;
    # the player's character's, said when they are swapped in. None: "they".
    gender: Literal["male", "female"] | None = None
    # A SillyTavern card's fields a story has no place for (models/tavern.py):
    # None for a character never on a card.
    tavern: TavernFields | None = None
    # Kept in the author's own characters (storage/collection.py), with which
    # version of its character it is; None in a story.
    collection: CollectionInfo | None = None
    # In a story, brought in from the author's own characters: which card,
    # and what the story was given from it (engine/card_link.py).
    linked: CardLink | None = None
    # The card in fewer words, sent in its place when the cast's cards don't
    # fit their share of the context (engine/card_condense.py), with the
    # fingerprint of the card it was written from: a card edited since has an
    # out-of-date one, which is never sent.
    condensed: str | None = None
    condensed_from: str | None = None
    # Never sent condensed, however large the cast (engine/cast_fit.py): the
    # author's own mark for a main character.
    keep_whole: bool = False
    # Played by their own model, as an additional player (the trial, Nov
    # 2026): after each passage, the model named here answers it as this
    # character — what they think or want to do next, blind to what the
    # others answered — and the storyteller works that in with the author's
    # next turn, treating it as intention, not fact. None: the storyteller
    # writes them, exactly as before.
    own_model: str | None = None
    # Which of NanoGPT's hosts serves `own_model` (models/route.py), as a
    # role's route does; None is NanoGPT's own routing. Sent only while the
    # model is on NanoGPT and not in an enclave (engine/routing.py).
    own_route: ModelRoute | None = None
    # The author's own instructions to that model, in their system prompt
    # after the card (`characters.own.notes`): how to play them, beyond what
    # the card says. Never sent to the storyteller.
    own_notes: str | None = None

    def swaps(self, *, supporting: bool = False) -> bool:
        """Whether the player may swap this card for one of their own: as
        `swappable` says, else a playable cast member may and anyone else
        may not (a supporting card only when marked)."""
        if self.player_fills:
            return True
        if self.swappable is not None:
            return self.swappable
        return self.is_player_available and not supporting

    def forget_part(self) -> None:
        """The part they had was one story's (whether a player may swap them,
        or fills it at the start, and what it is called): one who leaves it
        goes without it. Someone who had filled a part, kept in Your
        characters and brought into another story, was "left to the story"
        there, and a stranger made up in their place."""
        self.swappable = None
        self.player_fills = False
        self.part = None

    def forget_own_model(self) -> None:
        """The model that plays them is one story's choice on one computer
        (its endpoint's name, its route, the notes written for it): a copy
        that leaves the story goes without it. Saved to Your characters,
        joining another story or shared in a scenario file, it played them
        there too, unasked and paid for, or named an endpoint that computer
        hasn't. Restart, Duplicate and a story's backup keep it: they stay
        the same story on the same computer."""
        self.own_model = None
        self.own_route = None
        self.own_notes = None
