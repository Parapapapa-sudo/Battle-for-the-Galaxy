"""PvP-2: рейтинг капитанов, трофей без кражи у офлайн-игрока, таймер мира."""
import sqlalchemy as sa

from alembic import op

revision = "0055"
down_revision = "0054"
branch_labels = None
depends_on = None

KEYS = (
    ("pvp.trophy_per_bp", "2"),
    ("pvp.peace_timeout_sec", "60"),
    ("pvp.rating_win", "25"),
    ("pvp.rating_loss", "15"),
)


def upgrade() -> None:
    op.add_column(
        "characters",
        sa.Column("pvp_rating", sa.Integer(), nullable=False, server_default="1000"),
    )
    op.add_column(
        "characters", sa.Column("pvp_wins", sa.Integer(), nullable=False, server_default="0")
    )
    op.add_column(
        "characters", sa.Column("pvp_losses", sa.Integer(), nullable=False, server_default="0")
    )
    values = ", ".join(f"('{k}', '{v}')" for k, v in KEYS)
    op.execute(
        sa.text(f"INSERT INTO config_params (key, value) VALUES {values} "
                "ON CONFLICT (key) DO NOTHING")
    )


def downgrade() -> None:
    keys = ",".join(f"'{k}'" for k, _ in KEYS)
    op.execute(sa.text(f"DELETE FROM config_params WHERE key IN ({keys})"))
    op.drop_column("characters", "pvp_losses")
    op.drop_column("characters", "pvp_wins")
    op.drop_column("characters", "pvp_rating")
