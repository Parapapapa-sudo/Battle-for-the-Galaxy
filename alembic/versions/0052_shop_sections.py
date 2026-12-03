"""Магазин: подписки 50/200 Эонов, наборы предметов, улучшение инвентаря;
PaymentOrder.offer_id nullable (заказы произвольного количества Эонов)."""
import json

import sqlalchemy as sa

from alembic import op

revision = "0052"
down_revision = "0051"
branch_labels = None
depends_on = None

OFFERS = (
    ("pack_repair_kit_10", "items", 50,
     {"items": [{"code": "repair_kit", "qty": 10}]}),
    ("pack_nano_large_10", "items", 50,
     {"items": [{"code": "nano_bots_large", "qty": 10}]}),
    ("upgrade_inv_5", "upgrade", 20, {"inventory_slots": 5}),
)


def upgrade() -> None:
    op.alter_column("payment_orders", "offer_id", nullable=True)
    op.execute(sa.text("UPDATE shop_offers SET price_eon = 50 WHERE code = 'sub_7'"))
    op.execute(sa.text("UPDATE shop_offers SET price_eon = 200 WHERE code = 'sub_30'"))
    for code, kind, price_eon, payload in OFFERS:
        op.execute(
            sa.text(
                "INSERT INTO shop_offers (id, code, kind, price_eon, payload, status) "
                "VALUES (gen_random_uuid(), :code, :kind, :price, CAST(:payload AS jsonb), "
                "'published') ON CONFLICT (code) DO NOTHING"
            ).bindparams(
                code=code, kind=kind, price=price_eon,
                payload=json.dumps(payload, ensure_ascii=False),
            )
        )


def downgrade() -> None:
    codes = ",".join(f"'{o[0]}'" for o in OFFERS)
    op.execute(sa.text(f"DELETE FROM shop_offers WHERE code IN ({codes})"))
    op.execute(sa.text("UPDATE shop_offers SET price_eon = 99 WHERE code = 'sub_7'"))
    op.execute(sa.text("UPDATE shop_offers SET price_eon = 249 WHERE code = 'sub_30'"))
    op.alter_column("payment_orders", "offer_id", nullable=False)
