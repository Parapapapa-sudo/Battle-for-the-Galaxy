"""Нано-боты: нанопластырь → малые (15%+15), новые средние (25%+25) и большие (35%+35)."""
import sqlalchemy as sa

from alembic import op

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None

NEW_ITEMS = [
    ("nano_bots_medium", "Нано-боты (средние)", 25, 25),
    ("nano_bots_large", "Нано-боты (большие)", 35, 35),
]


def upgrade() -> None:
    # малый: процент от максимальной прочности + фикс
    op.execute(
        sa.text(
            "UPDATE item_templates SET name = 'Нано-боты (малые)', "
            "description = 'Боевой расходник: восстанавливает 15% максимальной прочности + 15.', "
            "params = '{\"heal_pct\": 15, \"heal\": 15}'::jsonb "
            "WHERE code = 'nano_patch'"
        )
    )
    for code, name, pct, flat in NEW_ITEMS:
        op.execute(
            sa.text(
                "INSERT INTO item_templates (id, code, name, description, category, rarity, "
                "stack_limit, is_unique, sellable, tradable, losable_on_defeat, params) VALUES "
                "(gen_random_uuid(), :code, :name, :descr, 'consumable', 'common', 10, "
                "false, true, true, true, CAST(:params AS jsonb)) "
                "ON CONFLICT (code) DO NOTHING"
            ).bindparams(
                code=code,
                name=name,
                descr=f"Боевой расходник: восстанавливает {pct}% максимальной прочности + {flat}.",
                params=f'{{"heal_pct": {pct}, "heal": {flat}}}',
            )
        )
    op.execute(
        sa.text(
            "UPDATE config_params SET value = CAST(:v AS jsonb) "
            "WHERE key = 'combat.allowed_consumables'"
        ).bindparams(v='["nano_patch", "nano_bots_medium", "nano_bots_large"]')
    )


def downgrade() -> None:
    op.execute(
        sa.text("DELETE FROM item_templates WHERE code IN ('nano_bots_medium', 'nano_bots_large')")
    )
    op.execute(
        sa.text(
            "UPDATE item_templates SET name = 'Нанопластырь', params = '{\"heal\": 15}'::jsonb "
            "WHERE code = 'nano_patch'"
        )
    )
