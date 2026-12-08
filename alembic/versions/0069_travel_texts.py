"""Тексты путешествия (travel.texts): пул вступительных строк экрана «Исследовать»."""
import sqlalchemy as sa

from alembic import op

revision = "0069"
down_revision = "0068"
branch_labels = None
depends_on = None

DEFAULT_TRAVEL_TEXTS = '["🚀 Вы отправились в путешествие по просторам космоса. Впереди ждут приключения!"]'


def upgrade() -> None:
    op.execute(
        sa.text(
            "INSERT INTO config_params (key, value) VALUES ('travel.texts', "
            f"'{DEFAULT_TRAVEL_TEXTS}'::jsonb) ON CONFLICT (key) DO NOTHING"
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM config_params WHERE key = 'travel.texts'"))
