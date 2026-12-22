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
    "broker": {
        "name": "Брокер",
        "description": "−0.5% комиссии аукциона за уровень.",
        "max_level": 10,
    },
    "partner": {
        "name": "Партнёр",
        "description": "+1 активный лот аукциона за уровень.",
        "max_level": 5,
    },
    "junker": {
        "name": "Мусорщик",
        "description": "+1% к бонусному дропу событий за уровень.",
        "max_level": 10,
    },
    "archaeologist": {
        "name": "Археолог",
        "description": "+1% к цене скупщика реликвий за уровень.",
        "max_level": 10,
    },
    "pyrotechnician": {
        "name": "Пиротехник",
        "description": "+1% шанс не потратить тепловую ловушку за уровень.",
        "max_level": 10,
    },
    "geologist": {
        "name": "Геолог",
        "description": "+2% ресурса с жил за уровень.",
        "max_level": 10,
    },
    "gambler": {
        "name": "Казино-инстинкт",
        "description": "+1% к шансу выигрыша в «Удаче» за уровень.",
        "max_level": 10,
    },
    "diplomat": {
        "name": "Дипломат",
        "description": "+1% к положительной репутации из событий за уровень.",
        "max_level": 10,
    },
    "supplier": {
        "name": "Снабженец",
        "description": "+1% очков за сдачу ресурсов на войне за уровень.",
        "max_level": 10,
    },
    "foreman": {
        "name": "Прораб",
        "description": "+1% часов за смену на стройке станции за уровень.",
        "max_level": 5,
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
            f"— «{code}» {spec['name']} {lvl}/{spec['max_level']} · "
            f"{spec['description']} · {price_txt}"
        )
    lines.append("Купить: «перк код» (код — в кавычках у каждого перка).")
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


def auction_commission_mult(character: Character) -> float:
    return max(0.0, 1.0 - 0.005 * level(character, "broker"))


def auction_extra_lots(character: Character) -> int:
    return level(character, "partner")


def event_drop_mult(character: Character) -> float:
    return 1.0 + 0.01 * level(character, "junker")


def relic_price_mult(character: Character) -> float:
    return 1.0 + 0.01 * level(character, "archaeologist")


def decoy_save_chance_pct(character: Character) -> float:
    return 1.0 * level(character, "pyrotechnician")


def vein_qty_mult(character: Character) -> float:
    return 1.0 + 0.02 * level(character, "geologist")


def casino_chance_add_pct(character: Character) -> float:
    return 1.0 * level(character, "gambler")


def rep_positive_mult(character: Character) -> float:
    return 1.0 + 0.01 * level(character, "diplomat")


def donate_points_mult(character: Character) -> float:
    return 1.0 + 0.01 * level(character, "supplier")


def station_hours_mult(character: Character) -> float:
    return 1.0 + 0.01 * level(character, "foreman")
