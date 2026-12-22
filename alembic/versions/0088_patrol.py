"""Патруль границы (дело на стадии напряжения) + провокации чаще.

- characters.last_patrol_at — кулдаун патруля (20 ч, ежедневный ритуал)
- war.provocation_chance_pct 3 → 8 (напряжение должно ощущаться)
- конфиг патруля: награды, кулдаун.
"""
import sqlalchemy as sa

from alembic import op

revision = "0088"
down_revision = "0087"
branch_labels = None
depends_on = None

CONFIG = (
    ("war.patrol_cooldown_sec", "72000"),
    ("war.patrol_quant", "[80, 150]"),
    ("extra.jettison_chance_pct", "2"),
    ("extra.prism_chance_pct", "2"),
)


def upgrade() -> None:
    op.execute(
        sa.text(
            "ALTER TABLE characters ADD COLUMN IF NOT EXISTS "
            "last_patrol_at TIMESTAMPTZ"
        )
    )
    op.execute(
        sa.text("UPDATE config_params SET value = '8'::jsonb "
                "WHERE key = 'war.provocation_chance_pct'")
    )
    values = ", ".join(f"('{k}', '{v}'::jsonb)" for k, v in CONFIG)
    op.execute(
        sa.text(f"INSERT INTO config_params (key, value) VALUES {values} "
                "ON CONFLICT (key) DO NOTHING")
    )


def downgrade() -> None:
    op.execute(sa.text("ALTER TABLE characters DROP COLUMN IF EXISTS last_patrol_at"))
    op.execute(
        sa.text("UPDATE config_params SET value = '3'::jsonb "
                "WHERE key = 'war.provocation_chance_pct'")
    )
    keys = ", ".join(f"'{k}'" for k, _ in CONFIG)
    op.execute(sa.text(f"DELETE FROM config_params WHERE key IN ({keys})"))
