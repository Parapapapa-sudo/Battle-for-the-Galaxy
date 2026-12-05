"""Нейтральные события (ТЗ): спор, помощь, скупщик реликвий, уклонение от астероидов."""
import random
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from app import characters, economy, eventgames, expeditions, neutral_events
from app.models import Timer
from app.models_game import Character, Faction, Reputation
from app.timer_handlers import build_timer_handlers
from core.errors import DomainError
from tests.conftest import requires_db


async def _character(session, seeded) -> Character:
    account, _ = await characters.get_or_create_account(
        session, platform="console", platform_user_id=f"user-{uuid.uuid4().hex[:12]}"
    )
    character = await characters.create_character(
        session,
        account_id=account.id,
        name=f"Тестер{uuid.uuid4().hex[:6]}",
        faction_code="azimuth",
    )
    await session.flush()
    return character


async def _rep(session, character, faction_code: str) -> int:
    faction = await session.scalar(sa.select(Faction).where(Faction.code == faction_code))
    row = await session.get(Reputation, (character.id, faction.id))
    return int(row.value) if row else 0


async def _forced_event(session, character, code: str):
    expedition = await expeditions.launch_expedition(session, character)
    expedition.event_queue = [code]
    expedition.queue_pos = 0
    await session.execute(
        sa.text(
            "UPDATE config_params SET value='0' WHERE key IN "
            "('pvp.chance_pct','neutral.dispute_chance_pct','neutral.help_chance_pct',"
            "'neutral.relic_chance_pct','expedition.faction_quest_chance_pct',"
            "'expedition.trader_chance_pct','expedition.fuel_cache_low_pct',"
            "'expedition.fuel_cache_critical_pct')"
        )
    )
    await session.flush()
    await expeditions.proceed(session, character, rng=random.Random(1))
    expedition.next_event_at = datetime.now(UTC) - timedelta(seconds=1)
    await session.flush()
    await expeditions.arrive_event(
        session, {"expedition_id": str(expedition.id)}, rng=random.Random(1)
    )
    from app.expeditions import _current_offered_event

    event = await _current_offered_event(session, expedition)
    assert event is not None and event.snapshot["code"] == code
    return event


@requires_db
async def test_dispute_support_gives_rep_and_battle(session, seeded):
    """Спор (ТЗ): поддержка фракции → +репутация с ней и бой с противником другой."""
    character = await _character(session, seeded)
    expedition = await expeditions.launch_expedition(session, character)
    event = await neutral_events.offer_dispute(
        session, character, expedition, random.Random(1)
    )
    assert event is not None and event.snapshot["code"] == "neutral_dispute"
    choices = event.snapshot["script"]["choices"]
    assert len(choices) == 3  # две стороны + «пролететь мимо»

    support_code = choices[0]["outcome"]["dispute"]["support"]
    before = await _rep(session, character, support_code)
    await expeditions.resolve_choice(session, character, "1", rng=random.Random(1))
    assert await _rep(session, character, support_code) == before + 250

    from app.battles import get_active_battle

    battle = await get_active_battle(session, character.id)
    assert battle is not None  # бой с противником отвергнутой фракции
    against = choices[0]["outcome"]["dispute"]["against"]
    faction = await session.scalar(sa.select(Faction).where(Faction.code == against))
    from app.models_game import EnemyTemplate

    enemy = await session.get(EnemyTemplate, battle.enemy_template_id)
    assert enemy is not None and enemy.faction_id == faction.id


@requires_db
async def test_help_gives_rep_and_quants_for_parts(session, seeded):
    """Помощь (ТЗ): передал детали → кванты + репутация; нет деталей — понятная ошибка."""
    character = await _character(session, seeded)
    expedition = await expeditions.launch_expedition(session, character)
    event = await neutral_events.offer_help(session, character, expedition, random.Random(1))
    assert event is not None
    help_spec = event.snapshot["script"]["choices"][0]["outcome"]["help"]

    # деталей нет — выбор отклоняется, событие остаётся
    with pytest.raises(DomainError) as exc_info:
        await expeditions.resolve_choice(session, character, "1", rng=random.Random(1))
    assert exc_info.value.code == "no_item"

    await characters.grant_items(
        session, character, code=help_spec["item"], qty=help_spec["qty"], allow_loss=True
    )
    await session.flush()
    before = await _rep(session, character, help_spec["faction"])
    wallet_before = (await economy.get_wallet(session, character.id, economy.QUANT)).balance
    await expeditions.resolve_choice(session, character, "1", rng=random.Random(1))
    assert await _rep(session, character, help_spec["faction"]) == before + help_spec["rep"]
    wallet_after = (await economy.get_wallet(session, character.id, economy.QUANT)).balance
    assert wallet_after - wallet_before >= 50


@requires_db
async def test_relic_trader_buys_all_shards(session, seeded):
    """Скупщик (ТЗ): выкупает ВСЕ осколки по случайной цене + репутация; без осколков — нет события."""
    character = await _character(session, seeded)
    expedition = await expeditions.launch_expedition(session, character)
    # без осколков событие не предлагается
    assert await neutral_events.offer_relic_trader(
        session, character, expedition, random.Random(1)
    ) is None

    await characters.grant_items(session, character, code="relic_shard", qty=3)
    await session.flush()
    event = await neutral_events.offer_relic_trader(
        session, character, expedition, random.Random(1)
    )
    assert event is not None
    sale = event.snapshot["script"]["choices"][0]["outcome"]["relic_sale"]
    assert 100 <= sale["price"] <= 500

    wallet_before = (await economy.get_wallet(session, character.id, economy.QUANT)).balance
    before = await _rep(session, character, sale["faction"])
    await expeditions.resolve_choice(session, character, "1", rng=random.Random(1))
    _, rows = await characters.list_inventory(session, character.id)
    assert sum(r.qty for r in rows if r.code == "relic_shard") == 0  # выкуплены все
    wallet_after = (await economy.get_wallet(session, character.id, economy.QUANT)).balance
    assert wallet_after - wallet_before == 3 * sale["price"]
    assert await _rep(session, character, sale["faction"]) == before + 150


@requires_db
async def test_dodge_success_and_fail(session, seeded, bus):
    """Астероидный рой (ТЗ): уклонение в окно — без урона; просрочка — урон."""
    from app.models_game import Ship

    character = await _character(session, seeded)
    event = await _forced_event(session, character, "asteroid_swarm")
    await expeditions.resolve_choice(session, character, "1", rng=random.Random(1))
    await session.refresh(event)
    state = (event.resolution or {})["dodge"]
    assert state["waves_left"] == 3

    ship = await session.get(Ship, character.id)
    assert ship is not None
    hull_before = ship.current_hull
    wallet_before = (await economy.get_wallet(session, character.id, economy.QUANT)).balance

    # две волны уклоняемся, третью просыпаем
    await eventgames.dodge_evade(session, character)
    await eventgames.dodge_evade(session, character)
    await session.refresh(event)
    state = dict((event.resolution or {})["dodge"])
    state["deadline"] = (datetime.now(UTC) - timedelta(seconds=1)).isoformat()
    event.resolution = {**(event.resolution or {}), "dodge": state}
    await session.flush()
    await session.execute(
        sa.update(Timer)
        .where(Timer.type == "event_dodge_expire", Timer.status == "pending")
        .values(fires_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    await session.flush()
    handlers = await build_timer_handlers()
    await bus.run_due_timers(timer_handlers=handlers, session=session)

    await session.refresh(event)
    assert event.status == "resolved"
    await session.refresh(ship)
    assert ship.current_hull == hull_before - 5  # одна волна: 5% от 100
    # награды за чистое прохождение нет (было попадание)
    wallet_after = (await economy.get_wallet(session, character.id, economy.QUANT)).balance
    assert wallet_after == wallet_before


@requires_db
async def test_dodge_perfect_run_reward(session, seeded):
    """Все волны уклонены — награда квантов (ТЗ)."""
    character = await _character(session, seeded)
    event = await _forced_event(session, character, "asteroid_swarm")
    await expeditions.resolve_choice(session, character, "1", rng=random.Random(1))
    wallet_before = (await economy.get_wallet(session, character.id, economy.QUANT)).balance
    await eventgames.dodge_evade(session, character)
    await eventgames.dodge_evade(session, character)
    text = await eventgames.dodge_evade(session, character)
    assert "без царапин" in text
    await session.refresh(event)
    assert event.status == "resolved"
    wallet_after = (await economy.get_wallet(session, character.id, economy.QUANT)).balance
    assert 80 <= wallet_after - wallet_before <= 150
