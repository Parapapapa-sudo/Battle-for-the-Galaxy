"""Этап 3: экспедиции — топливо, события, три сценария возвращения, таймер прибытия.

Офлайн-заморозка (ТЗ) — структурная: фонового тикера экспедиции нет,
прогресс только по командам; проверяем косвенно: после launch "прошло время"
(изменение now в БД не требуется) — состояние не меняется без команд.
"""
import random
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import sqlalchemy as sa

from app import characters, expeditions
from app.models import Outbox, Timer
from app.models_game import EventTemplate, ExpeditionEvent, Ship
from core.errors import DomainError
from tests.conftest import requires_db


async def _character(session, seeded, fuel: int | None = None):
    account, _ = await characters.get_or_create_account(
        session, platform="console", platform_user_id=f"user-{uuid.uuid4().hex[:12]}"
    )
    character = await characters.create_character(
        session, account_id=account.id, name=f"Тестер{uuid.uuid4().hex[:6]}", faction_code="azimuth"
    )
    if fuel is not None:
        ship = await session.get(Ship, character.id)
        assert ship is not None
        ship.fuel = fuel
        await session.flush()
    return character


async def _outbox_texts(session, character) -> list[str]:
    rows = (
        await session.scalars(
            sa.select(Outbox).where(Outbox.character_id == character.id)
        )
    ).all()
    return [r.text for r in rows]



async def _skip_event(session, character, event) -> None:
    """Пропуск события в тестах: decline, а для боевых (отказ запрещён) —
    гарантированное «Проскочить» (шанс побега форсится в 100%)."""
    if event.snapshot.get("can_refuse", False):
        await expeditions.decline_event(session, character)
        return
    choices = event.snapshot["script"]["choices"]
    evade = next(
        (c for c in choices if "evade" in (c.get("outcome") or {})),
        None,
    )
    if evade is not None:
        await session.execute(
            sa.text("UPDATE config_params SET value='100' WHERE key='combat.retreat_chance_pct'")
        )
        await expeditions.resolve_choice(session, character, str(evade["key"]), rng=random.Random(1))
        return
    # свой «мирный» выход (Пройти мимо / Не рисковать и т.п.) — без долгих механик
    LONG_KEYS = {"battle", "dodge", "wait", "search", "pvp_battle", "pvp_peace", "help", "dispute", "relic_sale", "trader"}

    def _long(choice: dict[str, Any]) -> bool:
        outcomes: list[dict[str, Any]] = [choice.get("outcome") or {}]
        outcomes += [v or {} for v in choice.get("variants", [])]
        return any(LONG_KEYS & set(o.keys()) for o in outcomes)

    safe = next((c for c in choices if not _long(c)), None)
    assert safe is not None
    await expeditions.resolve_choice(session, character, str(safe["key"]), rng=random.Random(1))


async def _go(session, character, expedition, rng=None) -> ExpeditionEvent | None:
    """«Исследовать» + мгновенное прибытие события (в обход реальной задержки пути).

    proceed() отправляет корабль в путь (таймер exp_event); здесь доводим
    таймер до срабатывания напрямую. None — события нет (автовозврат по топливу).
    """
    rng = rng or random.Random(1)
    await expeditions.proceed(session, character, rng=rng)
    await session.refresh(expedition)
    if expedition.status != "active" or expedition.next_event_at is None:
        return None
    next_seq = expedition.queue_pos  # seq события, которое создаст arrive_event
    expedition.next_event_at = datetime.now(UTC) - timedelta(seconds=1)
    await session.flush()
    await expeditions.arrive_event(session, {"expedition_id": str(expedition.id)}, rng=rng)
    # None, если событие не создано (автовозврат по топливу)
    found: ExpeditionEvent | None = await session.scalar(
        sa.select(ExpeditionEvent).where(
            ExpeditionEvent.expedition_id == expedition.id,
            ExpeditionEvent.seq == next_seq,
        )
    )
    return found

@requires_db
async def test_launch_creates_expedition_with_queue(session, seeded):
    character = await _character(session, seeded, fuel=50)
    expedition = await expeditions.launch_expedition(session, character)

    assert expedition.status == "active"
    assert expedition.fuel_remaining == 50 == expedition.fuel_at_start
    assert len(expedition.event_queue) == 10  # config expedition.queue_length
    ship = await session.get(Ship, character.id)
    assert ship is not None and ship.status == "expedition"

    # повторный запуск невозможен (частичный уникальный индекс в БД)
    with pytest.raises(DomainError) as exc_info:
        await expeditions.launch_expedition(session, character)
    assert exc_info.value.code == "expedition_ongoing"


@requires_db
async def test_launch_requires_fuel(session, seeded):
    character = await _character(session, seeded, fuel=0)
    with pytest.raises(DomainError) as exc_info:
        await expeditions.launch_expedition(session, character)
    assert exc_info.value.code == "no_fuel"


@requires_db
async def test_go_spends_fuel_and_resolves_automatic_event(session, seeded):
    character = await _character(session, seeded, fuel=50)
    expedition = await expeditions.launch_expedition(session, character)
    before = expedition.fuel_remaining

    # очередь рандомна: крутим go, пока не встретим автоматическое событие
    for _ in range(20):
        event = await _go(session, character, expedition, rng=random.Random(1))
        if event is None:
            break
        if event.snapshot["kind"] == "interactive":
            await _skip_event(session, character, event)
        else:
            assert event.status == "resolved"  # автоматические закрываются сразу
            break
    ongoing = await expeditions.get_ongoing_expedition(session, character.id)
    assert ongoing is not None
    assert ongoing.fuel_remaining < before  # топливо потрачено (ТЗ)


@requires_db
async def test_interactive_event_choice_applies_grants(session, seeded):
    character = await _character(session, seeded, fuel=50)
    expedition = await expeditions.launch_expedition(session, character)

    # ищем интерактивное событие с ПРОСТЫМ первым выбором (без боя/ожидания/
    # поиска — они оставляют событие открытым), перебирая go/skip
    event = None
    for _ in range(25):
        event = await _go(session, character, expedition, rng=random.Random(7))
        if event is None:
            pytest.fail("топливо кончилось раньше, чем нашлось интерактивное событие")
        if event.snapshot["kind"] == "interactive":
            first = event.snapshot["script"]["choices"][0]
            if not any(
                k in (first.get("outcome") or {})
                for k in ("battle", "wait", "search", "dodge", "pvp_battle", "pvp_peace", "evade")
            ):
                break
            await _skip_event(session, character, event)
            continue
        # автоматическое событие уже разрешено — просто идём дальше
    else:
        pytest.fail("интерактивное событие не встретилось")
    assert event is not None

    # до выбора событие открыто; go во время него запрещён
    with pytest.raises(DomainError) as exc_info:
        await expeditions.proceed(session, character, rng=random.Random(1))
    assert exc_info.value.code == "event_pending"

    key = event.snapshot["script"]["choices"][0]["key"]
    await expeditions.resolve_choice(session, character, str(key), rng=random.Random(3))
    await session.refresh(event)
    assert event.status == "resolved"
    assert event.resolution is not None


@requires_db
async def test_decline_refusable_event_and_block_non_refusable(session, seeded):
    character = await _character(session, seeded, fuel=50)
    expedition = await expeditions.launch_expedition(session, character)

    for _ in range(25):
        event = await _go(session, character, expedition, rng=random.Random(11))
        if event is None:
            pytest.fail("топливо кончилось раньше времени")
        if event.snapshot["kind"] == "interactive":
            break
        # автоматическое событие уже разрешено — идём дальше

    assert event is not None
    await _skip_event(session, character, event)  # заглушки можно отклонить/проскочить
    await session.refresh(event)
    assert event.status in ("declined", "resolved")


@requires_db
async def test_voluntary_return_scenario(session, seeded):
    """Добровольное возвращение: без штрафа, топливо сохраняется, задержка + 2 сообщения."""
    character = await _character(session, seeded, fuel=50)
    expedition = await expeditions.launch_expedition(session, character)

    # во время активного события вернуться нельзя (ТЗ)
    for _ in range(25):
        event = await _go(session, character, expedition, rng=random.Random(5))
        if event is None:
            pytest.fail("топливо кончилось раньше времени")
        if event.snapshot["kind"] == "interactive":
            break
        # автоматическое событие уже разрешено — идём дальше
    assert event is not None
    with pytest.raises(DomainError) as exc_info:
        await expeditions.request_return(session, character)
    assert exc_info.value.code == "event_pending"
    await _skip_event(session, character, event)

    fuel_before = expedition.fuel_remaining
    await expeditions.request_return(session, character)
    await session.refresh(expedition)
    assert expedition.status == "returning"
    assert expedition.return_reason == "voluntary"
    assert expedition.return_eta is not None
    assert expedition.fuel_remaining == fuel_before  # топливо сохраняется (ТЗ)

    ship = await session.get(Ship, character.id)
    assert ship is not None and ship.status == "returning"

    # таймер прибытия поставлен
    timer = await session.scalar(
        sa.select(Timer).where(
            Timer.type == "exp_return_arrival", Timer.status == "pending"
        )
    )
    assert timer is not None

    # прибытие: worker-обработчик таймера; игрок попадает в основной зал (ТЗ)
    character.hall = "hq"
    await session.flush()
    await expeditions.arrive_expedition(session, {"expedition_id": str(expedition.id)})
    await session.refresh(expedition)
    assert expedition.status == "completed"
    assert expedition.arrived_at is not None
    ship = await session.get(Ship, character.id)
    assert ship is not None and ship.status == "dock"
    # остаток топлива экспедиции возвращается в бак корабля (для заправки в Мастерской)
    assert ship.fuel == expedition.fuel_remaining
    await session.refresh(character)
    assert character.hall == "main"

    # повторная обработка того же таймера — идемпотентна (ТЗ)
    await expeditions.arrive_expedition(session, {"expedition_id": str(expedition.id)})

    texts = await _outbox_texts(session, character)
    # «Возвращение началось» — ответ на команду (не дублируем в outbox);
    # прибытие уведомляет через outbox
    assert any("Прибыли в космопорт" in t for t in texts)


@requires_db
async def test_fuel_empty_return_scenario(session, seeded):
    """Исчерпание топлива: автовозврат + поломки. Состояние фиксируется (не DomainError)."""
    character = await _character(session, seeded, fuel=1)
    expedition = await expeditions.launch_expedition(session, character)

    # go пока топливо не кончится: любое событие стоит >= 1
    for _ in range(30):
        event = await _go(session, character, expedition, rng=random.Random(2))
        if event is None:
            break
        if event.snapshot["kind"] == "interactive":
            await _skip_event(session, character, event)
    # автовозврат по топливу приходит уведомлением в outbox
    texts = await _outbox_texts(session, character)
    assert any("Топливо исчерпано" in text for text in texts)

    await session.refresh(expedition)
    assert expedition.status == "returning"
    assert expedition.return_reason == "fuel_empty"
    ship = await session.get(Ship, character.id)
    assert ship is not None and ship.malfunctions >= 1  # поломки при автовозврате (ТЗ)


@requires_db
async def test_defeat_from_hull_damage_loses_part_of_loot(session, seeded):
    """Поражение: автовозврат, поломки, потеря доли добычи (только losable-предметы)."""
    character = await _character(session, seeded, fuel=50)
    expedition = await expeditions.launch_expedition(session, character)
    ship = await session.get(Ship, character.id)
    assert ship is not None
    ship.current_hull = 10

    # выдадим добычу напрямую и «провалим» событие с уроном > 10
    await characters.grant_items(session, character, code="scrap_metal", qty=40, allow_loss=True)
    quiet = await session.scalar(
        sa.select(EventTemplate).where(EventTemplate.code == "quiet_drift")
    )
    assert quiet is not None
    session.add(
        ExpeditionEvent(
            expedition_id=expedition.id,
            event_template_id=quiet.id,
            seq=900,
            status="resolved",
            snapshot={"code": "test", "name": "Тест", "kind": "automatic"},
            resolution={
                "outcome": {"message": "удар", "grants": [{"code": "scrap_metal", "qty": 40}]},
                "effects": [],
            },
            resolved_at=datetime.now(UTC),
        )
    )
    await session.flush()
    _, scrap_before = await characters.list_inventory(session, character.id)

    await expeditions._apply_defeat(session, character, expedition, random.Random(4))
    await session.refresh(expedition)
    assert expedition.status == "returning"
    assert expedition.return_reason == "defeat"
    ship = await session.get(Ship, character.id)
    assert ship is not None and ship.malfunctions >= 1

    # потерялась лишь часть (10–30% от 80 лома: стартовые 10 + 40 добычи + 40 выданных)
    # стартовые ресурсы «не затрагиваются» — но они фунгибельны со добычей; проверяем факт частичной потери
    _, scrap_after = await characters.list_inventory(session, character.id)
    qty_before = sum(r.qty for r in scrap_before if r.code == "scrap_metal")
    qty_after = sum(r.qty for r in scrap_after if r.code == "scrap_metal")
    assert qty_after < qty_before
    assert qty_after > qty_before * 0.5  # не всё потеряно


@requires_db
async def test_expedition_extends_queue_when_exhausted(session, seeded):
    """Экспедиции бесконечны по структуре (ТЗ): очередь пополняется."""
    character = await _character(session, seeded, fuel=50)
    expedition = await expeditions.launch_expedition(session, character)
    initial_len = len(expedition.event_queue)
    # проходим всю очередь (отклоняя события), топлива хватит при fuel_cost<=4: 50/1..4
    for _ in range(initial_len + 5):
        if expedition.status != "active":
            break
        event = await _go(session, character, expedition, rng=random.Random(9))
        if event is None:
            break
        if event.snapshot["kind"] == "interactive":
            await _skip_event(session, character, event)
        await session.refresh(expedition)
    # после исчерпания очереди она должна была пополниться (или закончилось топливо)
    if expedition.status == "active":
        assert len(expedition.event_queue) > initial_len or expedition.queue_pos < len(
            expedition.event_queue
        )


@requires_db
async def test_queue_never_exceeds_unique_constraint(session, seeded):
    """Уникальные события ≤1 за экспедицию даже при продлении очереди (ТЗ).

    «Триниевая жила» удалена (ТЗ) — уникальность проверяем на solar_storm,
    помеченном уникальным в рамках теста.
    """
    await session.execute(
        sa.text(
            "UPDATE event_templates SET is_unique_per_expedition = true "
            "WHERE code = 'solar_storm'"
        )
    )
    character = await _character(session, seeded, fuel=500)
    expedition = await expeditions.launch_expedition(session, character)
    rng = random.Random(13)
    for _ in range(60):
        if expedition.status != "active":
            break
        event = await _go(session, character, expedition, rng=rng)
        if event is None:
            break
        if event.snapshot["kind"] == "interactive":
            await _skip_event(session, character, event)
            await session.refresh(expedition)
    assert expedition.event_queue.count("solar_storm") <= 1


@requires_db
async def test_travel_between_events(session, seeded):
    """ТЗ: между событиями — путешествие с задержкой 10с + (базовое топливо − текущее)/2.

    В пути доступна только кнопка «Инфо»: go не плодит таймеры, return/patch
    заблокированы, событие прибывает само по таймеру exp_event.
    """
    character = await _character(session, seeded, fuel=50)
    expedition = await expeditions.launch_expedition(session, character)

    # «Исследовать» → экран путешествия, события сразу нет
    event, note = await expeditions.proceed(session, character, rng=random.Random(1))
    assert event is None
    assert "путешествие" in note
    assert "Топливо: 50/100" in note  # максимум шкалы — ёмкость бака (баг 93/93)
    await session.refresh(expedition)
    assert expedition.next_event_at is not None
    assert expedition.next_event_at > datetime.now(UTC)
    delay = (expedition.next_event_at - datetime.now(UTC)).total_seconds()
    assert 9 < delay <= 10  # база 10с, топливо ещё не тратилось

    # повторный go в пути → тот же экран, новый таймер не создаётся
    event2, note2 = await expeditions.proceed(session, character, rng=random.Random(1))
    assert event2 is None and note2 == note
    timers = (
        await session.scalars(
            sa.select(Timer).where(
                Timer.character_id == character.id,
                Timer.type == "exp_event",
                Timer.status == "pending",
            )
        )
    ).all()
    assert len(timers) == 1

    # в пути return и patch заблокированы
    with pytest.raises(DomainError) as exc_info:
        await expeditions.request_return(session, character)
    assert exc_info.value.code == "traveling"
    with pytest.raises(DomainError) as exc_info:
        await expeditions.start_patch(session, character)
    assert exc_info.value.code == "traveling"

    # таймер срабатывает → событие прибыло, уведомление в outbox
    expedition.next_event_at = datetime.now(UTC) - timedelta(seconds=1)
    await session.execute(
        sa.update(Timer)
        .where(Timer.type == "exp_event", Timer.status == "pending")
        .values(fires_at=expedition.next_event_at)
    )
    await session.flush()
    await expeditions.arrive_event(
        session, {"expedition_id": str(expedition.id)}, rng=random.Random(1)
    )
    await session.refresh(expedition)
    assert expedition.next_event_at is None  # снова свободное плавание
    arrived = await expeditions._current_offered_event(session, expedition)
    last = await session.scalar(
        sa.select(ExpeditionEvent)
        .where(ExpeditionEvent.expedition_id == expedition.id)
        .order_by(ExpeditionEvent.seq.desc())
        .limit(1)
    )
    assert arrived is not None or (last is not None and last.status == "resolved")
    texts = await _outbox_texts(session, character)
    assert any("Событие «" in text for text in texts)

    # закрываем прибывшее событие, чтобы снова исследовать
    if arrived is not None:
        await _skip_event(session, character, arrived)

    # задержка растёт от потраченного топлива: потрачено = fuel_cost первого события
    spent = expedition.fuel_at_start - expedition.fuel_remaining
    await expeditions.proceed(session, character, rng=random.Random(2))
    await session.refresh(expedition)
    assert expedition.next_event_at is not None
    delay2 = (expedition.next_event_at - datetime.now(UTC)).total_seconds()
    assert 9 + spent // 2 < delay2 <= 10 + spent // 2


@requires_db
async def test_status_message_after_event_completion(session, seeded):
    """После завершения события — отдельное сообщение: прочность, поломки, слоты."""
    character = await _character(session, seeded, fuel=50)
    expedition = await expeditions.launch_expedition(session, character)
    # детерминизм: нейтральное интерактивное событие без боя (в бою статус
    # не приходит по ТЗ — тест ловил «Принять бой» случайного патруля)
    expedition.event_queue = ["derelict_probe"]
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

    event = await _go(session, character, expedition, rng=random.Random(7))
    assert event is not None
    if event.snapshot["kind"] == "interactive":
        key = str(event.snapshot["script"]["choices"][0]["key"])
        await expeditions.resolve_choice(session, character, key, rng=random.Random(3))

    texts = await _outbox_texts(session, character)
    status_idx = [i for i, text in enumerate(texts) if "Состояние корабля" in text]
    assert status_idx, "сообщение о состоянии не пришло"
    status = texts[status_idx[-1]]
    assert "Прочность:" in status and "Поломки:" in status
    assert "Инвентарь: свободно" in status
    # порядок: сначала событие, потом состояние
    outcome_idx = [i for i, text in enumerate(texts) if "Событие «" in text]
    assert outcome_idx and status_idx[-1] > outcome_idx[-1]


@requires_db
async def test_go_blocked_when_hull_too_low(session, seeded):
    """Прочность <= 1: исследование запрещено (лечение — «Залатать»)."""
    character = await _character(session, seeded, fuel=50)
    await expeditions.launch_expedition(session, character)
    ship = await session.get(Ship, character.id)
    assert ship is not None
    ship.current_hull = 1
    await session.flush()

    with pytest.raises(DomainError) as exc_info:
        await expeditions.proceed(session, character, rng=random.Random(1))
    assert exc_info.value.code == "hull_too_low"
    assert "не позволяет продолжить исследование" in exc_info.value.message

    # ремонт возвращает возможность исследовать
    await expeditions.start_patch(session, character)
    expedition = await expeditions.get_ongoing_expedition(session, character.id)
    assert expedition is not None
    expedition.patch_eta = datetime.now(UTC) - timedelta(seconds=1)
    await session.execute(
        sa.update(Timer)
        .where(Timer.type == "ship_patch", Timer.status == "pending")
        .values(fires_at=expedition.patch_eta)
    )
    await session.flush()
    await session.execute(
        sa.text("UPDATE config_params SET value='0' WHERE key='patch.ambush_chance_pct'")
    )
    await session.flush()
    await expeditions.patch_complete(session, {"expedition_id": str(expedition.id)})
    await session.refresh(ship)
    assert ship.current_hull == 100
    event = await _go(session, character, expedition, rng=random.Random(1))
    assert event is not None  # go снова работает


@requires_db
async def test_elite_events_gated_until_enough_wins(session, seeded):
    """P0: элитный враг не выпадает новичку — порог побед (config)."""
    from app.models_game import Battle, EnemyTemplate, EventTemplate

    character = await _character(session, seeded, fuel=50)
    entries = await expeditions._table_entries(session, character)
    codes = {e.code for e in entries}
    assert "pirate_ambush" in codes  # обычные бои доступны
    assert "pirate_captain_hunt" not in codes  # 0 побед — элитный капитан закрыт

    # прямой вызов боя не ограничен, поэтому фиксируем три победы в журнале боёв
    enemy = await session.scalar(
        sa.select(EnemyTemplate).where(EnemyTemplate.code == "pirate_scout")
    )
    event_template = await session.scalar(
        sa.select(EventTemplate).where(EventTemplate.code == "pirate_captain_hunt")
    )
    assert enemy is not None and event_template is not None
    for _ in range(3):
        session.add(
            Battle(
                character_id=character.id,
                enemy_template_id=enemy.id,
                enemy_snapshot={"code": enemy.code},
                player_snapshot={"attack": 5},
                state={"enemy_hull": 0},
                status="won",
            )
        )
    await session.flush()

    entries = await expeditions._table_entries(session, character)
    assert "pirate_captain_hunt" in {e.code for e in entries}


@requires_db
async def test_own_faction_patrol_not_in_queue(session, seeded):
    """Противника своей фракции встретить нельзя (ТЗ): патруль Лиги недоступен игроку Лиги."""
    character = await _character(session, seeded)  # azimuth
    await session.execute(
        sa.text("UPDATE config_params SET value='0' WHERE key='expedition.elite_unlock_wins'")
    )
    entries = await expeditions._table_entries(session, character)
    codes = {e.code for e in entries}
    assert "patrol_azimuth" not in codes
    assert {"patrol_helion", "patrol_cinder", "patrol_dark_cartel"} <= codes


@requires_db
async def test_pick_enemy_excludes_own_faction(session, seeded):
    from app import reputation

    character = await _character(session, seeded)  # azimuth
    pool = ["league_corsair", "corporate_guard", "solar_scout"]
    for seed in range(10):
        picked = await reputation.pick_enemy_by_reputation(
            session, character, pool, random.Random(seed)
        )
        assert picked == "solar_scout"  # враги Лиги исключены из пула
    assert (
        await reputation.pick_enemy_by_reputation(
            session, character, ["league_corsair"], random.Random(1)
        )
        is None
    )


@requires_db
async def test_patrol_evade_chance_and_forced_battle(session, seeded):
    """«Уйти с курса» — с шансом побега из боя: 100% — ушли, 0% — бой (ТЗ)."""
    from app.battles import get_active_battle

    character = await _character(session, seeded, fuel=100)
    expedition = await expeditions.launch_expedition(session, character)
    expedition.event_queue = ["patrol_cinder"]
    expedition.queue_pos = 0
    await session.flush()

    await session.execute(
        sa.text(
            "UPDATE config_params SET value='0' WHERE key IN "
            "('pvp.chance_pct','neutral.dispute_chance_pct','neutral.help_chance_pct',"
            "'neutral.relic_chance_pct','expedition.faction_quest_chance_pct',"
            "'expedition.trader_chance_pct','extra.container_chance_pct','extra.black_market_chance_pct','extra.deep_vein_chance_pct','extra.refugee_chance_pct','extra.ghost_ship_chance_pct','extra.casino_chance_pct','extra.jettison_chance_pct','extra.prism_chance_pct','war.convoy_chance_pct','war.provocation_chance_pct')"
        )
    )
    # уход гарантирован при 100%
    await session.execute(
        sa.text("UPDATE config_params SET value='100' WHERE key='combat.retreat_chance_pct'")
    )
    event = await _go(session, character, expedition, rng=random.Random(1))
    assert event is not None and event.snapshot["code"] == "patrol_cinder"
    assert event.snapshot["can_refuse"] is False  # отказ от патруля невозможен
    await expeditions.resolve_choice(session, character, "2", rng=random.Random(1))
    assert await get_active_battle(session, character.id) is None
    await session.refresh(event)
    assert event.status == "resolved"

    # при 0% уйти не вышло — начинается бой с врагом фракции патруля
    await session.execute(
        sa.text("UPDATE config_params SET value='0' WHERE key='combat.retreat_chance_pct'")
    )
    expedition.event_queue = list(expedition.event_queue) + ["patrol_cinder"]
    await session.flush()
    event = await _go(session, character, expedition, rng=random.Random(2))
    assert event is not None and event.snapshot["code"] == "patrol_cinder"
    await expeditions.resolve_choice(session, character, "2", rng=random.Random(2))
    battle = await get_active_battle(session, character.id)
    assert battle is not None
    from app.models_game import EnemyTemplate

    template = await session.get(EnemyTemplate, battle.enemy_template_id)
    assert template is not None and template.code in {
        "void_marauder",
        "clan_cutthroat",
        "boarding_raider",
        "ash_destroyer",
    }


@requires_db
async def test_neutral_and_negative_outcomes_give_no_rewards(session, seeded):
    """Нейтральный/негативный исход глушит БОНУСНЫЙ дроп; явные grants выдаются
    всегда — полярность это цена (урон/бой), а не отмена заявленного лута."""
    from app.models_game import ItemTemplate

    character = await _character(session, seeded, fuel=100)
    expedition = await expeditions.launch_expedition(session, character)
    template = await session.scalar(
        sa.select(EventTemplate).where(EventTemplate.code == "patrol_cinder")
    )
    assert template is not None
    # 100% бонусный дроп ионного газа — чтобы проверить, что он не сработает
    ion_gas = await session.scalar(
        sa.select(ItemTemplate).where(ItemTemplate.code == "ion_gas")
    )
    assert ion_gas is not None
    ion_gas.drop_weight = 100
    await session.flush()

    async def _items() -> dict[str, int]:
        # суммируем по стекам: полный стек (5/5) при гранте порождает вторую строку
        _, rows = await characters.list_inventory(session, character.id)
        out: dict[str, int] = {}
        for r in rows:
            out[r.code] = out.get(r.code, 0) + r.qty
        return out

    async def _event(seq: int) -> ExpeditionEvent:
        event = ExpeditionEvent(
            expedition_id=expedition.id,
            event_template_id=template.id,
            seq=seq,
            snapshot={"code": "patrol_cinder", "kind": "interactive", "script": {}},
        )
        session.add(event)
        await session.flush()
        return event

    before = await _items()
    for seq, polarity in ((900, "neutral"), (901, "negative")):
        await expeditions._apply_outcome(
            session, character, expedition, await _event(seq),
            {"polarity": polarity, "message": "…", "grants": [{"code": "repair_kit", "qty": 1}]},
            random.Random(1),
        )
    after = await _items()
    # явные grants выданы (глубокая разведка жилы, трюм призрака); дроп — нет
    assert after.get("repair_kit", 0) == before.get("repair_kit", 0) + 2
    assert after.get("ion_gas", 0) == before.get("ion_gas", 0)  # дроп не сработал

    # положительный исход — и грант, и бонусный дроп
    await expeditions._apply_outcome(
        session, character, expedition, await _event(902),
        {"polarity": "positive", "message": "…", "grants": [{"code": "repair_kit", "qty": 1}]},
        random.Random(1),
    )
    after = await _items()
    assert after.get("repair_kit", 0) == before.get("repair_kit", 0) + 3
    assert after.get("ion_gas", 0) > before.get("ion_gas", 0)

    ion_gas.drop_weight = 0  # откат, чтобы не влиять на другие тесты
    await session.flush()


@requires_db
async def test_fuel_cache_appears_on_low_fuel_and_restores(session, seeded):
    """Топливный тайник (ТЗ): при <25% запаса — шанс 10% (форсим 100%), +10% запаса."""
    character = await _character(session, seeded, fuel=100)
    expedition = await expeditions.launch_expedition(session, character)
    await session.execute(
        sa.text(
            "UPDATE config_params SET value='0' WHERE key IN "
            "('expedition.faction_quest_chance_pct','expedition.trader_chance_pct','extra.container_chance_pct','extra.black_market_chance_pct','extra.deep_vein_chance_pct','extra.refugee_chance_pct','extra.ghost_ship_chance_pct','extra.casino_chance_pct','extra.jettison_chance_pct','extra.prism_chance_pct','war.convoy_chance_pct','war.provocation_chance_pct')"
        )
    )
    await session.execute(
        sa.text(
            "UPDATE config_params SET value='100.0' "
            "WHERE key='expedition.fuel_cache_critical_pct'"
        )
    )
    expedition.fuel_remaining = 20  # 20% от запаса 100 — критический порог
    await session.flush()

    event = await _go(session, character, expedition, rng=random.Random(1))
    assert event is not None and event.snapshot["code"] == "fuel_cache"
    await session.refresh(expedition)
    assert expedition.fuel_remaining == 29  # −1 перелёт; остальное вернул тайник (+10%)


@requires_db
async def test_fuel_cache_not_offered_on_high_fuel(session, seeded):
    """При топливе ≥50% тайник не выпадает, даже если шансы выкручены."""
    character = await _character(session, seeded, fuel=100)
    expedition = await expeditions.launch_expedition(session, character)
    await session.execute(
        sa.text(
            "UPDATE config_params SET value='0' WHERE key IN "
            "('expedition.faction_quest_chance_pct','expedition.trader_chance_pct','extra.container_chance_pct','extra.black_market_chance_pct','extra.deep_vein_chance_pct','extra.refugee_chance_pct','extra.ghost_ship_chance_pct','extra.casino_chance_pct','extra.jettison_chance_pct','extra.prism_chance_pct','war.convoy_chance_pct','war.provocation_chance_pct')"
        )
    )
    await session.execute(
        sa.text(
            "UPDATE config_params SET value='100.0' WHERE key IN "
            "('expedition.fuel_cache_critical_pct','expedition.fuel_cache_low_pct')"
        )
    )
    expedition.fuel_remaining = 80
    await session.flush()

    event = await _go(session, character, expedition, rng=random.Random(1))
    assert event is not None and event.snapshot["code"] != "fuel_cache"


@requires_db
async def test_travel_fuel_bar_uses_tank_capacity(session, seeded):
    """Баг 93/93: максимум шкалы топлива — ёмкость бака, а не топливо на старте."""
    character = await _character(session, seeded, fuel=93)
    expedition = await expeditions.launch_expedition(session, character)
    text = await expeditions.describe_travel(session, character, expedition)
    assert "93/100" in text and "93/93" not in text


@requires_db
async def test_negative_outcome_malfunction_chance(session, seeded):
    """Негативный исход события: шанс поломки (форсим 100%) (ТЗ)."""
    from app.models_game import Ship

    character = await _character(session, seeded, fuel=100)
    expedition = await expeditions.launch_expedition(session, character)
    template = await session.scalar(
        sa.select(EventTemplate).where(EventTemplate.code == "patrol_cinder")
    )
    assert template is not None
    await session.execute(
        sa.text("UPDATE config_params SET value='100' WHERE key='malfunction.negative_chance_pct'")
    )
    ship = await session.get(Ship, character.id)
    assert ship is not None
    before = ship.malfunctions
    event = ExpeditionEvent(
        expedition_id=expedition.id,
        event_template_id=template.id,
        seq=950,
        snapshot={"code": "patrol_cinder", "kind": "interactive", "script": {}},
    )
    session.add(event)
    await session.flush()
    effects = await expeditions._apply_outcome(
        session, character, expedition, event,
        {"polarity": "negative", "message": "Беда."}, random.Random(1),
    )
    await session.refresh(ship)
    assert ship.malfunctions == before + 1
    assert any("Поломка" in e for e in effects)
    await session.execute(
        sa.text("UPDATE config_params SET value='33' WHERE key='malfunction.negative_chance_pct'")
    )


@requires_db
async def test_tip_shown_during_travel(session, seeded):
    """Подсказки (ТЗ): отдельное сообщение с задержкой после старта перелёта."""
    from app.models import Outbox

    character = await _character(session, seeded, fuel=100)
    expedition = await expeditions.launch_expedition(session, character)
    await session.execute(
        sa.text("UPDATE config_params SET value='[\"Тестовый совет.\"]'::jsonb WHERE key='tips.list'")
    )
    await session.flush()

    event, note = await expeditions.proceed(session, character, rng=random.Random(1))
    assert event is None
    assert "Подсказка" not in note  # основное сообщение — без подсказки

    rows = (await session.scalars(
        sa.select(Outbox).where(Outbox.character_id == character.id)
    )).all()
    tip_msgs = [m for m in rows if "💡 Подсказка: Тестовый совет." in m.text]
    assert len(tip_msgs) == 1
    # задержка: отправка не раньше чем через tips.delay_sec
    from datetime import UTC, datetime

    assert tip_msgs[0].next_attempt_at > datetime.now(UTC)

    # выключено — подсказки нет
    await session.execute(sa.text("UPDATE config_params SET value='0' WHERE key='tips.enabled'"))
    await session.flush()
    expedition.next_event_at = None
    await session.flush()
    await expeditions.proceed(session, character, rng=random.Random(2))
    rows = (await session.scalars(
        sa.select(Outbox).where(Outbox.character_id == character.id)
    )).all()
    assert len([m for m in rows if "💡 Подсказка" in m.text]) == 1  # новых нет


@requires_db
async def test_battle_start_flow_two_messages_no_status(session, seeded):
    """Старт боя из события (ТЗ): «Вы вступили в бой» + отдельный HP-блок (враг первым),
    без повтора события и без «Состояния корабля»."""
    from app.models import Outbox

    character = await _character(session, seeded, fuel=100)
    await session.execute(
        sa.text(
            "UPDATE config_params SET value='0' WHERE key IN "
            "('pvp.chance_pct','neutral.dispute_chance_pct','neutral.help_chance_pct',"
            "'neutral.relic_chance_pct','expedition.faction_quest_chance_pct',"
            "'expedition.trader_chance_pct','extra.container_chance_pct','extra.black_market_chance_pct','extra.deep_vein_chance_pct','extra.refugee_chance_pct','extra.ghost_ship_chance_pct','extra.casino_chance_pct','extra.jettison_chance_pct','extra.prism_chance_pct','war.convoy_chance_pct','war.provocation_chance_pct')"
        )
    )
    expedition = await expeditions.launch_expedition(session, character)
    expedition.event_queue = ["patrol_cinder"]
    expedition.queue_pos = 0
    await session.flush()
    event = await _go(session, character, expedition, rng=random.Random(1))
    assert event is not None and event.snapshot["code"] == "patrol_cinder"

    before = len((await session.scalars(
        sa.select(Outbox).where(Outbox.character_id == character.id)
    )).all())
    await expeditions.resolve_choice(session, character, "1", rng=random.Random(1))

    effects = (event.resolution or {}).get("effects") or []
    assert any("Вы вступили в бой:" in str(e) for e in effects)
    assert not any("Бой начался" in str(e) for e in effects)

    rows = (await session.scalars(
        sa.select(Outbox).where(Outbox.character_id == character.id)
    )).all()
    new_msgs = [m.text for m in rows][before:]
    # вступительная карточка отдельным сообщением: противник первым, статы значками
    hp_msg = next(t for t in new_msgs if "❤️" in t)
    assert hp_msg.index("❤️") < hp_msg.index("💚")
    assert "⚔️" in hp_msg and "🎯" in hp_msg and "💨" in hp_msg and "💥" in hp_msg
    # «Состояние корабля» в бою не приходит
    assert not any("Состояние корабля" in t for t in new_msgs)


@requires_db
async def test_resource_vein_event_replaces_automatic(session, seeded):
    """Жила ресурса (ТЗ): шанс = drop_weight предмета; редкие молча не падают."""

    character = await _character(session, seeded, fuel=100)
    expedition = await expeditions.launch_expedition(session, character)
    expedition.event_queue = ["quiet_drift"] * 3
    expedition.queue_pos = 0
    # форсим жилу дюрастали, глушим остальные инъекции
    await session.execute(
        sa.text("UPDATE item_templates SET drop_weight = 0 WHERE rarity IN ('rare','epic')")
    )
    await session.execute(
        sa.text("UPDATE item_templates SET drop_weight = 100 WHERE code = 'durastal'")
    )
    await session.execute(
        sa.text(
            "UPDATE config_params SET value='0' WHERE key IN "
            "('pvp.chance_pct','neutral.dispute_chance_pct','neutral.help_chance_pct','neutral.relic_chance_pct','expedition.faction_quest_chance_pct',"
            "'expedition.trader_chance_pct','expedition.fuel_cache_low_pct',"
            "'expedition.fuel_cache_critical_pct')"
        )
    )
    await session.flush()

    event = await _go(session, character, expedition, rng=random.Random(1))
    assert event is not None and event.snapshot["code"] == "vein_durastal"
    assert event.status == "resolved"
    _, rows = await characters.list_inventory(session, character.id)
    assert sum(r.qty for r in rows if r.code == "durastal") == 2  # жила дала ×2

    # молчаливый дроп редких/эпических отключён: после позитивного исхода
    # дюрасталь падает только через жилу
    lines = await expeditions._roll_expedition_drop(session, character, random.Random(1))
    assert not any("Дюрасталь" in line for line in lines)
