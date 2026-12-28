"""Торговые товары у нейтральных скупщиков (0096).

- 3 крафтовых «торговых товара» (категория trade): рационы, болванка, энергоячейка
- скупщик реликвий встречается в 2 раза чаще; 50/50 выкуп осколков ИЛИ товаров
  (1–3 шт). Цена: max(базовая, средняя аукциона за 7 дней при ≥5 сделках)
  + наценка, в рамках ±30% от базовой. Лимит выкупа за встречу.
"""
import sqlalchemy as sa

from alembic import op

revision = "0096"
down_revision = "0095"
branch_labels = None
depends_on = None

CONFIG = (
    ("trader.markup_pct", "7"),
    ("trader.max_qty", "3"),
    ("trader.min_deals", "5"),
    ("trader.clamp_pct", "30"),
    ("trader.goods_rep", "100"),
)

ITEMS = (
    # code, name, desc, rarity, base_price
    ("trade_rations", "Рационы экипажа",
     "Сухпаёк гражданского флота. Всегда в цене у нейтральных станций.",
     "common", 40),
    ("trade_ingot", "Дюрастальная болванка",
     "Стандартизированная заготовка для верфей. Ходовой товар.",
     "rare", 120),
    ("trade_cell", "Энергоячейка",
     "Сертифицированный накопитель энергии. Покупают станции и конвои.",
     "rare", 260),
)

RECIPES = (
    # code, name, result, materials, duration
    ("craft_trade_rations", "Сборка рационов", "trade_rations",
     '[{"code": "scrap_metal", "qty": 8}, {"code": "ion_gas", "qty": 2}]', 600),
    ("craft_trade_ingot", "Отливка болванки", "trade_ingot",
     '[{"code": "scrap_metal", "qty": 5}, {"code": "durastal", "qty": 3}]', 1800),
    ("craft_trade_cell", "Сборка энергоячейки", "trade_cell",
     '[{"code": "energy_crystal", "qty": 3}, {"code": "microchips", "qty": 2}]', 3600),
)


def _q(value: str) -> str:
    return value.replace("'", "''")


def upgrade() -> None:
    for code, name, desc, rarity, base in ITEMS:
        op.execute(
            sa.text(
                "INSERT INTO item_templates (id, code, name, description, category, "
                "rarity, stack_limit, sellable, tradable) "
                "SELECT gen_random_uuid(), "
                f"'{_q(code)}', '{_q(name)}', '{_q(desc)}', 'trade', '{rarity}', 50, "
                "true, true "
                f"WHERE NOT EXISTS (SELECT 1 FROM item_templates WHERE code = '{_q(code)}')"
            )
        )
        op.execute(
            sa.text(
                "INSERT INTO config_params (key, value) VALUES "
                f"('trader.base.{_q(code)}', '{base}'::jsonb) ON CONFLICT (key) DO NOTHING"
            )
        )
    for code, name, result, materials, duration in RECIPES:
        op.execute(
            sa.text(
                "INSERT INTO recipe_templates (id, code, name, result_item_code, "
                "materials, duration_sec) "
                "SELECT gen_random_uuid(), "
                f"'{_q(code)}', '{_q(name)}', '{_q(result)}', '{_q(materials)}'::jsonb, "
                f"{duration} "
                f"WHERE NOT EXISTS (SELECT 1 FROM recipe_templates WHERE code = '{_q(code)}')"
            )
        )
    # скупщик встречается в 2 раза чаще (было 3%, станет 6%)
    op.execute(
        sa.text(
            "UPDATE config_params SET value='6'::jsonb "
            "WHERE key='neutral.relic_chance_pct'"
        )
    )
    values = ", ".join(f"('{k}', '{v}'::jsonb)" for k, v in CONFIG)
    op.execute(
        sa.text(f"INSERT INTO config_params (key, value) VALUES {values} "
                "ON CONFLICT (key) DO NOTHING")
    )


def downgrade() -> None:
    for code, _name, _result, _materials, _duration in RECIPES:
        op.execute(
            sa.text(f"DELETE FROM recipe_templates WHERE code = '{_q(code)}'")
        )
    for code, *_ in ITEMS:
        op.execute(sa.text(f"DELETE FROM item_templates WHERE code = '{_q(code)}'"))
        op.execute(
            sa.text(f"DELETE FROM config_params WHERE key = 'trader.base.{_q(code)}'")
        )
    op.execute(
        sa.text(
            "UPDATE config_params SET value='3'::jsonb "
            "WHERE key='neutral.relic_chance_pct'"
        )
    )
    keys = ", ".join(f"'{k}'" for k, _ in CONFIG)
    op.execute(sa.text(f"DELETE FROM config_params WHERE key IN ({keys})"))
