"""Private Journey read model and reward history. No player backfill at migration."""

import sqlalchemy as sa
from alembic import op

revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None


def _user(*, primary=True):
    return sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"),
                     primary_key=primary, nullable=False)


def _timestamp(name):
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False)


def upgrade():
    op.create_table(
        "journey_states", _user(),
        sa.Column("values", sa.JSON(), nullable=False),
        sa.Column("summary", sa.JSON(), nullable=False),
        sa.Column("record_history", sa.JSON(), nullable=False),
        _timestamp("updated_at"),
    )
    op.create_index("ix_journey_states_updated_at", "journey_states", ["updated_at"])
    op.create_table(
        "journey_ranks", _user(),
        sa.Column("rank", sa.Integer(), nullable=False), _timestamp("observed_at"),
        sa.CheckConstraint("rank BETWEEN 1 AND 100", name="ck_journey_rank_top_100"),
    )
    op.create_table(
        "journey_awards", _user(),
        sa.Column("achievement_id", sa.String(128), primary_key=True),
        sa.Column("version", sa.Integer(), nullable=False),
        _timestamp("earned_at"), _timestamp("recorded_at"),
    )
    op.create_index("ix_journey_award_owners", "journey_awards", ["achievement_id", "version", "user_id"])
    op.create_index("ix_journey_award_history", "journey_awards", ["user_id", "earned_at"])
    op.create_table(
        "journey_award_events",
        sa.Column("id", sa.String(36), primary_key=True), _user(primary=False),
        sa.Column("achievement_id", sa.String(128), nullable=False),
        sa.Column("action", sa.String(12), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        _timestamp("earned_at"), _timestamp("recorded_at"),
    )
    op.create_index("ix_journey_event_user", "journey_award_events", ["user_id", "recorded_at"])
    op.create_index("ix_journey_event_action", "journey_award_events", ["action", "recorded_at"])
    op.create_table(
        "journey_preferences", _user(),
        sa.Column("goals", sa.JSON(), nullable=False),
        sa.Column("favorites", sa.JSON(), nullable=False),
        sa.Column("showcase", sa.JSON(), nullable=False),
        sa.Column("title_id", sa.String(128)),
        sa.Column("frame_id", sa.String(128)),
        sa.Column("background_id", sa.String(128)),
        sa.Column("publish", sa.Boolean(), server_default=sa.false(), nullable=False),
        _timestamp("updated_at"),
    )
    op.create_table(
        "journey_policies",
        sa.Column("achievement_id", sa.String(128), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("reward_enabled", sa.Boolean(), nullable=False),
        _timestamp("updated_at"),
    )
    op.create_table(
        "journey_queue", _user(), _timestamp("pending_since"), _timestamp("available_at"),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.String(96)),
    )
    op.create_index("ix_journey_queue_ready", "journey_queue", ["available_at", "user_id"])


def downgrade():
    # Queue rows are replaceable. Recorded scores, user choices, policies and
    # earned awards are not. Roll back application code without dropping them.
    if op.get_context().as_sql:
        raise RuntimeError("An online data preservation check is required")
    for name in ("journey_preferences", "journey_policies", "journey_awards", "journey_award_events",
                 "journey_ranks", "journey_states"):
        if op.get_bind().scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {name})")):
            raise RuntimeError(f"Cannot discard {name}. Roll back application code and keep the schema")
    for name in ("journey_queue", "journey_policies", "journey_preferences", "journey_award_events",
                 "journey_awards", "journey_ranks", "journey_states"):
        op.drop_table(name)
