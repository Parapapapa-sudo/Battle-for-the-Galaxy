"""«Разведка сектора» (0090): еженедельные личные цели с вехами наград.

Каждый понедельник — 3 случайные цели из пула (детерминировано от персонажа
и недели). Прогресс идёт через общий track(). Вехи: 1 цель — кванты,
2 — ядра, 3 — Эоны. Даёт «длинную палку» между понедельниками и заставляет
трогать разные системы игры.
"""
import random
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app import characters, economy, stores
from app.models_game import Character
from app.mutators import current_week

POOL: list[dict[str, Any]] = [
    {"code": "wg_battles5", "text": "Победить в 5 боях", "event": "battle_won", "count": 5},
    {"code": "wg_events10", "text": "Разрешить 10 событий экспедиции", "event": "event_resolved", "count": 10},
    {"code": "wg_arena3", "text": "Победить живых игроков в PvP 3 раза", "event": "pvp_won", "count": 3},
    {"code": "wg_donate2", "text": "Сдать припасы на войне 2 раза", "event": "war_donate", "count": 2},
    {"code": "wg_boss2", "text": "Сразиться с боссом фракции 2 раза", "event": "boss_fight", "count": 2},
    {"code": "wg_craft5", "text": "Завершить 5 крафтов", "event": "crafted", "count": 5},
    {"code": "wg_elite2", "text": "Победить элитного врага или босса 2 раза",
     "event": "elite_boss", "count": 2},
]

BY_CODE = {g["code"]: g for g in POOL}
GOAL_COUNT = 3


async def ensure_week(session: AsyncSession, character: Character) -> dict[str, Any]:
    """Состояние недели: новая тройка целей по понедельникам (детерминировано)."""
    state = dict(character.weekly or {})
    week = current_week()
    if state.get("week") == week and state.get("goals"):
        return state
    rng = random.Random(f"weekly:{character.id}:{week}")
    picked = rng.sample(POOL, k=GOAL_COUNT)
    state = {
        "week": week,
        "goals": [{"code": g["code"], "progress": 0, "done": False} for g in picked],
        "claimed": [],
    }
    character.weekly = state
    await session.flush()
    return state


async def track_event(
    session: AsyncSession, character: Character, event_type: str, data: dict[str, Any]
) -> None:
    """Прогресс целей; выполнение цели — уведомление, веха — награда."""
    if str(await stores.get_param(session, "weekly_goals.enabled", "true")).lower() != "true":
        return
    state = await ensure_week(session, character)
    changed = False
    rewards: list[str] = []
    goals = [dict(g) for g in state["goals"]]
    for i, entry in enumerate(goals):
        template = BY_CODE.get(str(entry["code"]))
        if template is None or entry["done"]:
            continue
        hit = False
        if template["event"] == event_type:
            hit = True
        elif template["event"] == "elite_boss" and event_type == "battle_won":
            hit = str(data.get("category")) in ("elite", "boss")
        if not hit:
            continue
        entry["progress"] = int(entry["progress"]) + 1
        changed = True
        if entry["progress"] >= int(template["count"]):
            entry["done"] = True
            await stores.add_outbox(
                session,
                character_id=character.id,
                text=f"🧭 Цель разведки выполнена: «{template['text']}»!",
            )
        goals[i] = entry
    if not changed:
        return
    state["goals"] = goals
    done_count = sum(1 for g in goals if g["done"])
    claimed = list(state.get("claimed") or [])
    # вехи: 1 — кванты, 2 — ядра, 3 — Эоны
    milestone_rewards = {
        1: ("quant", int(await stores.get_param(session, "weekly_goals.reward_quant", 150))),
        2: ("module_core", int(await stores.get_param(session, "weekly_goals.reward_cores", 3))),
        3: ("eons", int(await stores.get_param(session, "weekly_goals.reward_eons", 5))),
    }
    for milestone in sorted(milestone_rewards):
        if done_count >= milestone and milestone not in claimed:
            claimed.append(milestone)
            kind, amount = milestone_rewards[milestone]
            if kind == "quant":
                await economy.credit(session, character, economy.QUANT, amount, reason="weekly_goal")
                rewards.append(f"🪙 +{amount} квантов")
            elif kind == "eons":
                await economy.credit(session, character, economy.EON, amount, reason="weekly_goal")
                rewards.append(f"💎 +{amount} Эонов")
            else:
                await characters.grant_items(
                    session, character, code="module_core", qty=amount, allow_loss=True
                )
                rewards.append(f"🔧 {amount}× Модульное ядро")
    state["claimed"] = claimed
    character.weekly = state
    await session.flush()
    for line in rewards:
        await stores.add_outbox(
            session, character_id=character.id,
            text=f"🧭 Веха разведки недели: {line}!",
        )


async def describe_data(session: AsyncSession, character: Character) -> dict[str, Any]:
    """Структура целей недели и вех для мини-аппа."""
    state = await ensure_week(session, character)
    goals = []
    for entry in state["goals"]:
        template = BY_CODE[str(entry["code"])]
        count = int(template["count"])
        goals.append({
            "text": template["text"],
            "progress": min(int(entry["progress"]), count),
            "count": count,
            "done": bool(entry["done"]),
        })
    return {"week": state["week"], "goals": goals, "claimed": list(state.get("claimed") or [])}


async def describe(session: AsyncSession, character: Character) -> str:
    data = await describe_data(session, character)
    lines = [f"🧭 Разведка недели ({data['week']}):"]
    for g in data["goals"]:
        mark = "✅" if g["done"] else f"{g['progress']}/{g['count']}"
        lines.append(f"— {g['text']}: {mark}")
    claimed = set(data["claimed"])
    lines.append(
        "Вехи: "
        + " ".join(
            f"{n}{'✅' if n in claimed else '⬜'}" for n in (1, 2, 3)
        )
        + " (кванты / ядра / Эоны)"
    )
    return "\n".join(lines)
