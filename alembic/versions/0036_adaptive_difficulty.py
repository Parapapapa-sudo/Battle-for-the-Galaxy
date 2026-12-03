"""Адаптивная сложность: characters.adaptive_pct/kill_streak + конфиг adaptive.*."""
import sqlalchemy as sa

from alembic import op

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "characters",
        sa.Column("adaptive_pct", sa.Float(), nullable=False, server_default="0"),
    )
    op.add_column(
        "characters",
        sa.Column("kill_streak", sa.Integer(), nullable=False, server_default="0"),
    )
    op.execute(
        sa.text(
            "INSERT INTO config_params (key, value) VALUES "
            "('adaptive.step_pct', '2.5'), "
            "('adaptive.cap_pct', '20'), "
            "('adaptive.recover_kills', '2'), "
            "('adaptive.empower_kills', '5') "
            "ON CONFLICT (key) DO NOTHING"
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            "DELETE FROM config_params WHERE key IN "
            "('adaptive.step_pct','adaptive.cap_pct','adaptive.recover_kills',"
            "'adaptive.empower_kills')"
        )
    )
    op.drop_column("characters", "kill_streak")
    op.drop_column("characters", "adaptive_pct")
