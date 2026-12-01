"""P0-воронка: цена ремонта за кванты и порог открытия элитных событий."""
import sqlalchemy as sa

from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None

_KEYS = (
    ("repair.quant_per_hull", "4"),
    ("repair.quant_per_malfunction", "150"),
    ("expedition.elite_unlock_wins", "3"),
)


def upgrade() -> None:
    for key, value in _KEYS:
        op.execute(
            sa.text(
                "INSERT INTO config_params (key, value) VALUES (:k, CAST(:v AS jsonb)) "
                "ON CONFLICT (key) DO NOTHING"
            ).bindparams(k=key, v=value)
        )


def downgrade() -> None:
    for key, _value in _KEYS:
        op.execute(
            sa.text("DELETE FROM config_params WHERE key = :k").bindparams(k=key)
        )