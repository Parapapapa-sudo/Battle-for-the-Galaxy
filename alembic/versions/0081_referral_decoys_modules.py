"""Реферальная система, уход от перехвата (тепловые ловушки), новые модули.

- accounts.referral: {"invited_by": код, "rewarded": true} — один реферал на аккаунт
- item heat_decoys + рецепт: сбегать из PvP-перехвата (сложный крафт)
- 12 новых модулей: 4 фракционных навыка, 4 универсальных навыка, 4 способности.
"""
import sqlalchemy as sa

from alembic import op

revision = "0081"
down_revision = "0080"
branch_labels = None
depends_on = None

CONFIG = (
    ("referral.enabled", "true"),
    ("referral.max_invites", "20"),
)

MODULES = [
    # --- фракционные навыки (флейвор + гейт фракции) ---
    ("mod_concord_discipline", "Дисциплина Конкордата", "skill", "helion",
     '{"accuracy_bonus": {"base": 8, "per_level": 2}}', 1),
    ("mod_league_datalog", "Торговый даталог Лиги", "skill", "azimuth",
     '{"luck_bonus": {"base": 2, "per_level": 1}}', 1),
    ("mod_ash_camouflage", "Пепельная маскировка", "skill", "cinder",
     '{"evasion_bonus": {"base": 8, "per_level": 2}}', 1),
    ("mod_eon_harmony", "Гармония Эонов", "skill", "lumen",
     '{"crit_damage_bonus": {"base": 6, "per_level": 2}}', 1),
    # --- универсальные навыки ---
    ("mod_nanoplating", "Нанопокрытие корпуса", "skill", None,
     '{"hull_bonus": {"base": 25, "per_level": 6}}', 1),
    ("mod_gunner_drills", "Наводчикская выучка", "skill", None,
     '{"attack_bonus": {"base": 2, "per_level": 1}}', 2),
    ("mod_anomaly_scanner", "Сканер аномалий", "skill", None,
     '{"luck_bonus": {"base": 1, "per_level": 1}}', 1),
    ("mod_target_predictor", "Предсказатель траекторий", "skill", None,
     '{"crit_chance_bonus": {"base": 3, "per_level": 1}}', 1),
    # --- универсальные способности ---
    ("mod_railgun_overdrive", "Рейлган-форсаж", "ability", None,
     '{"ability": {"combat_cmd": "rail_over", "name": "Форсаж рейлгана", "damage_mult": 2.2, "cooldown": 3}}', 1),
    ("mod_shield_pulsar", "Щитовой пульсар", "ability", None,
     '{"ability": {"combat_cmd": "shield_pulse", "name": "Щитовой импульс", "heal_pct": 12, "cooldown": 4}}', 1),
    ("mod_crit_matrix", "Крит-матрица", "ability", None,
     '{"ability": {"combat_cmd": "crit_matrix", "name": "Крит-матрица", "damage_mult": 1.8, "cooldown": 3}}', 1),
    ("mod_salvage_ray", "Сборочный луч", "ability", None,
     '{"ability": {"combat_cmd": "salvage_ray", "name": "Демонтажный луч", "damage_mult": 1.5, "cooldown": 2}}', 1),
]


def upgrade() -> None:
    op.execute(
        sa.text(
            "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS "
            "referral JSONB NOT NULL DEFAULT '{}'::jsonb"
        )
    )
    # тепловые ловушки: уход из PvP-перехвата (сложный крафт)
    op.execute(
        sa.text(
            "INSERT INTO item_templates (id, code, name, description, category, rarity, stack_limit) "
            "VALUES (gen_random_uuid(), 'heat_decoys', 'Тепловые ловушки', "
            "'Сбрасываемые ловушки-имитаторы: дают кораблю шанс сорвать перехват и уйти с курса. "
            "Расходуется при уклонении.', 'consumable', 'rare', 5) "
            "ON CONFLICT (code) DO NOTHING"
        )
    )
    op.execute(
        sa.text(
            "INSERT INTO recipe_templates (id, code, name, result_item_code, result_qty, materials, "
            "duration_sec, cancel_return_pct, requirements) VALUES ("
            "gen_random_uuid(), 'craft_heat_decoys', 'Тепловые ловушки', 'heat_decoys', 1, "
            "'[{\"code\": \"ion_gas\", \"qty\": 5}, {\"code\": \"microchips\", \"qty\": 3}, "
            "{\"code\": \"energy_crystal\", \"qty\": 2}]'::jsonb, 1200, 50, '{}'::jsonb) "
            "ON CONFLICT (code) DO NOTHING"
        )
    )
    for code, name, kind, faction, params, mps in MODULES:
        faction_sql = (
            f"(SELECT id FROM factions WHERE code='{faction}')" if faction else "NULL"
        )
        op.execute(
            sa.text(
                f"INSERT INTO module_templates (id, code, name, kind, faction_id, params, max_per_ship) "
                f"SELECT gen_random_uuid(), '{code}', '{name}', '{kind}', {faction_sql}, '{params}'::jsonb, {mps} "
                f"WHERE NOT EXISTS (SELECT 1 FROM module_templates WHERE code='{code}')"
            )
        )
    values = ", ".join(f"('{k}', '{v}'::jsonb)" for k, v in CONFIG)
    op.execute(
        sa.text(f"INSERT INTO config_params (key, value) VALUES {values} "
                "ON CONFLICT (key) DO NOTHING")
    )


def downgrade() -> None:
    op.execute(sa.text("ALTER TABLE accounts DROP COLUMN IF EXISTS referral"))
    op.execute(sa.text("DELETE FROM item_templates WHERE code = 'heat_decoys'"))
    op.execute(sa.text("DELETE FROM recipe_templates WHERE code = 'craft_heat_decoys'"))
    codes = ", ".join(f"'{m[0]}'" for m in MODULES)
    op.execute(sa.text(f"DELETE FROM module_templates WHERE code IN ({codes})"))
    keys = ", ".join(f"'{k}'" for k, _ in CONFIG)
    op.execute(sa.text(f"DELETE FROM config_params WHERE key IN ({keys})"))
