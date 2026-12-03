"""Засада при «Залатать» (5%) и награда Эонами за победу (1%, 1-3 Эона)."""
import sqlalchemy as sa

from alembic import op

revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None

KEYS = (
    ("patch.ambush_chance_pct", "5"),
    ("combat.eon_reward_chance_pct", "1"),
    ("combat.eon_reward_min", "1"),
    ("combat.eon_reward_max", "3"),
)


def upgrade() -> None:
    values = ", ".join(f"('{k}', '{v}')" for k, v in KEYS)
    op.execute(
        sa.text(f"INSERT INTO config_params (key, value) VALUES {values} "
                "ON CONFLICT (key) DO NOTHING")
    )


def downgrade() -> None:
    keys = ",".join(f"'{k}'" for k, _ in KEYS)
    op.execute(sa.text(f"DELETE FROM config_params WHERE key IN ({keys})"))
