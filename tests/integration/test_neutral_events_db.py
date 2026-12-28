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
    """Астероидный рой (ТЗ): пауза без кнопок → сигнал → уклонение; просрочка — урон 10%."""
    from app.models_game import Ship

    character = await _character(session, seeded)
    event = await _forced_event(session, character, "asteroid_swarm")
    await expeditions.resolve_choice(session, character, "1", rng=random.Random(1))
    await session.refresh(event)
    state = (event.resolution or {})["dodge"]
    assert state["phase"] == "wait"
    assert 8 <= int(state["waves_left"]) <= 15

    # до сигнала кнопка недоступна
    with pytest.raises(DomainError):
        await eventgames.dodge_evade(session, character)

    # укорачиваем рой до двух волн для теста
    state["waves_left"] = 2
    event.resolution = {**(event.resolution or {}), "dodge": state}
    await session.flush()

    ship = await session.get(Ship, character.id)
    assert ship is not None
    hull_before = ship.current_hull
    wallet_before = (await economy.get_wallet(session, character.id, economy.QUANT)).balance

    handlers = await build_timer_handlers()

    # сигнал первой волны → уклоняемся
    await _fire_dodge_signal(session, bus, handlers)
    text = await eventgames.dodge_evade(session, character)
    assert "Уклонились" in text
    await session.refresh(event)
    assert (event.resolution or {})["dodge"]["phase"] == "wait"

    # сигнал второй волны → просрочка: дедлайн и таймер в прошлое
    await _fire_dodge_signal(session, bus, handlers)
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
    await bus.run_due_timers(timer_handlers=handlers, session=session)

    await session.refresh(event)
    assert event.status == "resolved"
    await session.refresh(ship)
    assert ship.current_hull == hull_before - 10  # 10% от 100
    # награды за чистое прохождение нет (было попадание)
    wallet_after = (await economy.get_wallet(session, character.id, economy.QUANT)).balance
    assert wallet_after == wallet_before


async def _fire_dodge_signal(session, bus, handlers) -> None:
    """Прокрутить паузу: сигнал → окно реакции."""
    await session.execute(
        sa.update(Timer)
        .where(Timer.type == "event_dodge_signal", Timer.status == "pending")
        .values(fires_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    await session.flush()
    await bus.run_due_timers(timer_handlers=handlers, session=session)


@requires_db
async def test_dodge_perfect_run_reward(session, seeded, bus):
    """Все волны уклонены — награда квантов (ТЗ)."""
    character = await _character(session, seeded)
    event = await _forced_event(session, character, "asteroid_swarm")
    await expeditions.resolve_choice(session, character, "1", rng=random.Random(1))
    await session.refresh(event)
    state = (event.resolution or {})["dodge"]
    state["waves_left"] = 1  # одна волна для теста
    event.resolution = {**(event.resolution or {}), "dodge": state}
    await session.flush()

    wallet_before = (await economy.get_wallet(session, character.id, economy.QUANT)).balance
    handlers = await build_timer_handlers()
    await _fire_dodge_signal(session, bus, handlers)
    text = await eventgames.dodge_evade(session, character)
    assert "без царапин" in text
    await session.refresh(event)
    assert event.status == "resolved"
    wallet_after = (await economy.get_wallet(session, character.id, economy.QUANT)).balance
    assert 80 <= wallet_after - wallet_before <= 150


@requires_db
async def test_dodge_cannot_refuse(session, seeded):
    """«Пропустить» у роя недоступен (ТЗ): can_refuse=false."""
    character = await _character(session, seeded)
    event = await _forced_event(session, character, "asteroid_swarm")
    assert event.snapshot.get("can_refuse") is False
    with pytest.raises(DomainError):
        await expeditions.decline_event(session, character)


@requires_db
async def test_dodge_bypass_costs_fuel(session, seeded):
    """Облёт роя: −10 топлива, без награды; проход полем топливо не тратит (ТЗ)."""
    from app.models_game import Expedition, Ship

    character = await _character(session, seeded)
    ship = await session.get(Ship, character.id)
    ship.fuel = 50
    event = await _forced_event(session, character, "asteroid_swarm")
    expedition = await session.get(Expedition, event.expedition_id)
    fuel_before = expedition.fuel_remaining

    await expeditions.resolve_choice(session, character, "2", rng=random.Random(1))
    await session.refresh(expedition)
    assert expedition.fuel_remaining == fuel_before - 10
    await session.refresh(event)
    assert event.status == "resolved"


@requires_db
async def test_trader_goods_branch_price_and_sale(session, seeded):
    """Скупщик (0096): 50/50 выкупает крафтовые торговые товары по цене рынка + наценка."""
    character = await _character(session, seeded)
    expedition = await expeditions.launch_expedition(session, character)
    await characters.grant_items(session, character, code="trade_rations", qty=5)
    await session.flush()

    event = await neutral_events.offer_relic_trader(
        session, character, expedition, random.Random(1)  # goods-ветка
    )
    assert event is not None
    sale = event.snapshot["script"]["choices"][0]["outcome"]["trader_sale"]
    assert sale["item"] == "trade_rations" and sale["qty"] == 3  # лимит выкупа
    # цена: база 40 + 7% = 43 (сделок на аукционе нет)
    assert sale["price"] == 43

    wallet_before = (await economy.get_wallet(session, character.id, economy.QUANT)).balance
    await expeditions.resolve_choice(session, character, "1", rng=random.Random(1))
    _, rows = await characters.list_inventory(session, character.id)
    assert sum(r.qty for r in rows if r.code == "trade_rations") == 2  # 5 − 3
    wallet_after = (await economy.get_wallet(session, character.id, economy.QUANT)).balance
    assert wallet_after - wallet_before == 3 * 43


@requires_db
async def test_trader_goods_price_clamps_and_market_avg(session, seeded):
    """Цена выкупа: средняя 7д при достаточной выборке, иначе базовая; рамки ±clamp%."""
    await characters.grant_items(session, (await _character(session, seeded)), code="trade_cell", qty=1)
    # без сделок — база 260 + 7% = 278
    price = await neutral_events.trader_goods_price(session, "trade_cell")
    assert price == 278
    # наценка укладывается в рамки ±30% от базовой
    assert 260 * 0.7 <= price <= 260 * 1.3
