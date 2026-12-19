from pydantic import BaseModel


class ParticipantCoalitionV1DTO(BaseModel):
    """Student coalition (tribe) API model."""

    coalitionId: int  # 319
    name: str  # Capybaras
    rank: int | None = None  # 20
