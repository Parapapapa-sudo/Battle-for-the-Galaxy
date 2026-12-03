"""Дробные проценты дропа предметов (0.001%): drop_weight/battle_drop_weight → float."""
import sqlalchemy as sa

from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("item_templates", "drop_weight", type_=sa.Float())
    op.alter_column("item_templates", "battle_drop_weight", type_=sa.Float())


def downgrade() -> None:
    op.alter_column("item_templates", "battle_drop_weight", type_=sa.Integer())
    op.alter_column("item_templates", "drop_weight", type_=sa.Integer())
