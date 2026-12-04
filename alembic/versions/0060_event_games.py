"""Долгоживущие события: «Станция дальнего радара» (ожидание) и «Заброшенная планета» (поиск)."""
import json

import sqlalchemy as sa

from alembic import op

revision = "0060"
down_revision = "0059"
branch_labels = None
depends_on = None

EVENTS = (
    (
        "radar_station_wait",
        "Станция дальнего радара",
        "Станция просит помощи: нужен лишний экипаж на 20 минут, "
        "пока идёт калибровка антенн. Награда гарантирована за полную смену.",
        1, 3,
        {
            "choices": [
                {
                    "key": "1",
                    "text": "Помочь станции (20 мин)",
                    "outcome": {
                        "message": "Вы швартуетесь у станции.",
                        "wait": {
                            "duration_sec": 1200,
                            "kits": [1, 2],
                            "quant": [200, 400],
                            "drops": True,
                        },
                    },
                },
                {"key": "2", "text": "Пройти мимо",
                 "outcome": {"message": "Вы не стали задерживаться."}},
            ]
        },
    ),
    (
        "planet_search",
        "Заброшенная планета",
        "Под обломками древней колонии сканеры ловят сигналы. "
        "Попыток ограниченное число — и находку нужно забирать быстро!",
        3, 6,
        {
            "choices": [
                {
                    "key": "1",
                    "text": "Начать поиски",
                    "outcome": {"message": "Вы садитесь на поверхность.",
                                "search": {"attempts": 3}},
                },
                {"key": "2", "text": "Не рисковать",
                 "outcome": {"message": "Планета подождёт других."}},
            ]
        },
    ),
)

CONFIG = (
    ("search.min_sec", "5"),
    ("search.max_sec", "60"),
    ("search.react_window_sec", "10"),
    ("search.bonus_chance_pct", "30"),
    ("search.bonus_min", "1"),
    ("search.bonus_max", "3"),
    ("search.quant_min", "50"),
    ("search.quant_max", "150"),
)


def upgrade() -> None:
    for code, name, description, dmin, dmax, script in EVENTS:
        op.execute(
            sa.text(
                "INSERT INTO event_templates (id, code, name, description, kind, fuel_cost, "
                "danger_min, danger_max, conditions, script, is_unique_per_expedition, "
                "can_refuse, status) VALUES (gen_random_uuid(), :code, :name, :descr, "
                "'interactive', 2, :dmin, :dmax, CAST('{}' AS jsonb), CAST(:script AS jsonb), "
                "false, true, 'published') ON CONFLICT (code) DO NOTHING"
            ).bindparams(
                code=code, name=name, descr=description, dmin=dmin, dmax=dmax,
                script=json.dumps(script, ensure_ascii=False),
            )
        )
        op.execute(
            sa.text(
                "INSERT INTO event_table_entries (table_id, event_template_id, weight) "
                "SELECT t.id, e.id, 4 FROM event_tables t, event_templates e "
                "WHERE t.code = 'standard' AND e.code = :code ON CONFLICT DO NOTHING"
            ).bindparams(code=code)
        )
    values = ", ".join(f"('{k}', '{v}')" for k, v in CONFIG)
    op.execute(
        sa.text(f"INSERT INTO config_params (key, value) VALUES {values} "
                "ON CONFLICT (key) DO NOTHING")
    )


def downgrade() -> None:
    codes = ",".join(f"'{e[0]}'" for e in EVENTS)
    op.execute(sa.text(
        "DELETE FROM event_table_entries WHERE event_template_id IN "
        f"(SELECT id FROM event_templates WHERE code IN ({codes}))"
    ))
    op.execute(sa.text(f"DELETE FROM event_templates WHERE code IN ({codes})"))
    keys = ",".join(f"'{k}'" for k, _ in CONFIG)
    op.execute(sa.text(f"DELETE FROM config_params WHERE key IN ({keys})"))
