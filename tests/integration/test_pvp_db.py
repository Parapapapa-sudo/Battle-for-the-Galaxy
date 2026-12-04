"""PvP-перехваты (ТЗ, MVP): подбор по боевому потенциалу, бой с тенью, трофеи."""
import random
import uuid

import sqlalchemy as sa

from app import battles, characters, economy, pvp
from app.models import Outbox
from app.models_game import Character
from tests.conftest import requires_db


async def _character(session, seeded, faction: str = "azimuth") -> Character:
    account, _ = await characters.get_or_create_account(
        session, platform="console", platform_user_id=f"user-{uuid.uuid4().hex[:12]}"
    )
    character = await characters.create_character(
        session,
        account_id=account.id,
        name=f"Капитан{uuid.uuid4().hex[:6]}",
        faction_code=faction,
    )
    await session.flush()
    return character


@requires_db
async def test_matchmaking_bp_spread_and_no_own_faction(session, seeded):
    """Подбор (ТЗ): соперник в ±spread БП, своей фракции — нет."""
    attacker = await _character(session, seeded, faction="azimuth")
    friend = await _character(session, seeded, faction="azimuth")   # своя фракция
    rival = await _character(session, seeded, faction="helion")     # чужая, равный БП
    for _ in range(3):
        strong = await _character(session, seeded, faction="cinder")  # БП далеко
        # сильно усиливаем, чтобы выпасть из ±20%
        from app.models_game import Ship
        ship = await session.get(Ship, strong.id)
        ship.base_max_hull = 100000
        await session.flush()

    found = set()
    for seed in range(10):
        opponent = await pvp.find_opponent(session, attacker, random.Random(seed))
        if opponent is not None:
            found.add(opponent.id)
    assert friend.id not in found  # своих не перехватываем
    assert rival.id in found  # равный по БП чужак доступен


@requires_db
async def test_pvp_battle_win_steals_quant_and_notifies(session, seeded):
    """Победа (ТЗ): трофей — доля квантов защитника; защитник получает уведомление."""
    attacker = await _character(session, seeded, faction="azimuth")
    defender = await _character(session, seeded, faction="helion")
    await economy.credit(session, defender, economy.QUANT, 1000, reason="test")

    enemy = await pvp.loadout_snapshot(session, defender)
    assert enemy["pvp"] is True and enemy["max_hull"] == 100
    battle = await pvp.start_pvp_battle(session, attacker, enemy)
    assert battle.enemy_template_id is None
    assert battle.enemy_snapshot["name"] == defender.name

    # loadout строится из снапшота, а не из шаблона
    loadout = await battles._battle_loadout(session, battle)
    assert loadout.name == defender.name and loadout.hull == 100

    await battles._finish_win(session, attacker, battle, loadout, random.Random(1))

    def_wallet = await economy.get_wallet(session, defender.id, economy.QUANT)
    att_wallet = await economy.get_wallet(session, attacker.id, economy.QUANT)
    assert def_wallet.balance == 900  # −10%
    assert att_wallet.balance >= 100  # трофей (плюс могли быть свои)
    texts = [m.text for m in (await session.scalars(
        sa.select(Outbox).where(Outbox.character_id == defender.id)
    )).all()]
    assert any("перехватил вас" in t and "Потеряно 100 квантов" in t for t in texts)


@requires_db
async def test_pvp_steal_capped(session, seeded):
    """Трофей ограничен pvp.quant_steal_max."""
    attacker = await _character(session, seeded, faction="azimuth")
    defender = await _character(session, seeded, faction="helion")
    await economy.credit(session, defender, economy.QUANT, 100000, reason="test")
    enemy = await pvp.loadout_snapshot(session, defender)
    battle = await pvp.start_pvp_battle(session, attacker, enemy)
    loadout = await battles._battle_loadout(session, battle)
    await battles._finish_win(session, attacker, battle, loadout, random.Random(1))
    def_wallet = await economy.get_wallet(session, defender.id, economy.QUANT)
    assert def_wallet.balance == 100000 - 500  # кап 500


@requires_db
async def test_pvp_loss_notifies_defender(session, seeded):
    """Поражение нападающего: обычный проигрыш + «ваш корабль отбился» защитнику."""
    attacker = await _character(session, seeded, faction="azimuth")
    defender = await _character(session, seeded, faction="helion")
    enemy = await pvp.loadout_snapshot(session, defender)
    battle = await pvp.start_pvp_battle(session, attacker, enemy)
    await battles._finish_loss(session, attacker, battle, random.Random(1))
    texts = [m.text for m in (await session.scalars(
        sa.select(Outbox).where(Outbox.character_id == defender.id)
    )).all()]
    assert any("отбился" in t for t in texts)
    def_wallet = await economy.get_wallet(session, defender.id, economy.QUANT)
    assert def_wallet.balance == 0  # защитник ничего не теряет при победе


@requires_db
async def test_intercept_event_flow(session, seeded):
    """Сквозной сценарий (ТЗ): перехват как событие экспедиции → «Принять бой» → бой."""
    from app import expeditions

    attacker = await _character(session, seeded, faction="azimuth")
    await _character(session, seeded, faction="helion")  # кандидат в соперники
    await session.execute(
        sa.text("UPDATE config_params SET value='100' WHERE key='pvp.chance_pct'")
    )
    await session.execute(
        sa.text(
            "UPDATE config_params SET value='0' WHERE key IN "
            "('expedition.faction_quest_chance_pct','expedition.trader_chance_pct',"
            "'expedition.fuel_cache_low_pct','expedition.fuel_cache_critical_pct')"
        )
    )
    expedition = await expeditions.launch_expedition(session, attacker)
    from datetime import UTC, datetime, timedelta

    await expeditions.proceed(session, attacker, rng=random.Random(1))
    expedition.next_event_at = datetime.now(UTC) - timedelta(seconds=1)
    await session.flush()
    await expeditions.arrive_event(session, {"expedition_id": str(expedition.id)}, rng=random.Random(1))

    from app.expeditions import _current_offered_event

    event = await _current_offered_event(session, expedition)
    assert event is not None and event.snapshot["code"] == "pvp_intercept"
    assert "Перехват:" in event.snapshot["name"]
    assert event.snapshot["can_refuse"] is False

    await expeditions.resolve_choice(session, attacker, "1", rng=random.Random(1))
    battle = await battles.get_active_battle(session, attacker.id)
    assert battle is not None and battle.enemy_snapshot.get("pvp") is True
    effects = (event.resolution or {}).get("effects") or []
    assert any("Вы вступили в бой" in str(e) for e in effects)

    # «Проскочить» при 100% шансе побега — без боя
    await session.execute(
        sa.text("UPDATE config_params SET value='100' WHERE key='combat.retreat_chance_pct'")
    )
    await battles.player_retreat(session, attacker, rng=random.Random(1))
    await session.execute(sa.text("UPDATE config_params SET value='3' WHERE key='pvp.chance_pct'"))
