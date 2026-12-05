"""Покупка кораблей: поля продажи в ship_templates + 8 кораблей фракций."""
import json

import sqlalchemy as sa

from alembic import op

revision = "0061"
down_revision = "0060"
branch_labels = None
depends_on = None

# (code, faction, name, description, stats, slots, price_quant, min_rep)
SHIPS = (
    ("azimuth_courier", "azimuth", "Курьер Лиги",
     "Особенность: увеличенный бак (160) и манёвренность (+10 уклонения) — "
     "торговые маршруты Лиги требуют дальности.",
     {"max_hull": 120, "fuel_capacity": 160, "attack": 6, "defense": 5, "evasion": 10},
     4, 5000, 5000),
    ("azimuth_galleon", "azimuth", "Галеон торговых домов",
     "Особенность: огромный бак (200), 5 слотов модулей, +10 уклонения — "
     "флагман караванов Вольной Лиги.",
     {"max_hull": 160, "fuel_capacity": 200, "attack": 8, "defense": 6, "evasion": 10},
     5, 15000, 15000),
    ("helion_frigate", "helion", "Фрегат Конкордата",
     "Особенность: усиленная броня (150 прочности) и орудия помощнее (+3 к мощи) — "
     "патрульная основа флота Конкордата.",
     {"max_hull": 150, "fuel_capacity": 100, "attack": 8, "defense": 7},
     4, 5000, 5000),
    ("helion_dreadnought", "helion", "Дредноут Конкордата",
     "Особенность: 220 прочности и мощь 10 — плывущая крепость, гордость "
     "Астрийского Конкордата.",
     {"max_hull": 220, "fuel_capacity": 110, "attack": 10, "defense": 8},
     5, 15000, 15000),
    ("cinder_cutter", "cinder", "Катер Предела",
     "Особенность: +15 уклонения — быстрый рейдер, собранный из обломков "
     "и наглости.",
     {"max_hull": 110, "fuel_capacity": 120, "attack": 7, "defense": 4, "evasion": 15},
     4, 5000, 5000),
    ("cinder_warlord", "cinder", "Флагман кланов",
     "Особенность: мощь 11 и +20 уклонения — гроза торговых путей Пепельного Предела.",
     {"max_hull": 150, "fuel_capacity": 130, "attack": 11, "defense": 5, "evasion": 20},
     5, 15000, 15000),
    ("lumen_seeker", "lumen", "Искатель Синода",
     "Особенность: +15 точности и крит 25% — исследовательский корпус "
     "с прицельными системами Синода.",
     {"max_hull": 110, "fuel_capacity": 120, "attack": 6, "defense": 5,
      "accuracy": 15, "crit_chance": 25},
     4, 5000, 5000),
    ("lumen_ark", "lumen", "Ковчег Синода",
     "Особенность: +20 точности, крит 30%, 5 слотов — вершина технологий Эонов.",
     {"max_hull": 150, "fuel_capacity": 140, "attack": 9, "defense": 6,
      "accuracy": 20, "crit_chance": 30},
     5, 15000, 15000),
)


def upgrade() -> None:
    op.add_column("ship_templates", sa.Column("description", sa.Text(), nullable=False, server_default=""))
    op.add_column("ship_templates", sa.Column("price_quant", sa.BigInteger(), nullable=False, server_default="0"))
    op.add_column("ship_templates", sa.Column("price_eon", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("ship_templates", sa.Column("min_reputation", sa.Integer(), nullable=False, server_default="0"))
    for code, faction, name, description, stats, slots, price, min_rep in SHIPS:
        op.execute(
            sa.text(
                "INSERT INTO ship_templates (id, code, faction_id, name, description, "
                "base_stats, module_slots, price_quant, price_eon, min_reputation) VALUES "
                "(gen_random_uuid(), :code, (SELECT id FROM factions WHERE code = :faction), "
                ":name, :descr, CAST(:stats AS jsonb), :slots, :price, 0, :min_rep) "
                "ON CONFLICT (code) DO NOTHING"
            ).bindparams(
                code=code, faction=faction, name=name, descr=description,
                stats=json.dumps(stats), slots=slots, price=price, min_rep=min_rep,
            )
        )


def downgrade() -> None:
    codes = ",".join(f"'{s[0]}'" for s in SHIPS)
    op.execute(sa.text(f"DELETE FROM ship_templates WHERE code IN ({codes})"))
    op.drop_column("ship_templates", "min_reputation")
    op.drop_column("ship_templates", "price_eon")
    op.drop_column("ship_templates", "price_quant")
    op.drop_column("ship_templates", "description")
