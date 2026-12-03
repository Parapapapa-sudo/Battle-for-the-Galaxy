"""Задержка отдельного сообщения о состоянии корабля после боя."""
import sqlalchemy as sa

from alembic import op

revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        sa.text(
            "INSERT INTO config_params (key, value) VALUES "
            "('messages.status_delay_sec', '2') ON CONFLICT (key) DO NOTHING"
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM config_params WHERE key = 'messages.status_delay_sec'"))
