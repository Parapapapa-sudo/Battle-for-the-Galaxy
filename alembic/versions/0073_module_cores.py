"""Прокачка модулей ядрами: предмет «Модульное ядро», бесконечные уровни,
рег-ресурсы с высоких уровней; PvP-перехват ухудшает отношения фракций."""
import sqlalchemy as sa

from alembic import op

revision = "0073"
down_revision = "0072"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # предмет прокачки модулей — падает с PvE-противников вместо опыта
    op.execute(
        sa.text(
            "INSERT INTO item_templates (id, code, name, description, category, rarity, "
            "stack_limit, is_unique, sellable, tradable, losable_on_defeat, params) VALUES "
            "(gen_random_uuid(), 'module_core', 'Модульное ядро', "
            "'Сжатое поле нанитов: базовый компонент улучшения модулей. Добывается с "
            "поверженных противников.', 'component', 'rare', 100, false, true, true, true, "
            "CAST('{}' AS jsonb)) ON CONFLICT (code) DO NOTHING"
        )
    )
    # вложенный «опыт» становится вложенными ядрами (1:1)
    op.execute(
        sa.text("ALTER TABLE module_instances RENAME COLUMN xp_invested TO cores_invested")
    )
    # xp_pool больше не используется (прокачка — только ядрами)
    op.execute(sa.text("UPDATE characters SET xp_pool = 0"))
    # источник реального PvP-боя (арена/вызов/перехват)
    op.execute(
        sa.text("ALTER TABLE pvp_battles ADD COLUMN IF NOT EXISTS source VARCHAR(16) DEFAULT 'arena'")
    )
    values = ", ".join(
        f"('{k}', '{v}'::jsonb)" if v.isdigit() else f"('{k}', '\"{v}\"'::jsonb)"
        for k, v in (
            ("module.upgrade_base_qty", "10"),
            ("module.bonus_pct_per_level", "2"),
            ("module.rare_resource", "durastal"),
            ("module.epic_resource", "titanostal"),
            ("module.legendary_resource", "null_metal"),
            ("pvp.intercept_relation_hit", "25"),
        )
    )
    op.execute(
        sa.text(f"INSERT INTO config_params (key, value) VALUES {values} "
                "ON CONFLICT (key) DO NOTHING")
    )


def downgrade() -> None:
    op.execute(
        sa.text("ALTER TABLE module_instances RENAME COLUMN cores_invested TO xp_invested")
    )
    op.execute(sa.text("ALTER TABLE pvp_battles DROP COLUMN IF EXISTS source"))
    op.execute(sa.text("DELETE FROM item_templates WHERE code = 'module_core'"))
    keys = ", ".join(
        f"'{k}'" for k in (
            "module.upgrade_base_qty", "module.bonus_pct_per_level",
            "module.rare_resource", "module.epic_resource",
            "module.legendary_resource", "pvp.intercept_relation_hit",
        )
    )
    op.execute(sa.text(f"DELETE FROM config_params WHERE key IN ({keys})"))
