"""Эпические титулы-патроны v2: 6 тематических, навсегда, по одному.

Подменяет первичный набор 0085: переименование кодов/цен + 2 новых оффера.
Старые коды изымались из продажи (покупок на проде почти не было — бетa).
"""
import json

import sqlalchemy as sa

from alembic import op

revision = "0086"
down_revision = "0085"
branch_labels = None
depends_on = None

# код оффера -> (цена, код титула)
OFFERS = {
    "title_patron_boss": (60, "patron_orbits"),
    "title_patron_luck": (80, "patron_shadow"),
    "title_patron_void": (80, "patron_heir"),
    "title_patron_legend": (100, "patron_devourer"),
    "title_patron_voidlord": (120, "patron_voidlord"),
    "title_patron_waravatar": (150, "patron_waravatar"),
}


def upgrade() -> None:
    for code, (price, title_code) in OFFERS.items():
        op.execute(
            sa.text(
                "UPDATE shop_offers SET price_eon = :p, payload = CAST(:pl AS jsonb) "
                "WHERE code = :c"
            ).bindparams(p=price, pl=json.dumps({"title_code": title_code}), c=code)
        )
        op.execute(
            sa.text(
                "INSERT INTO shop_offers (id, code, kind, price_eon, price_rub, payload, status) "
                "SELECT gen_random_uuid(), :c, 'title', :p, NULL, CAST(:pl AS jsonb), 'published' "
                "WHERE NOT EXISTS (SELECT 1 FROM shop_offers WHERE code = :c)"
            ).bindparams(c=code, p=price, pl=json.dumps({"title_code": title_code}))
        )


def downgrade() -> None:
    for code in ("title_patron_voidlord", "title_patron_waravatar"):
        op.execute(sa.text(f"DELETE FROM shop_offers WHERE code = '{code}'"))
