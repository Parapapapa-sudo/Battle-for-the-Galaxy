"""0084: постоянные перки за Эоны (покупка, цена ×1.5/уровень, эффекты)."""
import uuid

import pytest

from app import crafting, economy, perks
from tests.conftest import requires_db


async def _character(session, seeded, name: str | None = None, scrap: int = 0):
    from app import characters

    account, _ = await characters.get_or_create_account(
        session, platform="console", platform_user_id=f"user-{uuid.uuid4().hex[:12]}"
    )
    character = await characters.create_character(
        session, account_id=account.id,
        name=name or f"Перкер{uuid.uuid4().hex[:6]}", faction_code="azimuth",
    )
    character.hall = "workshop"
    if scrap:
        await characters.grant_items(session, character, code="scrap_metal", qty=scrap, allow_loss=True)
        await characters.grant_items(session, character, code="durastal", qty=max(2, scrap // 5), allow_loss=True)
    await session.flush()
    return character


@requires_db
async def test_perk_buy_price_growth_and_max(session, seeded):
    character = await _character(session, seeded)
    await economy.credit(session, character, economy.EON, 100, reason="test")

    r1 = await perks.buy(session, character, "optimizer")
    assert r1["level"] == 1 and r1["cost"] == 10
    r2 = await perks.buy(session, character, "optimizer")
    assert r2["cost"] == 15  # 10 × 1.5
    assert perks.level(character, "optimizer") == 2
    eon = await economy.get_wallet(session, character.id, economy.EON)
    assert eon.balance == 75

    # неизвестный перк — отказ; нехватка Эонов — отказ
    from core.errors import DomainError

    with pytest.raises(DomainError):
        await perks.buy(session, character, "nope")
    from app import economy as economy_app

    await economy_app.debit(
        session, character, economy_app.EON,
        (await economy_app.get_wallet(session, character.id, economy_app.EON)).balance,
        reason="test_drain",
    )
    with pytest.raises(DomainError):
        await perks.buy(session, character, "optimizer")
    await economy_app.credit(session, character, economy_app.EON, 30, reason="test")
    # до максимума 40 уровней далеко; проверим кап: engineer max 10
    character.perks = {**character.perks, "engineer": 10}
    await session.flush()
    with pytest.raises(DomainError):
        await perks.buy(session, character, "engineer")

    text = await perks.describe_all(session, character)
    assert "Оптимизатор производства 2/40" in text


@requires_db
async def test_optimizer_reduces_craft_time(session, seeded):
    character = await _character(session, seeded, scrap=50)
    character.perks = {"optimizer": 10}  # ×0.904
    await session.flush()
    job = await crafting.start_craft(session, character, "craft_repair_kit")  # 90 с
    assert job is not None
    duration = (job.finishes_at - job.started_at).total_seconds()
    assert 75 < duration < 85  # 90 × 0.904 ≈ 81


@requires_db
async def test_engineer_raises_cancel_return(session, seeded):
    from app import characters as characters_app

    character = await _character(session, seeded, scrap=20)
    character.perks = {"engineer": 10}  # 50% + 10% = 60%
    await session.flush()
    await crafting.start_craft(session, character, "craft_repair_kit", qty=1)  # 10 лома
    text = await crafting.cancel_craft(session, character, 1)
    assert "6× Металлолом" in text  # 60% от 10
    _, items = await characters_app.list_inventory(session, character.id)
    scrap_total = sum(r.qty for r in items if r.code == "scrap_metal")
    assert scrap_total == 26  # старт 10 + 20 выдано − 10 крафт + 6 возврат (60%)


@requires_db
async def test_scavenger_boosts_battle_drop(session, seeded):
    character = await _character(session, seeded)
    character.perks = {"scavenger": 15}  # +7.5%
    assert perks.loot_mult_bonus(character) == pytest.approx(1.075)
    assert perks.loot_mult_bonus(await _character(session, seeded)) == 1.0


@requires_db
async def test_reservist_shortens_refuel_cooldown(session, seeded):
    from datetime import UTC, datetime, timedelta

    character = await _character(session, seeded)
    character.last_refuel_at = datetime.now(UTC) - timedelta(seconds=6000)
    character.perks = {"reservist": 10}  # ×0.737 → 7200×0.737 ≈ 5308
    from app.models_game import Ship

    ship = await session.get(Ship, character.id)
    ship.fuel = 0  # иначе бак полон — заправка не нужна
    await session.flush()
    await economy.credit(session, character, economy.QUANT, 1000, reason="test")
    # кулдаун ~5308 с; прошло 6000 — заправка доступна
    fuel, _cap = await crafting.refuel(session, character)
    assert fuel > 0
    # повторная сразу — кулдаун активен (5308 с > 0)
    from core.errors import DomainError

    with pytest.raises(DomainError):
        await crafting.refuel(session, character)
