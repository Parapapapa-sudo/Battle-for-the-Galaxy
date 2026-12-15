"""Реальное PvP: таблица боёв, онлайн-статус, очередь арены, личные вызовы."""
import sqlalchemy as sa

from alembic import op

revision = "0072"
down_revision = "0071"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # бой между двумя реальными игроками: общее состояние, ходы по очереди
    op.execute(
        sa.text(
            "CREATE TABLE IF NOT EXISTS pvp_battles ("
            "id UUID PRIMARY KEY DEFAULT gen_random_uuid(), "
            "attacker_id UUID NOT NULL REFERENCES characters(id) ON DELETE CASCADE, "
            "defender_id UUID NOT NULL REFERENCES characters(id) ON DELETE CASCADE, "
            "status VARCHAR(16) NOT NULL DEFAULT 'active', "
            "attacker_hull INT NOT NULL, "
            "defender_hull INT NOT NULL, "
            "attacker_max_hull INT NOT NULL, "
            "defender_max_hull INT NOT NULL, "
            "turn VARCHAR(8) NOT NULL, "
            "turn_deadline TIMESTAMPTZ, "
            "winner_id UUID REFERENCES characters(id) ON DELETE SET NULL, "
            "stake_amount INT NOT NULL DEFAULT 0, "
            "effects JSONB NOT NULL DEFAULT '{}'::jsonb, "
            "log JSONB NOT NULL DEFAULT '[]'::jsonb, "
            "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
            "finished_at TIMESTAMPTZ)"
        )
    )
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_pvp_battles_active "
            "ON pvp_battles (status) WHERE status = 'active'"
        )
    )
    # онлайн-статус: последняя активность (команда) персонажа
    op.execute(
        sa.text(
            "ALTER TABLE characters ADD COLUMN IF NOT EXISTS last_seen_at TIMESTAMPTZ"
        )
    )
    # очередь арены: NULL — не в очереди
    op.execute(
        sa.text(
            "ALTER TABLE characters ADD COLUMN IF NOT EXISTS arena_queued_at TIMESTAMPTZ"
        )
    )
    # входящий личный вызов: {"from_id", "from_name", "expires_at"}
    op.execute(
        sa.text(
            "ALTER TABLE characters ADD COLUMN IF NOT EXISTS challenge_pending JSONB"
        )
    )
    op.execute(
        sa.text(
            "INSERT INTO config_params (key, value) VALUES "
            "('pvp_rt.turn_sec', '90'), "
            "('pvp_rt.online_sec', '300'), "
            "('pvp_rt.challenge_timeout_sec', '120'), "
            "('pvp_rt.arena_bp_spread_pct', '25') "
            "ON CONFLICT (key) DO NOTHING"
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS pvp_battles"))
    op.execute(sa.text("ALTER TABLE characters DROP COLUMN IF EXISTS last_seen_at"))
    op.execute(sa.text("ALTER TABLE characters DROP COLUMN IF NOT EXISTS arena_queued_at"))
    op.execute(sa.text("ALTER TABLE characters DROP COLUMN IF NOT EXISTS challenge_pending"))
    op.execute(
        sa.text(
            "DELETE FROM config_params WHERE key IN ('pvp_rt.turn_sec', 'pvp_rt.online_sec', "
            "'pvp_rt.challenge_timeout_sec', 'pvp_rt.arena_bp_spread_pct')"
        )
    )
