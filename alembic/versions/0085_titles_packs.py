"""Наборы, титулы-патроны (WoW-стиль: выбор титула к нику), пропуск очереди на заправку.

- characters.active_title: экипированный титул (виден в PvP и событиях,
  не в рейтингах — там не помещается)
- shop offers: pack_research, pack_front, 4 титула-патрона (kind="title")
- config: refuel_now.price_eon.
"""
import sqlalchemy as sa

from alembic import op

revision = "0085"
down_revision = "0084"
branch_labels = None
depends_on = None

CONFIG = (
    ("refuel_now.price_eon", "5"),
)

OFFERS = (
    ("pack_research", "items", 25,
     '{"items": [{"code": "nano_patch", "qty": 10}, {"code": "nano_bots_medium", "qty": 10}, {"code": "nano_bots_large", "qty": 10}]}'),
    ("pack_front", "items", 35,
     '{"items": [{"code": "scrap_metal", "qty": 100}, {"code": "biogel", "qty": 20}]}'),
    ("title_patron_boss", "title", 60, '{"title_code": "patron_boss"}'),
    ("title_patron_luck", "title", 60, '{"title_code": "patron_luck"}'),
    ("title_patron_void", "title", 80, '{"title_code": "patron_void"}'),
    ("title_patron_legend", "title", 120, '{"title_code": "patron_legend"}'),
)


def upgrade() -> None:
    op.execute(
        sa.text(
            "ALTER TABLE characters ADD COLUMN IF NOT EXISTS "
            "active_title VARCHAR(64)"
        )
    )
    for code, kind, price, payload in OFFERS:
        op.execute(
            sa.text(
                "INSERT INTO shop_offers (id, code, kind, price_eon, price_rub, payload, status) "
                "SELECT gen_random_uuid(), :c, :k, :p, NULL, CAST(:pl AS jsonb), 'published' "
                "WHERE NOT EXISTS (SELECT 1 FROM shop_offers WHERE code = :c)"
            ).bindparams(c=code, k=kind, p=price, pl=payload)
        )
    values = ", ".join(f"('{k}', '{v}'::jsonb)" for k, v in CONFIG)
    op.execute(
        sa.text(f"INSERT INTO config_params (key, value) VALUES {values} "
                "ON CONFLICT (key) DO NOTHING")
    )


def downgrade() -> None:
    op.execute(sa.text("ALTER TABLE characters DROP COLUMN IF EXISTS active_title"))
    codes = ", ".join(f"'{o[0]}'" for o in OFFERS)
    op.execute(sa.text(f"DELETE FROM shop_offers WHERE code IN ({codes})"))
    keys = ", ".join(f"'{k}'" for k, _ in CONFIG)
    op.execute(sa.text(f"DELETE FROM config_params WHERE key IN ({keys})"))
