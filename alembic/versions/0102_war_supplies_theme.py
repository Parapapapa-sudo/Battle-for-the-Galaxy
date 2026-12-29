"""Космические названия военных припасов и категория supply (0102)."""

import sqlalchemy as sa

from alembic import op

revision = "0102"
down_revision = "0101"
branch_labels = None
depends_on = None

ITEMS = (
    (
        "war_ration",
        "Пищевой концентрат",
        "Запечатанный пищевой набор для экипажа на долгом патрулировании. "
        "Припас фронта — сдаётся в разделе «Война» и продаётся на аукционе.",
    ),
    (
        "war_ammo",
        "Кассета боезапаса",
        "Блок боеприпасов для корабельных орудий и турелей ПВО. "
        "Припас фронта — сдаётся в разделе «Война» и продаётся на аукционе.",
    ),
    (
        "war_fuel",
        "Топливная кассета",
        "Герметичный картридж реактивного топлива для флотской техники. "
        "Припас фронта — сдаётся в разделе «Война» и продаётся на аукционе.",
    ),
)


def upgrade() -> None:
    for code, name, desc in ITEMS:
        op.execute(
            sa.text(
                "UPDATE item_templates SET name = :name, description = :desc, "
                "category = 'supply' WHERE code = :code"
            ).bindparams(name=name, desc=desc, code=code)
        )
    for code, name in (
        ("craft_war_ration", "Пищевой концентрат"),
        ("craft_war_ammo", "Кассета боезапаса"),
        ("craft_war_fuel", "Топливная кассета"),
    ):
        op.execute(
            sa.text("UPDATE recipe_templates SET name = :name WHERE code = :code").bindparams(
                name=name, code=code
            )
        )


def downgrade() -> None:
    old = (
        ("war_ration", "Полевой паёк", "Военные припасы фронта: концентраты и вода на неделю."),
        ("war_ammo", "Патронный ящик", "Запечатанный ящик боеприпасов."),
        ("war_fuel", "Топливный контейнер", "Канистра реактивного топлива."),
    )
    for code, name, desc in old:
        op.execute(
            sa.text(
                "UPDATE item_templates SET name = :name, description = :desc, "
                "category = 'consumable' WHERE code = :code"
            ).bindparams(name=name, desc=desc, code=code)
        )
