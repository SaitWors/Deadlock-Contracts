from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, JSON, String
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


WINTER_SEASON = "winter-2026"
WINTER_PACK_KIND = "WINTER_RITUAL"


class WinterEvent(Base):
    __tablename__ = "winter_events"

    id: Mapped[str] = mapped_column(String(24), primary_key=True)
    revision: Mapped[int] = mapped_column(Integer)
    theme_enabled: Mapped[bool] = mapped_column(Boolean)
    tree_enabled: Mapped[bool] = mapped_column(Boolean)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    claims_end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    rules: Mapped[dict] = mapped_column(JSON)
    windows: Mapped[list[dict]] = mapped_column(JSON)
    pack_version_id: Mapped[str | None] = mapped_column(ForeignKey("archive_pack_versions.id"))
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    check_failed: Mapped[bool] = mapped_column(Boolean, default=False)


class WinterContribution(Base):
    __tablename__ = "winter_contributions"

    event_id: Mapped[str] = mapped_column(ForeignKey("winter_events.id"), primary_key=True)
    # This opaque identifier preserves credit when a player's account is deleted.
    option_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    played_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
