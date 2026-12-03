"""Источники удачи: счётчик повышений (затухание /3), модуль «Фортуна», бафф luck_boost."""
import sqlalchemy as sa

from alembic import op

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "characters",
        sa.Column("luck_gains", sa.Integer(), nullable=False, server_default="0"),
    )
    op.execute(
        sa.text(
            "INSERT INTO config_params (key, value) VALUES "
            "('luck.event_gain_base_pct', '15') ON CONFLICT (key) DO NOTHING"
        )
    )
    # бафф удачи — белый список эффектов модератора (ТЗ)
    op.execute(
        sa.text(
            "INSERT INTO effect_templates (id, code, scope, params_schema, duration_default_sec) "
            "VALUES (gen_random_uuid(), 'luck_boost', 'character', "
            "CAST('{\"luck\": 3}' AS jsonb), 3600) ON CONFLICT (code) DO NOTHING"
        )
    )
    # модуль-навык с бонусом удачи (контент — как в 0028/0029, чтобы доехал до прода)
    op.execute(
        sa.text(
            "INSERT INTO module_templates (id, code, name, description, kind, faction_id, params, "
            "max_per_ship, in_combat_restrictions, status) VALUES (gen_random_uuid(), "
            "'fortuna_nav', 'Навигатор «Фортуна»', "
            "'Пассивный навык: повышает удачу экипажа.', 'skill', "
            "(SELECT id FROM factions WHERE code = 'azimuth'), "
            "CAST('{\"luck_bonus\": {\"base\": 2, \"per_level\": 1}}' AS jsonb), "
            "1, CAST('{}' AS jsonb), 'published') ON CONFLICT (code) DO NOTHING"
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM module_templates WHERE code = 'fortuna_nav'"))
    op.execute(sa.text("DELETE FROM effect_templates WHERE code = 'luck_boost'"))
    op.execute(
        sa.text("DELETE FROM config_params WHERE key = 'luck.event_gain_base_pct'")
    )
    op.drop_column("characters", "luck_gains")
