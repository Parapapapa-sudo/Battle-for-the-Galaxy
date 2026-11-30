"""Mini App: мгновенный обмен Эонов/Квантов по курсу со спредом + история курса.

- eon_rate_history: точка курса на каждую сделку mgновенного обмена (для дашборда 24ч).
- config: market.exchange_spread_pct (5), market.exchange_drift_pct (1),
  market.exchange_base_price_quant (анкор для шага дрейфа — фиксируется при первой
  сделке равным текущему market.reference_price_quant, если не задан вручную).
"""
import sqlalchemy as sa

from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None

DT = sa.DateTime(timezone=True)
NOW = sa.text("now()")

CONFIG = {
    "market.exchange_spread_pct": "5",
    "market.exchange_drift_pct": "1",
}


def upgrade() -> None:
    op.create_table(
        "eon_rate_history",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("rate_quant", sa.BigInteger(), nullable=False),
        sa.Column("side", sa.String(length=8), nullable=False),
        sa.Column("created_at", DT, nullable=False, server_default=NOW),
    )
    op.create_index(
        "ix_eon_rate_history_created", "eon_rate_history", ["created_at"]
    )
    for key, value in CONFIG.items():
        op.execute(
            sa.text(
                "INSERT INTO config_params (key, value) VALUES (:k, CAST(:v AS jsonb)) "
                "ON CONFLICT (key) DO NOTHING"
            ).bindparams(k=key, v=value)
        )


def downgrade() -> None:
    op.drop_index("ix_eon_rate_history_created", table_name="eon_rate_history")
    op.drop_table("eon_rate_history")
    for key in CONFIG:
        op.execute(
            sa.text("DELETE FROM config_params WHERE key = :k").bindparams(k=key)
        )
