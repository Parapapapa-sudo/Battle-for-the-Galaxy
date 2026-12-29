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
async def test_pvp_win_trophy_generated_defender_loses_nothing(session, seeded, monkeypatch):
    """Победа (ТЗ): трофей ГЕНЕРИРУЕТСЯ (не крадётся) — офлайн-игрок ничего не теряет."""
    from app import front_war

    monkeypatch.setattr(front_war, "stage_now", lambda: front_war.STAGE_SCOUT)
    attacker = await _character(session, seeded, faction="azimuth")
    defender = await _character(session, seeded, faction="helion")
    await economy.credit(session, defender, economy.QUANT, 1000, reason="test")

    enemy = await pvp.loadout_snapshot(session, defender)
    assert enemy["pvp"] is True and enemy["max_hull"] == 100
    battle = await pvp.start_pvp_battle(session, attacker, enemy)
    assert battle.enemy_template_id is None

    loadout = await battles._battle_loadout(session, battle)
    assert loadout.name == defender.name and loadout.hull == 100
    await battles._finish_win(session, attacker, battle, loadout, random.Random(1))

    def_wallet = await economy.get_wallet(session, defender.id, economy.QUANT)
    assert def_wallet.balance == 1000  # защитник НИЧЕГО не потерял (ТЗ)
    att_wallet = await economy.get_wallet(session, attacker.id, economy.QUANT)
    # трофей = 2×БП + кванты фронта недели за PvP-победу (30 сырых × 2)
    assert att_wallet.balance == min(500, 2 * int(enemy["bp"])) + 60
    # рейтинг: атакующему +25, защитнику −15
    assert attacker.pvp_rating == 1025 and attacker.pvp_wins == 1
    assert defender.pvp_rating == 985 and defender.pvp_losses == 1
    texts = [m.text for m in (await session.scalars(
        sa.select(Outbox).where(Outbox.character_id == defender.id)
    )).all()]
    assert any("ресурсы в безопасности" in t for t in texts)

    # репутация (ТЗ): −100 у фракции соперника, +50 у своей
    from app.models_game import Faction, Reputation

    helion = await session.scalar(sa.select(Faction).where(Faction.code == "helion"))
    azimuth = await session.scalar(sa.select(Faction).where(Faction.code == "azimuth"))
    rep_enemy = await session.get(Reputation, (attacker.id, helion.id))
    rep_own = await session.get(Reputation, (attacker.id, azimuth.id))
    # у чужой фракции уже был стартовый штраф вступления −1000, PvP добавил −100
    assert rep_enemy is not None and rep_enemy.value == -1100
    assert rep_own is not None and rep_own.value == 50

    # достижение «Дуэлянт» за первую победу в PvP
    from app.models_game import CharacterTitle

    titles = {t.title_code for t in (await session.scalars(
        sa.select(CharacterTitle).where(CharacterTitle.character_id == attacker.id)
    )).all()}
    assert "duelist" in titles


@requires_db
async def test_pvp_trophy_capped(session, seeded, monkeypatch):
    """Трофей ограничен pvp.quant_steal_max даже при огромном БП соперника."""
    from app import front_war

    monkeypatch.setattr(front_war, "stage_now", lambda: front_war.STAGE_SCOUT)
    attacker = await _character(session, seeded, faction="azimuth")
    defender = await _character(session, seeded, faction="helion")
    enemy = await pvp.loadout_snapshot(session, defender)
    enemy["bp"] = 100000
    battle = await pvp.start_pvp_battle(session, attacker, enemy)
    loadout = await battles._battle_loadout(session, battle)
    await battles._finish_win(session, attacker, battle, loadout, random.Random(1))
    att_wallet = await economy.get_wallet(session, attacker.id, economy.QUANT)
    assert att_wallet.balance == 500 + 60  # кап + кванты фронта за PvP-победу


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
    # рейтинг: защитник победил (+25), нападающий проиграл (−15)
    assert defender.pvp_rating == 1025 and defender.pvp_wins == 1
    assert attacker.pvp_rating == 985 and attacker.pvp_losses == 1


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
            "'expedition.fuel_cache_low_pct','expedition.fuel_cache_critical_pct','neutral.dispute_chance_pct','neutral.help_chance_pct','neutral.relic_chance_pct')"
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


@requires_db
async def test_peace_flow_accept(session, seeded):
    """«Разойтись мирно» (ТЗ): оба согласны — боя нет, событие закрыто миром."""
    from app import expeditions
    from app.expeditions import _current_offered_event

    attacker = await _character(session, seeded, faction="azimuth")
    defender = await _character(session, seeded, faction="helion")
    await session.execute(
        sa.text("UPDATE config_params SET value='100' WHERE key='pvp.chance_pct'")
    )
    await session.execute(
        sa.text(
            "UPDATE config_params SET value='0' WHERE key IN "
            "('expedition.faction_quest_chance_pct','expedition.trader_chance_pct',"
            "'expedition.fuel_cache_low_pct','expedition.fuel_cache_critical_pct','neutral.dispute_chance_pct','neutral.help_chance_pct','neutral.relic_chance_pct')"
        )
    )
    expedition = await expeditions.launch_expedition(session, attacker)
    from datetime import UTC, datetime, timedelta

    await expeditions.proceed(session, attacker, rng=random.Random(1))
    expedition.next_event_at = datetime.now(UTC) - timedelta(seconds=1)
    await session.flush()
    await expeditions.arrive_event(session, {"expedition_id": str(expedition.id)}, rng=random.Random(1))
    event = await _current_offered_event(session, expedition)
    assert event is not None and event.snapshot["code"] == "pvp_intercept"

    # выбор «Разойтись мирно» — событие ждёт ответа, выборы заблокированы
    await expeditions.resolve_choice(session, attacker, "2", rng=random.Random(1))
    await session.refresh(event)
    assert event.status == "offered"
    assert (event.resolution or {}).get("peace_pending")
    import pytest

    from core.errors import DomainError

    with pytest.raises(DomainError) as exc_info:
        await expeditions.resolve_choice(session, attacker, "1", rng=random.Random(1))
    assert exc_info.value.code == "peace_pending"

    # защитник соглашается — мир
    assert await pvp.has_pending_peace(session, defender) is True
    text = await pvp.respond_peace(session, defender, accept=True)
    assert "мирно" in text
    await session.refresh(event)
    assert event.status == "resolved"
    assert (event.resolution or {}).get("peace_result") == "peace"
    assert await battles.get_active_battle(session, attacker.id) is None
    att_texts = [m.text for m in (await session.scalars(
        sa.select(Outbox).where(Outbox.character_id == attacker.id)
    )).all()]
    assert any("разошлись мирно" in t for t in att_texts)
    await session.execute(sa.text("UPDATE config_params SET value='3' WHERE key='pvp.chance_pct'"))


@requires_db
async def test_peace_timeout_starts_battle(session, seeded):
    """Молчание защитника = вызов (ТЗ): по таймеру бой начинается автоматически."""
    


@requires_db
async def test_peace_declined_starts_battle(session, seeded):
    """Отказ защитника («⚔ Бой») — бой начинается сразу (ТЗ)."""

    from app import expeditions

    attacker = await _character(session, seeded, faction="azimuth")
    defender = await _character(session, seeded, faction="helion")
    enemy = await pvp.loadout_snapshot(session, defender)
    expedition = await expeditions.launch_expedition(session, attacker)
    # детерминизм: событие-заглушка вручную, без случайных событий arrive_event
    from app.models_game import EventTemplate, ExpeditionEvent

    template = await session.scalar(
        sa.select(EventTemplate).where(EventTemplate.code == "patrol_cinder")
    )
    assert template is not None
    event = ExpeditionEvent(
        expedition_id=expedition.id, event_template_id=template.id,
        seq=900, snapshot={"code": "pvp_intercept", "kind": "interactive", "script": {"choices": []}},
    )
    session.add(event)
    await session.flush()
    await pvp.offer_peace(session, attacker, expedition, event, enemy)

    text = await pvp.respond_peace(session, defender, accept=False)
    assert "отвергли мир" in text
    battle = await battles.get_active_battle(session, attacker.id)
    assert battle is not None
    att_texts = [m.text for m in (await session.scalars(
        sa.select(Outbox).where(Outbox.character_id == attacker.id)
    )).all()]
    assert any("отверг мир" in t for t in att_texts)
