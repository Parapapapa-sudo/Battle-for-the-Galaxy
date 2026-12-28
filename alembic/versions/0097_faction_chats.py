"""Чаты фракций (0097): конфиг peer_id + первый таймер автоочистки.

Чаты создаются вручную в VK, бот добавляется админом; peer_id вписываются
в конфиг (chat.<код>) через админку. Бот выдаёт invite-ссылки своим и раз
в час исключает из чатов чужаков/неиграющих.
"""
import sqlalchemy as sa

from alembic import op

revision = "0097"
down_revision = "0096"
branch_labels = None
depends_on = None

CHAT_PARAMS = ("chat.azimuth", "chat.helion", "chat.cinder", "chat.lumen")


def upgrade() -> None:
    values = ", ".join(f"('{k}', 'null'::jsonb)" for k in CHAT_PARAMS)
    op.execute(
        sa.text(f"INSERT INTO config_params (key, value) VALUES {values} "
                "ON CONFLICT (key) DO NOTHING")
    )
    # первый таймер автоочистки ставит VK-бот при старте (0097)


def downgrade() -> None:
    keys = ", ".join(f"'{k}'" for k in CHAT_PARAMS)
    op.execute(sa.text(f"DELETE FROM config_params WHERE key IN ({keys})"))
