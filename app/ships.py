"""Покупка кораблей в магазине (ТЗ).

Все фракционные корабли доступны любому игроку, но каждый требует репутации
с фракцией-производителем (min_reputation шаблона). Покупка заменяет текущий
корабль: корпус/топливо обновляются под новый шаблон, поломки снимаются,
модули и вложенный в них опыт сохраняются (модули не привязаны к корпусу).
"""
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import economy
from app.models_game import Character, Faction, Ship, ShipTemplate
from core.errors import DomainError


async def purchasable_ships(
    session: AsyncSession, character: Character
) -> list[ShipTemplate]:
    """Корабли для витрины магазина (ТЗ заказчика):

    - без требования репутации — всегда видны;
    - своей фракции — всегда видны;
    - нейтральных фракций — только если репутации хватает для покупки;
    - чужих ОСНОВНЫХ фракций — не показываются (корабли врагов скрыты).
    """
    ships = list(
        (
            await session.scalars(
                sa.select(ShipTemplate)
                .where(
                    (ShipTemplate.price_quant > 0) | (ShipTemplate.price_eon > 0)
                )
                .order_by(ShipTemplate.price_quant, ShipTemplate.code)
            )
        ).all()
    )
    visible: list[ShipTemplate] = []
    for template in ships:
        if template.faction_id is None or template.min_reputation <= 0:
            visible.append(template)
            continue
        faction = await session.get(Faction, template.faction_id)
        if faction is None or faction.id == character.faction_id:
            visible.append(template)
            continue
        if faction.kind == "neutral":
            rep = await reputation_with(session, character, faction.id)
            if rep >= template.min_reputation:
                visible.append(template)
        # чужие основные фракции — скрыты
    return visible


async def reputation_with(
    session: AsyncSession, character: Character, faction_id: Any
) -> int:
    from app.models_game import Reputation

    if faction_id is None:
        return 0
    row = await session.get(Reputation, (character.id, faction_id))
    return int(row.value) if row else 0


async def ship_offer(
    session: AsyncSession, character: Character, template: ShipTemplate
) -> dict[str, Any]:
    """Карточка корабля для магазина: статы, цена, гейт репутации (ТЗ)."""
    from app import reputation as reputation_app

    faction = (
        await session.get(Faction, template.faction_id) if template.faction_id else None
    )
    rep = await reputation_with(session, character, template.faction_id)
    current = await session.get(Ship, character.id)
    stats = template.base_stats or {}
    return {
        "code": template.code,
        "name": template.name,
        "description": template.description,
        "faction": faction.name if faction else "?",
        "faction_code": faction.code if faction else None,
        "stats": {
            "max_hull": int(stats.get("max_hull", 100)),
            "fuel_capacity": int(stats.get("fuel_capacity", 100)),
            "attack": int(stats.get("attack", 5)),
            "accuracy": int(stats.get("accuracy", 0)),
            "evasion": int(stats.get("evasion", 0)),
            "crit_chance": int(stats.get("crit_chance", 0)),
            "module_slots": template.module_slots,
        },
        "price_quant": template.price_quant,
        "price_eon": template.price_eon,
        "min_reputation": template.min_reputation,
        "min_reputation_stage": (
            await reputation_app.stage_label(session, template.min_reputation, character.lang)
            if template.min_reputation > 0
            else None
        ),
        "my_reputation": rep,
        "locked": rep < template.min_reputation,
        "owned": current is not None and current.template_id == template.id,
    }


async def buy_ship(session: AsyncSession, character: Character, ship_code: str) -> str:
    """Купить корабль: гейт репутации + цена; заменяет текущий корпус (ТЗ)."""
    from app.expeditions import get_ship

    template = await session.scalar(
        sa.select(ShipTemplate).where(ShipTemplate.code == ship_code)
    )
    if template is None or (template.price_quant <= 0 and template.price_eon <= 0):
        raise DomainError("unknown_ship", f"Корабль «{ship_code}» не продаётся.")
    ship = await get_ship(session, character.id)
    if ship.status != "dock":
        raise DomainError(
            "ship_not_in_port", "Покупка корабля доступна только в космопорту."
        )
    if ship.template_id == template.id:
        raise DomainError("already_owned", "Этот корабль уже у вас.")

    rep = await reputation_with(session, character, template.faction_id)
    if rep < template.min_reputation:
        from app import reputation as reputation_app

        stage = await reputation_app.stage_label(
            session, template.min_reputation, character.lang
        )
        raise DomainError(
            "rep_locked",
            f"Фракция не продаёт вам этот корабль: нужна репутация «{stage}» "
            f"({template.min_reputation}), у вас {rep}.",
        )
    if template.price_quant > 0:
        await economy.debit(
            session, character, economy.QUANT, template.price_quant,
            reason="ship_purchase", ref_id=template.code,
        )
    if template.price_eon > 0:
        await economy.debit(
            session, character, economy.EON, template.price_eon,
            reason="ship_purchase", ref_id=template.code,
        )

    # замена корпуса: прочность/топливо под новый шаблон, поломки сняты (ТЗ)
    stats = template.base_stats or {}
    ship.template_id = template.id
    ship.base_max_hull = int(stats.get("max_hull", 100))
    ship.current_hull = ship.base_max_hull
    ship.fuel = int(stats.get("fuel_capacity", 100))
    ship.malfunctions = 0
    await session.flush()
    return (
        f"🚀 Новый корабль: «{template.name}»!\n\n"
        f"Прочность: {ship.current_hull} · Топливо: {ship.fuel} · "
        f"Слотов модулей: {template.module_slots}.\n"
        "Модули и их прокачка сохранены."
    )


# --- Прокачка корабля за кванты (ТЗ заказчика) ---------------------------------

SHIP_STATS = ("might", "hull")


async def ship_upgrade_info(session: AsyncSession, character: Character) -> dict[str, Any]:
    """Состояние прокачки корабля: уровни и стоимость следующих улучшений (ядра)."""
    from app import stores
    from core.progression import ship_upgrade_cost

    ship = await session.get(Ship, character.id)
    assert ship is not None
    base = int(await stores.get_param(session, "ship.upgrade_cost_base", 5))
    growth = int(await stores.get_param(session, "ship.upgrade_cost_growth", 2))
    return {
        "might_upgrades": int(ship.might_upgrades),
        "hull_upgrades": int(ship.hull_upgrades),
        "might_bonus": int(ship.might_upgrades),  # +1 к мощи за уровень
        "hull_bonus": int(ship.hull_upgrades),  # +1 к макс. прочности за уровень
        "next_might_cost": ship_upgrade_cost(base, growth, int(ship.might_upgrades)),
        "next_hull_cost": ship_upgrade_cost(base, growth, int(ship.hull_upgrades)),
    }


async def upgrade_ship_stat(
    session: AsyncSession, character: Character, stat: str
) -> dict[str, Any]:
    """+1 к мощи или прочности корабля за модульные ядра: 5, 10, 20… (цена ×2)."""
    from app import characters, stores
    from core.progression import ship_upgrade_cost

    if stat not in SHIP_STATS:
        raise DomainError("bad_stat", "Характеристика: might (мощь) или hull (прочность).")
    ship = await session.get(Ship, character.id)
    assert ship is not None
    base = int(await stores.get_param(session, "ship.upgrade_cost_base", 5))
    growth = int(await stores.get_param(session, "ship.upgrade_cost_growth", 2))
    done = int(ship.might_upgrades if stat == "might" else ship.hull_upgrades)
    cost = ship_upgrade_cost(base, growth, done)
    _, inv = await characters.list_inventory(session, character.id)
    owned = sum(int(r.qty) for r in inv if r.code == "module_core")
    if owned < cost:
        raise DomainError(
            "insufficient_funds",
            f"Нужно {cost} модульных ядер, есть {owned}.",
        )
    await characters.remove_items(session, character, code="module_core", qty=cost)
    if stat == "might":
        ship.might_upgrades = done + 1
    else:
        ship.hull_upgrades = done + 1
        # прочность выросла — текущую тоже поднимаем на +1 (не выше максимума)
        ship.current_hull += 1
    await session.flush()
    return {"stat": stat, "level": done + 1, "cost": cost}
