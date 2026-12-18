"""Разнообразные PvE-события + базовая удача 1.

- expeditions.state: JSONB-флаги экспедиции (беженец в трюме и т.п.)
- characters.luck 0 → 1 (базовая удача новых и существующих игроков)
- конфиг-параметры шансов новых событий и очков конвоя.
"""
import sqlalchemy as sa

from alembic import op

revision = "0076"
down_revision = "0075"
branch_labels = None
depends_on = None

CONFIG = (
    ("extra.container_chance_pct", "2"),
    ("extra.black_market_chance_pct", "1"),
    ("extra.deep_vein_chance_pct", "2"),
    ("extra.refugee_chance_pct", "2"),
    ("extra.ghost_ship_chance_pct", "2"),
    ("extra.casino_chance_pct", "1"),
    ("war.convoy_chance_pct", "3"),
    ("war.points_convoy", "200"),
    ("casino.win_base_pct", "45"),
    ("casino.win_luck_pct", "3"),
    ("casino.win_cap_pct", "65"),
    ("casino.stake_quant", "100"),
)


def upgrade() -> None:
    op.execute(
        sa.text(
            "ALTER TABLE expeditions ADD COLUMN IF NOT EXISTS "
            "state JSONB NOT NULL DEFAULT '{}'::jsonb"
        )
    )
    op.execute(sa.text("UPDATE characters SET luck = 1 WHERE luck = 0"))
    values = ", ".join(f"('{k}', '{v}'::jsonb)" for k, v in CONFIG)
    op.execute(
        sa.text(f"INSERT INTO config_params (key, value) VALUES {values} "
                "ON CONFLICT (key) DO NOTHING")
    )


def downgrade() -> None:
    op.execute(sa.text("ALTER TABLE expeditions DROP COLUMN IF EXISTS state"))
    keys = ", ".join(f"'{k}'" for k, _ in CONFIG)
    op.execute(sa.text(f"DELETE FROM config_params WHERE key IN ({keys})"))
