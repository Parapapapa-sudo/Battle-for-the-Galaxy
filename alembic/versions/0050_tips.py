"""Система подсказок: config tips.enabled + tips.list (JSON-список строк)."""
import json

import sqlalchemy as sa

from alembic import op

revision = "0050"
down_revision = "0049"
branch_labels = None
depends_on = None

FIRST_TIP = (
    "Усиления из раздела «Крафт → Усиления» действуют 1 час. Одновременно работает "
    "один атакующий (мощь, крит или точность) и один защитный (прочность или "
    "уклонение) эффект — новый усилитель той же группы заменяет старый."
)


def upgrade() -> None:
    op.execute(
        sa.text(
            "INSERT INTO config_params (key, value) VALUES "
            "('tips.enabled', '1'), ('tips.list', CAST(:tips AS jsonb)) "
            "ON CONFLICT (key) DO NOTHING"
        ).bindparams(tips=json.dumps([FIRST_TIP], ensure_ascii=False))
    )


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM config_params WHERE key IN ('tips.enabled', 'tips.list')"))
