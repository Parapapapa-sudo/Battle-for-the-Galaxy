"""Циклическая война фракций (ТЗ: docs/04-faction-war.md): напряжение →
подготовка (сбор) → война (операции) → награды и баффы победителя.

Полностью PvE-driven в v1; PvP-вклад заложен (source='pvp', war.pvp_enabled).
"""
import sqlalchemy as sa

from alembic import op

revision = "0075"
down_revision = "0074"
branch_labels = None
depends_on = None

CONFIG = (
    ("war.relation_threshold", "-20000"),
    ("war.tension_max_days", "5"),
    ("war.prep_days", "3"),
    ("war.war_days", "2"),
    ("war.relation_recovery_per_day", "100"),
    ("war.prep_goal_points", "100000"),
    ("war.prep_buff_per_milestone", "5"),
    ("war.overflow_rate", "0.5"),
    ("war.provocation_relation", "-100"),
    ("war.provocation_chance_pct", "3"),
    ("war.patrol_relation_hit", "-10"),
    ("war.points_normal", "100"),
    ("war.points_dangerous", "150"),
    ("war.points_elite", "250"),
    ("war.points_boss", "500"),
    ("war.points_dodge", "150"),
    ("war.points_search", "180"),
    ("war.points_flagship_kill", "2000"),
    ("war.pvp_points", "500"),
    ("war.pvp_enabled", "false"),
    ("war.underdog_bonus_cap", "50"),
    ("war.winner_buff_pct", "10"),
    ("war.loser_buff_pct", "5"),
    ("war.buff_days", "7"),
    ("war.tier2_eons", "10"),
    ("war.tier3_eons", "30"),
    ("war.top10_eons", "20"),
    ("war.donate_points_common", "1"),
    ("war.donate_points_rare", "5"),
    ("war.donate_points_epic", "25"),
    ("war.donate_points_unique", "100"),
)


def upgrade() -> None:
    op.execute(
        sa.text(
            "CREATE TABLE IF NOT EXISTS faction_wars ("
            "id UUID PRIMARY KEY DEFAULT gen_random_uuid(), "
            "cycle_no INT NOT NULL UNIQUE, "
            "faction_a_id UUID NOT NULL REFERENCES factions(id) ON DELETE CASCADE, "
            "faction_b_id UUID NOT NULL REFERENCES factions(id) ON DELETE CASCADE, "
            "stage VARCHAR(16) NOT NULL DEFAULT 'tension', "
            "prep_a INT NOT NULL DEFAULT 0, "
            "prep_b INT NOT NULL DEFAULT 0, "
            "score_a INT NOT NULL DEFAULT 0, "
            "score_b INT NOT NULL DEFAULT 0, "
            "buff_a DOUBLE PRECISION NOT NULL DEFAULT 0, "
            "buff_b DOUBLE PRECISION NOT NULL DEFAULT 0, "
            "winner_id UUID REFERENCES factions(id) ON DELETE SET NULL, "
            "flagship_a_done BOOLEAN NOT NULL DEFAULT false, "
            "flagship_b_done BOOLEAN NOT NULL DEFAULT false, "
            "starts_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
            "phase_ends_at TIMESTAMPTZ NOT NULL, "
            "finished_at TIMESTAMPTZ, "
            "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
            "updated_at TIMESTAMPTZ NOT NULL DEFAULT now())"
        )
    )
    op.execute(
        sa.text(
            "CREATE TABLE IF NOT EXISTS faction_war_participants ("
            "war_id UUID NOT NULL REFERENCES faction_wars(id) ON DELETE CASCADE, "
            "character_id UUID NOT NULL REFERENCES characters(id) ON DELETE CASCADE, "
            "faction_id UUID NOT NULL REFERENCES factions(id) ON DELETE CASCADE, "
            "donation_points INT NOT NULL DEFAULT 0, "
            "operation_points INT NOT NULL DEFAULT 0, "
            "pvp_points INT NOT NULL DEFAULT 0, "
            "rewards_granted BOOLEAN NOT NULL DEFAULT false, "
            "PRIMARY KEY (war_id, character_id))"
        )
    )
    values = ", ".join(f"('{k}', '{v}'::jsonb)" for k, v in CONFIG)
    op.execute(
        sa.text(f"INSERT INTO config_params (key, value) VALUES {values} "
                "ON CONFLICT (key) DO NOTHING")
    )
    # стартовый таймер цикла: сработает сразу после деплоя — первая война начнётся
    op.execute(
        sa.text(
            "INSERT INTO timers (id, type, character_id, payload, fires_at, status) "
            "SELECT gen_random_uuid(), 'war_phase', NULL, '{}'::jsonb, now(), 'pending' "
            "WHERE NOT EXISTS (SELECT 1 FROM timers WHERE type = 'war_phase' AND status = 'pending')"
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS faction_war_participants"))
    op.execute(sa.text("DROP TABLE IF EXISTS faction_wars"))
    keys = ", ".join(f"'{k}'" for k, _ in CONFIG)
    op.execute(sa.text(f"DELETE FROM config_params WHERE key IN ({keys})"))
    op.execute(sa.text("DELETE FROM timers WHERE type = 'war_phase'"))
