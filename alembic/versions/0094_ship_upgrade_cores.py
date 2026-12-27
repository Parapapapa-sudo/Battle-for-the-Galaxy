"""Прокачка корабля (мощь/прочность) — оплата модульными ядрами (база 5, ×2).

Раньше оплата была квантами (база 100). Значение в config_params обновляем —
кодовые дефолты уже 5.
"""
import sqlalchemy as sa

from alembic import op

revision = "0094"
down_revision = "0093"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        sa.text(
            "UPDATE config_params SET value='5'::jsonb "
            "WHERE key='ship.upgrade_cost_base'"
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            "UPDATE config_params SET value='100'::jsonb "
            "WHERE key='ship.upgrade_cost_base'"
        )
    )
