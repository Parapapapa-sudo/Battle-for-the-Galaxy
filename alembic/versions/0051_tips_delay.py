"""Задержка сообщения-подсказки (tips.delay_sec)."""
import sqlalchemy as sa

from alembic import op

revision = "0051"
down_revision = "0050"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        sa.text(
            "INSERT INTO config_params (key, value) VALUES ('tips.delay_sec', '3') "
            "ON CONFLICT (key) DO NOTHING"
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM config_params WHERE key = 'tips.delay_sec'"))
