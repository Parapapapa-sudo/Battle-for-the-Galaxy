"""Топливный тайник: событие fuel_cache (10% запаса) + пороги/шансы в конфиге."""
import json

import sqlalchemy as sa

from alembic import op

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None

SCRIPT = {
    "variants": [
        {"message": "Вы подобрали спрятанные запасы топлива.", "fuel_restore_pct": 10}
    ]
}


def upgrade() -> None:
    op.execute(
        sa.text(
            "INSERT INTO event_templates (id, code, name, description, kind, fuel_cost, "
            "danger_min, danger_max, conditions, script, is_unique_per_expedition, "
            "can_refuse, status) VALUES (gen_random_uuid(), 'fuel_cache', "
            "'Топливный тайник', 'Сканеры находят среди обломков спрятанный топливный тайник.', "
            "'automatic', 0, 1, 1, CAST('{}' AS jsonb), CAST(:script AS jsonb), "
            "false, true, 'published') ON CONFLICT (code) DO NOTHING"
        ).bindparams(script=json.dumps(SCRIPT, ensure_ascii=False))
    )
    op.execute(
        sa.text(
            "INSERT INTO config_params (key, value) VALUES "
            "('expedition.fuel_cache_low_pct', '1.0'), "
            "('expedition.fuel_cache_critical_pct', '10.0'), "
            "('expedition.fuel_cache_low_below_pct', '50.0'), "
            "('expedition.fuel_cache_critical_below_pct', '25.0') "
            "ON CONFLICT (key) DO NOTHING"
        )
    )
    # adaptive.cap_pct объявлен float-полем — приводим хранимое значение к float
    op.execute(
        sa.text(
            "UPDATE config_params SET value = '20.0'::jsonb "
            "WHERE key = 'adaptive.cap_pct' AND value = '20'::jsonb"
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM event_templates WHERE code = 'fuel_cache'"))
    op.execute(
        sa.text(
            "DELETE FROM config_params WHERE key IN "
            "('expedition.fuel_cache_low_pct','expedition.fuel_cache_critical_pct',"
            "'expedition.fuel_cache_low_below_pct','expedition.fuel_cache_critical_below_pct')"
        )
    )
