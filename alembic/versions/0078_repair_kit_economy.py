"""Бета-аудит экономики ремкомплектов: стабильный источник вне крафта.

- repair_kit: боевой дроп 8% (1 шт.) — расход поломок превышает supply (симуляция)
- рецепт craft_repair_kit: 3 металлолома (было 5) — лома не хватает на текущий расход.
"""
import sqlalchemy as sa

from alembic import op

revision = "0078"
down_revision = "0077"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        sa.text(
            "UPDATE item_templates SET battle_drop_weight = 8, "
            "drop_qty_min = 1, drop_qty_max = 1 WHERE code = 'repair_kit'"
        )
    )
    op.execute(
        sa.text(
            "UPDATE recipe_templates SET materials = "
            "'[{\"code\": \"scrap_metal\", \"qty\": 3}, {\"code\": \"durastal\", \"qty\": 1}]'::jsonb "
            "WHERE code = 'craft_repair_kit'"
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text("UPDATE item_templates SET battle_drop_weight = 0 WHERE code = 'repair_kit'")
    )
    op.execute(
        sa.text(
            "UPDATE recipe_templates SET materials = "
            "'[{\"code\": \"scrap_metal\", \"qty\": 5}, {\"code\": \"durastal\", \"qty\": 1}]'::jsonb "
            "WHERE code = 'craft_repair_kit'"
        )
    )
