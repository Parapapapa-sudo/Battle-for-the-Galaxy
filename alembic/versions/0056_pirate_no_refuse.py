"""Боевые события пиратов: отказ запрещён (свой «Проскочить» с шансом уже есть)."""
import sqlalchemy as sa

from alembic import op

revision = "0056"
down_revision = "0055"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        sa.text(
            "UPDATE event_templates SET can_refuse = false "
            "WHERE code IN ('pirate_ambush', 'pirate_captain_hunt')"
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            "UPDATE event_templates SET can_refuse = true "
            "WHERE code IN ('pirate_ambush', 'pirate_captain_hunt')"
        )
    )
