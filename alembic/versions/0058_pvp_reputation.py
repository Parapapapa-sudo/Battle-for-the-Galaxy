"""PvP-репутация за победу: pvp.win_rep_own / pvp.win_rep_enemy."""
import sqlalchemy as sa

from alembic import op

revision = "0058"
down_revision = "0057"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        sa.text(
            "INSERT INTO config_params (key, value) VALUES "
            "('pvp.win_rep_own', '50'), ('pvp.win_rep_enemy', '-100') "
            "ON CONFLICT (key) DO NOTHING"
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text("DELETE FROM config_params WHERE key IN ('pvp.win_rep_own', 'pvp.win_rep_enemy')")
    )
