"""Анонсы по расписанию (0099): текущие активные события помечены как анонсированные.

Иначе при включении планировщика он постил бы анонсы событий, которые уже
идут (и у игроков уже стоят на стене старые посты). Новые события будут
анонсироваться по таймеру в момент спавна.
"""
import sqlalchemy as sa

from alembic import op

revision = "0099"
down_revision = "0098"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        sa.text(
            "INSERT INTO announcement_log (event_key) "
            "SELECT 'boss:' || nb.cycle || ':' || f.code "
            "FROM neutral_bosses nb JOIN factions f ON f.id = nb.faction_id "
            "WHERE nb.status = 'active' ON CONFLICT (event_key) DO NOTHING"
        )
    )
    op.execute(
        sa.text(
            "INSERT INTO announcement_log (event_key) "
            "SELECT 'threat:' || ct.week || ':' || f.code "
            "FROM cosmic_threats ct JOIN factions f ON f.id = ct.faction_id "
            "WHERE ct.status = 'active' ON CONFLICT (event_key) DO NOTHING"
        )
    )


def downgrade() -> None:
    pass
