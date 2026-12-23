"""Движок вклада (events) + босс на энергии (0091).

- event_contributions: универсальный леджер вклада игроков в события
  (event_key = "boss:<неделя>:<фракция>" и будущие войны/ивенты):
  очки, число действий, выданные вехи
- faction_boss_hits.energy/energy_at: запас атак на босса с восстановлением
  (замена кулдауну boss.cooldown_sec — 1 попытка/день)
"""
import sqlalchemy as sa

from alembic import op

revision = "0091"
down_revision = "0090"
branch_labels = None
depends_on = None

CONFIG = (
    ("boss.energy_max", "5"),
    ("boss.energy_recharge_sec", "10800"),  # 3 ч — полное восстановление 15 ч
    ("boss.attacks_per_week", "35"),  # HP недели калиброван под столько атак/игрока
    ("boss.kill_reward_quant", "500"),
)


def upgrade() -> None:
    op.execute(
        sa.text(
            "CREATE TABLE IF NOT EXISTS event_contributions ("
            "event_key VARCHAR(96) NOT NULL, "
            "character_id UUID NOT NULL REFERENCES characters(id) ON DELETE CASCADE, "
            "points BIGINT NOT NULL DEFAULT 0, "
            "actions INT NOT NULL DEFAULT 0, "
            "claimed JSONB NOT NULL DEFAULT '[]'::jsonb, "
            "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
            "updated_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
            "PRIMARY KEY (event_key, character_id))"
        )
    )
    op.execute(
        sa.text(
            "ALTER TABLE faction_boss_hits ADD COLUMN IF NOT EXISTS "
            "energy INT NOT NULL DEFAULT 5"
        )
    )
    op.execute(
        sa.text(
            "ALTER TABLE faction_boss_hits ADD COLUMN IF NOT EXISTS "
            "energy_at TIMESTAMPTZ"
        )
    )
    values = ", ".join(f"('{k}', '{v}'::jsonb)" for k, v in CONFIG)
    op.execute(
        sa.text(f"INSERT INTO config_params (key, value) VALUES {values} "
                "ON CONFLICT (key) DO NOTHING")
    )


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS event_contributions"))
    op.execute(sa.text("ALTER TABLE faction_boss_hits DROP COLUMN IF EXISTS energy_at"))
    op.execute(sa.text("ALTER TABLE faction_boss_hits DROP COLUMN IF EXISTS energy"))
    keys = ", ".join(f"'{k}'" for k, _ in CONFIG)
    op.execute(sa.text(f"DELETE FROM config_params WHERE key IN ({keys})"))
