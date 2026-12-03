"""Крафт модулей: рецепты с result_module_code + 4 новых модуля характеристик."""
import json

import sqlalchemy as sa

from alembic import op

revision = "0044"
down_revision = "0043"
branch_labels = None
depends_on = None

MODULES = (
    ("sniper_complex", "Прицельный комплекс", "lumen",
     {"crit_chance_bonus": {"base": 3, "per_level": 1}},
     "Пассивный навык: +3% к шансу крита (+1% за уровень)."),
    ("overload_circuit", "Перегрузочный контур", "helion",
     {"crit_damage_bonus": {"base": 5, "per_level": 2}},
     "Пассивный навык: +5% к урону крита (+2% за уровень)."),
    ("long_range_radar", "Радар дальнего охвата", "azimuth",
     {"accuracy_bonus": {"base": 10, "per_level": 3}},
     "Пассивный навык: +10 к точности (+3 за уровень)."),
    ("maneuver_thrusters", "Манёвровые дюзы", "cinder",
     {"evasion_bonus": {"base": 10, "per_level": 3}},
     "Пассивный навык: +10 к уклонению (+3 за уровень)."),
)

RECIPES = (
    ("craft_sniper_complex", "Прицельный комплекс", "sniper_complex",
     [{"code": "microchips", "qty": 3}, {"code": "energy_crystal", "qty": 2},
      {"code": "durastal", "qty": 2}], 600),
    ("craft_overload_circuit", "Перегрузочный контур", "overload_circuit",
     [{"code": "plasma_concentrate", "qty": 2}, {"code": "microchips", "qty": 2},
      {"code": "titanostal", "qty": 1}], 900),
    ("craft_long_range_radar", "Радар дальнего охвата", "long_range_radar",
     [{"code": "microchips", "qty": 2}, {"code": "cobalt_ore", "qty": 3},
      {"code": "energy_crystal", "qty": 1}], 600),
    ("craft_maneuver_thrusters", "Манёвровые дюзы", "maneuver_thrusters",
     [{"code": "ion_gas", "qty": 5}, {"code": "durastal", "qty": 2},
      {"code": "xeno_mass", "qty": 1}], 600),
    ("craft_fortuna_nav", "Навигатор «Фортуна»", "fortuna_nav",
     [{"code": "psi_crystal", "qty": 1}, {"code": "quantum_processor", "qty": 1},
      {"code": "osmium_ore", "qty": 2}], 1800),
)


def upgrade() -> None:
    op.add_column(
        "recipe_templates", sa.Column("result_module_code", sa.String(64), nullable=True)
    )
    for code, name, faction, params, description in MODULES:
        op.execute(
            sa.text(
                "INSERT INTO module_templates (id, code, name, description, kind, faction_id, "
                "params, max_per_ship, in_combat_restrictions, status) VALUES "
                "(gen_random_uuid(), :code, :name, :descr, 'skill', "
                "(SELECT id FROM factions WHERE code = :faction), CAST(:params AS jsonb), "
                "1, CAST('{}' AS jsonb), 'published') ON CONFLICT (code) DO NOTHING"
            ).bindparams(
                code=code, name=name, descr=description, faction=faction,
                params=json.dumps(params),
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
    op.drop_column("recipe_templates", "result_module_code")
    mod_codes = ",".join(f"'{m[0]}'" for m in MODULES)
    op.execute(sa.text(f"DELETE FROM module_templates WHERE code IN ({mod_codes})"))
