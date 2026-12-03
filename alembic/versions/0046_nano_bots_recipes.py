"""Рецепты: −«Переработка триния», нано-боты (малые/средние/большие)."""
import sqlalchemy as sa

from alembic import op

revision = "0046"
down_revision = "0045"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(sa.text("DELETE FROM recipe_templates WHERE code = 'craft_trinium_refine'"))
    op.execute(
        sa.text(
            "UPDATE recipe_templates SET name = 'Нано-боты (малые)' "
            "WHERE code = 'craft_nano_patch'"
        )
    )
    op.execute(
        sa.text(
            "INSERT INTO recipe_templates (id, code, name, result_item_code, result_qty, "
            "materials, duration_sec, cancel_return_pct, requirements, status) VALUES "
            "(gen_random_uuid(), 'craft_nano_bots_medium', 'Нано-боты (средние)', "
            "'nano_bots_medium', 1, "
            "CAST('[{\"code\": \"scrap_metal\", \"qty\": 5}, {\"code\": \"biogel\", \"qty\": 2}]' AS jsonb), "
            "90, 50, CAST('{}' AS jsonb), 'published'), "
            "(gen_random_uuid(), 'craft_nano_bots_large', 'Нано-боты (большие)', "
            "'nano_bots_large', 1, "
            "CAST('[{\"code\": \"scrap_metal\", \"qty\": 8}, {\"code\": \"biogel\", \"qty\": 3}, "
            "{\"code\": \"energy_crystal\", \"qty\": 1}]' AS jsonb), "
            "180, 50, CAST('{}' AS jsonb), 'published') "
            "ON CONFLICT (code) DO NOTHING"
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            "DELETE FROM recipe_templates WHERE code IN "
            "('craft_nano_bots_medium','craft_nano_bots_large')"
        )
    )
    op.execute(
        sa.text(
            "UPDATE recipe_templates SET name = 'Нанопластырь' WHERE code = 'craft_nano_patch'"
        )
    )
