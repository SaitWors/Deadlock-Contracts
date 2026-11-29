"""Introduce an independent Souls wallet and rollout state."""
import sqlalchemy as sa
from alembic import op


revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None


def upgrade() -> None:
    state = op.create_table(
        "soul_economy_state",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("policy_version", sa.String(32), nullable=False, server_default="souls-v1"),
        sa.Column("duplicate_protection", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("extraction_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("envelopes_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("rewards_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("rewards_active_since", sa.DateTime(timezone=True)),
        sa.CheckConstraint("id = 1 AND revision > 0", name="ck_soul_economy_singleton"),
        sa.CheckConstraint("rewards_enabled = (rewards_active_since IS NOT NULL)", name="ck_soul_reward_activation"),
    )
    op.bulk_insert(state, [{"id": 1}])
    op.create_table(
        "soul_ledger",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("source_id", sa.String(36), nullable=False),
        sa.Column("scope", sa.String(8), nullable=False, server_default="REAL"),
        sa.Column("delta", sa.BigInteger(), nullable=False),
        sa.Column("balance_after", sa.BigInteger(), nullable=False),
        sa.Column("policy_version", sa.String(32), nullable=False),
        sa.Column("reward_day", sa.Date()),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("user_id", "kind", "source_id", name="uq_soul_ledger_source"),
        sa.UniqueConstraint("user_id", "reward_day", name="uq_soul_ledger_reward_day"),
        sa.CheckConstraint("scope = 'REAL'", name="ck_soul_ledger_scope"),
        sa.CheckConstraint(
            "(kind = 'CASE_REWARD' AND delta > 0 AND reward_day IS NOT NULL) OR "
            "(kind = 'EXTRACTION' AND delta > 0 AND reward_day IS NULL) OR "
            "(kind IN ('ENVELOPE', 'CASE_CORRECTION') AND delta < 0 AND reward_day IS NULL)",
            name="ck_soul_ledger_kind",
        ),
        sa.CheckConstraint("balance_after BETWEEN -1000000000 AND 1000000000", name="ck_soul_ledger_balance"),
    )
    op.create_index("ix_soul_ledger_user_time", "soul_ledger", ["user_id", "created_at", "id"])
    op.create_index("ix_soul_ledger_created_at", "soul_ledger", ["created_at"])


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM soul_ledger LIMIT 1")).first():
        raise RuntimeError("Disable Souls features and preserve the ledger when rolling back application code")
    op.drop_table("soul_ledger")
    op.drop_table("soul_economy_state")
