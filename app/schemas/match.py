from app.schemas.types import UtcDateTime
from typing import Optional
from pydantic import BaseModel
from app.models.match import MatchStatus
from app.schemas.urgent import UrgentRequestResponse


class MatchSuggestionResponse(BaseModel):
    id: str
    lost_id: str
    found_id: str
    score: float
    status: MatchStatus
    suggested_at: UtcDateTime
    confirmed_by_user_id: Optional[str] = None
    confirmed_at: Optional[UtcDateTime] = None
    # The "other side" of the pair from the caller's perspective.
    other: Optional[UrgentRequestResponse] = None

    class Config:
        from_attributes = True
