"""Космоугроза (0093): совместная оборона фракции, сессии по 30 минут.

- cosmic_threats: угроза недели фракции (тип, HP, корпус флотилии,
  прогресс сессий, статус, дебаф до)
- cosmic_threat_actions: одно действие игрока за сессию (повтор заменяет)
"""
import sqlalchemy as sa

from alembic import op

revision = "0093"
down_revision = "0092"
branch_labels = None
depends_on = None

CONFIG = (
    ("threat.session_sec", "1800"),
    ("threat.hp_min", "50000"),
    ("threat.hp_factor", "8"),
    ("threat.hull_factor", "2"),
    ("threat.daily_reward_per_session", "25"),
    ("threat.debuff_quant_mult", "0.75"),
    ("threat.debuff_repair_mult", "1.5"),
    ("threat.cores_per_point", "0.1"),
    ("threat.cores_threshold", "1000"),
    ("threat.cores_per_point_reduced", "0.03"),
    ("threat.rank_bonus_cores", "[40, 20, 8]"),
    ("threat.rank_limits", "[3, 10, 25]"),
)


def upgrade() -> None:
    op.execute(
        sa.text(
            "CREATE TABLE IF NOT EXISTS cosmic_threats ("
            "id UUID PRIMARY KEY DEFAULT gen_random_uuid(), "
            "faction_id UUID NOT NULL REFERENCES factions(id) ON DELETE CASCADE, "
            "week VARCHAR(10) NOT NULL, "
            "type_code VARCHAR(16) NOT NULL, "
            "hp_total BIGINT NOT NULL, "
            "hp_left BIGINT NOT NULL, "
            "hull_total BIGINT NOT NULL, "
            "hull_left BIGINT NOT NULL, "
            "base_damage INT NOT NULL DEFAULT 10, "
            "last_session INT NOT NULL DEFAULT -1, "
            "day_stats JSONB NOT NULL DEFAULT '{}'::jsonb, "
            "rewarded_days JSONB NOT NULL DEFAULT '[]'::jsonb, "
            "status VARCHAR(16) NOT NULL DEFAULT 'active', "  # active|defeated|escaped
            "ends_at TIMESTAMPTZ NOT NULL, "
            "debuff_until TIMESTAMPTZ, "
            "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
            "UNIQUE (faction_id, week))"
        )
    )
    op.execute(
        sa.text(
            "CREATE TABLE IF NOT EXISTS cosmic_threat_actions ("
            "threat_id UUID NOT NULL REFERENCES cosmic_threats(id) ON DELETE CASCADE, "
            "session_idx INT NOT NULL, "
            "character_id UUID NOT NULL REFERENCES characters(id) ON DELETE CASCADE, "
            "kind VARCHAR(16) NOT NULL, "
            "power INT NOT NULL DEFAULT 0, "
            "updated_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
            "PRIMARY KEY (threat_id, session_idx, character_id))"
        )
    )
    values = ", ".join(f"('{k}', '{v}'::jsonb)" for k, v in CONFIG)
    op.execute(
        sa.text(f"INSERT INTO config_params (key, value) VALUES {values} "
                "ON CONFLICT (key) DO NOTHING")
    )


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS cosmic_threat_actions"))
    op.execute(sa.text("DROP TABLE IF EXISTS cosmic_threats"))
    keys = ", ".join(f"'{k}'" for k, _ in CONFIG)
    op.execute(sa.text(f"DELETE FROM config_params WHERE key IN ({keys})"))
