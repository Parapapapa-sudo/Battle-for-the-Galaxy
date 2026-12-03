"""Ремонт корабля в космопорту: ремкомплект или кванты.

ТЗ: ремкомплект устраняет поломку и возвращает максимальную прочность;
нанопластырь (боевой расходник) лечит только текущую прочность в бою и
максимум не поднимает. Ремонт возможен только в порту — в экспедиции
работает «Залатать» (временный ремонт без снятия поломок).
"""
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app import characters, economy, stores
from app.models_game import Character, Ship
from core.errors import DomainError


async def _cap(session: AsyncSession, character: Character) -> int:
    """Эффективный максимум прочности: корпус + модули, с учётом травм (ТЗ)."""
    from app.modules import effective_max_hull

    return await effective_max_hull(session, character)


async def _ship(session: AsyncSession, character: Character) -> Ship:
    ship = await session.get(Ship, character.id)
    if ship is None:
        raise DomainError("no_ship", "Корабль не найден.")
    return ship


def quote(ship: Ship, *, cap: int, per_hull: int, per_malfunction: int) -> int:
    """Стоимость ремонта за кванты: недостающая прочность + поломки."""
    missing = max(0, cap - ship.current_hull)
    return missing * per_hull + ship.malfunctions * per_malfunction


async def needs_repair(session: AsyncSession, character: Character) -> bool:
    """Есть ли что ремонтировать (поломки или потерянная прочность)."""
    ship = await session.get(Ship, character.id)
    if ship is None:
        return False
    return ship.malfunctions > 0 or ship.current_hull < await _cap(session, character)


async def repair_ship(
    session: AsyncSession, character: Character, method: str
) -> dict[str, Any]:
    """Ремонт: method = kit (ремкомплект) | quant (кванты).

    Ремкомплект снимает одну поломку и восстанавливает прочность до нового
    максимума; квантовый ремонт в доке убирает все поломки и чинит корпус
    полностью за плату по config repair.*.
    """
    if method not in ("kit", "quant"):
        raise DomainError("bad_method", "Ремонт: kit (ремкомплект) или quant (кванты).")
    ship = await _ship(session, character)
    if ship.status != "dock":
        raise DomainError(
            "repair_not_port", "Ремонт доступен только в космопорту — вернитесь из экспедиции."
        )
    if not await needs_repair(session, character):
        raise DomainError("hull_full", "Корабль в полном порядке — ремонт не нужен.")

    if method == "kit":
        removed = await characters.remove_items(session, character, code="repair_kit", qty=1)
        if removed == 0:
            raise DomainError(
                "no_repair_kit",
                "В инвентаре нет ремкомплекта. Его можно создать в Мастерской или купить у торговца.",
            )
        ship.malfunctions = max(0, ship.malfunctions - 1)
        cap = await _cap(session, character)
        ship.current_hull = cap
        await session.flush()
        return {
            "method": "kit",
            "hull": ship.current_hull,
            "max_hull": cap,
            "malfunctions": ship.malfunctions,
            "price": 0,
        }

    per_hull = int(await stores.get_param(session, "repair.quant_per_hull", 4))
    per_malfunction = int(await stores.get_param(session, "repair.quant_per_malfunction", 150))
    cap = await _cap(session, character)
    price = quote(ship, cap=cap, per_hull=per_hull, per_malfunction=per_malfunction)
    wallet = await economy.get_wallet(session, character.id, economy.QUANT)
    if wallet.balance < price:
        raise DomainError(
            "insufficient_funds",
            f"Не хватает квантов на ремонт: нужно {price}, есть {wallet.balance}.",
            details={"price": price, "balance": wallet.balance},
        )
    await economy.debit(session, character, economy.QUANT, price, reason="ship_repair")
    ship.malfunctions = 0
    cap = await _cap(session, character)
    ship.current_hull = cap
    await session.flush()
    return {
        "method": "quant",
        "hull": ship.current_hull,
        "max_hull": cap,
        "malfunctions": 0,
        "price": price,
    }