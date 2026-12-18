"""Строительство станции фракции (еженедельное кооп-событие) + награды босса.

- faction_stations/faction_station_work: недельная станция (человеко-часы от
  числа игроков фракции) и личный вклад часами
- characters.construction: игрок «улетел помогать» (таймер до 12 ч, отмена
  в любой момент с пропорциональным зачётом часов)
- boss.milestone_items: реагенты в майлстоунах босса.
"""
import sqlalchemy as sa

from alembic import op

revision = "0083"
down_revision = "0082"
branch_labels = None
depends_on = None

CONFIG = (
    ("station.shift_hours", "4"),
    ("station.max_shift_hours", "12"),
    ("station.hours_per_player", "6"),
    ("station.cores_base", "3"),
    ("station.cores_per_hour", "1"),
    ("station.quant_per_hour", "200"),
    ("station.veteran_hours", "8"),
    ("station.veteran_item", '"titanostal"'),
    ("station.veteran_item_qty", "1"),
    ("boss.milestone_items", '[[{"code": "durastal", "qty": 2}], [{"code": "energy_crystal", "qty": 1}], [{"code": "titanostal", "qty": 1}]]'),
)


def upgrade() -> None:
    op.execute(
        sa.text(
            "CREATE TABLE IF NOT EXISTS faction_stations ("
            "id UUID PRIMARY KEY DEFAULT gen_random_uuid(), "
            "faction_id UUID NOT NULL REFERENCES factions(id) ON DELETE CASCADE, "
            "week VARCHAR(10) NOT NULL, "
            "hours_total DOUBLE PRECISION NOT NULL, "
            "hours_done DOUBLE PRECISION NOT NULL DEFAULT 0, "
            "completed_at TIMESTAMPTZ, "
            "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
            "UNIQUE (faction_id, week))"
        )
    )
    op.execute(
        sa.text(
            "CREATE TABLE IF NOT EXISTS faction_station_work ("
            "station_id UUID NOT NULL REFERENCES faction_stations(id) ON DELETE CASCADE, "
            "character_id UUID NOT NULL REFERENCES characters(id) ON DELETE CASCADE, "
            "hours DOUBLE PRECISION NOT NULL DEFAULT 0, "
            "rewards_granted BOOLEAN NOT NULL DEFAULT false, "
            "PRIMARY KEY (station_id, character_id))"
        )
    )
    op.execute(
        sa.text(
            "ALTER TABLE characters ADD COLUMN IF NOT EXISTS "
            "construction JSONB NOT NULL DEFAULT '{}'::jsonb"
        )
    )
    values = ", ".join(f"('{k}', '{v}'::jsonb)" for k, v in CONFIG)
    op.execute(
        sa.text(f"INSERT INTO config_params (key, value) VALUES {values} "
                "ON CONFLICT (key) DO NOTHING")
    )


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS faction_station_work"))
    op.execute(sa.text("DROP TABLE IF EXISTS faction_stations"))
    op.execute(sa.text("ALTER TABLE characters DROP COLUMN IF EXISTS construction"))
    keys = ", ".join(f"'{k}'" for k, _ in CONFIG)
    op.execute(sa.text(f"DELETE FROM config_params WHERE key IN ({keys})"))
