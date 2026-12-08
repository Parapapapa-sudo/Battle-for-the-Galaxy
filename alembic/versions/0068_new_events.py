"""Контент-спринт: 9 новых событий экспедиций (конвой, груз, обломки, зонд,
пари, попутчик, инспекция, аномалия, микрометеориты)."""
import json

import sqlalchemy as sa

from alembic import op

revision = "0068"
down_revision = "0067"
branch_labels = None
depends_on = None

# (code, name, description, kind, fuel_cost, dmin, dmax, weight, can_refuse, script)
EVENTS = (
    (
        "convoy_under_attack",
        "Конвой под ударом",
        "Торговый конвой отбивается от пиратского рейда. Капитан эскорта "
        "просит помощи по открытому каналу и обещает награду.",
        "interactive", 2, 4, 7, 5, False,
        {
            "choices": [
                {
                    "key": "1",
                    "text": "Вступить в бой",
                    "outcome": {
                        "message": "Вы врываетесь в строй пиратов, прикрывая конвой!",
                        "battle": {"enemy": "pirate_raider"},
                        "reputation": {"red_syndicate": 150},
                    },
                },
                {
                    "key": "2",
                    "text": "Проскочить",
                    "outcome": {"message": "Чужая война. Вы уходите с курса перестрелки."},
                },
            ]
        },
    ),
    (
        "abandoned_cargo",
        "Брошенный груз",
        "Сканеры находят контейнеры без опознавательных меток, дрейфующие в пустоте.",
        "interactive", 1, 2, 5, 6, False,
        {
            "choices": [
                {
                    "key": "1",
                    "text": "Подобрать контейнеры",
                    "variants": [
                        {
                            "chance": 0.45,
                            "polarity": "positive",
                            "message": "Контейнеры забиты ценным сырьём!",
                            "grants": [{"code": "scrap_metal", "qty": 6}, {"code": "biogel", "qty": 2}],
                        },
                        {
                            "chance": 0.30,
                            "polarity": "neutral",
                            "message": "Пустые ящики и космический мусор. Зря потраченное время.",
                        },
                        {
                            "chance": 0.25,
                            "polarity": "negative",
                            "message": "Контейнеры заминированы! Взрыв потрепал корпус.",
                            "hull_damage": 12,
                        },
                    ],
                },
                {"key": "2", "text": "Оставить", "outcome": {"message": "Сомнительная находка. Вы летите дальше."}},
            ]
        },
    ),
    (
        "caravan_wreckage",
        "Обломки каравана",
        "Поле обломков после разгрома каравана. Среди обломков может "
        "оставаться что-то ценное — если успеете забрать.",
        "interactive", 2, 3, 6, 5, False,
        {
            "choices": [
                {
                    "key": "1",
                    "text": "Искать среди обломков",
                    "outcome": {
                        "message": "Вы стыкуетесь с крупным фрагментом корпуса.",
                        "search": {"attempts": 3},
                    },
                },
                {"key": "2", "text": "Не рисковать", "outcome": {"message": "Обломки могут быть опасны. Вы уходите."}},
            ]
        },
    ),
    (
        "lost_probe",
        "Пропавший зонд",
        "Синод Эонов теряет научный зонд в поясе обломков. Официальный "
        "запрос о помощи транслируется на всех частотах.",
        "interactive", 2, 1, 4, 4, False,
        {
            "choices": [
                {
                    "key": "1",
                    "text": "Помочь с поисками",
                    "outcome": {
                        "message": "Вы выходите на поисковый курс по последним данным зонда.",
                        "search": {"attempts": 2, "reputation": {"lumen": 150}},
                    },
                },
                {"key": "2", "text": "Отказаться", "outcome": {"message": "Не ваше дело. Синод найдёт других."}},
            ]
        },
    ),
    (
        "captains_bet",
        "Пари капитана",
        "Встречный капитан предлагает пари: кто первым достигнет "
        "ближайшей навигационной точки. Ставка — 100 квантов.",
        "interactive", 1, 1, 3, 4, False,
        {
            "choices": [
                {
                    "key": "1",
                    "text": "Принять пари (100 квантов)",
                    "variants": [
                        {
                            "chance": 0.5,
                            "polarity": "positive",
                            "message": "Ваши двигатели рвутся вперёд — вы первыми пересекаете точку!",
                            "quant": 200,
                        },
                        {
                            "chance": 0.5,
                            "polarity": "negative",
                            "message": "Встречный корабль оказывается быстрее. Ставка уходит ему.",
                            "quant": -100,
                        },
                    ],
                },
                {"key": "2", "text": "Отказаться", "outcome": {"message": "Гонки — не ваше. Капитан пожимает плечами."}},
            ]
        },
    ),
    (
        "hitchhiker",
        "Попутчик",
        "На станции к вам подходит пассажир и просит подбросить до ближайшего сектора.",
        "automatic", 1, 1, 3, 5, True,
        {
            "variants": [
                {
                    "chance": 0.35,
                    "polarity": "positive",
                    "message": "Пассажир щедро оплачивает проезд и благодарит за скорость.",
                    "quant": 150,
                },
                {
                    "chance": 0.25,
                    "polarity": "negative",
                    "message": "Попутчик оказывается вором: сходя на станции, он обчищает ваш кошелёк.",
                    "quant": -100,
                },
                {
                    "chance": 0.40,
                    "polarity": "neutral",
                    "message": "Обычный попутчик. Молча доехал, скромно оплатил проезд.",
                    "quant": 60,
                },
            ]
        },
    ),
    (
        "customs_inspection",
        "Инспекция",
        "Патрульный катер Конкордата выходит на связь: плановый досмотр "
        "грузов и документов.",
        "interactive", 1, 2, 5, 4, False,
        {
            "choices": [
                {
                    "key": "1",
                    "text": "Разрешить досмотр",
                    "variants": [
                        {
                            "chance": 0.7,
                            "polarity": "positive",
                            "message": "Досмотр чист. Инспектор вежливо благодарит за содействие.",
                            "reputation": {"helion": 100},
                        },
                        {
                            "chance": 0.3,
                            "polarity": "negative",
                            "message": "Инспектор находит незадекларированный груз и штрафует вас.",
                            "quant": -150,
                        },
                    ],
                },
                {
                    "key": "2",
                    "text": "Отказаться",
                    "outcome": {
                        "message": "Отказ от досмотра фиксируется. Конкордат запомнит это.",
                        "reputation": {"helion": -150},
                    },
                },
            ]
        },
    ),
    (
        "gravity_anomaly",
        "Гравитационная аномалия",
        "Незарегистрированная аномалия искривляет курс и тянет корабль внутрь.",
        "automatic", 1, 4, 7, 5, True,
        {
            "variants": [
                {
                    "chance": 0.5,
                    "polarity": "neutral",
                    "message": "Вы сбрасываете балластное топливо и вырываетесь из притяжения.",
                    "fuel": -8,
                },
                {
                    "chance": 0.5,
                    "polarity": "negative",
                    "message": "Корабль проходит сквозь сдвиг гравитации — корпус трещит по швам.",
                    "hull_damage": 14,
                },
            ]
        },
    ),
    (
        "micrometeor_stream",
        "Микрометеоритный поток",
        "Скопление микрометеоритов пересекает курс. Щиты напрягаются.",
        "automatic", 1, 3, 6, 6, True,
        {
            "variants": [
                {
                    "chance": 0.55,
                    "polarity": "negative",
                    "message": "Поток бьёт по корпусу, оставляя выбоины.",
                    "hull_damage": 8,
                },
                {
                    "chance": 0.45,
                    "polarity": "positive",
                    "message": "Щиты держатся. Вы проходите поток без повреждений.",
                },
            ]
        },
    ),
)


def _insert(events: tuple[tuple[object, ...], ...]) -> None:
    for code, name, description, kind, fuel, dmin, dmax, weight, can_refuse, script in events:
        op.execute(
            sa.text(
                "INSERT INTO event_templates (id, code, name, description, kind, fuel_cost, "
                "danger_min, danger_max, conditions, script, is_unique_per_expedition, "
                "can_refuse, status) VALUES (gen_random_uuid(), :code, :name, :description, "
                ":kind, :fuel, :dmin, :dmax, CAST('{}' AS jsonb), CAST(:script AS jsonb), "
                "false, :can_refuse, 'published') ON CONFLICT (code) DO NOTHING"
            ).bindparams(
                code=code, name=name, description=description, kind=kind,
                fuel=fuel, dmin=dmin, dmax=dmax,
                can_refuse=can_refuse,
                script=json.dumps(script, ensure_ascii=False),
            )
        )
        op.execute(
            sa.text(
                "INSERT INTO event_table_entries (table_id, event_template_id, weight) "
                "SELECT t.id, e.id, :weight FROM event_tables t, event_templates e "
                "WHERE t.code = 'standard' AND e.code = :code ON CONFLICT DO NOTHING"
            ).bindparams(weight=weight, code=code)
        )


def upgrade() -> None:
    _insert(EVENTS)


def downgrade() -> None:
    codes = ", ".join(f"'{e[0]}'" for e in EVENTS)
    op.execute(
        sa.text(
            "DELETE FROM event_table_entries WHERE event_template_id IN "
            f"(SELECT id FROM event_templates WHERE code IN ({codes}))"
        )
    )
    op.execute(sa.text(f"DELETE FROM event_templates WHERE code IN ({codes})"))
