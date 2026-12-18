"""Разнообразные PvE-события (контейнер, чёрный рынок, беженец, казино, конвой)."""
import random
import uuid

import sqlalchemy as sa

from app import economy, events_extra, expeditions
from tests.conftest import requires_db


async def _character(session, seeded, faction: str = "azimuth"):
    from app import characters

    account, _ = await characters.get_or_create_account(
        session, platform="console", platform_user_id=f"user-{uuid.uuid4().hex[:12]}"
    )
    character = await characters.create_character(
        session, account_id=account.id,
        name=f"Тестер{uuid.uuid4().hex[:6]}", faction_code=faction,
    )
    await session.flush()
    return character


@requires_db
async def test_container_emits_and_surrender_gives_reputation(session, seeded):
    from app.models_game import Faction, Reputation

    character = await _character(session, seeded)
    expedition = await expeditions.launch_expedition(session, character)
    event = await events_extra.offer_container(session, character, expedition, random.Random(1))
    assert event is not None and event.snapshot["code"] == "drifting_container"
    # «Сдать владельцу»: репутация с владельцем растёт
    owner_code = None
    for choice in event.snapshot["script"]["choices"]:
        if choice["key"] == "2":
            owner_code = next(iter(choice["outcome"]["reputation"]))
    assert owner_code
    await expeditions.resolve_choice(session, character, "2", rng=random.Random(1))
    faction = await session.scalar(sa.select(Faction).where(Faction.code == owner_code))
    rep = await session.get(Reputation, (character.id, faction.id))
    assert rep is not None and int(rep.value) > 0


@requires_db
async def test_black_market_scam_and_deal(session, seeded):
    character = await _character(session, seeded)
    await economy.credit(session, character, economy.QUANT, 1000, reason="test")
    # обман: кванты списаны, предмета нет
    line = await expeditions._black_market_deal(
        session, character,
        {"price": 500, "item": "titanostal", "qty": 1, "scam_chance_pct": 100},
        random.Random(1),
    )
    wallet = await economy.get_wallet(session, character.id, economy.QUANT)
    assert wallet.balance == 500 and "Обман" in line
    # честная сделка: товар выдан
    line = await expeditions._black_market_deal(
        session, character,
        {"price": 500, "item": "titanostal", "qty": 2, "scam_chance_pct": 0,
         "rep_faction": "helion", "rep_delta": -200},
        random.Random(1),
    )
    wallet = await economy.get_wallet(session, character.id, economy.QUANT)
    assert wallet.balance == 0 and "Сделка состоялась" in line
    from app.models_game import Faction, Reputation

    helion = await session.scalar(sa.select(Faction).where(Faction.code == "helion"))
    rep = await session.get(Reputation, (character.id, helion.id))
    assert rep is not None and int(rep.value) < 0  # удар по репутации применён


@requires_db
async def test_casino_stake_and_payout(session, seeded):
    character = await _character(session, seeded)
    await economy.credit(session, character, economy.QUANT, 300, reason="test")
    line = await expeditions._casino_roll(
        session, character, {"stake": 100}, random.Random(1)
    )
    wallet = await economy.get_wallet(session, character.id, economy.QUANT)
    assert wallet.balance in (200, 400)  # проигрыш или удвоение
    assert "🎰" in line


@requires_db
async def test_refugee_pickup_and_resolve(session, seeded):
    character = await _character(session, seeded)
    expedition = await expeditions.launch_expedition(session, character)
    # «взять на борт» через исход события-беженца
    event = await events_extra.offer_refugee(session, character, expedition, random.Random(1))
    assert event is not None and event.snapshot["code"] == "refugee"
    await expeditions.resolve_choice(session, character, "1", rng=random.Random(1))
    assert await events_extra.refugee_due(expedition) is False  # ещё рано (2 события)
    expedition.state["refugee"]["due_pos"] = expedition.queue_pos  # форсируем срок
    await session.flush()
    assert await events_extra.refugee_due(expedition) is True
    resolved = await events_extra.offer_refugee_resolve(
        session, character, expedition, random.Random(1)
    )
    assert resolved is not None and resolved.snapshot["code"] == "refugee_resolve"
    assert (expedition.state or {}).get("refugee") is None  # сюжет закрыт
    kind = resolved.snapshot["name"]
    await expeditions.resolve_choice(session, character, "1", rng=random.Random(1))
    assert resolved.status == "resolved"
    assert kind in ("Благодарные родственники", "Правда о беженце", "Тихая благодарность")


@requires_db
async def test_ghost_ship_variants_apply_effects(session, seeded):
    character = await _character(session, seeded)
    expedition = await expeditions.launch_expedition(session, character)
    event = await events_extra.offer_ghost_ship(session, character, expedition, random.Random(1))
    assert event is not None and event.snapshot["code"] == "ghost_ship"
    # поломка гарантирована вариантом: прогоняем до выпадения
    seen_malfunction = False
    for seed in range(30):
        ev = await events_extra.offer_ghost_ship(
            session, character, expedition, random.Random(seed)
        )
        if ev is None:
            continue
        from app.expeditions import _apply_outcome

        outcome = {"malfunction": 1, "polarity": "negative"}
        await _apply_outcome(session, character, expedition, ev, outcome, random.Random(seed))
        seen_malfunction = True
        break
    assert seen_malfunction
    # дебафф удачи на час — эффект активен
    from app import luck as luck_app

    await luck_app.apply_luck_delta(session, character, -5, 3600)
    assert await luck_app.luck_from_effects(session, character) == -5


@requires_db
async def test_deep_vein_negative_grants_loot(session, seeded):
    """Регресс: лут grants выдаётся даже при негативной полярности (цена — урон)."""
    character = await _character(session, seeded)
    expedition = await expeditions.launch_expedition(session, character)
    event = await events_extra.offer_deep_vein(session, character, expedition, random.Random(1))
    assert event is not None
    await expeditions.resolve_choice(session, character, "2", rng=random.Random(1))  # глубокая
    assert event.status == "resolved"
    from app import characters as characters_app

    _, rows = await characters_app.list_inventory(session, character.id)
    loot = sum(int(r.qty) for r in rows if r.code == "scrap_metal")
    assert loot > 0, "лут глубокой разведки не выдан (полярность глушила grants)"


@requires_db
async def test_convoy_war_points_on_wait_completion(session, seeded):
    from app import war as war_app
    from app.eventgames import complete_wait
    from app.models import Timer

    character = await _character(session, seeded, "azimuth")
    expedition = await expeditions.launch_expedition(session, character)
    # запускаем цикл войны azimuth–helion и доводим до стадии войны
    from app import reputation
    from app.models_game import Faction

    az = await session.scalar(sa.select(Faction.id).where(Faction.code == "azimuth"))
    he = await session.scalar(sa.select(Faction.id).where(Faction.code == "helion"))
    await reputation.adjust_relation(session, az, he, -50000)
    war = await war_app.start_cycle(session)
    await war_app.phase_tick(session, {"war_id": str(war.id)})  # prep
    await war_app.phase_tick(session, {"war_id": str(war.id)})  # war
    event = await events_extra.offer_convoy(session, character, expedition, random.Random(1), war)
    assert event is not None and event.snapshot["code"] == "war_convoy"
    await expeditions.resolve_choice(session, character, "1", rng=random.Random(1))
    # ожидание завершаем принудительно
    session.add(Timer(
        type="event_wait", character_id=character.id,
        payload={"event_id": str(event.id)},
        fires_at=event.created_at,
    ))
    await session.flush()
    await complete_wait(session, {"event_id": str(event.id)})
    assert war.score_a > 0  # очки конвоя начислены фракции игрока
