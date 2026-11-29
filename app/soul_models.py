"""Independent, append-only accounting for the REAL Souls wallet."""
from datetime import date, datetime
from typing import Any

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, JSON, String, UniqueConstraint, event, false, true
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base
from .models import utcnow, uuid4


class SoulEconomyState(Base):
    __tablename__ = "soul_economy_state"
    __table_args__ = (
        CheckConstraint("id = 1 AND revision > 0", name="ck_soul_economy_singleton"),
        CheckConstraint("rewards_enabled = (rewards_active_since IS NOT NULL)", name="ck_soul_reward_activation"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    policy_version: Mapped[str] = mapped_column(String(32), default="souls-v1", server_default="souls-v1")
    duplicate_protection: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    extraction_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    envelopes_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    rewards_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    rewards_active_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SoulLedgerEntry(Base):
    __tablename__ = "soul_ledger"
    __table_args__ = (
        UniqueConstraint("user_id", "kind", "source_id", name="uq_soul_ledger_source"),
        UniqueConstraint("user_id", "reward_day", name="uq_soul_ledger_reward_day"),
        CheckConstraint("scope = 'REAL'", name="ck_soul_ledger_scope"),
        CheckConstraint(
            "(kind = 'CASE_REWARD' AND delta > 0 AND reward_day IS NOT NULL) OR "
            "(kind = 'EXTRACTION' AND delta > 0 AND reward_day IS NULL) OR "
            "(kind IN ('ENVELOPE', 'CASE_CORRECTION') AND delta < 0 AND reward_day IS NULL)",
            name="ck_soul_ledger_kind",
        ),
        CheckConstraint("balance_after BETWEEN -1000000000 AND 1000000000", name="ck_soul_ledger_balance"),
        Index("ix_soul_ledger_user_time", "user_id", "created_at", "id"),
        Index("ix_soul_ledger_created_at", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid4)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(20))
    source_id: Mapped[str] = mapped_column(String(36))
    scope: Mapped[str] = mapped_column(String(8), default="REAL", server_default="REAL")
    delta: Mapped[int] = mapped_column(BigInteger)
    balance_after: Mapped[int] = mapped_column(BigInteger)
    policy_version: Mapped[str] = mapped_column(String(32))
    reward_day: Mapped[date | None] = mapped_column(Date)
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


@event.listens_for(SoulLedgerEntry, "before_update")
def immutable_soul_entry(mapper, connection, target):
    raise ValueError("Soul ledger entries are append-only")
