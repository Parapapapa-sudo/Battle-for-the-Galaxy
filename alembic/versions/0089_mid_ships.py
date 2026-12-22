"""Промежуточные корабли фракций (между стартом и 5000) + редкие рег-награды босса.

- 4 корабля: ~1800 квантов + 1000 репутации (веха на пути к топовому корпусу)
- boss.milestone_items: рег-ресурсы во 2-м и 3-м майлстоунах (прокачка модулей).
"""
import json

import sqlalchemy as sa

from alembic import op

revision = "0089"
down_revision = "0088"
branch_labels = None
depends_on = None

SHIPS = (
    # (code, faction, name, описание-особенность, stats, module_slots)
    ("azimuth_lieutenant", "azimuth", "Лейтенант Лиги",
     "Особенность: усиленный бак (140) и +5 уклонения — рабочая лошадка торговых маршрутов.",
     {"max_hull": 130, "fuel_capacity": 140, "attack": 7, "defense": 6, "evasion": 5}, 4),
    ("helion_legionnaire", "helion", "Легионер",
     "Особенность: броня 160 прочности и мощь 8 — наследие имперской доктрины.",
     {"max_hull": 160, "fuel_capacity": 110, "attack": 8, "defense": 8}, 4),
    ("cinder_razor", "cinder", "Бритва Предела",
     "Особенность: +15 уклонения и мощь 9 — собран из чужих обломков, режет быстро.",
     {"max_hull": 120, "fuel_capacity": 120, "attack": 9, "defense": 5, "evasion": 15}, 4),
    ("lumen_acolyte", "lumen", "Аколит Синода",
     "Особенность: +10 точности и крит 25% — исследовательский корпус с боевым сердцем.",
     {"max_hull": 125, "fuel_capacity": 130, "attack": 7, "defense": 6,
      "accuracy": 10, "crit_chance": 25}, 4),
)

BOSS_ITEMS = ('[[{"code": "durastal", "qty": 3}], '
              '[{"code": "energy_crystal", "qty": 2}, {"code": "psi_crystal", "qty": 1}], '
              '[{"code": "titanostal", "qty": 2}, {"code": "plasma_concentrate", "qty": 1}]]')


def upgrade() -> None:
    for code, faction, name, desc, stats, slots in SHIPS:
        op.execute(
            sa.text(
                "INSERT INTO ship_templates (id, code, faction_id, name, description, "
                "base_stats, module_slots, price_quant, price_eon, min_reputation) "
                "SELECT gen_random_uuid(), :c, (SELECT id FROM factions WHERE code = :f), "
                ":n, :d, CAST(:s AS jsonb), :slots, 1800, 0, 1000 "
                "WHERE NOT EXISTS (SELECT 1 FROM ship_templates WHERE code = :c)"
            ).bindparams(c=code, f=faction, n=name, d=desc, s=json.dumps(stats), slots=slots)
        )
    op.execute(
        sa.text("UPDATE config_params SET value = CAST(:v AS jsonb) WHERE key = 'boss.milestone_items'")
        .bindparams(v=BOSS_ITEMS)
    )


def downgrade() -> None:
    codes = ", ".join(f"'{s[0]}'" for s in SHIPS)
    op.execute(sa.text(f"DELETE FROM ship_templates WHERE code IN ({codes})"))
