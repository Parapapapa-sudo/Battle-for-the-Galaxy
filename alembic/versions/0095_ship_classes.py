"""Корабли (0095): классы корпуса + системные улучшения вместо витрины шаблонов.

- ships.class_code (scout/corvette/frigate/cruiser), engine_upgrades, nav_upgrades
- уровни систем = might_upgrades (орудия) и hull_upgrades (броня) — переиспользуем
- миграция класса по цене старого шаблона (стартовый → scout)
"""
import sqlalchemy as sa

from alembic import op

revision = "0095"
down_revision = "0094"
branch_labels = None
depends_on = None

CONFIG = (
    ("shipsys.rep_per_level", "3000"),  # репутация фракции-специалиста на уровень
    ("shipsys.minutes_per_level", "20"),
    ("shipsys.rush_eon_per_level", "5"),
)


def upgrade() -> None:
    op.execute(
        sa.text(
            "ALTER TABLE ships ADD COLUMN IF NOT EXISTS "
            "class_code VARCHAR(16) NOT NULL DEFAULT 'scout'"
        )
    )
    op.execute(
        sa.text(
            "ALTER TABLE ships ADD COLUMN IF NOT EXISTS "
            "engine_upgrades INT NOT NULL DEFAULT 0"
        )
    )
    op.execute(
        sa.text(
            "ALTER TABLE ships ADD COLUMN IF NOT EXISTS "
            "nav_upgrades INT NOT NULL DEFAULT 0"
        )
    )
    op.execute(
        sa.text(
            "UPDATE ships s SET class_code = CASE\n"
            "  WHEN t.price_quant <= 0 THEN 'scout'\n"
            "  WHEN t.price_quant <= 2500 THEN 'corvette'\n"
            "  WHEN t.price_quant <= 8000 THEN 'frigate'\n"
            "  ELSE 'cruiser'\n"
            "END\n"
            "FROM ship_templates t WHERE s.template_id = t.id"
        )
    )
    # корпус класса: базовая прочность под новый класс (системы сверху)
    op.execute(
        sa.text(
            "UPDATE ships SET base_max_hull = CASE class_code\n"
            "  WHEN 'scout' THEN 100\n"
            "  WHEN 'corvette' THEN 130\n"
            "  WHEN 'frigate' THEN 170\n"
            "  ELSE 220\n"
            "END"
        )
    )
    values = ", ".join(f"('{k}', '{v}'::jsonb)" for k, v in CONFIG)
    op.execute(
        sa.text(f"INSERT INTO config_params (key, value) VALUES {values} "
                "ON CONFLICT (key) DO NOTHING")
    )


def downgrade() -> None:
    op.execute(sa.text("ALTER TABLE ships DROP COLUMN IF EXISTS nav_upgrades"))
    op.execute(sa.text("ALTER TABLE ships DROP COLUMN IF EXISTS engine_upgrades"))
    op.execute(sa.text("ALTER TABLE ships DROP COLUMN IF EXISTS class_code"))
    keys = ", ".join(f"'{k}'" for k, _ in CONFIG)
    op.execute(sa.text(f"DELETE FROM config_params WHERE key IN ({keys})"))
