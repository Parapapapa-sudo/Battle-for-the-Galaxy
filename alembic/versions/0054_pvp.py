"""PvP-перехваты: battles.enemy_template_id nullable + конфиг pvp.*."""
import sqlalchemy as sa

from alembic import op

revision = "0054"
down_revision = "0053"
branch_labels = None
depends_on = None

KEYS = (
    ("pvp.chance_pct", "3"),
    ("pvp.bp_spread_pct", "20"),
    ("pvp.quant_steal_pct", "10"),
    ("pvp.quant_steal_max", "500"),
    ("pvp.candidates", "15"),
)


def upgrade() -> None:
    op.alter_column("battles", "enemy_template_id", nullable=True)
    values = ", ".join(f"('{k}', '{v}')" for k, v in KEYS)
    op.execute(
        sa.text(f"INSERT INTO config_params (key, value) VALUES {values} "
                "ON CONFLICT (key) DO NOTHING")
    )


def downgrade() -> None:
    keys = ",".join(f"'{k}'" for k, _ in KEYS)
    op.execute(sa.text(f"DELETE FROM config_params WHERE key IN ({keys})"))
    op.alter_column("battles", "enemy_template_id", nullable=False)
