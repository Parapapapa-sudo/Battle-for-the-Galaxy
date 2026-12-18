"""Негативная удача и задержка статуса: конфиг-параметры.

- messages.event_status_delay_sec: пауза между итогами события и «Состоянием корабля»
- luck.malfunction_*: внеплановые поломки при удаче < 0 (растут с глубиной минуса)
- luck.loot_penalty_*: снижение шансов дропа при удаче < 0.
"""
import sqlalchemy as sa

from alembic import op

revision = "0077"
down_revision = "0076"
branch_labels = None
depends_on = None

CONFIG = (
    ("messages.event_status_delay_sec", "10"),
    ("luck.malfunction_base_pct", "15"),
    ("luck.malfunction_per_pct", "5"),
    ("luck.malfunction_cap_pct", "40"),
    ("luck.loot_penalty_per_pct", "2"),
    ("luck.loot_penalty_cap_pct", "50"),
)


def upgrade() -> None:
    values = ", ".join(f"('{k}', '{v}'::jsonb)" for k, v in CONFIG)
    op.execute(
        sa.text(f"INSERT INTO config_params (key, value) VALUES {values} "
                "ON CONFLICT (key) DO NOTHING")
    )


def downgrade() -> None:
    keys = ", ".join(f"'{k}'" for k, _ in CONFIG)
    op.execute(sa.text(f"DELETE FROM config_params WHERE key IN ({keys})"))
