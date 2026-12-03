"""Патрули фракций: 8 событий экспедиций (бой/уход с курса) в таблице standard."""
import json

import sqlalchemy as sa

from alembic import op

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None

ROSTERS = {
    "helion": ["concord_interceptor", "concord_frigate", "imperial_destroyer",
               "concord_battlecruiser"],
    "azimuth": ["league_corsair", "corporate_guard", "trade_raider", "house_cruiser"],
    "cinder": ["void_marauder", "clan_cutthroat", "boarding_raider", "ash_destroyer"],
    "lumen": ["eon_observer", "eon_warden", "matrix_keeper", "eon_arbiter"],
    "dark_cartel": ["shadow_courier", "cartel_liquidator", "dusk_hunter", "black_executioner"],
    "helios": ["solar_scout", "helios_guard", "plasma_punisher", "solar_colossus"],
    "red_syndicate": ["red_striker", "syndicate_executioner", "blood_destroyer",
                      "red_dominator"],
    "veil_keepers": ["veil_warden", "silent_sentinel", "dusk_keeper", "abyss_herald"],
}

META = {
    "helion": ("Патруль Конкордата",
               "Боевой отряд Астрийского Конкордата взял вас на прицел. Переговоры бессмысленны."),
    "azimuth": ("Отряд Вольной Лиги",
                "Наёмные корабли Вольной Лиги требуют «пошлину за проход». Их настрой враждебен."),
    "cinder": ("Рейд Пепельного Предела",
               "Корабли Пепельного Предела вышли из-за астероидов. Они идут на абордаж!"),
    "lumen": ("Группа Синода Эонов",
              "Автоматизированные корабли Синода Эонов классифицировали вас как угрозу."),
    "dark_cartel": ("Засада Тёмного картеля",
                    "Глушилки Тёмного картеля окружили ваш корабль. Выхода нет."),
    "helios": ("Каратели Гелиоса",
               "Отряд Гелиоса обвинил вас в нарушении границ сектора."),
    "red_syndicate": ("Охотники Красного синдиката",
                      "Красный синдикат назначил за вашу голову награду. Охотники уже здесь."),
    "veil_keepers": ("Тени Завесы",
                     "Из аномалии вышли корабли Хранителей Завесы. Они не оставят свидетелей."),
}

TIER_WEIGHTS = [60, 25, 12, 3]


def _script(faction: str) -> dict:
    pool = {"enemies": ROSTERS[faction], "weights": TIER_WEIGHTS}
    return {
        "choices": [
            {"key": "1", "text": "Принять бой", "outcome": {"battle": pool}},
            {"key": "2", "text": "Уйти с курса", "outcome": {"evade": pool}},
        ]
    }


def upgrade() -> None:
    for faction, (name, description) in META.items():
        op.execute(
            sa.text(
                "INSERT INTO event_templates (id, code, name, description, kind, fuel_cost, "
                "danger_min, danger_max, conditions, script, is_unique_per_expedition, "
                "can_refuse, status) VALUES (gen_random_uuid(), :code, :name, :descr, "
                "'interactive', 2, 3, 9, CAST('{}' AS jsonb), CAST(:script AS jsonb), "
                "false, false, 'published') ON CONFLICT (code) DO NOTHING"
            ).bindparams(
                code=f"patrol_{faction}",
                name=name,
                descr=description,
                script=json.dumps(_script(faction), ensure_ascii=False),
            )
        )
        op.execute(
            sa.text(
                "INSERT INTO event_table_entries (table_id, event_template_id, weight) "
                "SELECT t.id, e.id, 4 FROM event_tables t, event_templates e "
                "WHERE t.code = 'standard' AND e.code = :code "
                "ON CONFLICT DO NOTHING"
            ).bindparams(code=f"patrol_{faction}")
        )


def downgrade() -> None:
    codes = [f"patrol_{f}" for f in META]
    op.execute(
        sa.text(
            "DELETE FROM event_table_entries WHERE event_template_id IN "
            "(SELECT id FROM event_templates WHERE code = ANY(:codes))"
        ).bindparams(codes=codes)
    )
    op.execute(
        sa.text("DELETE FROM event_templates WHERE code = ANY(:codes)").bindparams(codes=codes)
    )
