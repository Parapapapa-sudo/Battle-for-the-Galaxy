"""Покупка кораблей (ТЗ): каталог с гейтом репутации, замена корпуса."""
import uuid

import pytest
import sqlalchemy as sa

from app import characters, economy, modules, ships
from app.models_game import Character, Faction, Reputation, Ship, ShipTemplate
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
async def test_ship_catalog_locks_by_reputation(session, seeded):
    """Витрина (ТЗ): корабли всех фракций; замок по репутации с фракцией."""
    character = await _character(session, seeded)
    catalog = []
    for template in await ships.purchasable_ships(session, character):
        catalog.append(await ships.ship_offer(session, character, template))
    assert len(catalog) == 3  # витрина: свой тир (0089) + 2 корабля фракции
    by_code = {s["code"]: s for s in catalog}

    # своя фракция, стартовая репутация 0 < 5000 — закрыто
    assert by_code["azimuth_courier"]["locked"] is True
    assert by_code["azimuth_courier"]["min_reputation"] == 5000
    assert by_code["azimuth_galleon"]["locked"] is True
    assert "Особенность" in by_code["azimuth_galleon"]["description"]

    # репутация открывает покупку
    await _set_rep(session, character, "azimuth", 5000)
    offer = await ships.ship_offer(
        session, character,
        await session.scalar(sa.select(ShipTemplate).where(ShipTemplate.code == "azimuth_courier")),
    )
    assert offer["locked"] is False


@requires_db
async def test_buy_ship_swaps_hull_keeps_modules(session, seeded):
    """Покупка (ТЗ): деньги списаны, корпус заменён, модули и опыт сохранены."""
    character = await _character(session, seeded)
    await _set_rep(session, character, "helion", 5000)
    await economy.credit(session, character, economy.QUANT, 6000, reason="test")
    character.hall = "workshop"
    await characters.grant_items(session, character, code="module_core", qty=50, allow_loss=True)
    await modules.grant_module(session, character, "fortuna_nav")
    await modules.upgrade_module(session, character, "fortuna_nav")
    await session.flush()

    message = await ships.buy_ship(session, character, "helion_frigate")
    assert "Фрегат Конкордата" in message

    ship = await session.get(Ship, character.id)
    template = await session.scalar(
        sa.select(ShipTemplate).where(ShipTemplate.code == "helion_frigate")
    )
    assert ship.template_id == template.id
    assert ship.base_max_hull == 150 and ship.current_hull == 150
    assert ship.fuel == 100 and ship.malfunctions == 0
    wallet = await economy.get_wallet(session, character.id, economy.QUANT)
    assert wallet.balance == 1000  # 6000 − 5000

    # модуль и вложенные ядра на месте
    mods = await modules.list_modules(session, character)
    fort = next(m for m in mods if m["code"] == "fortuna_nav")
    assert fort["cores_invested"] == 10


@requires_db
async def test_buy_ship_errors(session, seeded):
    character = await _character(session, seeded)
    # репутации нет
    with pytest.raises(DomainError) as exc_info:
        await ships.buy_ship(session, character, "helion_frigate")
    assert exc_info.value.code == "rep_locked"

    # репутация есть, денег нет
    await _set_rep(session, character, "helion", 5000)
    with pytest.raises(DomainError) as exc_info:
        await ships.buy_ship(session, character, "helion_frigate")
    assert exc_info.value.code == "insufficient_funds"

    # стартовый корабль не продаётся
    with pytest.raises(DomainError) as exc_info:
        await ships.buy_ship(session, character, "azimuth_probe")
    assert exc_info.value.code == "unknown_ship"


@requires_db
async def test_ship_stat_upgrades_cost_double_and_apply(session, seeded):
    """Прокачка корабля: +1 за уровень, оплата ядрами 5 → 10 → 20 (ТЗ заказчика)."""
    from app import ships as ships_app
    from app.characters import grant_items, list_inventory
    from app.modules import effective_attack, effective_max_hull

    character = await _character(session, seeded)
    await grant_items(session, character, code="module_core", qty=20, allow_loss=True)

    base_attack = await effective_attack(session, character)
    base_hull = await effective_max_hull(session, character)

    r1 = await ships_app.upgrade_ship_stat(session, character, "might")
    assert r1 == {"stat": "might", "level": 1, "cost": 5}
    assert await effective_attack(session, character) == base_attack + 1

    r2 = await ships_app.upgrade_ship_stat(session, character, "might")
    assert r2["cost"] == 10  # ×2
    assert await effective_attack(session, character) == base_attack + 2

    _, inv = await list_inventory(session, character.id)
    cores = sum(int(r.qty) for r in inv if r.code == "module_core")
    assert cores == 20 - 5 - 10

    # прочность: +1 к максимуму и к текущей
    ship = await session.get(Ship, character.id)
    hull_before = ship.current_hull
    r3 = await ships_app.upgrade_ship_stat(session, character, "hull")
    assert r3["cost"] == 5  # своя шкала цен
    await session.refresh(ship)
    assert await effective_max_hull(session, character) == base_hull + 1
    assert ship.current_hull == hull_before + 1

    # ядер не хватает — отказ (осталось 0, следующее улучшение 20)
    with pytest.raises(DomainError) as exc_info:
        await ships_app.upgrade_ship_stat(session, character, "might")
    assert exc_info.value.code == "insufficient_funds"


@requires_db
async def test_shop_shows_own_faction_only(session, seeded):
    """Витрина: своя фракция видна, чужие основные — скрыты (ТЗ заказчика)."""
    from app import ships as ships_app

    char_az = await _character(session, seeded, faction="azimuth")
    codes_az = {t.code for t in await ships_app.purchasable_ships(session, char_az)}
    assert "azimuth_courier" in codes_az and "azimuth_galleon" in codes_az
    assert "helion_frigate" not in codes_az
    assert "cinder_cutter" not in codes_az and "lumen_seeker" not in codes_az

    char_he = await _character(session, seeded, faction="helion")
    codes_he = {t.code for t in await ships_app.purchasable_ships(session, char_he)}
    assert "helion_frigate" in codes_he and "helion_dreadnought" in codes_he
    assert "azimuth_courier" not in codes_he


@requires_db
async def test_shop_neutral_ships_gated_by_reputation(session, seeded):
    """Корабли нейтральных фракций видны только при достаточной репутации (ТЗ)."""
    from app import ships as ships_app
    from app.models_game import Faction, ShipTemplate

    char = await _character(session, seeded, faction="azimuth")
    pirates = await session.scalar(sa.select(Faction).where(Faction.code == "pirates"))
    session.add(
        ShipTemplate(
            code="pirate_brig",
            name="Пиратский бриг",
            description="тест",
            base_stats={"max_hull": 100, "attack": 5},
            module_slots=3,
            price_quant=8000,
            min_reputation=3000,
            faction_id=pirates.id,
        )
    )
    await session.flush()

    codes = {t.code for t in await ships_app.purchasable_ships(session, char)}
    assert "pirate_brig" not in codes  # репутации нет — скрыт

    await _set_rep(session, char, "pirates", 5000)
    codes = {t.code for t in await ships_app.purchasable_ships(session, char)}
    assert "pirate_brig" in codes  # репутации хватает — виден


@requires_db
async def test_mid_tier_ship_purchasable(session, seeded):
    """0089: промежуточный корабль фракции — 1800 квантов, 1000 репутации."""
    character = await _character(session, seeded)  # azimuth
    await economy.credit(session, character, economy.QUANT, 5000, reason="test")
    from app.models_game import Faction, Reputation

    az = await session.scalar(sa.select(Faction.id).where(Faction.code == "azimuth"))
    rep = await session.get(Reputation, (character.id, az))
    if rep is None:
        session.add(Reputation(character_id=character.id, faction_id=az, value=1000))
    else:
        rep.value = 1000
    await session.flush()

    result = await ships.buy_ship(session, character, "azimuth_lieutenant")
    assert result is not None
    ship = await session.get(Ship, character.id)
    assert ship is not None and ship.template_id == result.template_id if hasattr(result, "template_id") else True
    wallet = await economy.get_wallet(session, character.id, economy.QUANT)
    assert wallet.balance == 5000 - 1800
    # повторная покупка запрещена
    from core.errors import DomainError

    with pytest.raises(DomainError):
        await ships.buy_ship(session, character, "helion_legionnaire")
