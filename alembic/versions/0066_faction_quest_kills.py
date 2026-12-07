"""Квесты нейтральных фракций: победить N кораблей другой нейтральной фракции."""
import json

import sqlalchemy as sa

from alembic import op

revision = "0066"
down_revision = "0065"
branch_labels = None
depends_on = None

# (код, название, описание, цель)
QUESTS = (
    (
        "faction_quest_pirates",
        "Счёт с Гелиосом",
        "Пираты платят за головы карателей: победите 3 корабля Гелиоса.",
        {"type": "battle_won", "count": 3, "faction": "helios"},
    ),
    (
        "faction_quest_helios",
        "Испытание Гелиоса",
        "Гелиос проверяет новичков делом: победите 3 пиратских корабля.",
        {"type": "battle_won", "count": 3, "faction": "pirates"},
    ),
    (
        "faction_quest_dark_cartel",
        "Услуга Тёмного картеля",
        "Картель ценит деловых: победите 3 корабля Хранителей завесы.",
        {"type": "battle_won", "count": 3, "faction": "veil_keepers"},
    ),
    (
        "faction_quest_veil_keepers",
        "Служба Хранителей завесы",
        "Хранители просит зачистить следы: победите 3 корабля Красного синдиката.",
        {"type": "battle_won", "count": 3, "faction": "red_syndicate"},
    ),
    (
        "faction_quest_red_syndicate",
        "Контракт Красного синдиката",
        "Синдикат платит за результат: победите 3 корабля Тёмного картеля.",
        {"type": "battle_won", "count": 3, "faction": "dark_cartel"},
    ),
)

OLD_QUESTS = (
    (
        "faction_quest_pirates",
        "Уважение Пепельного Предела",
        "Пираты готовы считаться с вами: докажите силу — победите 2 противников.",
        {"type": "battle_won", "count": 2},
    ),
    (
        "faction_quest_helios",
        "Испытание Гелиоса",
        "Гелиос проверяет новичков делом: разберитесь с 5 событиями экспедиций.",
        {"type": "event_resolved", "count": 5},
    ),
    (
        "faction_quest_dark_cartel",
        "Услуга Тёмного картеля",
        "Картель ценит деловых: разберитесь с 5 событиями экспедиций.",
        {"type": "event_resolved", "count": 5},
    ),
    (
        "faction_quest_veil_keepers",
        "Служба Хранителей завесы",
        "Хранители ищут союзников: разберитесь с 5 событиями экспедиций.",
        {"type": "event_resolved", "count": 5},
    ),
    (
        "faction_quest_red_syndicate",
        "Контракт Красного синдиката",
        "Синдикат платит за результат: победите 2 противников.",
        {"type": "battle_won", "count": 2},
    ),
)


def _apply(rows: tuple[tuple[str, str, str, dict[str, object]], ...]) -> None:
    for code, name, description, objective in rows:
        op.execute(
            sa.text(
                "UPDATE quest_templates SET name = :name, description = :description, "
                "objectives = CAST(:objectives AS jsonb) WHERE code = :code"
            ).bindparams(
                name=name,
                description=description,
                objectives=json.dumps([objective], ensure_ascii=False),
                code=code,
            )
        )


def upgrade() -> None:
    _apply(QUESTS)


def downgrade() -> None:
    _apply(OLD_QUESTS)
