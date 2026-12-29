"""PvE-двойники в очереди арены (ТЗ заказчика).

Нет живого соперника за arena.bot_wait_sec сек — таймер arena_bot_match
стартует бой с капитаном-двойником; рейтинг PvP двигается, награда — кванты.
"""
import random
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from app import arena_bot, battles, characters, economy, pvpreal, stores
from app.models import Outbox, Timer
from app.models_game import Battle, Character, EnemyTemplate, Ship
from app.timer_handlers import build_timer_handlers, sync_character_timers
from core.errors import DomainError
from tests.conftest import requires_db


async def _character(
    session, seeded, name: str | None = None, faction: str = "azimuth"
) -> Character:
    account, _ = await characters.get_or_create_account(
        session, platform="console", platform_user_id=f"user-{uuid.uuid4().hex[:12]}"
    )
    character = await characters.create_character(
        session,
        account_id=account.id,
        name=name or f"Тестер{uuid.uuid4().hex[:6]}",
        faction_code=faction,
    )
    ship = await session.get(Ship, character.id)
    assert ship is not None
    ship.base_max_hull = 2000
    ship.current_hull = 2000
    await pvpreal.touch_online(session, character)
    await session.flush()
    return character


async def _pending_bot_timer(session, character_id: uuid.UUID) -> Timer | None:
    row: Timer | None = await session.scalar(
        sa.select(Timer).where(
            Timer.type == "arena_bot_match",
            Timer.character_id == character_id,
            Timer.status == "pending",
        )
    )
    return row


async def test_arena_bot_match_handler_registered() -> None:
    handlers = await build_timer_handlers()
    assert "arena_bot_match" in handlers


@requires_db
async def test_queue_sets_timer_and_leave_cancels(session, seeded) -> None:
    """Вход в очередь без соперника ставит pending-таймер; выход отменяет."""
    c = await _character(session, seeded)
    msg = await pvpreal.arena_join(session, c)
    assert c.arena_queued_at is not None
    assert "двойник" in msg and "60" in msg
    timer = await _pending_bot_timer(session, c.id)
    assert timer is not None
    assert timer.fires_at > datetime.now(UTC)
    await pvpreal.arena_leave(session, c)
    assert c.arena_queued_at is None
    timer = await session.get(Timer, timer.id)
    assert timer is not None and timer.status == "cancelled"
    assert await _pending_bot_timer(session, c.id) is None


@requires_db
async def test_due_timer_starts_bot_battle(session, seeded) -> None:
    """Просроченный таймер через registry обработчиков стартует бой с маркером."""
    c = await _character(session, seeded)
    await pvpreal.arena_join(session, c)
    await session.execute(
        sa.update(Timer)
        .where(Timer.type == "arena_bot_match", Timer.character_id == c.id)
        .values(fires_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    await session.flush()
    fired = await sync_character_timers(session, c.id)
    assert "arena_bot_match" in fired
    battle = await battles.get_active_battle(session, c.id)
    assert battle is not None and battle.status == "active"
    assert battle.state.get("arena_bot") is True
    assert c.arena_queued_at is None
    texts = (
        await session.scalars(
            sa.select(Outbox.text).where(Outbox.character_id == c.id)
        )
    ).all()
    assert any("встречает" in t for t in texts)


@requires_db
async def test_double_stats_close_to_player(session, seeded) -> None:
    """Статы двойника ≈ сила игрока × arena.bot_stat_factor (по умолчанию 0.95)."""
    c = await _character(session, seeded)
    await pvpreal.arena_join(session, c)
    await arena_bot.match_or_rearm(session, c.id)
    battle = await battles.get_active_battle(session, c.id)
    assert battle is not None
    snap = battle.enemy_snapshot
    player_might = int(battle.player_snapshot["attack"])
    assert player_might > 0
    # мощь двойника — доля мощи игрока (адаптив в тестах на базе)
    assert player_might * 0.5 <= int(snap["damage"]) <= player_might
    # HP двойника — доля макс. прочности игрока (2000, задано в фикстуре)
    assert 0.8 * 2000 * 0.95 <= int(snap["max_hull"]) <= 2000
    assert int(battle.state["enemy_hull"]) == int(snap["max_hull"])
    template = await session.get(EnemyTemplate, battle.enemy_template_id)
    assert template is not None
    assert template.code == f"arena_bot_{c.id.hex}"
    # других капитанов в БД нет — имя по умолчанию
    assert template.name == "Эхо арены"


@requires_db
async def test_double_name_takes_nearest_captain(session, seeded) -> None:
    """Имя двойника — от капитана с ближайшим PvP-рейтингом."""
    other = await _character(session, seeded, name="Ветер")
    other.pvp_rating = 1040
    c = await _character(session, seeded)
    await pvpreal.arena_join(session, c)
    await arena_bot.match_or_rearm(session, c.id)
    battle = await battles.get_active_battle(session, c.id)
    assert battle is not None
    template = await session.get(EnemyTemplate, battle.enemy_template_id)
    assert template is not None and template.name == "Двойник капитана «Ветер»"


@requires_db
async def test_match_rearms_when_player_busy(session, seeded) -> None:
    """Бой уже идёт — очередь переносится на +30 сек, второй бой не стартует."""
    c = await _character(session, seeded)
    await pvpreal.arena_join(session, c)
    await arena_bot.match_or_rearm(session, c.id)
    assert await battles.get_active_battle(session, c.id) is not None
    c.arena_queued_at = datetime.now(UTC)
    await session.flush()
    await arena_bot.match_or_rearm(session, c.id)
    assert c.arena_queued_at is not None  # очередь сохранена
    active = (
        await session.scalars(
            sa.select(Battle).where(
                Battle.character_id == c.id, Battle.status == "active"
            )
        )
    ).all()
    assert len(active) == 1
    timers = (
        await session.scalars(
            sa.select(Timer)
            .where(
                Timer.type == "arena_bot_match",
                Timer.character_id == c.id,
                Timer.status == "pending",
            )
            .order_by(Timer.fires_at)
        )
    ).all()
    assert len(timers) == 2  # исходный (60 с) + перенос (+30 с)
    assert 0 < (timers[0].fires_at - datetime.now(UTC)).total_seconds() <= 31


@requires_db
async def test_arena_join_forbidden_during_active_battle(session, seeded) -> None:
    """Повторный вход в арену с активным боем с двойником запрещён."""
    c = await _character(session, seeded)
    await pvpreal.arena_join(session, c)
    await arena_bot.match_or_rearm(session, c.id)
    with pytest.raises(DomainError):
        await pvpreal.arena_join(session, c)


@requires_db
async def test_win_over_double_grants_rating_and_quants(session, seeded) -> None:
    """Победа: pvp_rating += arena.bot_rating_win, кванты >= arena.bot_win_quant."""
    c = await _character(session, seeded)
    await pvpreal.arena_join(session, c)
    await arena_bot.match_or_rearm(session, c.id)
    battle = await battles.get_active_battle(session, c.id)
    assert battle is not None
    rating_before = c.pvp_rating
    quant_before = (await economy.get_wallet(session, c.id, economy.QUANT)).balance
    # легально добиваем двойника: доводим прочность противника до минимума
    battle.state = {**battle.state, "enemy_hull": 2}
    await session.flush()
    for _ in range(50):
        if battle.status != "active":
            break
        await battles.player_attack(session, c, rng=random.Random(7))
        await session.refresh(battle)
    assert battle.status == "won"
    win_k = int(await stores.get_param(session, "arena.bot_rating_win", 15))
    assert c.pvp_rating == rating_before + win_k
    bot_quant = int(await stores.get_param(session, "arena.bot_win_quant", 60))
    quant_after = (await economy.get_wallet(session, c.id, economy.QUANT)).balance
    assert quant_after - quant_before >= bot_quant
    outcome = str(battle.state.get("outcome_message") or "")
    assert "Арена (двойник)" in outcome


@requires_db
async def test_loss_to_double_lowers_rating_not_below_zero(session, seeded) -> None:
    """Поражение: pvp_rating -= arena.bot_rating_loss, не ниже нуля."""
    c = await _character(session, seeded)
    await pvpreal.arena_join(session, c)
    await arena_bot.match_or_rearm(session, c.id)
    battle = await battles.get_active_battle(session, c.id)
    assert battle is not None
    c.pvp_rating = 5
    ship = await session.get(Ship, c.id)
    assert ship is not None
    ship.current_hull = 1  # любой ответный удар выводит корабль из боя
    await session.flush()
    for _ in range(50):
        if battle.status != "active":
            break
        await battles.player_attack(session, c, rng=random.Random(3))
        await session.refresh(battle)
    assert battle.status == "lost"
    assert c.pvp_rating == 0  # max(0, 5 - 8)
    outcome = str(battle.state.get("outcome_message") or "")
    assert "Арена (двойник)" in outcome
