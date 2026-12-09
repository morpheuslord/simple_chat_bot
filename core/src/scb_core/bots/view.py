"""Read-only view of a bot, handed to the rest of the platform."""

from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints

from scb_core.bots.config import BotConfig

# A display name: trimmed, 1-200 characters, no control characters.
BotName = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=200, pattern=r"^[^\x00-\x1f\x7f]+$"
    ),
]


class BotView(BaseModel):
    """A bot as stored, with its configuration already validated."""

    model_config = ConfigDict(frozen=True)

    id: UUID
    public_id: str
    name: BotName
    enabled: bool
    allowed_origins: list[str]
    config: BotConfig
