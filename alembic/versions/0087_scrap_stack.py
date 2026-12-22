"""Металлолом: стак 5 → 100 (инвентарь забивался на 2-й день игры)."""
import sqlalchemy as sa

from alembic import op

revision = "0087"
down_revision = "0086"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        sa.text("UPDATE item_templates SET stack_limit = 100 WHERE code = 'scrap_metal'")
    )


def downgrade() -> None:
    op.execute(
        sa.text("UPDATE item_templates SET stack_limit = 5 WHERE code = 'scrap_metal'")
    )
