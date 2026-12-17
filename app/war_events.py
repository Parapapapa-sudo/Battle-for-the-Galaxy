"""Ивенты цикла войны фракций (ТЗ: docs/04-faction-war.md).

Динамические инъекции в arrive_event (как нейтральные события):
- «Провокация» (стадия напряжения): вмешательство в стычку на границе
  ухудшает отношения воюющей пары (war.provocation_relation) — приближает войну;
  отойти — без последствий.
- «Флагман противника» (стадия война, 1 раз за цикл на сторону): бой с
  флагманом враждебной фракции (очки war.points_boss + war.points_flagship_kill);
  уйти — без последствий.
"""
import random
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models_game import Character, Expedition, ExpeditionEvent, Faction, FactionWar
from app.neutral_events import _emit


async def offer_provocation(
    session: AsyncSession,
    character: Character,
    expedition: Expedition,
    rng: random.Random,
    war: FactionWar,
) -> ExpeditionEvent | None:
    from app import war as war_app

    name_a, name_b = await war_app._faction_names(session, war)
    snapshot: dict[str, Any] = {
        "code": "war_provocation",
        "name": "Провокация на границе",
        "description": (
            f"Патрули «{name_a}» и «{name_b}» открыли огонь друг по другу у границы "
            "сектора. Вмешательство в стычку обострит напряжение между фракциями."
        ),
        "kind": "interactive",
        "danger_min": 3,
        "danger_max": 5,
        "can_refuse": False,  # есть вариант «Отойти» — decline не нужен
        "script": {
            "choices": [
                {
                    "key": "1",
                    "text": "Вмешаться в стычку",
                    "outcome": {
                        "message": "Ваше вмешательство переросло в перестрелку. "
                        "Провокация не останется без последствий.",
                        "war_provocation": True,
                    },
                },
                {
                    "key": "2",
                    "text": "Отойти",
                    "outcome": {"message": "Вы оставили патрули разбираться самим."},
                },
            ]
        },
    }
    return await _emit(session, character, expedition, snapshot)


async def offer_flagship(
    session: AsyncSession,
    character: Character,
    expedition: Expedition,
    rng: random.Random,
    war: FactionWar,
) -> ExpeditionEvent | None:
    from app import war as war_app

    side = war_app.side_of(war, character.faction_id)
    if side is None:
        return None
    # флагман ПРОТИВНИКА стороны игрока
    enemy_faction_id = war.faction_b_id if side == war_app._SIDE_A else war.faction_a_id
    enemy = await session.get(Faction, enemy_faction_id)
    enemy_name = enemy.name if enemy is not None else "противника"
    snapshot = {
        "code": "war_flagship_battle",
        "name": "Флагман противника",
        "description": (
            f"Сенсоры зафиксировали флагман «{enemy_name}» — командный корабль "
            "враждебной фракции. Уничтожение флагмана станет тяжёлым ударом по "
            "боевому духу противника и принесёт огромный вклад в войну."
        ),
        "kind": "interactive",
        "danger_min": 9,
        "danger_max": 10,
        "can_refuse": False,  # есть вариант «Уйти» — decline не нужен
        "script": {
            "choices": [
                {
                    "key": "1",
                    "text": "Атаковать флагман",
                    "outcome": {
                        "message": "Флагман противника встречает вас залпом всех батарей!",
                        "battle": {"enemies": ["war_flagship"]},
                    },
                },
                {
                    "key": "2",
                    "text": "Уйти с курса",
                    "outcome": {"message": "Вы уходите в тень астероидов. Флагман не заметил вас."},
                },
            ]
        },
    }
    return await _emit(session, character, expedition, snapshot)
