"""Торговцы нейтральных фракций, веса встреч по репутации, межфракционные отношения.

- factions.trader_offers: товары торговца [{code, qty, price, min_rep}]
- faction_relations: отношения между основными фракциями (основа войны фракций)
- config: шанс торговца, масштаб влияния репутации, пороги отношений
"""
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None

DT = sa.DateTime(timezone=True)
NOW = sa.text("now()")

PIRATES_OFFERS = [
    {"code": "nano_patch", "qty": 3, "price": 150, "min_rep": 0},
    {"code": "repair_kit", "qty": 2, "price": 300, "min_rep": 10000},
    {"code": "trinium_ore", "qty": 5, "price": 2000, "min_rep": 50000},
]

CONFIG = {
    "expedition.trader_chance_pct": "1",
    "reputation.weight_scale": "10000",
    "relation.trade_from": "1000000",
    "relation.partnership_from": "100000000",
    "relation.trust_from": "1000000000",
    "relation.alliance_from": "5000000000",
    "relation.feud_below": "-100000000",
    "relation.war_below": "-5000000000",
}


def upgrade() -> None:
    op.add_column(
        "factions",
        sa.Column("trader_offers", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
    )
    op.create_table(
        "faction_relations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "faction_a_id",
            sa.Uuid(),
            sa.ForeignKey("factions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "faction_b_id",
            sa.Uuid(),
            sa.ForeignKey("factions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("value", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("created_at", DT, nullable=False, server_default=NOW),
        sa.Column("updated_at", DT, nullable=False, server_default=NOW),
        sa.UniqueConstraint("faction_a_id", "faction_b_id", name="uq_faction_relation_pair"),
    )
    import json

    op.execute(
        sa.text(
            "UPDATE factions SET trader_offers = CAST(:offers AS jsonb) WHERE code = 'pirates'"
        ).bindparams(offers=json.dumps(PIRATES_OFFERS))
    )
    for key, value in CONFIG.items():
        op.execute(
            sa.text(
                "INSERT INTO config_params (key, value) VALUES (:k, CAST(:v AS jsonb)) "
                "ON CONFLICT (key) DO NOTHING"
            ).bindparams(k=key, v=value)
        )


def downgrade() -> None:
    op.drop_table("faction_relations")
    op.drop_column("factions", "trader_offers")
