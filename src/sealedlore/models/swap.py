"""A character the player swapped for one of their own when the story began
(engine/swap.py): the card as the story had it, kept for the check of what
the plot needs of the part, and for whoever wants to see what was there."""

from __future__ import annotations

from pydantic import BaseModel, Field

from sealedlore.models.character import Character


class Swap(BaseModel):
    # The story's card before the swap. The player's character took its id,
    # so everything the story ties to the part (an event that brings them,
    # a condition on where they are) is theirs now.
    original: Character
    # The names the story's words were changed from, and to what: as they were
    # called when the words were last filled (engine/swap.py `called_now`).
    renamed: list[tuple[str, str]] = Field(default_factory=list)
    # How many of the story's texts had a name changed.
    texts_changed: int = 0
