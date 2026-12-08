"""Нано-боты: 1 шт за крафт (вместо пачки 50), материалы пересчитаны."""
import sqlalchemy as sa

from alembic import op

revision = "0071"
down_revision = "0070"
branch_labels = None
depends_on = None

RECIPES = (
    ("craft_nano_patch", 1, '[{"code": "scrap_metal", "qty": 3}]'),
    ("craft_nano_bots_medium", 1,
     '[{"code": "scrap_metal", "qty": 2}, {"code": "biogel", "qty": 1}, '
     '{"code": "nano_patch", "qty": 1}]'),
    ("craft_nano_bots_large", 1,
     '[{"code": "scrap_metal", "qty": 3}, {"code": "biogel", "qty": 2}, '
     '{"code": "energy_crystal", "qty": 1}, {"code": "nano_bots_medium", "qty": 1}]'),
)

OLD_RECIPES = (
    ("craft_nano_patch", 50, '[{"code": "scrap_metal", "qty": 3}]'),
    ("craft_nano_bots_medium", 50,
     '[{"code": "scrap_metal", "qty": 5}, {"code": "biogel", "qty": 2}, '
     '{"code": "nano_patch", "qty": 2}]'),
    ("craft_nano_bots_large", 50,
     '[{"code": "scrap_metal", "qty": 8}, {"code": "biogel", "qty": 3}, '
     '{"code": "energy_crystal", "qty": 1}, {"code": "nano_bots_medium", "qty": 2}]'),
)


def _apply(rows: tuple[tuple[str, int, str], ...]) -> None:
    for code, qty, materials in rows:
        op.execute(
            sa.text(
                "UPDATE recipe_templates SET result_qty = :qty, "
                "materials = CAST(:materials AS jsonb) WHERE code = :code"
            ).bindparams(qty=qty, materials=materials, code=code)
        )


def upgrade() -> None:
    _apply(RECIPES)


def downgrade() -> None:
    _apply(OLD_RECIPES)
