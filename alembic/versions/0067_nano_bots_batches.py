"""Нано-боты: пачки по 50 (стак и результат крафта), компоненты-боты в рецептах."""
import json

import sqlalchemy as sa

from alembic import op

revision = "0067"
down_revision = "0066"
branch_labels = None
depends_on = None

RECIPES = (
    (
        "craft_nano_patch",
        50,
        [{"code": "scrap_metal", "qty": 3}],
    ),
    (
        "craft_nano_bots_medium",
        50,
        [{"code": "scrap_metal", "qty": 5}, {"code": "biogel", "qty": 2},
         {"code": "nano_patch", "qty": 2}],
    ),
    (
        "craft_nano_bots_large",
        50,
        [{"code": "scrap_metal", "qty": 8}, {"code": "biogel", "qty": 3},
         {"code": "energy_crystal", "qty": 1}, {"code": "nano_bots_medium", "qty": 2}],
    ),
)

OLD_RECIPES = (
    (
        "craft_nano_patch",
        1,
        [{"code": "scrap_metal", "qty": 3}],
    ),
    (
        "craft_nano_bots_medium",
        1,
        [{"code": "scrap_metal", "qty": 5}, {"code": "biogel", "qty": 2}],
    ),
    (
        "craft_nano_bots_large",
        1,
        [{"code": "scrap_metal", "qty": 8}, {"code": "biogel", "qty": 3},
         {"code": "energy_crystal", "qty": 1}],
    ),
)

NANO_ITEMS = ("nano_patch", "nano_bots_medium", "nano_bots_large")


def _apply_recipes(rows: tuple[tuple[str, int, list[dict[str, object]]], ...]) -> None:
    for code, qty, materials in rows:
        op.execute(
            sa.text(
                "UPDATE recipe_templates SET result_qty = :qty, "
                "materials = CAST(:materials AS jsonb) WHERE code = :code"
            ).bindparams(
                qty=qty,
                materials=json.dumps(materials, ensure_ascii=False),
                code=code,
            )
        )


def _apply_stacks(limit: int) -> None:
    codes = ", ".join(f"'{c}'" for c in NANO_ITEMS)
    op.execute(
        sa.text(f"UPDATE item_templates SET stack_limit = {limit} WHERE code IN ({codes})")
    )


def upgrade() -> None:
    _apply_recipes(RECIPES)
    _apply_stacks(50)


def downgrade() -> None:
    _apply_recipes(OLD_RECIPES)
    _apply_stacks(10)
