"""Постоянные перки за Эоны (0084): уровни, растущая цена, эффекты.

Принцип: перки работают на время/комфорт, не на боевую мощь и не на
инфляцию квантов. Цена растёт экспоненциально — ранние уровни доступны
фармом через рынок Эонов, поздние — роскошь. Капы уровней страхуют баланс.
"""
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app import economy, stores
from app.models_game import Character
from core.errors import DomainError

PERKS: dict[str, dict[str, Any]] = {
    "optimizer": {
        "name": "Оптимизатор производства",
        "description": "Время крафта −1% за уровень (мультипликативно, минимум 60 с).",
        "max_level": 40,
    },
    "engineer": {
        "name": "Инженерная интуиция",
        "description": "+1% возврата материалов при отмене крафта за уровень.",
        "max_level": 10,
    },
    "scavenger": {
        "name": "Сборщик",
        "description": "+0.5% к шансу боевого дропа за уровень.",
        "max_level": 15,
    },
    "reservist": {
        "name": "Резервист",
        "description": "Кулдаун заправки −3% за уровень (мультипликативно).",
        "max_level": 10,
    },
}


def level(character: Character, code: str) -> int:
    return int((character.perks or {}).get(code, 0))


async def price(session: AsyncSession, character: Character, code: str) -> int:
    """Цена следующего уровня: база × рост^текущий уровень."""
    base = int(await stores.get_param(session, "perk.base_price", 10))
    growth = float(await stores.get_param(session, "perk.price_growth", 1.5))
    return max(1, int(round(base * growth ** level(character, code))))


async def buy(session: AsyncSession, character: Character, code: str) -> dict[str, Any]:
    spec = PERKS.get(code)
    if spec is None:
        raise DomainError("unknown_perk", f"Неизвестный перк: {code}. Список: «перки».")
    current = level(character, code)
    if current >= int(spec["max_level"]):
        raise DomainError("perk_max", f"«{spec['name']}» прокачан до максимума.")
    cost = await price(session, character, code)
    wallet = await economy.get_wallet(session, character.id, economy.EON)
    if wallet.balance < cost:
        raise DomainError(
            "not_enough_eons", f"Нужно {cost} Эонов, есть {wallet.balance}. "
            "Эоны: покупка или обмен квантов на рынке."
        )
    await economy.debit(session, character, economy.EON, cost, reason="perk_purchase")
    character.perks = {**(character.perks or {}), code: current + 1}
    await session.flush()
    return {"perk": spec["name"], "level": current + 1, "cost": cost}


async def describe_all(session: AsyncSession, character: Character) -> str:
    lines = ["⚙️ Постоянные перки (покупаются за Эоны, действуют навсегда):"]
    for code, spec in PERKS.items():
        lvl = level(character, code)
        if lvl >= int(spec["max_level"]):
            price_txt = "МАКС"
        else:
            price_txt = f"{await price(session, character, code)} 💎"
        lines.append(
            f"— {spec['name']} {lvl}/{spec['max_level']} · {spec['description']} · {price_txt}"
        )
    lines.append("Купить: «перк код» (коды: optimizer, engineer, scavenger, reservist).")
    lines.append("Эоны покупаются или меняются на кванты на рынке.")
    return "\n".join(lines)


# --- эффекты ---------------------------------------------------------------------


def craft_duration_mult(character: Character) -> float:
    return 0.99 ** level(character, "optimizer")


def craft_min_sec() -> int:
    return 60


def cancel_return_add(character: Character) -> int:
    return level(character, "engineer")


def loot_mult_bonus(character: Character) -> float:
    return 1.0 + 0.005 * level(character, "scavenger")


def refuel_cooldown_mult(character: Character) -> float:
    return 0.97 ** level(character, "reservist")
