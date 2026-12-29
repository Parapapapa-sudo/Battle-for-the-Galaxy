"""Корабли (0095): классы корпуса + системные улучшения вместо витрины шаблонов.

Корпус = один из классов (разведчик → линейный крейсер). Каждый корабль
прокачивается по 4 системам: орудия (мощь/крит), бронирование (прочность),
двигатель (топливо), навигация (точность/уклонение). Улучшение системы —
крафт: модульные ядра + ресурсы фракции-специалиста; рецепты (уровни)
открываются репутацией с этой фракцией. Внешний вид корпуса меняется
по тирам суммарной прокачки (assets/images/ships/<класс>/).
"""
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import characters, economy, stores
from app.models import Timer
from app.models_game import Character, Faction, Reputation, Ship
from core.errors import DomainError

# --- Классы корпуса ---------------------------------------------------------------

SHIP_CLASSES: dict[str, dict[str, Any]] = {
    "scout": {
        "name": "Разведчик",
        "hull": 100, "fuel": 100, "attack": 5,
        "accuracy": 0, "evasion": 0, "crit_chance": 0,
        "slots": 3, "price_quant": 0,
        "desc": "Стартовый корпус. Быстрый и дешёвый в обслуживании.",
    },
    "corvette": {
        "name": "Корвет",
        "hull": 130, "fuel": 130, "attack": 7,
        "accuracy": 1, "evasion": 1, "crit_chance": 2,
        "slots": 4, "price_quant": 2000,
        "desc": "Лёгкий боевой корпус. Золотая середина новичка.",
    },
    "frigate": {
        "name": "Фрегат",
        "hull": 170, "fuel": 150, "attack": 9,
        "accuracy": 2, "evasion": 0, "crit_chance": 4,
        "slots": 5, "price_quant": 7000,
        "desc": "Тяжёлый фрегат для уверенных капитанов.",
    },
    "cruiser": {
        "name": "Линейный крейсер",
        "hull": 220, "fuel": 180, "attack": 12,
        "accuracy": 2, "evasion": 0, "crit_chance": 6,
        "slots": 6, "price_quant": 20000,
        "desc": "Гордость флота. Максимум слотов и прочности.",
    },
}

CLASS_ORDER = ("scout", "corvette", "frigate", "cruiser")

# --- Системы -----------------------------------------------------------------------

SHIP_SYSTEMS: dict[str, dict[str, Any]] = {
    "weapons": {
        "name": "Орудийная система",
        "faction": "cinder",  # Пепельный Предел — вооружение
        "effect": "+2 мощи и +1% крит. шанса за уровень",
        "mats": ["scrap_metal", "durastal", "titanostal"],
    },
    "armor": {
        "name": "Бронирование",
        "faction": "helion",  # Конкордат — броня
        "effect": "+4 к макс. прочности за уровень",
        "mats": ["scrap_metal", "durastal", "titanostal"],
    },
    "engine": {
        "name": "Двигатель",
        "faction": "azimuth",  # Вольная Лига — двигатели
        "effect": "+8 к ёмкости топливных баков за уровень",
        "mats": ["ion_gas", "cobalt_ore", "osmium_ore"],
    },
    "nav": {
        "name": "Навигация",
        "faction": "lumen",  # Синод Эонов — сенсоры
        "effect": "+1 точности и +1 уклонения за уровень",
        "mats": ["microchips", "energy_crystal", "psi_crystal"],
    },
}

SYS_MAX_LEVEL = 8


def _levels(ship: Ship) -> dict[str, int]:
    return {
        "weapons": int(ship.might_upgrades),
        "armor": int(ship.hull_upgrades),
        "engine": int(ship.engine_upgrades),
        "nav": int(ship.nav_upgrades),
    }


def class_of(ship: Ship) -> dict[str, Any]:
    return SHIP_CLASSES.get(ship.class_code, SHIP_CLASSES["scout"])


async def _ship(session: AsyncSession, character: Character) -> Ship:
    ship = await session.get(Ship, character.id)
    if ship is None:
        raise DomainError("no_ship", "Корабль не найден.")
    return ship


async def ship_base_stats(session: AsyncSession, ship: Ship) -> dict[str, int]:
    """База корабля: класс корпуса (колонка base_max_hull) + уровни систем.

    max_hull берём из колонки корпуса — она задаётся классом при покупке/миграции
    и позволяет отдельные подстройки; прочность систем = +4 за уровень брони.
    """
    cls = class_of(ship)
    lv = _levels(ship)
    return {
        "attack": int(cls["attack"]) + 2 * lv["weapons"],
        "crit_chance": int(cls["crit_chance"]) + lv["weapons"],
        "accuracy": int(cls["accuracy"]) + lv["nav"],
        "evasion": int(cls["evasion"]) + lv["nav"],
        "max_hull": int(ship.base_max_hull) + 4 * lv["armor"],
        "fuel_capacity": int(cls["fuel"]) + 8 * lv["engine"],
        "module_slots": int(cls["slots"]),
    }


def visual_tier(ship: Ship) -> int:
    """Визуальный тир корпуса: суммарная прокачка // 3 (0..3) — картинки ships/<класс>/."""
    return min(3, sum(_levels(ship).values()) // 3)


async def system_cost(session: AsyncSession, track: str, next_level: int) -> dict[str, Any]:
    """Стоимость улучшения системы до next_level: ядра + материалы + репутация."""
    spec = SHIP_SYSTEMS[track]
    lvl = next_level
    cores = 2 * lvl
    if lvl <= 3:
        mat_code, mat_qty = spec["mats"][0], 6 * lvl
    elif lvl <= 6:
        mat_code, mat_qty = spec["mats"][1], 5 * lvl
    else:
        mat_code, mat_qty = spec["mats"][2], 4 * lvl
    rep_per = int(await stores.get_param(session, "shipsys.rep_per_level", 1000))
    minutes = int(await stores.get_param(session, "shipsys.minutes_per_level", 20)) * lvl
    return {
        "cores": cores,
        "mat_code": mat_code,
        "mat_qty": mat_qty,
        "rep_required": max(0, lvl - 1) * rep_per,
        "faction_code": None,  # гейт — своя фракция, проставляется вызывающим
        "minutes": minutes,
        "rush_eon": int(await stores.get_param(session, "shipsys.rush_eon_per_level", 5)) * lvl,
    }


async def systems_info(session: AsyncSession, character: Character) -> dict[str, Any]:
    ship = await _ship(session, character)
    lv = _levels(ship)
    out: dict[str, Any] = {}
    for track, spec in SHIP_SYSTEMS.items():
        entry: dict[str, Any] = {
            "name": spec["name"],
            "effect": spec["effect"],
            "level": lv[track],
            "max_level": SYS_MAX_LEVEL,
        }
        if lv[track] < SYS_MAX_LEVEL:
            cost = await system_cost(session, track, lv[track] + 1)
            faction = (
                await session.get(Faction, character.faction_id)
                if character.faction_id
                else None
            )
            rep = 0
            if faction is not None:
                row = await session.get(Reputation, (character.id, faction.id))
                rep = int(row.value) if row else 0
            entry["next"] = {
                **cost,
                "faction_name": faction.name if faction else "Своя фракция",
                "mat_name": await characters.item_name(session, cost["mat_code"]),
                "rep_current": rep,
                "rep_ok": rep >= cost["rep_required"],
            }
        out[track] = entry
    return {"ship": ship, "class": class_of(ship), "systems": out}


async def _has_pending_upgrade(session: AsyncSession, character: Character) -> bool:
    row = await session.scalar(
        sa.select(Timer).where(
            Timer.type == "ship_system",
            Timer.character_id == character.id,
            Timer.status == "pending",
        )
    )
    return row is not None


async def start_system_upgrade(
    session: AsyncSession, character: Character, track: str
) -> dict[str, Any]:
    """Оплата (ядра + материалы) → таймер крафта; репутация фракции-специалиста."""
    if track not in SHIP_SYSTEMS:
        raise DomainError("bad_track", "Система: weapons, armor, engine или nav.")
    ship = await _ship(session, character)
    if ship.status != "dock":
        raise DomainError("ship_not_in_port", "Модернизация доступна только в космопорту.")
    if await _has_pending_upgrade(session, character):
        raise DomainError("upgrade_busy", "Улучшение уже идёт — дождитесь завершения (или ускорьте за Эоны).")
    lv = _levels(ship)[track]
    if lv >= SYS_MAX_LEVEL:
        raise DomainError("sys_maxed", "Система улучшена до максимума.")
    cost = await system_cost(session, track, lv + 1)

    faction = (
        await session.get(Faction, character.faction_id)
        if character.faction_id
        else None
    )
    rep = 0
    if faction is not None:
        row = await session.get(Reputation, (character.id, faction.id))
        rep = int(row.value) if row else 0
    if cost["rep_required"] > 0 and rep < cost["rep_required"]:
        faction_name = faction.name if faction is not None else SHIP_SYSTEMS[track]["faction"]
        raise DomainError(
            "rep_locked",
            f"Нужна репутация {cost['rep_required']} со своей фракцией «{faction_name}», "
            f"у вас {rep}. Репутация растёт в заданиях и событиях фракции.",
        )

    _, inv = await characters.list_inventory(session, character.id)
    owned = {r.code: int(r.qty) for r in inv}
    missing: list[str] = []
    if owned.get("module_core", 0) < cost["cores"]:
        missing.append(f"🔧 ядер {cost['cores']} (есть {owned.get('module_core', 0)})")
    if owned.get(cost["mat_code"], 0) < cost["mat_qty"]:
        missing.append(f"{cost['mat_code']} ×{cost['mat_qty']} (есть {owned.get(cost['mat_code'], 0)})")
    if missing:
        raise DomainError("insufficient_funds", "Не хватает: " + ", ".join(missing))
    await characters.remove_items(session, character, code="module_core", qty=cost["cores"])
    await characters.remove_items(session, character, code=cost["mat_code"], qty=cost["mat_qty"])

    fires_at = datetime.now(UTC) + timedelta(minutes=cost["minutes"])
    session.add(
        Timer(
            type="ship_system",
            character_id=character.id,
            payload={"character_id": str(character.id), "track": track},
            fires_at=fires_at,
        )
    )
    await session.flush()
    return {"track": track, "level": lv + 1, "cost": cost, "fires_at": fires_at}


async def complete_system_upgrade(session: AsyncSession, payload: dict[str, Any]) -> None:
    """Таймер ship_system: уровень +1, уведомление (смена тира — новый облик)."""
    character = await session.get(Character, uuid.UUID(str(payload["character_id"])))
    if character is None:
        return
    track = str(payload.get("track", ""))
    ship = await session.get(Ship, character.id)
    if ship is None or track not in SHIP_SYSTEMS:
        return
    before_tier = visual_tier(ship)
    if track == "weapons":
        ship.might_upgrades = int(ship.might_upgrades) + 1
    elif track == "armor":
        ship.hull_upgrades = int(ship.hull_upgrades) + 1
        ship.current_hull += 4
    elif track == "engine":
        ship.engine_upgrades = int(ship.engine_upgrades) + 1
    else:
        ship.nav_upgrades = int(ship.nav_upgrades) + 1
    spec = SHIP_SYSTEMS[track]
    tier_line = ""
    if visual_tier(ship) > before_tier:
        tier_line = "\n✨ Корпус изменился — новый облик корабля!"
    await stores.add_outbox(
        session,
        character_id=character.id,
        text=(
            f"🔩 «{spec['name']}» улучшена до ур. {_levels(ship)[track]}!{tier_line}\n"
            f"{spec['effect']}"
        ),
    )
    await session.flush()


async def rush_system_upgrade(session: AsyncSession, character: Character) -> dict[str, Any]:
    """Ускорение за Эоны: текущее улучшение завершается немедленно."""
    timer = await session.scalar(
        sa.select(Timer).where(
            Timer.type == "ship_system",
            Timer.character_id == character.id,
            Timer.status == "pending",
        )
    )
    if timer is None:
        raise DomainError("no_upgrade", "Нет активного улучшения.")
    track = str((timer.payload or {}).get("track", ""))
    ship = await _ship(session, character)
    lvl = _levels(ship).get(track, 0) + 1
    cost = int(await stores.get_param(session, "shipsys.rush_eon_per_level", 5)) * lvl
    await economy.debit(session, character, economy.EON, cost, reason="ship_rush")
    await session.delete(timer)
    await complete_system_upgrade(session, dict(timer.payload or {}))
    await session.flush()
    return {"track": track, "level": lvl, "rush_eon": cost}


# --- Магазин корпусов (вместо витрины шаблонов) -------------------------------------


async def purchasable_classes(session: AsyncSession, character: Character) -> list[dict[str, Any]]:
    """Корпуса на витрине: все классы, кроме текущего (цена в квантах)."""
    ship = await session.get(Ship, character.id)
    current = ship.class_code if ship else "scout"
    out = []
    for code in CLASS_ORDER:
        if code == current:
            continue
        cls = SHIP_CLASSES[code]
        out.append({**cls, "code": code})
    return out


async def buy_class(session: AsyncSession, character: Character, class_code: str) -> str:
    """Покупка корпуса класса: заменяет корпус, модули и прокачка систем сохраняются."""
    if class_code not in SHIP_CLASSES or class_code == "scout":
        raise DomainError("unknown_class", "Такой корпус не продаётся.")
    cls = SHIP_CLASSES[class_code]
    ship = await _ship(session, character)
    if ship.status != "dock":
        raise DomainError("ship_not_in_port", "Покупка корпуса доступна только в космопорту.")
    if ship.class_code == class_code:
        raise DomainError("already_owned", "Этот корпус уже установлен.")
    await economy.debit(
        session, character, economy.QUANT, int(cls["price_quant"]),
        reason="ship_class_purchase", ref_id=class_code,
    )
    ship.class_code = class_code
    ship.base_max_hull = int(cls["hull"])
    ship.current_hull = (await ship_base_stats(session, ship))["max_hull"]
    ship.fuel = (await ship_base_stats(session, ship))["fuel_capacity"]
    ship.malfunctions = 0
    await session.flush()
    return (
        f"🚀 Новый корпус: «{cls['name']}»!\n\n"
        f"Прочность: {ship.current_hull} · Топливо: {ship.fuel} · "
        f"Слотов модулей: {cls['slots']}.\nСистемы и модули сохранены."
    )


# --- Совместимость со старым интерфейсом прокачки (заменено системами) --------------


async def ship_upgrade_info(session: AsyncSession, character: Character) -> dict[str, Any]:
    """Информация по системам (мини-апп «Оснащение»)."""
    info = await systems_info(session, character)
    systems = info["systems"]
    return {
        "class_code": info["ship"].class_code,
        "class_name": info["class"]["name"],
        "systems": systems,
        "pending": await _has_pending_upgrade(session, character),
        "visual_tier": visual_tier(info["ship"]),
    }


async def upgrade_ship_stat(
    session: AsyncSession, character: Character, stat: str
) -> dict[str, Any]:
    """Старое имя: 'might'/'hull' → запуск улучшения системы (таймер)."""
    track = {"might": "weapons", "hull": "armor"}.get(stat, stat)
    result = await start_system_upgrade(session, character, track)
    return {"stat": stat, "level": result["level"], "cost": result["cost"]}


# --- Легаси: шаблоны остаются только как источник стартового корабля -----------------


async def reputation_with(
    session: AsyncSession, character: Character, faction_id: Any
) -> int:
    from app.models_game import Reputation as _Rep

    if faction_id is None:
        return 0
    row = await session.get(_Rep, (character.id, faction_id))
    return int(row.value) if row else 0
