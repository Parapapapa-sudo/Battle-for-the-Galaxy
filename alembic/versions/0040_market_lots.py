"""Аукцион-маркет: фикс-цена за единицу, частичные выкупы, журнал продаж для статистики."""
import sqlalchemy as sa

from alembic import op

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "auction_lots", sa.Column("unit_price_quant", sa.BigInteger(), nullable=True)
    )
    op.add_column("auction_lots", sa.Column("sold_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "auction_lots",
        sa.Column("sold_price_total", sa.BigInteger(), nullable=False, server_default="0"),
    )
    op.add_column(
        "auction_lots", sa.Column("sold_qty", sa.Integer(), nullable=False, server_default="0")
    )
    op.create_index(
        "ix_lots_market_book", "auction_lots", ["item_code", "status", "unit_price_quant"]
    )


def downgrade() -> None:
    op.drop_index("ix_lots_market_book", table_name="auction_lots")
    op.drop_column("auction_lots", "sold_qty")
    op.drop_column("auction_lots", "sold_price_total")
    op.drop_column("auction_lots", "sold_at")
    op.drop_column("auction_lots", "unit_price_quant")
