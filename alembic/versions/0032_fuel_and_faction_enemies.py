"""Топливо 100 всем кораблям; 32 врага фракций (4 тира × 8 фракций) + лут тиров."""
import json

import sqlalchemy as sa

from alembic import op

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None

# (category, stats, репутация, abilities, passives, weaknesses, loot)
TIERS = [
    ("normal", {"hull": 40, "damage": 8, "xp": 15}, -25, [], {}, {}, "tier_normal_loot"),
    ("dangerous", {"hull": 70, "damage": 12, "xp": 30}, -50, ["railgun_burst"], {}, {},
     "tier_dangerous_loot"),
    ("elite", {"hull": 120, "damage": 16, "xp": 60}, -100, ["railgun_burst"],
     {"damage_reduction_pct": 20}, {"bonus_damage_taken_pct": 25}, "tier_elite_loot"),
    ("boss", {"hull": 200, "damage": 22, "xp": 120}, -200, ["railgun_burst"],
     {"damage_reduction_pct": 30}, {"bonus_damage_taken_pct": 25}, "tier_boss_loot"),
]

ROSTERS = {
    "helion": [
        ("concord_interceptor", "Конкордатский перехватчик"),
        ("concord_frigate", "Конкордатский фрегат"),
        ("imperial_destroyer", "Имперский эсминец"),
        ("concord_battlecruiser", "Линейный крейсер Конкордата"),
    ],
    "azimuth": [
        ("league_corsair", "Наёмный корсар"),
        ("corporate_guard", "Корпоративный страж"),
        ("trade_raider", "Торговый рейдер"),
        ("house_cruiser", "Крейсер торгового дома"),
    ],
    "cinder": [
        ("void_marauder", "Пустотный мародёр"),
        ("clan_cutthroat", "Клановый головорез"),
        ("boarding_raider", "Абордажный рейдер"),
        ("ash_destroyer", "Пепельный разрушитель"),
    ],
    "lumen": [
        ("eon_observer", "Эоновский наблюдатель"),
        ("eon_warden", "Эоновский страж"),
        ("matrix_keeper", "Хранитель матрицы"),
        ("eon_arbiter", "Эоновский арбитр"),
    ],
    "dark_cartel": [
        ("shadow_courier", "Теневой курьер"),
        ("cartel_liquidator", "Картельный ликвидатор"),
        ("dusk_hunter", "Сумрачный охотник"),
        ("black_executioner", "Чёрный палач"),
    ],
    "helios": [
        ("solar_scout", "Солнечный разведчик"),
        ("helios_guard", "Гелиосский страж"),
        ("plasma_punisher", "Плазменный каратель"),
        ("solar_colossus", "Солнечный исполин"),
    ],
    "red_syndicate": [
        ("red_striker", "Красный штурмовик"),
        ("syndicate_executioner", "Синдикатский палач"),
        ("blood_destroyer", "Кровавый эсминец"),
        ("red_dominator", "Красный доминатор"),
    ],
    "veil_keepers": [
        ("veil_warden", "Страж Завесы"),
        ("silent_sentinel", "Безмолвный дозорный"),
        ("dusk_keeper", "Сумрачный хранитель"),
        ("abyss_herald", "Вестник Бездны"),
    ],
}

LOOT = {
    "tier_normal_loot": [
        ("scrap_metal", 10, 8, 12, 1.0), ("ion_gas", 4, 1, 2, 0.4),
    ],
    "tier_dangerous_loot": [
        ("scrap_metal", 10, 12, 20, 1.0), ("biogel", 4, 1, 2, 0.4), ("ion_gas", 4, 1, 3, 0.5),
    ],
    "tier_elite_loot": [
        ("scrap_metal", 10, 20, 30, 1.0), ("durastal", 5, 1, 2, 0.5),
        ("energy_crystal", 4, 1, 1, 0.4), ("microchips", 4, 1, 2, 0.4),
    ],
    "tier_boss_loot": [
        ("scrap_metal", 10, 30, 45, 1.0), ("titanostal", 4, 1, 2, 0.5),
        ("psi_crystal", 3, 1, 1, 0.35), ("trinium_ore", 2, 1, 2, 0.3),
        ("quantum_processor", 2, 1, 1, 0.25),
    ],
}


def upgrade() -> None:
    # базовый запас топлива у всех кораблей — 100 (ТЗ)
    op.execute(
        sa.text(
            "UPDATE ship_templates SET base_stats = jsonb_set(base_stats, '{fuel_capacity}', '100')"
        )
    )
    for table_code, entries in LOOT.items():
        op.execute(
            sa.text(
                "INSERT INTO loot_tables (id, code) VALUES (gen_random_uuid(), :code) "
                "ON CONFLICT (code) DO NOTHING"
            ).bindparams(code=table_code)
        )
        for item_code, weight, qty_min, qty_max, chance in entries:
            op.execute(
                sa.text(
                    "INSERT INTO loot_entries (id, table_id, item_template_id, weight, "
                    "qty_min, qty_max, chance) "
                    "SELECT gen_random_uuid(), t.id, i.id, :w, :qmin, :qmax, :chance "
                    "FROM loot_tables t, item_templates i "
                    "WHERE t.code = :tcode AND i.code = :icode AND NOT EXISTS ("
                    "SELECT 1 FROM loot_entries le "
                    "WHERE le.table_id = t.id AND le.item_template_id = i.id)"
                ).bindparams(
                    w=weight, qmin=qty_min, qmax=qty_max, chance=chance,
                    tcode=table_code, icode=item_code,
                )
            )
    for faction, roster in ROSTERS.items():
        for (category, stats, rep, abilities, passives, weaknesses, loot), (code, name) in zip(
            TIERS, roster, strict=True
        ):
            op.execute(
                sa.text(
                    "INSERT INTO enemy_templates (id, code, category, name, stats, abilities, "
                    "faction_id, reputation, passives, weaknesses, loot_table_id, behavior) "
                    "SELECT gen_random_uuid(), :code, :cat, :name, CAST(:stats AS jsonb), "
                    "CAST(:ab AS jsonb), f.id, CAST(:rep AS jsonb), CAST(:pa AS jsonb), "
                    "CAST(:wk AS jsonb), lt.id, CAST('{}' AS jsonb) "
                    "FROM factions f, loot_tables lt "
                    "WHERE f.code = :fcode AND lt.code = :lcode "
                    "ON CONFLICT (code) DO NOTHING"
                ).bindparams(
                    code=code,
                    cat=category,
                    name=name,
                    stats=json.dumps(stats),
                    ab=json.dumps(abilities),
                    rep=json.dumps({faction: rep}),
                    pa=json.dumps(passives),
                    wk=json.dumps(weaknesses),
                    fcode=faction,
                    lcode=loot,
                )
            )


def downgrade() -> None:
    codes = [code for roster in ROSTERS.values() for code, _ in roster]
    op.execute(
        sa.text("DELETE FROM enemy_templates WHERE code = ANY(:codes)").bindparams(codes=codes)
    )
    op.execute(
        sa.text("DELETE FROM loot_tables WHERE code = ANY(:codes)").bindparams(
            codes=list(LOOT.keys())
        )
    )
    op.execute(
        sa.text(
            "UPDATE ship_templates SET base_stats = jsonb_set(base_stats, '{fuel_capacity}', '50')"
        )
    )
