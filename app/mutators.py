"""Мутаторы недели (0080): глобальные модификаторы мира, меняются по понедельникам.

Принцип анти-рутины: правила недели детерминированы от ISO-недели —
ни заучивать, ни угадать заранее нельзя; каждая неделя играется иначе.
Эффекты — множители на существующие механики (награды, поломки, удача).
"""
import random
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app import stores
from app.models_game import Character

MUTATORS: list[dict[str, Any]] = [
    {
        "code": "pirate_boom",
        "name": "Пиратский бум",
        "description": "Пираты срывают торговлю: награды за победу в бою +50%.",
        "battle_quant_mult": 1.5,
    },
    {
        "code": "ion_storms",
        "name": "Ионные бури",
        "description": "Звёздная активность бьёт по кораблям: поломки чаще на 10%, "
        "но квантовые находки в событиях +30%.",
        "mal_add_pct": 10.0,
        "event_quant_mult": 1.3,
    },
    {
        "code": "trade_wind",
        "name": "Торговый ветер",
        "description": "Оживлённые маршруты: подработка в Штабе платит в полтора раза больше.",
        "sidejob_quant_mult": 1.5,
    },
    {
        "code": "quiet_sector",
        "name": "Тихий сектор",
        "description": "Пустота благословляет странников: квантовые находки −20%, "
        "но удача растёт вдвое чаще.",
        "event_quant_mult": 0.8,
        "luck_gain_mult": 2.0,
    },
]

BY_CODE = {m["code"]: m for m in MUTATORS}


def current_week() -> str:
    iso = datetime.now(UTC).isocalendar()
    return f"{iso[0]}-W{iso[1]:02d}"


async def active(session: AsyncSession) -> dict[str, Any] | None:
    """Активный мутатор недели (или None, если выключены). Детерминирован."""
    if str(await stores.get_param(session, "mutators.enabled", "true")).lower() != "true":
        return None
    rng = random.Random(f"mutators:{current_week()}")
    code = rng.choice([m["code"] for m in MUTATORS])
    return BY_CODE[code]


def mult(mutator: dict[str, Any] | None, key: str, default: float = 1.0) -> float:
    """Множитель эффекта активного мутатора (default — без мутатора)."""
    if not mutator:
        return default
    return float(mutator.get(key, default))


async def describe_line(session: AsyncSession) -> str | None:
    """Строка для статуса/ежедневного сообщения: «Мутатор недели: …»."""
    mut = await active(session)
    if mut is None:
        return None
    return f"🌀 Мутатор недели «{mut['name']}»: {mut['description']}"


async def notify_if_new_week(session: AsyncSession, character: Character) -> None:
    """Раз в неделю (при активации дня) — уведомление об активном мутаторе."""
    state = dict(character.daily_state or {})
    week = current_week()
    if state.get("mut_week") == week:
        return
    line = await describe_line(session)
    character.daily_state = {**state, "mut_week": week}
    await session.flush()
    if line:
        await stores.add_outbox(session, character_id=character.id, text=line)
