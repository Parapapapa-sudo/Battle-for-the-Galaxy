"""Переименование конфига слотов: modules.crew_slots → modules.active_slots."""
import sqlalchemy as sa

from alembic import op

revision = "0047"
down_revision = "0046"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # если старый ключ существовал — переносим значение, иначе просто удаляем
    op.execute(
        sa.text(
            "INSERT INTO config_params (key, value) "
            "SELECT 'modules.active_slots', value FROM config_params "
            "WHERE key = 'modules.crew_slots' "
            "ON CONFLICT (key) DO NOTHING"
        )
    )
    op.execute(sa.text("DELETE FROM config_params WHERE key = 'modules.crew_slots'"))


def downgrade() -> None:
    op.execute(
        sa.text(
            "INSERT INTO config_params (key, value) "
            "SELECT 'modules.crew_slots', value FROM config_params "
            "WHERE key = 'modules.active_slots' "
            "ON CONFLICT (key) DO NOTHING"
        )
    )
    op.execute(sa.text("DELETE FROM config_params WHERE key = 'modules.active_slots'"))
