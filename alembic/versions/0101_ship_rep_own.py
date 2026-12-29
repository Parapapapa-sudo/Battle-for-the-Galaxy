"""Репутация систем корабля — своя фракция, плавный порог (0101)."""

import sqlalchemy as sa

from alembic import op

revision = "0101"
down_revision = "0100"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        sa.text(
            "INSERT INTO config_params (key, value) VALUES "
            "('shipsys.rep_per_level', '1000'::jsonb) "
            "ON CONFLICT (key) DO UPDATE SET value = '1000'::jsonb"
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text("UPDATE config_params SET value = '3000'::jsonb WHERE key = 'shipsys.rep_per_level'")
    )
