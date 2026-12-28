"""Долгоживущие события (ТЗ): «Ожидание» и «Поиск на планете»."""
import random
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from app import characters, economy, eventgames, expeditions
from app.models import Timer
from app.models_game import Character, ExpeditionEvent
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


async def _forced_event(session, character, code: str) -> ExpeditionEvent:
    """Экспедиция с принудительным событием и выбором ключа «1»."""
    expedition = await expeditions.launch_expedition(session, character)
    expedition.event_queue = [code]
    expedition.queue_pos = 0
    await session.execute(
        sa.text(
            "UPDATE config_params SET value='0' WHERE key IN "
            "('pvp.chance_pct','neutral.dispute_chance_pct','neutral.help_chance_pct','neutral.relic_chance_pct','expedition.faction_quest_chance_pct',"
            "'expedition.trader_chance_pct','expedition.fuel_cache_low_pct',"
            "'expedition.fuel_cache_critical_pct')"
        )
    )
    await session.flush()
    from datetime import timedelta

    await expeditions.proceed(session, character, rng=random.Random(1))
    expedition.next_event_at = datetime.now(UTC) - timedelta(seconds=1)
    await session.flush()
    await expeditions.arrive_event(
        session, {"expedition_id": str(expedition.id)}, rng=random.Random(1)
    )
    event: ExpeditionEvent | None = await session.scalar(
        sa.select(ExpeditionEvent)
        .where(ExpeditionEvent.expedition_id == expedition.id)
        .order_by(ExpeditionEvent.seq.desc())
        .limit(1)
    )
    assert event is not None and event.snapshot["code"] == code
    return event


async def _expire_deadline(session, event) -> None:
    """Просрочить окно реакции поиска (guard по deadline в обработчике)."""
    state = dict((event.resolution or {})["search"])
    state["deadline"] = (datetime.now(UTC) - timedelta(seconds=1)).isoformat()
    event.resolution = {**(event.resolution or {}), "search": state}
    await session.flush()


async def _fire(session, bus, timer_type: str) -> None:
    await session.execute(
        sa.update(Timer)
        .where(Timer.type == timer_type, Timer.status == "pending")
        .values(fires_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    await session.flush()
    handlers = await build_timer_handlers()
    assert await bus.run_due_timers(timer_handlers=handlers, session=session) >= 1




@requires_db
async def test_wait_full_cycle_rewards(session, seeded, bus):
    """Ожидание (ТЗ): 20 мин → награда (кванты); выборы заблокированы."""
    character = await _character(session, seeded)
    event = await _forced_event(session, character, "radar_station_wait")
    await expeditions.resolve_choice(session, character, "1", rng=random.Random(1))
    await session.refresh(event)
    assert event.status == "offered"
    assert (event.resolution or {}).get("wait_pending")

    # повторный выбор заблокирован
    with pytest.raises(DomainError) as exc_info:
        await expeditions.resolve_choice(session, character, "2", rng=random.Random(1))
    assert exc_info.value.code == "event_busy"

    wallet_before = (await economy.get_wallet(session, character.id, economy.QUANT)).balance
    await _fire(session, bus, "event_wait")
    await session.refresh(event)
    assert event.status == "resolved"
    assert (event.resolution or {}).get("game_result") == "wait_done"
    _, rows = await characters.list_inventory(session, character.id)
    kits = sum(r.qty for r in rows if r.code == "repair_kit")
    assert kits == 5  # старт 5; ремкомплекты из событий не выпадают (ТЗ)
    wallet_after = (await economy.get_wallet(session, character.id, economy.QUANT)).balance
    assert 200 <= wallet_after - wallet_before <= 400  # дельта: туториал мог начислить своё


@requires_db
async def test_wait_abort_no_reward(session, seeded, bus):
    """Прерывание ожидания — без награды (ТЗ)."""
    character = await _character(session, seeded)
    event = await _forced_event(session, character, "radar_station_wait")
    await expeditions.resolve_choice(session, character, "1", rng=random.Random(1))
    wallet_before = (await economy.get_wallet(session, character.id, economy.QUANT)).balance
    text = await eventgames.abort_wait(session, character)
    assert "прервано" in text
    await session.refresh(event)
    assert event.status == "resolved"
    assert (event.resolution or {}).get("game_result") == "wait_aborted"
    wallet = await economy.get_wallet(session, character.id, economy.QUANT)
    assert wallet.balance == wallet_before  # награды за ожидание нет
    # таймер отменён — повторное срабатывание не выдаст награду
    await session.execute(
        sa.update(Timer)
        .where(Timer.type == "event_wait")
        .values(fires_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    await session.flush()
    handlers = await build_timer_handlers()
    await bus.run_due_timers(timer_handlers=handlers, session=session)
    assert (
        await economy.get_wallet(session, character.id, economy.QUANT)
    ).balance == wallet_before  # и после «срабатывания» отменённого таймера


@requires_db
async def test_search_take_in_time_reward_and_bonus(session, seeded, bus):
    """Поиск (ТЗ): сигнал → реакция в окне → награда; бонус попыток (форс 100%)."""
    character = await _character(session, seeded)
    await session.execute(
        sa.text("UPDATE config_params SET value='100' WHERE key='search.bonus_chance_pct'")
    )
    event = await _forced_event(session, character, "planet_search")
    await expeditions.resolve_choice(session, character, "1", rng=random.Random(1))

    text = await eventgames.search_go(session, character)
    assert "Поиски начались" in text
    await _fire(session, bus, "event_search_react")
    await session.refresh(event)
    state = (event.resolution or {})["search"]
    assert state["phase"] == "react"

    wallet_before = (await economy.get_wallet(session, character.id, economy.QUANT)).balance
    text = await eventgames.search_take(session, character)
    assert "Находка взята" in text and "Бонус" in text
    await session.refresh(event)
    state = (event.resolution or {})["search"]
    # потратили 1, бонус 1-3 → осталось 3-5, фаза снова idle
    assert state["phase"] == "idle"
    assert 3 <= int(state["attempts_left"]) <= 5
    wallet_after = (await economy.get_wallet(session, character.id, economy.QUANT)).balance
    assert 50 <= wallet_after - wallet_before <= 150


@requires_db
async def test_search_expire_burns_attempt_and_ends(session, seeded, bus):
    """Поиск (ТЗ): просроченная реакция сжигает попытку; 0 попыток — конец события."""
    character = await _character(session, seeded)
    await session.execute(
        sa.text("UPDATE config_params SET value='0' WHERE key='search.bonus_chance_pct'")
    )
    event = await _forced_event(session, character, "planet_search")
    await expeditions.resolve_choice(session, character, "1", rng=random.Random(1))

    for expected_left in (2, 1):
        await eventgames.search_go(session, character)
        await _fire(session, bus, "event_search_react")
        await session.refresh(event)
        await _expire_deadline(session, event)
        await _fire(session, bus, "event_search_expire")
        await session.refresh(event)
        state = (event.resolution or {})["search"]
        assert state["phase"] == "idle" and int(state["attempts_left"]) == expected_left

    # последняя попытка: просрочка завершает событие
    await eventgames.search_go(session, character)
    await _fire(session, bus, "event_search_react")
    await session.refresh(event)
    await _expire_deadline(session, event)
    await _fire(session, bus, "event_search_expire")
    await session.refresh(event)
    assert event.status == "resolved"
    assert (event.resolution or {}).get("game_result") == "search_попытки исчерпаны"


@requires_db
async def test_search_leave_ends_event(session, seeded):
    """Уход с планеты завершает событие с текущим результатом (ТЗ)."""
    character = await _character(session, seeded)
    event = await _forced_event(session, character, "planet_search")
    await expeditions.resolve_choice(session, character, "1", rng=random.Random(1))
    summary = await eventgames.search_leave(session, character)
    assert "Поиски завершены" in summary
    await session.refresh(event)
    assert event.status == "resolved"


@requires_db
async def test_wait_no_status_until_done(session, seeded, bus):
    """«Состояние корабля» не выводится при старте ожидания — только по завершении."""
    from app.models import Outbox

    character = await _character(session, seeded)
    event = await _forced_event(session, character, "radar_station_wait")
    await expeditions.resolve_choice(session, character, "1", rng=random.Random(1))

    rows = (
        await session.scalars(
            sa.select(Outbox.text).where(
                Outbox.character_id == character.id,
                Outbox.text.like("%Состояние корабля%"),
            )
        )
    ).all()
    assert not rows  # преждевременного статуса нет

    # ожидание завершилось по таймеру → статус появился
    await _fire(session, bus, "event_wait")
    rows = (
        await session.scalars(
            sa.select(Outbox.text).where(
                Outbox.character_id == character.id,
                Outbox.text.like("%Состояние корабля%"),
            )
        )
    ).all()
    assert len(rows) == 1
    await session.refresh(event)
    assert event.status == "resolved"


@requires_db
async def test_wait_pending_text_has_local_time(session, seeded):
    """Текст ожидания: «…запланированы до HH:MM» по местному времени (ТЗ)."""
    from app.expeditions import describe_event

    character = await _character(session, seeded)
    event = await _forced_event(session, character, "radar_station_wait")
    await expeditions.resolve_choice(session, character, "1", rng=random.Random(1))
    await session.refresh(event)
    text = describe_event(event, lang="ru", header=False)
    assert "персоналу станции" in text
    assert "до " in text and ":" in text.split("до ")[1][:6]
    assert "UTC" not in text


@requires_db
async def test_radar_station_no_decline_button(session, seeded):
    """У станции радара свой «Пройти мимо» — decline запрещён (ТЗ)."""
    character = await _character(session, seeded)
    event = await _forced_event(session, character, "radar_station_wait")
    assert event.snapshot.get("can_refuse") is False
    with pytest.raises(DomainError):
        await expeditions.decline_event(session, character)
