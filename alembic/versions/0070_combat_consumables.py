"""Боевые расходники атакующего типа: коррозионная граната, крит-стимулятор,
гарпун добивания + рецепты + разрешение в бою."""
import sqlalchemy as sa

from alembic import op

revision = "0070"
down_revision = "0069"
branch_labels = None
depends_on = None

ALLOWED = '["nano_patch", "nano_bots_medium", "nano_bots_large", "corrosion_grenade", "crit_stim", "finisher_harpoon"]'

ITEMS = (
    (
        "corrosion_grenade",
        "Коррозионная граната",
        "Боевой расходник: разбрызгивает едкий нанитовый туман — противник "
        "получает урон в начале каждого вашего хода (3 хода).",
        "common",
        '{"dot_damage": 6, "dot_turns": 3}',
    ),
    (
        "crit_stim",
        "Крит-стимулятор",
        "Боевой расходник: следующий ваш удар получает +40% к шансу крита.",
        "common",
        '{"next_crit_pct": 40}',
    ),
    (
        "finisher_harpoon",
        "Гарпун добивания",
        "Боевой расходник: наносит урон, равный 20% от недостающей прочности "
        "противника — чем ближе враг к гибели, тем больнее.",
        "rare",
        '{"missing_hull_pct": 20}',
    ),
)

RECIPES = (
    ("craft_corrosion_grenade", "Коррозионная граната", "corrosion_grenade", 3, 60,
     '[{"code": "scrap_metal", "qty": 4}, {"code": "biogel", "qty": 2}]'),
    ("craft_crit_stim", "Крит-стимулятор", "crit_stim", 3, 60,
     '[{"code": "microchips", "qty": 1}, {"code": "energy_crystal", "qty": 1}]'),
    ("craft_finisher_harpoon", "Гарпун добивания", "finisher_harpoon", 2, 90,
     '[{"code": "scrap_metal", "qty": 3}, {"code": "durastal", "qty": 1}]'),
)


def upgrade() -> None:
    for code, name, descr, rarity, params in ITEMS:
        op.execute(
            sa.text(
                "INSERT INTO item_templates (id, code, name, description, category, rarity, "
                "stack_limit, is_unique, sellable, tradable, losable_on_defeat, params) VALUES "
                "(gen_random_uuid(), :code, :name, :descr, 'consumable', :rarity, 20, "
                "false, true, true, true, CAST(:params AS jsonb)) "
                "ON CONFLICT (code) DO NOTHING"
            ).bindparams(code=code, name=name, descr=descr, rarity=rarity, params=params)
        )
    for code, name, result, qty, duration, materials in RECIPES:
        op.execute(
            sa.text(
                "INSERT INTO recipe_templates (id, code, name, result_item_code, result_qty, "
                "materials, duration_sec, cancel_return_pct, requirements, status) VALUES "
                "(gen_random_uuid(), :code, :name, :result, :qty, CAST(:materials AS jsonb), "
                ":duration, 50, '{}'::jsonb, 'published') ON CONFLICT (code) DO NOTHING"
            ).bindparams(code=code, name=name, result=result, qty=qty,
                         duration=duration, materials=materials)
        )
    op.execute(
        sa.text(
            "UPDATE config_params SET value = CAST(:v AS jsonb) "
            "WHERE key = 'combat.allowed_consumables'"
        ).bindparams(v=ALLOWED)
    )


def downgrade() -> None:
    codes = ", ".join(f"'{r[0]}'" for r in RECIPES)
    op.execute(sa.text(f"DELETE FROM recipe_templates WHERE code IN ({codes})"))
    item_codes = ", ".join(f"'{i[0]}'" for i in ITEMS)
    op.execute(sa.text(f"DELETE FROM item_templates WHERE code IN ({item_codes})"))
    op.execute(
        sa.text(
            "UPDATE config_params SET value = CAST(:v AS jsonb) "
            "WHERE key = 'combat.allowed_consumables'"
        ).bindparams(v='["nano_patch", "nano_bots_medium", "nano_bots_large"]')
    )
