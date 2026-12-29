"""Война фракций — неделя фронта (0100).

- front_wars: недельный цикл (ISO-неделя, МСК), пары фракций-сторон по балансу силы
- front_daily_contrib: сырой дневной вклад игрока (ступенчатый потолок, планка)
- военные припасы (3 предмета) и их рецепты — дублируют сиды
- config_params: баланс war2.* и выключатель старого цикла war.legacy_enabled=false
"""
import sqlalchemy as sa

from alembic import op

revision = "0100"
down_revision = "0099"
branch_labels = None
depends_on = None

CONFIG = (
    ("war.legacy_enabled", "false"),
    ("war2.daily_cap", "100"),
    ("war2.quant_per_point", "2"),
    ("war2.daily_bonus_quant", "150"),
    ("war2.points.ration", "10"),
    ("war2.points.ammo", "20"),
    ("war2.points.fuel", "12"),
    ("war2.points.pve", "25"),
    ("war2.points.pvp", "30"),
    ("war2.points.pvp_supply", "10"),
    ("war2.pve_inject_pct", "8"),
    ("war2.supply_mult_supply", "1.5"),
    ("war2.supply_mult_scout", "1.0"),
    ("war2.supply_mult_fire", "0.7"),
    ("war2.week_min_points", "50"),
    ("war2.winner_cores", "8"),
    ("war2.winner_quant", "200"),
    ("war2.loser_cores", "4"),
    ("war2.loser_quant", "100"),
    ("war2.top_eons", "15"),
    ("war2.top_cores", "5"),
)

ITEMS = (
    # code, name, desc, stack_limit
    ("war_ration", "Полевой паёк",
     "Военные припасы фронта: концентраты и вода на неделю. Сдаётся на войне "
     "фракций; можно продать на аукционе.", 50),
    ("war_ammo", "Патронный ящик",
     "Запечатанный ящик боеприпасов для фронтовых винтовок и турелей. Сдаётся "
     "на войне фракций; можно продать на аукционе.", 50),
    ("war_fuel", "Топливный контейнер",
     "Стандартизированная канистра реактивного топлива для фронтовой техники. "
     "Сдаётся на войне фракций; можно продать на аукционе.", 50),
)

RECIPES = (
    # code, name, result, materials, duration
    ("craft_war_ration", "Полевой паёк", "war_ration",
     '[{"code": "scrap_metal", "qty": 6}, {"code": "ion_gas", "qty": 2}]', 600),
    ("craft_war_ammo", "Патронный ящик", "war_ammo",
     '[{"code": "scrap_metal", "qty": 5}, {"code": "microchips", "qty": 2}]', 900),
    ("craft_war_fuel", "Топливный контейнер", "war_fuel",
     '[{"code": "scrap_metal", "qty": 4}, {"code": "ion_gas", "qty": 4}]', 600),
)


def _q(value: str) -> str:
    return value.replace("'", "''")


def upgrade() -> None:
    op.execute(
        sa.text(
            "CREATE TABLE IF NOT EXISTS front_wars ("
            "id UUID PRIMARY KEY DEFAULT gen_random_uuid(), "
            "week VARCHAR(10) NOT NULL UNIQUE, "
            "pairs JSONB NOT NULL DEFAULT '[]'::jsonb, "
            "status VARCHAR(16) NOT NULL DEFAULT 'active', "
            "rewards_given BOOLEAN NOT NULL DEFAULT false, "
            "created_at TIMESTAMPTZ NOT NULL DEFAULT now())"
        )
    )
    op.execute(
        sa.text(
            "CREATE TABLE IF NOT EXISTS front_daily_contrib ("
            "week VARCHAR(10) NOT NULL, "
            "character_id UUID NOT NULL REFERENCES characters(id) ON DELETE CASCADE, "
            "day VARCHAR(10) NOT NULL, "
            "raw_points INT NOT NULL DEFAULT 0, "
            "bonus_given BOOLEAN NOT NULL DEFAULT false, "
            "PRIMARY KEY (week, character_id, day))"
        )
    )
    for code, name, desc, stack in ITEMS:
        op.execute(
            sa.text(
                "INSERT INTO item_templates (id, code, name, description, category, "
                "rarity, stack_limit, sellable, tradable) "
                "SELECT gen_random_uuid(), "
                f"'{_q(code)}', '{_q(name)}', '{_q(desc)}', 'consumable', 'common', "
                f"{stack}, true, true "
                f"WHERE NOT EXISTS (SELECT 1 FROM item_templates WHERE code = '{_q(code)}')"
            )
        )
    for code, name, result, materials, duration in RECIPES:
        op.execute(
            sa.text(
                "INSERT INTO recipe_templates (id, code, name, result_item_code, "
                "materials, result_qty, duration_sec, cancel_return_pct) "
                "SELECT gen_random_uuid(), "
                f"'{_q(code)}', '{_q(name)}', '{_q(result)}', '{_q(materials)}'::jsonb, "
                f"1, {duration}, 50 "
                f"WHERE NOT EXISTS (SELECT 1 FROM recipe_templates WHERE code = '{_q(code)}')"
            )
        )
    values = ", ".join(f"('{k}', '{v}'::jsonb)" for k, v in CONFIG)
    op.execute(
        sa.text(f"INSERT INTO config_params (key, value) VALUES {values} "
                "ON CONFLICT (key) DO NOTHING")
    )


def downgrade() -> None:
    keys = ", ".join(f"'{k}'" for k, _ in CONFIG)
    op.execute(sa.text(f"DELETE FROM config_params WHERE key IN ({keys})"))
    for code, _name, _result, _materials, _duration in RECIPES:
        op.execute(
            sa.text(f"DELETE FROM recipe_templates WHERE code = '{_q(code)}'")
        )
    for code, _name, _desc, _stack in ITEMS:
        op.execute(sa.text(f"DELETE FROM item_templates WHERE code = '{_q(code)}'"))
    op.execute(sa.text("DROP TABLE IF EXISTS front_daily_contrib"))
    op.execute(sa.text("DROP TABLE IF EXISTS front_wars"))
