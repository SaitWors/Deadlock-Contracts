"""Private, replaceable progress snapshots and non-spendable medal entitlements."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, JSON, String, false
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base
from .models import utcnow, uuid4


class JourneyState(Base):
    __tablename__ = "journey_states"

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    values: Mapped[dict[str, int]] = mapped_column(JSON, default=dict)
    summary: Mapped[dict] = mapped_column(JSON, default=dict)
    record_history: Mapped[list[dict]] = mapped_column(JSON, default=list)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class JourneyRank(Base):
    """Private best observed all-time rank, with its first observation time."""
    __tablename__ = "journey_ranks"
    __table_args__ = (CheckConstraint("rank BETWEEN 1 AND 100", name="ck_journey_rank_top_100"),)

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    rank: Mapped[int] = mapped_column(Integer)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class JourneyAward(Base):
    __tablename__ = "journey_awards"
    __table_args__ = (
        Index("ix_journey_award_owners", "achievement_id", "version", "user_id"),
        Index("ix_journey_award_history", "user_id", "earned_at"),
    )

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    achievement_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    earned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class JourneyAwardEvent(Base):
    """Append-only trace for processing and corrections, removed on account deletion."""
    __tablename__ = "journey_award_events"
    __table_args__ = (
        Index("ix_journey_event_user", "user_id", "recorded_at"),
        Index("ix_journey_event_action", "action", "recorded_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid4)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    achievement_id: Mapped[str] = mapped_column(String(128))
    action: Mapped[str] = mapped_column(String(12))
    version: Mapped[int] = mapped_column(Integer)
    earned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class JourneyPreference(Base):
    __tablename__ = "journey_preferences"

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    goals: Mapped[list[dict]] = mapped_column(JSON, default=list)
    favorites: Mapped[list[str]] = mapped_column(JSON, default=list)
    showcase: Mapped[list[str]] = mapped_column(JSON, default=list)
    title_id: Mapped[str | None] = mapped_column(String(128))
    frame_id: Mapped[str | None] = mapped_column(String(128))
    background_id: Mapped[str | None] = mapped_column(String(128))
    publish: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class JourneyPolicy(Base):
    __tablename__ = "journey_policies"

    achievement_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    reward_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class JourneyQueue(Base):
    __tablename__ = "journey_queue"
    __table_args__ = (Index("ix_journey_queue_ready", "available_at", "user_id"),)

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    pending_since: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(String(96))


# Register transactional invalidation whenever the application registers its models.
from .services import journey_queue as journey_queue  # noqa: E402,F401
