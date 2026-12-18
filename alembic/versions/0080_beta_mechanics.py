"""Бета-механики: еженедельные боссы фракций, сезоны PvP, охота за меткой,
мутаторы недели.

- faction_bosses/faction_boss_hits: общий HP-босс фракции на неделю; урон —
  боевой потенциал капитана; лимит атак в день; майлстоуны по личному урону;
  топ-3 недели получают Эоны при смене недели.
- characters.pvp_season/pvp_prev_rating: сезоны PvP — софт-резет рейтинга
  (сжатие к 1000) и награды по итогам прошлого сезона.
- Конфиг: boss.*, bounty.*, season.*, mutators.*.
"""
import sqlalchemy as sa

from alembic import op

revision = "0080"
down_revision = "0079"
branch_labels = None
depends_on = None

CONFIG = (
    ("mutators.enabled", "true"),
    ("boss.attacks_per_day", "3"),
    ("boss.hp_min", "100000"),
    ("boss.hp_per_player", "25000"),
    ("boss.milestones", "[10000, 50000, 150000]"),
    ("boss.milestone_rewards", "[300, 600, 1200]"),
    ("boss.top_eons", "[20, 10, 5]"),
    ("bounty.top_n", "10"),
    ("bounty.bonus_quant", "150"),
    ("season.length_weeks", "4"),
    ("season.reward_eons", "[30, 15, 5]"),
    ("season.reward_thresholds", "[1600, 1300, 1100]"),
)


def upgrade() -> None:
    op.execute(
        sa.text(
            "CREATE TABLE IF NOT EXISTS faction_bosses ("
            "id UUID PRIMARY KEY DEFAULT gen_random_uuid(), "
            "faction_id UUID NOT NULL REFERENCES factions(id) ON DELETE CASCADE, "
            "week VARCHAR(10) NOT NULL, "
            "hp_total INT NOT NULL, hp_left INT NOT NULL, "
            "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
            "UNIQUE (faction_id, week))"
        )
    )
    op.execute(
        sa.text(
            "CREATE TABLE IF NOT EXISTS faction_boss_hits ("
            "boss_id UUID NOT NULL REFERENCES faction_bosses(id) ON DELETE CASCADE, "
            "character_id UUID NOT NULL REFERENCES characters(id) ON DELETE CASCADE, "
            "hits INT NOT NULL DEFAULT 0, "
            "damage INT NOT NULL DEFAULT 0, "
            "claimed JSONB NOT NULL DEFAULT '[]'::jsonb, "
            "PRIMARY KEY (boss_id, character_id))"
        )
    )
    op.execute(
        sa.text(
            "ALTER TABLE characters ADD COLUMN IF NOT EXISTS "
            "pvp_season INT NOT NULL DEFAULT 0"
        )
    )
    op.execute(
        sa.text(
            "ALTER TABLE characters ADD COLUMN IF NOT EXISTS pvp_prev_rating INT"
        )
    )
    values = ", ".join(f"('{k}', '{v}'::jsonb)" for k, v in CONFIG)
    op.execute(
        sa.text(f"INSERT INTO config_params (key, value) VALUES {values} "
                "ON CONFLICT (key) DO NOTHING")
    )
    # стартовый анонс мутаторов: сработает сразу после деплоя, дальше — по понедельникам
    op.execute(
        sa.text(
            "INSERT INTO timers (id, type, character_id, payload, fires_at, status) "
            "SELECT gen_random_uuid(), 'mutators_week', NULL, '{}'::jsonb, now(), 'pending' "
            "WHERE NOT EXISTS (SELECT 1 FROM timers WHERE type = 'mutators_week' AND status = 'pending')"
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS faction_boss_hits"))
    op.execute(sa.text("DROP TABLE IF EXISTS faction_bosses"))
    op.execute(sa.text("ALTER TABLE characters DROP COLUMN IF EXISTS pvp_prev_rating"))
    op.execute(sa.text("ALTER TABLE characters DROP COLUMN IF EXISTS pvp_season"))
    keys = ", ".join(f"'{k}'" for k, _ in CONFIG)
    op.execute(sa.text(f"DELETE FROM config_params WHERE key IN ({keys})"))
