"""Ремонт по дизайну заказчика: поломки — осознанная дилемма, не рутина.

- repair_kit НЕ падает с боёв (откат 0078): комплекты только крафт/подработка
- один ремкомплект чинит НЕСКОЛЬКО поломок (repair.kit_fix_count, дефолт 3)
- крафт дороже: 10 металлолома + 2 дюрастали — игрок сам выбирает баланс
  «чиниться всегда» vs «летать слегка сломанным и качать корабль».
"""
import sqlalchemy as sa

from alembic import op

revision = "0079"
down_revision = "0078"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        sa.text("UPDATE item_templates SET battle_drop_weight = 0 WHERE code = 'repair_kit'")
    )
    op.execute(
        sa.text(
            "UPDATE recipe_templates SET materials = "
            "'[{\"code\": \"scrap_metal\", \"qty\": 10}, {\"code\": \"durastal\", \"qty\": 2}]'::jsonb "
            "WHERE code = 'craft_repair_kit'"
        )
    )
    op.execute(
        sa.text(
            "INSERT INTO config_params (key, value) VALUES "
            "('repair.kit_fix_count', '3') ON CONFLICT (key) DO NOTHING"
        )
    )
    # подработка: 1-2 ремкомплекта (было до 4 — активные тонули в комплектах)
    op.execute(
        sa.text(
            "UPDATE config_params SET value = '1'::jsonb WHERE key = 'sidejob.kit_min'"
        )
    )
    op.execute(
        sa.text(
            "UPDATE config_params SET value = '2'::jsonb WHERE key = 'sidejob.kit_max'"
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text("UPDATE item_templates SET battle_drop_weight = 8 WHERE code = 'repair_kit'")
    )
    op.execute(
        sa.text(
            "UPDATE recipe_templates SET materials = "
            "'[{\"code\": \"scrap_metal\", \"qty\": 3}, {\"code\": \"durastal\", \"qty\": 1}]'::jsonb "
            "WHERE code = 'craft_repair_kit'"
        )
    )
    op.execute(sa.text("DELETE FROM config_params WHERE key = 'repair.kit_fix_count'"))
