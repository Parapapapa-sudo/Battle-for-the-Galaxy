"""Масштабирование PvE-противников под боевой потенциал игрока (факторы тиров)."""
import sqlalchemy as sa

from alembic import op

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None

KEYS = (
    ("enemy.scale_enabled", "1"),
    ("enemy.tier_factor_normal", "80"),
    ("enemy.tier_factor_dangerous", "100"),
    ("enemy.tier_factor_elite", "125"),
    ("enemy.tier_factor_boss", "150"),
)


def upgrade() -> None:
    values = ", ".join(f"('{k}', '{v}')" for k, v in KEYS)
    op.execute(
        sa.text(f"INSERT INTO config_params (key, value) VALUES {values} "
                "ON CONFLICT (key) DO NOTHING")
    )


def downgrade() -> None:
    keys = ",".join(f"'{k}'" for k, _ in KEYS)
    op.execute(sa.text(f"DELETE FROM config_params WHERE key IN ({keys})"))
