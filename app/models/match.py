import uuid
from datetime import datetime
from enum import Enum as PyEnum
from sqlalchemy import Column, String, Float, DateTime, Enum, ForeignKey, UniqueConstraint
from app.database import Base


class MatchStatus(str, PyEnum):
    SUGGESTED = "suggested"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"


class MatchSuggestion(Base):
    __tablename__ = "match_suggestions"
    __table_args__ = (UniqueConstraint("lost_id", "found_id", name="uq_match_pair"),)

    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    lost_id = Column(String(36), ForeignKey("urgent_requests.id", ondelete="CASCADE"), nullable=False, index=True)
    found_id = Column(String(36), ForeignKey("urgent_requests.id", ondelete="CASCADE"), nullable=False, index=True)
    score = Column(Float, nullable=False, default=0.0)
    status = Column(Enum(MatchStatus), nullable=False, default=MatchStatus.SUGGESTED, index=True)
    suggested_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    confirmed_by_user_id = Column(String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    confirmed_at = Column(DateTime, nullable=True)
