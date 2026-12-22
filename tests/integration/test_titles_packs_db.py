"""0085: титулы-патроны (покупка/экипировка/отображение), пропуск очереди, наборы."""
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from app import crafting, economy, market, titles
from tests.conftest import requires_db


async def _character(session, seeded, name: str | None = None):
    from app import characters

    account, _ = await characters.get_or_create_account(
        session, platform="console", platform_user_id=f"user-{uuid.uuid4().hex[:12]}"
    )
    character = await characters.create_character(
        session, account_id=account.id,
        name=name or f"Титулер{uuid.uuid4().hex[:6]}", faction_code="azimuth",
    )
    character.hall = "workshop"
    await session.flush()
    return character


@requires_db
async def test_title_buy_grant_equip_and_display(session, seeded):
    character = await _character(session, seeded, "Звезда")
    await economy.credit(session, character, economy.EON, 500, reason="test")

    purchase = await market.buy_offer(session, character, "title_patron_boss")
    assert purchase.status == "paid"
    owned = await titles.owned_titles(session, character)
    assert "patron_orbits" in owned

    # повторная покупка того же титула — не дублируется
    await market.buy_offer(session, character, "title_patron_boss")
    from app.models_game import CharacterTitle

    count = await session.scalar(
        sa.select(sa.func.count()).select_from(CharacterTitle).where(
            CharacterTitle.character_id == character.id
        )
    )
    assert int(count or 0) == 1

    msg = await titles.equip(session, character, "patron_orbits")
    assert "Повелитель Орбит Звезда" in msg
    assert titles.display_name(character) == "Повелитель Орбит Звезда"
    msg = await titles.equip(session, character, None)
    assert "просто Звезда" in msg
    from core.errors import DomainError

    with pytest.raises(DomainError):
        await titles.equip(session, character, "patron_waravatar")  # не куплен


@requires_db
async def test_title_shown_in_pvp_messages(session, seeded):
    from app import pvpreal

    a = await _character(session, seeded, "Атакер")
    b = await _character(session, seeded, "Дефендер")
    await titles.grant(session, b, "patron_shadow")
    await titles.equip(session, b, "patron_shadow")
    battle = await pvpreal.create_battle(session, a, b)
    battle.attacker_hull = 1000
    battle.defender_hull = 1
    await session.flush()
    await pvpreal._finish(session, battle, winner_side="attacker", note="")
    from app.models import Outbox

    texts = [m.text for m in (await session.scalars(
        sa.select(Outbox).where(Outbox.character_id == a.id)
    )).all()]
    assert any("Победа над Тень Галактики Дефендер" in t for t in texts)


@requires_db
async def test_refuel_now_skips_cooldown_for_eons(session, seeded):
    from app.models_game import Ship

    character = await _character(session, seeded)
    await economy.credit(session, character, economy.EON, 100, reason="test")
    await economy.credit(session, character, economy.QUANT, 1000, reason="test")
    ship = await session.get(Ship, character.id)
    ship.fuel = 0
    character.last_refuel_at = datetime.now(UTC)  # кулдаун только начался
    await session.flush()

    from core.errors import DomainError

    with pytest.raises(DomainError):
        await crafting.refuel(session, character)  # обычная заправка — кулдаун
    fuel, _cap = await crafting.instant_refuel(session, character)
    assert fuel > 0
    eon = await economy.get_wallet(session, character.id, economy.EON)
    assert eon.balance == 95  # 5 Эонов за пропуск

    # когда кулдаун истёк — пропуск не нужен и отклоняется
    character.last_refuel_at = datetime.now(UTC) - timedelta(hours=3)
    ship.fuel = 0
    await session.flush()
    with pytest.raises(DomainError):
        await crafting.instant_refuel(session, character)


@requires_db
async def test_item_packs_grant_contents(session, seeded):
    from app import characters as characters_app

    character = await _character(session, seeded)
    await economy.credit(session, character, economy.EON, 100, reason="test")
    await market.buy_offer(session, character, "pack_front")
    _, rows = await characters_app.list_inventory(session, character.id)
    _, waiting = await characters_app.list_inventory(session, character.id, kind="waiting")
    amounts: dict[str, int] = {}
    for r in list(rows) + list(waiting):
        amounts[r.code] = amounts.get(r.code, 0) + int(r.qty)
    assert amounts.get("scrap_metal", 0) >= 100  # лишнее ушло в «Ожидание» (стек 5)
    assert amounts.get("biogel", 0) >= 20
    eon = await economy.get_wallet(session, character.id, economy.EON)
    assert eon.balance == 65  # 100 − 35
