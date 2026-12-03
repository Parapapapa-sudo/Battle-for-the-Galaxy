"""Модули прочности корпуса и боевые способности (+рецепты крафта)."""
import json

import sqlalchemy as sa

from alembic import op

revision = "0045"
down_revision = "0044"
branch_labels = None
depends_on = None

MODULES = (
    ("reinforced_plating", "Усиленная броня", "skill", "helion",
     {"hull_bonus": {"base": 20, "per_level": 5}},
     "Пассивный навык: +20 к макс. прочности (+5 за уровень)."),
    ("nano_lattice", "Нано-решётка", "skill", "lumen",
     {"hull_bonus": {"base": 40, "per_level": 10}},
     "Пассивный навык: +40 к макс. прочности (+10 за уровень)."),
    ("plasma_volley", "Плазменный залп", "ability", "cinder",
     {"ability": {"combat_cmd": "volley", "name": "Плазменный залп",
                  "damage_mult": 2.5, "cooldown": 4}},
     "Активная способность: мощный залп (×2.5 урона), кулдаун 4 хода."),
    ("repair_drone", "Ремонтный дрон", "ability", "helion",
     {"ability": {"combat_cmd": "drone_fix", "name": "Ремонтный дрон",
                  "heal_pct": 15, "cooldown": 5}},
     "Активная способность: ремонт 15% макс. прочности, кулдаун 5 ходов."),
    ("emp_burst", "ЭМИ-импульс", "ability", "dark_cartel",
     {"ability": {"combat_cmd": "emp", "name": "ЭМИ-импульс",
                  "damage_mult": 1.4, "cooldown": 2}},
     "Активная способность: быстрый импульс (×1.4 урона), кулдаун 2 хода."),
)

RECIPES = (
    ("craft_reinforced_plating", "Усиленная броня", "reinforced_plating",
     [{"code": "scrap_metal", "qty": 20}, {"code": "durastal", "qty": 3},
      {"code": "microchips", "qty": 1}], 600),
    ("craft_nano_lattice", "Нано-решётка", "nano_lattice",
     [{"code": "titanostal", "qty": 2}, {"code": "null_metal", "qty": 1},
      {"code": "microchips", "qty": 3}], 1800),
    ("craft_plasma_volley", "Плазменный залп", "plasma_volley",
     [{"code": "plasma_concentrate", "qty": 3}, {"code": "energy_crystal", "qty": 2},
      {"code": "durastal", "qty": 2}], 900),
    ("craft_repair_drone", "Ремонтный дрон", "repair_drone",
     [{"code": "biogel", "qty": 3}, {"code": "microchips", "qty": 2},
      {"code": "osmium_ore", "qty": 1}], 900),
    ("craft_emp_burst", "ЭМИ-импульс", "emp_burst",
     [{"code": "ion_gas", "qty": 4}, {"code": "microchips", "qty": 2},
      {"code": "psi_crystal", "qty": 1}], 900),
)


def upgrade() -> None:
    for code, name, kind, faction, params, description in MODULES:
        op.execute(
            sa.text(
                "INSERT INTO module_templates (id, code, name, description, kind, faction_id, "
                "params, max_per_ship, in_combat_restrictions, status) VALUES "
                "(gen_random_uuid(), :code, :name, :descr, :kind, "
                "(SELECT id FROM factions WHERE code = :faction), CAST(:params AS jsonb), "
                "1, CAST('{}' AS jsonb), 'published') ON CONFLICT (code) DO NOTHING"
            ).bindparams(
                code=code, name=name, descr=description, kind=kind, faction=faction,
                params=json.dumps(params, ensure_ascii=False),
            )
        )
    for code, name, module_code, materials, duration in RECIPES:
        op.execute(
            sa.text(
                "INSERT INTO recipe_templates (id, code, name, result_item_code, "
                "result_module_code, result_qty, materials, duration_sec, "
                "cancel_return_pct, requirements, status) VALUES (gen_random_uuid(), "
                ":code, :name, :module_code, :module_code, 1, CAST(:materials AS jsonb), "
                ":duration, 50, CAST('{}' AS jsonb), 'published') "
                "ON CONFLICT (code) DO NOTHING"
            ).bindparams(
                code=code, name=name, module_code=module_code,
                materials=json.dumps(materials), duration=duration,
            )
        )


def downgrade() -> None:
    codes = ",".join(f"'{r[0]}'" for r in RECIPES)
    op.execute(sa.text(f"DELETE FROM recipe_templates WHERE code IN ({codes})"))
    mod_codes = ",".join(f"'{m[0]}'" for m in MODULES)
    op.execute(sa.text(f"DELETE FROM module_templates WHERE code IN ({mod_codes})"))
