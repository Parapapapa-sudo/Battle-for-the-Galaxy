"""Достижения (ТЗ): звания за вехи; проверка по игровым событиям через track().

Метрики — COUNT-запросы по существующим таблицам (без отдельных счётчиков);
проверяются только метрики, релевантные событию. Награда — титул
(character_titles, переживает смену фракции) + уведомление в чат.
"""
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import stores
from app.models_game import (
    AuctionLot,
    Battle,
    Character,
    CharacterQuest,
    CharacterTitle,
    CraftJob,
    EnemyTemplate,
    Expedition,
    RecipeTemplate,
)

ACHIEVEMENTS: list[dict[str, Any]] = [
    {"code": "first_blood", "name": "Первая кровь", "metric": "battles_won", "threshold": 1,
     "description": "Одержите первую победу в бою."},
    {"code": "hunter_10", "name": "Охотник", "metric": "battles_won", "threshold": 10,
     "description": "Одержите 10 побед в боях."},
    {"code": "hunter_100", "name": "Истребитель", "metric": "battles_won", "threshold": 100,
     "description": "Одержите 100 побед в боях."},
    {"code": "boss_slayer", "name": "Гроза флагманов", "metric": "bosses_won", "threshold": 1,
     "description": "Победите противника класса «босс»."},
    {"code": "explorer_10", "name": "Следопыт", "metric": "expeditions", "threshold": 10,
     "description": "Отправьтесь в 10 экспедиций."},
    {"code": "engineer", "name": "Инженер", "metric": "modules_crafted", "threshold": 1,
     "description": "Скрафтите свой первый модуль."},
    {"code": "foreman_25", "name": "Мастер верфи", "metric": "crafts_done", "threshold": 25,
     "description": "Завершите 25 заказов крафта."},
    {"code": "trader_10", "name": "Делец", "metric": "lots_sold", "threshold": 10,
     "description": "Продайте 10 лотов на аукционе."},
    {"code": "veteran", "name": "Ветеран кампании", "metric": "quests_done", "threshold": 4,
     "description": "Завершите цепочку обучающих заданий."},
    {"code": "duelist", "name": "Дуэлянт", "metric": "pvp_wins", "threshold": 1,
     "description": "Одержите первую победу в PvP-перехвате."},
    {"code": "terror_10", "name": "Террор сектора", "metric": "pvp_wins", "threshold": 10,
     "description": "Одержите 10 побед в PvP-перехватах."},
    {"code": "terror_50", "name": "Легенда перехватов", "metric": "pvp_wins", "threshold": 50,
     "description": "Одержите 50 побед в PvP-перехватах."},
]

# событие track() → метрики, которые могло изменить (лишних COUNT-запросов нет)
_EVENT_METRICS: dict[str, set[str]] = {
    "battle_won": {"battles_won", "bosses_won"},
    "expedition_start": {"expeditions"},
    "crafted": {"crafts_done", "modules_crafted"},
    "market_sale": {"lots_sold"},
    "quest_completed": {"quests_done"},
    "pvp_won": {"pvp_wins"},
}

BY_CODE = {a["code"]: a for a in ACHIEVEMENTS}


async def _metric(session: AsyncSession, character: Character, metric: str) -> int:
    cid = character.id
    if metric == "battles_won":
        return int(await session.scalar(
            sa.select(sa.func.count()).select_from(Battle).where(
                Battle.character_id == cid, Battle.status == "won"
            )
        ) or 0)
    if metric == "bosses_won":
        return int(await session.scalar(
            sa.select(sa.func.count()).select_from(Battle)
            .join(EnemyTemplate, EnemyTemplate.id == Battle.enemy_template_id)
            .where(Battle.character_id == cid, Battle.status == "won",
                   EnemyTemplate.category == "boss")
        ) or 0)
    if metric == "expeditions":
        return int(await session.scalar(
            sa.select(sa.func.count()).select_from(Expedition).where(
                Expedition.character_id == cid
            )
        ) or 0)
    if metric == "crafts_done":
        return int(await session.scalar(
            sa.select(sa.func.count()).select_from(CraftJob).where(
                CraftJob.character_id == cid, CraftJob.status == "done"
            )
        ) or 0)
    if metric == "modules_crafted":
        return int(await session.scalar(
            sa.select(sa.func.count()).select_from(CraftJob)
            .join(RecipeTemplate, RecipeTemplate.id == CraftJob.recipe_id)
            .where(CraftJob.character_id == cid, CraftJob.status == "done",
                   RecipeTemplate.result_module_code.is_not(None))
        ) or 0)
    if metric == "lots_sold":
        return int(await session.scalar(
            sa.select(sa.func.count()).select_from(AuctionLot).where(
                AuctionLot.seller_id == cid, AuctionLot.sold_qty > 0
            )
        ) or 0)
    if metric == "pvp_wins":
        return int(character.pvp_wins)
    if metric == "quests_done":
        return int(await session.scalar(
            sa.select(sa.func.count()).select_from(CharacterQuest).where(
                CharacterQuest.character_id == cid, CharacterQuest.status == "completed"
            )
        ) or 0)
    return 0


async def check(session: AsyncSession, character: Character, event_type: str) -> None:
    """Проверка достижений по событию: выдача титула + уведомление (ТЗ)."""
    metrics = _EVENT_METRICS.get(event_type)
    if not metrics:
        return
    owned = set(
        (
            await session.scalars(
                sa.select(CharacterTitle.title_code).where(
                    CharacterTitle.character_id == character.id
                )
            )
        ).all()
    )
    cache: dict[str, int] = {}
    for achievement in ACHIEVEMENTS:
        if achievement["metric"] not in metrics or achievement["code"] in owned:
            continue
        metric = achievement["metric"]
        if metric not in cache:
            cache[metric] = await _metric(session, character, metric)
        if cache[metric] >= int(achievement["threshold"]):
            session.add(
                CharacterTitle(character_id=character.id, title_code=achievement["code"])
            )
            await stores.add_outbox(
                session,
                character_id=character.id,
                text=f"🏅 Достижение «{achievement['name']}»!\n{achievement['description']}",
            )
    await session.flush()


def describe(code: str) -> dict[str, str]:
    """Имя/описание достижения по коду (для журнала)."""
    achievement = BY_CODE.get(code)
    if achievement is None:
        return {"code": code, "name": code, "description": ""}
    return {
        "code": code,
        "name": achievement["name"],
        "description": achievement["description"],
    }
