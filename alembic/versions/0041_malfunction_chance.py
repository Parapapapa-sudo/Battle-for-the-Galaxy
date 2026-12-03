"""Шанс поломки при негативном исходе события/боя (malfunction.negative_chance_pct)."""
import sqlalchemy as sa

from alembic import op

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        sa.text(
            "INSERT INTO config_params (key, value) VALUES "
            "('malfunction.negative_chance_pct', '33') ON CONFLICT (key) DO NOTHING"
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text("DELETE FROM config_params WHERE key = 'malfunction.negative_chance_pct'")
    )
