"""Магазин: единый набор снабжения, эскалация цены улучшения; ремкомплект +дюрасталь."""
import json

import sqlalchemy as sa

from alembic import op

revision = "0053"
down_revision = "0052"
branch_labels = None
depends_on = None

KIT_MATERIALS = [{"code": "scrap_metal", "qty": 5}, {"code": "durastal", "qty": 1}]
SUPPLIES = {
    "title": "Набор снабжения",
    "items": [{"code": "repair_kit", "qty": 10}, {"code": "nano_bots_large", "qty": 10}],
}


def upgrade() -> None:
    op.execute(
        sa.text(
            "UPDATE recipe_templates SET materials = CAST(:m AS jsonb) "
            "WHERE code = 'craft_repair_kit'"
        ).bindparams(m=json.dumps(KIT_MATERIALS))
    )
    op.execute(
        sa.text("DELETE FROM shop_offers WHERE code IN ('pack_repair_kit_10','pack_nano_large_10')")
    )
    op.execute(
        sa.text(
            "INSERT INTO shop_offers (id, code, kind, price_eon, payload, status) VALUES "
            "(gen_random_uuid(), 'pack_supplies', 'items', 50, CAST(:p AS jsonb), 'published') "
            "ON CONFLICT (code) DO NOTHING"
        ).bindparams(p=json.dumps(SUPPLIES, ensure_ascii=False))
    )
    op.execute(
        sa.text(
            "UPDATE shop_offers SET price_eon = 35, "
            "payload = CAST('{\"inventory_slots\": 5, \"price_step\": 15}' AS jsonb) "
            "WHERE code = 'upgrade_inv_5'"
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM shop_offers WHERE code = 'pack_supplies'"))
    op.execute(
        sa.text(
            "UPDATE recipe_templates SET materials = CAST('[{\"code\": \"scrap_metal\", \"qty\": 5}]' AS jsonb) "
            "WHERE code = 'craft_repair_kit'"
        )
    )
