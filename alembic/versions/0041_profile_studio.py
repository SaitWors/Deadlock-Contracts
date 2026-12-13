"""Player presentation and sanitized local artwork. Existing profiles keep their themes."""

import sqlalchemy as sa
from alembic import context, op


revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("public_profiles", sa.Column("design", sa.JSON()))
    op.add_column("public_profiles", sa.Column("design_revision", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("public_profiles", sa.Column("avatar_data", sa.LargeBinary()))
    op.add_column("public_profiles", sa.Column("cover_data", sa.LargeBinary()))


def downgrade():
    if not context.is_offline_mode() and op.get_bind().scalar(sa.text(
        "SELECT EXISTS (SELECT 1 FROM public_profiles WHERE design IS NOT NULL "
        "OR avatar_data IS NOT NULL OR cover_data IS NOT NULL)"
    )):
        raise RuntimeError("Preserve customized profiles when rolling back application code")
    for column in ("cover_data", "avatar_data", "design_revision", "design"):
        op.drop_column("public_profiles", column)
