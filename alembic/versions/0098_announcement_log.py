"""Журнал анонсов (0098): метка фиксируется отдельной транзакцией ДО поста.

Иначе спам: пост уходил на стену внутри игровой транзакции, та откатывалась
(строка спавна исчезала) — следующий заход игрока спавнил событие заново
и постил снова. ON CONFLICT защищает и от откатов, и от гонок спавна.
"""
import sqlalchemy as sa

from alembic import op

revision = "0098"
down_revision = "0097"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        sa.text(
            "CREATE TABLE IF NOT EXISTS announcement_log ("
            "event_key VARCHAR(96) PRIMARY KEY, "
            "posted_at TIMESTAMPTZ NOT NULL DEFAULT now())"
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS announcement_log"))
