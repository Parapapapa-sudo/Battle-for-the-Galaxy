"""Ремонт корабля в космопорту: только ремкомплект (ТЗ).

Поломки НЕ снимаются за кванты — ремкомплект единственный способ (крафт,
магазин, подработка в Штабе). Нано-боты лечат только текущую прочность в бою.
Ремонт возможен только в порту — в экспедиции работает «Залатать».
"""
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app import characters, stores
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


async def needs_repair(session: AsyncSession, character: Character) -> bool:
    """Есть ли что ремонтировать (поломки или потерянная прочность)."""
    ship = await session.get(Ship, character.id)
    if ship is None:
        return False
    return ship.malfunctions > 0 or ship.current_hull < await _cap(session, character)


async def repair_ship(
    session: AsyncSession, character: Character, method: str
) -> dict[str, Any]:
    """Ремонт ремкомплектом: снимает одну поломку и чинит корпус до максимума.

    Ремонта за кванты нет (ТЗ): поломки снимаются только ремкомплектами.
    """
    if method != "kit":
        raise DomainError(
            "bad_method",
            "Ремонт доступен только ремкомплектом. Ремкомплекты: крафт в Мастерской, "
            "магазин, подработка в Штабе.",
        )
    ship = await _ship(session, character)
    if ship.status != "dock":
        raise DomainError(
            "repair_not_port", "Ремонт доступен только в космопорту — вернитесь из экспедиции."
        )
    if not await needs_repair(session, character):
        raise DomainError("hull_full", "Корабль в полном порядке — ремонт не нужен.")

    removed = 0
    # дебаф космоугрозы (0093): ремонт дороже — расходуется ceil(mult) комплектов
    import math

    from app import cosmic_threat

    kits_needed = max(
        1, math.ceil(await cosmic_threat.threat_debuff_mult(session, character, "repair"))
    )
    removed = await characters.remove_items(session, character, code="repair_kit", qty=kits_needed)
    if removed < kits_needed:
        raise DomainError(
            "no_repair_kit",
            f"В инвентаре нет ремкомплектов (нужно {kits_needed}). Его можно создать "
            "в Мастерской, купить в магазине или получить за подработку в Штабе.",
        )
    # один комплект чинит НЕСКОЛЬКО поломок (repair.kit_fix_count): поломки —
    # осознанная дилемма игрока, а не рутина «починил-после-каждого-боя».
    fixes = int(await stores.get_param(session, "repair.kit_fix_count", 3))
    before = int(ship.malfunctions)
    ship.malfunctions = max(0, before - fixes)
    cap = await _cap(session, character)
    ship.current_hull = cap
    await session.flush()
    return {
        "method": "kit",
        "hull": ship.current_hull,
        "max_hull": cap,
        "malfunctions": ship.malfunctions,
        "fixed": before - int(ship.malfunctions),
        "price": 0,
    }

