"""Босс фракции v2: реальный бой с лимитом раундов.

- faction_boss_hits.last_attempt_at — кулдаун между попытками (daily_state
  не подходит: ежедневки перезаписывают его целиком)
- конфиг: boss.max_rounds, boss.cooldown_sec, boss.hp_factor, boss.damage_divisor.
"""
import sqlalchemy as sa

from alembic import op

revision = "0082"
down_revision = "0081"
branch_labels = None
depends_on = None

CONFIG = (
    ("boss.max_rounds", "10"),
    ("boss.cooldown_sec", "86400"),
    ("boss.hp_factor", "10"),
    ("boss.damage_divisor", "3"),
)


def upgrade() -> None:
    op.execute(
        sa.text(
            "ALTER TABLE faction_boss_hits ADD COLUMN IF NOT EXISTS "
            "last_attempt_at TIMESTAMPTZ"
        )
    )
    values = ", ".join(f"('{k}', '{v}'::jsonb)" for k, v in CONFIG)
    op.execute(
        sa.text(f"INSERT INTO config_params (key, value) VALUES {values} "
                "ON CONFLICT (key) DO NOTHING")
    )


def downgrade() -> None:
    op.execute(
        sa.text("ALTER TABLE faction_boss_hits DROP COLUMN IF EXISTS last_attempt_at")
    )
    keys = ", ".join(f"'{k}'" for k, _ in CONFIG)
    op.execute(sa.text(f"DELETE FROM config_params WHERE key IN ({keys})"))
