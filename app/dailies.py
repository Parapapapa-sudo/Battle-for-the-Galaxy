"""Ежедневные задания (ТЗ): 3 случайных из пула на день, авто-награда за выполнение.

Состояние — characters.daily_state (JSONB): {"date": "YYYY-MM-DD", "quests":
[{"code", "progress", "done"}]}. Набор детерминирован от (персонаж, дата) —
в течение дня не меняется; прогресс идёт через единый track().
"""
import random
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app import economy, stores
from app.models_game import Character

POOL: list[dict[str, Any]] = [
    {"code": "d_battles3", "name": "Победить в 3 боях", "event": "battle_won",
     "count": 3, "reward_quant": 150},
    {"code": "d_events5", "name": "Разрешить 5 событий экспедиции", "event": "event_resolved",
     "count": 5, "reward_quant": 150},
    {"code": "d_craft3", "name": "Завершить 3 крафта", "event": "crafted",
     "count": 3, "reward_quant": 150},
    {"code": "d_expeditions2", "name": "Отправиться в 2 экспедиции", "event": "expedition_start",
     "count": 2, "reward_quant": 100},
    {"code": "d_market1", "name": "Продать что-нибудь на аукционе", "event": "market_sale",
     "count": 1, "reward_quant": 100},
    {"code": "d_patch1", "name": "Использовать «Залатать» в экспедиции", "event": "patch_used",
     "count": 1, "reward_quant": 75},
    # --- боевой и фракционный блок (бета: разнообразие ежедневных целей) ---
    {"code": "d_pvp2", "name": "Победить в 2 PvP-боях", "event": "pvp_won",
     "count": 2, "reward_quant": 200},
    {"code": "d_elite1", "name": "Победить элитного врага или босса", "event": "battle_won",
     "match": {"category": ["elite", "boss"]}, "count": 1, "reward_quant": 200},
    {"code": "d_modules1", "name": "Вложить ядра в прокачку модуля", "event": "module_upgraded",
     "count": 1, "reward_quant": 150},
    {"code": "d_wardonate1", "name": "Сдать ресурсы фракции (война)", "event": "war_donate",
     "count": 1, "reward_quant": 150},
    {"code": "d_sidejob1", "name": "Отработать смену в Штабе", "event": "sidejob_done",
     "count": 1, "reward_quant": 100},
]

BY_CODE = {q["code"]: q for q in POOL}
DAILY_COUNT = 4


def _matches(template: dict[str, Any], data: dict[str, Any]) -> bool:
    """Фильтр pool.match: значение payload должно совпадать или входить в список."""
    for key, expected in (template.get("match") or {}).items():
        actual = data.get(key)
        if isinstance(expected, list):
            if actual not in expected:
                return False
        elif actual != expected:
            return False
    return True


def _today() -> str:
    return datetime.now(UTC).date().isoformat()


async def ensure_today(session: AsyncSession, character: Character) -> dict[str, Any]:
    """Состояние дня: при смене даты — новая тройка заданий (детерминированно)."""
    state = dict(character.daily_state or {})
    today = _today()
    if state.get("date") == today and state.get("quests"):
        return state
    rng = random.Random(f"{character.id}:{today}")
    picked = rng.sample(POOL, k=min(DAILY_COUNT, len(POOL)))
    state = {
        "date": today,
        "quests": [{"code": q["code"], "progress": 0, "done": False} for q in picked],
    }
    character.daily_state = state
    await session.flush()
    from app import mutators

    await mutators.notify_if_new_week(session, character)
    return dict(character.daily_state or state)


async def track_event(
    session: AsyncSession, character: Character, event_type: str,
    data: dict[str, Any] | None = None,
) -> None:
    """Прогресс ежедневок по событию; выполнение — авто-награда + уведомление.

    День активируется просмотром журнала/команды quests (describe_dailies):
    без активации прогресс не пишется. Шаблоны с match фильтруют payload
    (например, элитные враги: {"category": ["elite", "boss"]}).
    """
    data = data or {}
    state = dict(character.daily_state or {})
    if state.get("date") != _today() or not state.get("quests"):
        return
    changed = False
    quests = [dict(q) for q in state["quests"]]
    for i, entry in enumerate(quests):
        if entry["done"]:
            continue
        template = BY_CODE.get(str(entry["code"]))
        if template is None or template["event"] != event_type:
            continue
        if not _matches(template, data):
            continue
        entry["progress"] = int(entry["progress"]) + 1
        changed = True
        if entry["progress"] >= int(template["count"]):
            entry["done"] = True
            await economy.credit(
                session, character, economy.QUANT, int(template["reward_quant"]),
                reason="daily_quest", ref_id=str(template["code"]),
            )
            await stores.add_outbox(
                session,
                character_id=character.id,
                text=(
                    f"📅 Ежедневное задание выполнено: «{template['name']}»!\n"
                    f"Награда: +{template['reward_quant']} квантов."
                ),
            )
        quests[i] = entry
    if changed:
        character.daily_state = {**state, "quests": quests}
        await session.flush()


async def describe_dailies(session: AsyncSession, character: Character) -> list[dict[str, Any]]:
    """Список ежедневок с прогрессом (журнал мини-аппа и бот)."""
    state = await ensure_today(session, character)
    out = []
    for entry in state["quests"]:
        template = BY_CODE.get(str(entry["code"]))
        if template is None:
            continue
        out.append(
            {
                "code": template["code"],
                "name": template["name"],
                "progress": min(int(entry["progress"]), int(template["count"])),
                "count": int(template["count"]),
                "done": bool(entry["done"]),
                "reward_quant": int(template["reward_quant"]),
            }
        )
    return out
