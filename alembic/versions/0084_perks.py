"""0084: постоянные перки за Эоны (characters.perks) + конфиг цены и капов."""
import sqlalchemy as sa

from alembic import op

revision = "0084"
down_revision = "0083"
branch_labels = None
depends_on = None

CONFIG = (
    ("perk.base_price", "10"),
    ("perk.price_growth", "1.5"),
    ("optimizer.max_level", "40"),
    ("engineer.max_level", "10"),
    ("scavenger.max_level", "15"),
    ("reservist.max_level", "10"),
)


def upgrade() -> None:
    op.execute(
        sa.text(
            "ALTER TABLE characters ADD COLUMN IF NOT EXISTS "
            "perks JSONB NOT NULL DEFAULT '{}'::jsonb"
        )
    )
    values = ", ".join(f"('{k}', '{v}'::jsonb)" for k, v in CONFIG)
    op.execute(
        sa.text(f"INSERT INTO config_params (key, value) VALUES {values} "
                "ON CONFLICT (key) DO NOTHING")
    )


def downgrade() -> None:
    op.execute(sa.text("ALTER TABLE characters DROP COLUMN IF EXISTS perks"))
    keys = ", ".join(f"'{k}'" for k, _ in CONFIG)
    op.execute(sa.text(f"DELETE FROM config_params WHERE key IN ({keys})"))
