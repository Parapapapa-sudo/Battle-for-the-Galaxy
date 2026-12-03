"""Крафт временных бонусов: result_buff в рецептах + шаблон combat_boost + 5 стимов."""
import json

import sqlalchemy as sa

from alembic import op

revision = "0048"
down_revision = "0047"
branch_labels = None
depends_on = None

RECIPES = (
    ("craft_stim_fury", "Стим «Ярость» (+10 мощи на 1 ч)", "stim_fury",
     {"stat": "might", "value": 10, "group": "attack", "duration_sec": 3600},
     [{"code": "biogel", "qty": 2}, {"code": "ion_gas", "qty": 2}]),
    ("craft_stim_aim", "Стим «Прицел» (+10% крит на 1 ч)", "stim_aim",
     {"stat": "crit_chance_pct", "value": 10, "group": "attack", "duration_sec": 3600},
     [{"code": "biogel", "qty": 1}, {"code": "energy_crystal", "qty": 1},
      {"code": "ion_gas", "qty": 1}]),
    ("craft_stim_oracle", "Стим «Оракул» (+25 точности на 1 ч)", "stim_oracle",
     {"stat": "accuracy", "value": 25, "group": "attack", "duration_sec": 3600},
     [{"code": "microchips", "qty": 1}, {"code": "ion_gas", "qty": 2}]),
    ("craft_gel_bastion", "Гель «Бастион» (+50 прочности на 1 ч)", "gel_bastion",
     {"stat": "hull_bonus", "value": 50, "group": "defense", "duration_sec": 3600},
     [{"code": "biogel", "qty": 3}, {"code": "scrap_metal", "qty": 5}]),
    ("craft_stim_phantom", "Стим «Фантом» (+25 уклонения на 1 ч)", "stim_phantom",
     {"stat": "evasion", "value": 25, "group": "defense", "duration_sec": 3600},
     [{"code": "biogel", "qty": 2}, {"code": "xeno_mass", "qty": 1}]),
)


def upgrade() -> None:
    op.add_column(
        "recipe_templates",
        sa.Column("result_buff", sa.dialects.postgresql.JSONB(), nullable=True),
    )
    op.execute(
        sa.text(
            "INSERT INTO effect_templates (id, code, scope, params_schema, duration_default_sec) "
            "VALUES (gen_random_uuid(), 'combat_boost', 'character', "
            "CAST('{\"stat\": \"might\", \"value\": 10, \"group\": \"attack\"}' AS jsonb), 3600) "
            "ON CONFLICT (code) DO NOTHING"
        )
    )
    for code, name, result_code, buff, materials in RECIPES:
        op.execute(
            sa.text(
                "INSERT INTO recipe_templates (id, code, name, result_item_code, result_buff, "
                "result_qty, materials, duration_sec, cancel_return_pct, requirements, status) "
                "VALUES (gen_random_uuid(), :code, :name, :rcode, CAST(:buff AS jsonb), 1, "
                "CAST(:materials AS jsonb), 60, 50, CAST('{}' AS jsonb), 'published') "
                "ON CONFLICT (code) DO NOTHING"
            ).bindparams(
                code=code, name=name, rcode=result_code,
                buff=json.dumps(buff, ensure_ascii=False),
                materials=json.dumps(materials),
            )
        )


def downgrade() -> None:
    codes = ",".join(f"'{r[0]}'" for r in RECIPES)
    op.execute(sa.text(f"DELETE FROM recipe_templates WHERE code IN ({codes})"))
    op.execute(sa.text("DELETE FROM effect_templates WHERE code = 'combat_boost'"))
    op.drop_column("recipe_templates", "result_buff")
