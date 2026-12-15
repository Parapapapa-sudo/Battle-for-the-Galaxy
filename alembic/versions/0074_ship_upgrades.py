"""Прокачка корабля за кванты: мощь и прочность (+1 за уровень, цена ×2)."""
import sqlalchemy as sa

from alembic import op

revision = "0074"
down_revision = "0073"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        sa.text("ALTER TABLE ships ADD COLUMN IF NOT EXISTS might_upgrades INT NOT NULL DEFAULT 0")
    )
    op.execute(
        sa.text("ALTER TABLE ships ADD COLUMN IF NOT EXISTS hull_upgrades INT NOT NULL DEFAULT 0")
    )
    values = ", ".join(
        f"('{k}', '{v}'::jsonb)" for k, v in (
            ("ship.upgrade_cost_base", "100"),
            ("ship.upgrade_cost_growth", "2"),
        )
    )
    op.execute(
        sa.text(f"INSERT INTO config_params (key, value) VALUES {values} "
                "ON CONFLICT (key) DO NOTHING")
    )


def downgrade() -> None:
    op.execute(sa.text("ALTER TABLE ships DROP COLUMN IF EXISTS might_upgrades"))
    op.execute(sa.text("ALTER TABLE ships DROP COLUMN IF EXISTS hull_upgrades"))
    op.execute(
        sa.text(
            "DELETE FROM config_params WHERE key IN "
            "('ship.upgrade_cost_base', 'ship.upgrade_cost_growth')"
        )
    )
