"""Боевые рейтинги: базовые криты и мин. шанс попадания в конфиге."""
import sqlalchemy as sa

from alembic import op

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        sa.text(
            "INSERT INTO config_params (key, value) VALUES "
            "('combat.min_hit_pct', '25'), "
            "('combat.crit_chance_base', '20'), "
            "('combat.crit_damage_base', '20') "
            "ON CONFLICT (key) DO NOTHING"
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            "DELETE FROM config_params WHERE key IN "
            "('combat.min_hit_pct','combat.crit_chance_base','combat.crit_damage_base')"
        )
    )
