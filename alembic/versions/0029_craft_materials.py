"""Материалы крафта: металлы/руды/кристаллы/компоненты + редкость legendary.

Дроп в экспедициях градуирован по редкости (легендарные — 1%, минимум
целочисленного процента); металлы/руды падают и в боях (обломки).
"""
import sqlalchemy as sa

from alembic import op

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None

# (code, name, rarity, stack, drop_w, drop_min, drop_max, battle_w, description)
ITEMS = [
    ("durastal", "Дюрасталь", "rare", 50, 15, 1, 2, 8,
     "Прочный металлический сплав для качественного корабельного оборудования."),
    ("titanostal", "Титаносталь", "epic", 50, 5, 1, 1, 3,
     "Высокотехнологичный сплав: прочность и устойчивость к экстремальным нагрузкам."),
    ("null_metal", "Нуль-металл", "legendary", 20, 1, 1, 1, 0,
     "Чрезвычайно редкий материал неизвестного происхождения с необычными физическими свойствами."),
    ("cobalt_ore", "Кобальтовая руда", "rare", 50, 12, 1, 2, 6,
     "Ценная руда для производства электроники и корабельных систем."),
    ("osmium_ore", "Осмиевая руда", "epic", 50, 4, 1, 1, 2,
     "Очень плотная и редкая руда для высокопрочных компонентов и сложных механизмов."),
    ("energy_crystal", "Энергокристалл", "rare", 50, 10, 1, 1, 0,
     "Источник энергии для оборудования и расходников."),
    ("psi_crystal", "Пси-кристалл", "epic", 20, 4, 1, 1, 0,
     "Редкий минерал для создания необычных модулей и усилений."),
    ("ion_gas", "Ионный газ", "common", 50, 10, 1, 2, 0,
     "Используется в производстве топлива и энергетических компонентов."),
    ("plasma_concentrate", "Плазменный концентрат", "epic", 20, 3, 1, 1, 0,
     "Материал для высокотехнологичных модулей и оружия."),
    ("xeno_mass", "Ксеномасса", "rare", 20, 3, 1, 1, 0,
     "Органический материал инопланетного происхождения."),
    ("biogel", "Биогель", "common", 50, 8, 1, 2, 0,
     "Используется в медицинских расходниках и средствах восстановления."),
    ("microchips", "Микросхемы", "common", 50, 0, 1, 1, 0,
     "Базовый компонент для создания оборудования и электроники."),
    ("quantum_processor", "Квантовый процессор", "rare", 20, 0, 1, 1, 0,
     "Редкий компонент для сложных корабельных модулей."),
]

RECIPES = [
    ("craft_microchips", "Микросхемы", "microchips", 1,
     [{"code": "cobalt_ore", "qty": 2}, {"code": "energy_crystal", "qty": 1}], 120),
    ("craft_quantum_processor", "Квантовый процессор", "quantum_processor", 1,
     [{"code": "microchips", "qty": 3}, {"code": "psi_crystal", "qty": 1},
      {"code": "osmium_ore", "qty": 1}], 300),
]


def upgrade() -> None:
    for code, name, rarity, stack, dw, dmin, dmax, bw, descr in ITEMS:
        op.execute(
            sa.text(
                "INSERT INTO item_templates (id, code, name, description, category, rarity, "
                "stack_limit, is_unique, sellable, tradable, losable_on_defeat, params, "
                "drop_weight, drop_qty_min, drop_qty_max, battle_drop_weight) VALUES "
                "(gen_random_uuid(), :code, :name, :descr, :cat, :rarity, :stack, "
                "false, true, true, true, '{}'::jsonb, :dw, :dmin, :dmax, :bw) "
                "ON CONFLICT (code) DO NOTHING"
            ).bindparams(
                code=code, name=name, descr=descr,
                cat="component" if code in ("microchips", "quantum_processor") else "resource",
                rarity=rarity, stack=stack, dw=dw, dmin=dmin, dmax=dmax, bw=bw,
            )
        )
    # триниевая руда — легендарная и действительно редкая (ТЗ)
    op.execute(
        sa.text(
            "UPDATE item_templates SET rarity = 'legendary', drop_weight = 1, "
            "drop_qty_min = 1, drop_qty_max = 1 WHERE code = 'trinium_ore'"
        )
    )
    import json

    for code, name, result, qty, materials, duration in RECIPES:
        op.execute(
            sa.text(
                "INSERT INTO recipe_templates (id, code, name, result_item_code, result_qty, "
                "materials, duration_sec, cancel_return_pct, requirements, status) VALUES "
                "(gen_random_uuid(), :code, :name, :result, :qty, CAST(:mats AS jsonb), "
                ":dur, 50, '{}'::jsonb, 'published') ON CONFLICT (code) DO NOTHING"
            ).bindparams(
                code=code, name=name, result=result, qty=qty,
                mats=json.dumps(materials), dur=duration,
            )
        )


def downgrade() -> None:
    op.execute(
        sa.text(
            "DELETE FROM recipe_templates WHERE code IN ('craft_microchips', 'craft_quantum_processor')"
        )
    )
    codes = "', '".join(i[0] for i in ITEMS)
    op.execute(sa.text(f"DELETE FROM item_templates WHERE code IN ('{codes}')"))
