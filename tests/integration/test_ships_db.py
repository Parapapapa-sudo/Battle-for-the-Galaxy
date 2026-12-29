"""Корабли (0095): классы корпуса + системные улучшения вместо витрины шаблонов."""
import uuid

import pytest
import sqlalchemy as sa

from app import characters, economy, ships
from app.models_game import Character, Faction, Reputation, Ship
from core.errors import DomainError
from tests.conftest import requires_db


async def _character(session, seeded, faction: str = "azimuth") -> Character:
    account, _ = await characters.get_or_create_account(
        session, platform="console", platform_user_id=f"user-{uuid.uuid4().hex[:12]}"
    )
    character = await characters.create_character(
        session,
        account_id=account.id,
        name=f"Тестер{uuid.uuid4().hex[:6]}",
        faction_code=faction,
    )
    await session.flush()
    return character


async def _set_rep(session, character, faction_code: str, value: int) -> None:
    faction = await session.scalar(sa.select(Faction).where(Faction.code == faction_code))
    row = await session.get(Reputation, (character.id, faction.id))
    if row is None:
        session.add(Reputation(character_id=character.id, faction_id=faction.id, value=value))
    else:
        row.value = value
    await session.flush()


@requires_db
async def test_class_showcase_and_purchase(session, seeded):
    """Витрина классов: все, кроме текущего; покупка меняет корпус, системы сохраняются."""
    character = await _character(session, seeded)
    await economy.credit(session, character, economy.QUANT, 100000, reason="test")

    showcase = await ships.purchasable_classes(session, character)
    codes = [s["code"] for s in showcase]
    assert "scout" not in codes and "corvette" in codes and "cruiser" in codes

    # докупаем уровни систем до покупки — должны сохраниться
    ship = await session.get(Ship, character.id)
    ship.might_upgrades = 2
    await session.flush()

    text = await ships.buy_class(session, character, "frigate")
    assert "Фрегат" in text
    ship = await session.get(Ship, character.id)
    assert ship.class_code == "frigate"
    assert int(ship.might_upgrades) == 2  # прокачка систем сохранена
    base = await ships.ship_base_stats(session, ship)
    assert base["attack"] == 9 + 2 * 2  # класс + системы
    assert base["max_hull"] == 170
    assert base["module_slots"] == 5

    # свой класс и неизвестный — отказ
    with pytest.raises(DomainError) as exc_info:
        await ships.buy_class(session, character, "frigate")
    assert exc_info.value.code == "already_owned"
    with pytest.raises(DomainError) as exc_info:
        await ships.buy_class(session, character, "dreadnought")
    assert exc_info.value.code == "unknown_class"


@requires_db
async def test_system_upgrade_full_cycle(session, seeded, bus):
    """Улучшение системы: оплата ядрами+ресурсами, гейт репутации, таймер, эффект."""
    from app.characters import grant_items, list_inventory

    character = await _character(session, seeded)
    ship = await session.get(Ship, character.id)
    base_attack = (await ships.ship_base_stats(session, ship))["attack"]

    # без репутации Предела (старт −1000 у чужих фракций) — отказ
    character.inventory_size = 200  # место под стаки материалов
    from app.characters import get_inventory

    inv_row = await get_inventory(session, character.id, "ship")
    inv_row.size_limit = 200  # строка хранилища создана до правки размера
    await session.flush()
    await grant_items(session, character, code="module_core", qty=50, allow_loss=True)
    await grant_items(session, character, code="scrap_metal", qty=100, allow_loss=True)
    _, inv = await list_inventory(session, character.id)
    granted: dict[str, int] = {}
    for r in inv:
        granted[r.code] = granted.get(r.code, 0) + int(r.qty)  # стаки суммируем
    scrap_before = granted.get("scrap_metal", 0)
    cores_before = granted.get("module_core", 0)
    # 1-й уровень открыт без репутации (даже при отрицательной репутации у чужих фракций)
    await _set_rep(session, character, "cinder", -1000)
    r1 = await ships.start_system_upgrade(session, character, "weapons")
    assert r1["level"] == 1 and r1["cost"]["cores"] == 2

    # одновременно второе улучшение нельзя
    with pytest.raises(DomainError) as exc_info:
        await ships.start_system_upgrade(session, character, "armor")
    assert exc_info.value.code == "upgrade_busy"

    # досрочное завершение таймера — уровень применился, строка таймера остаётся в БД
    from tests.integration.test_eventgames_db import _fire

    await _fire(session, bus, "ship_system")
    ship = await session.get(Ship, character.id)
    assert int(ship.might_upgrades) == 1
    assert (await ships.ship_base_stats(session, ship))["attack"] == base_attack + 2

    # ядра и материалы списаны
    _, inv = await list_inventory(session, character.id)
    owned: dict[str, int] = {}
    for r in inv:
        owned[r.code] = owned.get(r.code, 0) + int(r.qty)
    assert owned["module_core"] == cores_before - 2
    assert owned["scrap_metal"] == scrap_before - 6  # 6×1 за уровень

    # 2-й уровень: гейт по репутации СВОЕЙ фракции, а старый fired-таймер не мешает
    info = await ships.systems_info(session, character)
    weapons_next = info["systems"]["weapons"]["next"]
    own_faction = await session.get(Faction, character.faction_id)
    assert weapons_next["rep_required"] > 0
    assert weapons_next["faction_name"] == (own_faction.name if own_faction else "")
    with pytest.raises(DomainError) as exc_info:
        await ships.start_system_upgrade(session, character, "weapons")
    assert exc_info.value.code == "rep_locked"

    await _set_rep(session, character, "azimuth", int(weapons_next["rep_required"]))
    await grant_items(session, character, code="module_core", qty=30, allow_loss=True)
    await grant_items(
        session, character, code=str(weapons_next["mat_code"]),
        qty=int(weapons_next["mat_qty"]) + 20, allow_loss=True,
    )
    await economy.credit(session, character, economy.EON, 100, reason="test")
    await ships.start_system_upgrade(session, character, "weapons")
    r2 = await ships.rush_system_upgrade(session, character)
    assert r2["level"] == 2 and r2["rush_eon"] == 10
    ship = await session.get(Ship, character.id)
    assert int(ship.might_upgrades) == 2


@requires_db
async def test_visual_tier_grows_with_systems(session, seeded):
    """Облик корпуса: тир = суммарная прокачка // 3 (меняется по мере улучшений)."""
    character = await _character(session, seeded)
    ship = await session.get(Ship, character.id)
    assert ships.visual_tier(ship) == 0
    ship.might_upgrades = 2
    ship.hull_upgrades = 1
    assert ships.visual_tier(ship) == 1
    ship.engine_upgrades = 8
    ship.nav_upgrades = 1
    assert ships.visual_tier(ship) == 3  # сумма 12 → 12//3, тир ограничен тройкой


@requires_db
async def test_fuel_and_hull_include_systems(session, seeded):
    """Топливо и прочность считаются от класса + систем (modules/expeditions видят эффект)."""
    from app.expeditions import _fuel_capacity
    from app.modules import effective_max_hull

    character = await _character(session, seeded)
    ship = await session.get(Ship, character.id)
    fuel0 = await _fuel_capacity(session, character)
    hull0 = await effective_max_hull(session, character)
    ship.engine_upgrades = 2
    ship.hull_upgrades = 2
    await session.flush()
    assert await _fuel_capacity(session, character) == fuel0 + 16
    assert await effective_max_hull(session, character) == hull0 + 8
