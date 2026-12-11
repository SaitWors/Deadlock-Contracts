"""Seasonal cards, packs and community event."""

import sqlalchemy as sa
from alembic import op


revision = "0040_winter_ritual"
down_revision = "0039_soul_archive"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("archive_cards", sa.Column("season", sa.String(24), nullable=True))
    op.add_column("archive_packs", sa.Column("season", sa.String(24), nullable=True))
    op.create_table(
        "winter_events",
        sa.Column("id", sa.String(24), primary_key=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("theme_enabled", sa.Boolean(), nullable=False),
        sa.Column("tree_enabled", sa.Boolean(), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("claims_end_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("rules", sa.JSON(), nullable=False),
        sa.Column("windows", sa.JSON(), nullable=False),
        sa.Column("pack_version_id", sa.String(36), sa.ForeignKey("archive_pack_versions.id")),
        sa.Column("checked_at", sa.DateTime(timezone=True)),
        sa.Column("check_failed", sa.Boolean(), nullable=False),
    )
    op.create_table(
        "winter_contributions",
        sa.Column("event_id", sa.String(24), sa.ForeignKey("winter_events.id"), primary_key=True),
        sa.Column("option_id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("played_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_winter_contributions_user_id", "winter_contributions", ["user_id"])


def downgrade():
    op.drop_index("ix_winter_contributions_user_id", table_name="winter_contributions")
    op.drop_table("winter_contributions")
    op.drop_table("winter_events")
    op.drop_column("archive_packs", "season")
    op.drop_column("archive_cards", "season")
