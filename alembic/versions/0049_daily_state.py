"""Ежедневные задания: characters.daily_state (JSONB)."""
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0049"
down_revision = "0048"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "characters",
        sa.Column("daily_state", JSONB(), nullable=False, server_default="{}"),
    )


def downgrade() -> None:
    op.drop_column("characters", "daily_state")
