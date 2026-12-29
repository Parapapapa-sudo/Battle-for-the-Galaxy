"""Реальное PvP между онлайн-игроками (ТЗ): арена, вызов, ходы, ставки, таймер."""
import random
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from app import characters, economy, pvpreal, stores
from app.models_game import Character, PvpBattle, Ship
from app.timer_handlers import build_timer_handlers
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


async def _make_battle(session, a: Character, b: Character) -> PvpBattle:
    return await pvpreal.create_battle(session, a, b)


@requires_db
async def test_create_battle_notify_and_turns(session, seeded):
    """Создание: оба онлайн, ход атакующего, дедлайн выставлен (ТЗ)."""
    a = await _character(session, seeded, name="Атакер")
    b = await _character(session, seeded, name="Дефендер")
    battle = await _make_battle(session, a, b)
    assert battle.turn == "attacker"
    assert battle.turn_deadline is not None
    assert battle.attacker_hull == 2000 and battle.defender_hull == 2000
    # второй бой для того же игрока запрещён
    from core.errors import DomainError

    c = await _character(session, seeded)
    with pytest.raises(DomainError):
        await _make_battle(session, a, c)


@requires_db
async def test_attack_switches_turn_and_damages(session, seeded):
    """Атака: урон противнику, ход переходит; чужой ход — отказ (ТЗ)."""
    a = await _character(session, seeded)
    b = await _character(session, seeded)
    battle = await _make_battle(session, a, b)
    await pvpreal.attack(session, a, rng=random.Random(1))
    await session.refresh(battle)
    assert battle.turn == "defender"
    assert battle.defender_hull < 2000
    # защитник бьёт в ответ
    await pvpreal.attack(session, b, rng=random.Random(1))
    await session.refresh(battle)
    assert battle.turn == "attacker"
    assert battle.attacker_hull < 2000
    # ходить не в свою очередь нельзя
    from core.errors import DomainError

    with pytest.raises(DomainError):
        await pvpreal.attack(session, b, rng=random.Random(1))


@requires_db
async def test_turn_timeout_is_forfeit(session, seeded, bus):
    """Просрочка хода = техническое поражение того, чей ход (ТЗ)."""
    a = await _character(session, seeded)
    b = await _character(session, seeded)
    battle = await _make_battle(session, a, b)
    # дедлайн в прошлое + таймер в прошлое
    battle.turn_deadline = datetime.now(UTC) - timedelta(seconds=1)
    await session.flush()
    await session.execute(
        sa.update(__import__("app.models", fromlist=["Timer"]).Timer)
        .where(__import__("app.models", fromlist=["Timer"]).Timer.type == "pvp_rt_turn")
        .values(fires_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    await session.flush()
    handlers = await build_timer_handlers()
    await bus.run_due_timers(timer_handlers=handlers, session=session)
    await session.refresh(battle)
    assert battle.status == "finished"
    assert battle.winner_id == b.id  # ход был атакующего — он проиграл


@requires_db
async def test_stake_transfer_on_finish(session, seeded, monkeypatch):
    """Ставка: проигравший теряет долю квантов, победитель получает (ТЗ)."""
    from app import front_war

    monkeypatch.setattr(front_war, "stage_now", lambda: front_war.STAGE_SCOUT)
    await session.execute(
        sa.text("UPDATE config_params SET value='0'::jsonb WHERE key='bounty.top_n'")
    )
    a = await _character(session, seeded)
    b = await _character(session, seeded)
    await economy.credit(session, a, economy.QUANT, 1000, reason="setup")  # проиграет a
    loser_balance = (await economy.get_wallet(session, a.id, economy.QUANT)).balance
    battle = await _make_battle(session, a, b)
    await pvpreal.surrender(session, a)
    await session.refresh(battle)
    assert battle.status == "finished"
    assert battle.winner_id == b.id
    steal_pct = int(await stores.get_param(session, "pvp.quant_steal_pct", 10))
    stake = min(500, loser_balance * steal_pct // 100)
    assert battle.stake_amount == stake
    a_wallet = await economy.get_wallet(session, a.id, economy.QUANT)
    b_wallet = await economy.get_wallet(session, b.id, economy.QUANT)
    assert a_wallet.balance == loser_balance - stake
    # ставка + мгновенные кванты фронта за PvP-победу (30 сырых × 2)
    assert b_wallet.balance == stake + 60


@requires_db
async def test_arena_match_two_online(session, seeded):
    """Арена: два онлайн-игрока с близким БП находят друг друга (ТЗ)."""
    a = await _character(session, seeded, faction="azimuth")
    b = await _character(session, seeded, faction="helion")  # другая фракция
    text = await pvpreal.arena_join(session, a)
    assert "очереди" in text
    text = await pvpreal.arena_join(session, b)
    assert "Соперник найден" in text
    assert a.arena_queued_at is None and b.arena_queued_at is None
    battle = await pvpreal.active_battle_for(session, a.id)
    assert battle is not None


@requires_db
async def test_arena_same_faction_allowed_no_rep_loss(session, seeded):
    """Арена/вызов: своя фракция допустима, репутация с фракцией не меняется (ТЗ)."""
    from app.models_game import Faction, Reputation

    a = await _character(session, seeded, faction="azimuth")
    b = await _character(session, seeded, faction="azimuth")  # та же фракция
    text = await pvpreal.arena_join(session, a)
    assert "очереди" in text
    text = await pvpreal.arena_join(session, b)
    assert "Соперник найден" in text
    battle = await pvpreal.active_battle_for(session, a.id)
    assert battle is not None

    faction = await session.scalar(sa.select(Faction).where(Faction.code == "azimuth"))
    rep_before_a = (await session.get(Reputation, (a.id, faction.id))).value
    rep_before_b = (await session.get(Reputation, (b.id, faction.id))).value
    await pvpreal.surrender(session, a)
    rep_after_a = (await session.get(Reputation, (a.id, faction.id))).value
    rep_after_b = (await session.get(Reputation, (b.id, faction.id))).value
    assert rep_after_a == rep_before_a  # репутация не отнялась
    assert rep_after_b == rep_before_b


@requires_db
async def test_challenge_flow(session, seeded):
    """Личный вызов: отправка → принятие → бой начался (ТЗ)."""
    a = await _character(session, seeded, name="Вызовник")
    b = await _character(session, seeded, name="Принимающий")
    text = await pvpreal.challenge_send(session, a, "принимающий")
    assert "Вызов отправлен" in text
    text = await pvpreal.challenge_accept(session, b)
    assert "принят" in text.lower()
    battle = await pvpreal.active_battle_for(session, a.id)
    assert battle is not None
    assert battle.attacker_id == a.id  # вызвавший ходит первым


@requires_db
async def test_use_heal_in_pvp(session, seeded):
    """Расходники в PvP: нано-боты лечат своего корабля (ТЗ)."""
    a = await _character(session, seeded)
    b = await _character(session, seeded)
    battle = await _make_battle(session, a, b)
    battle.attacker_hull = 1000
    await characters.grant_items(session, a, code="nano_patch", qty=1)
    await pvpreal.use_item(session, a, "nano_patch", rng=random.Random(1))
    await session.refresh(battle)
    assert battle.attacker_hull > 1000
    assert battle.turn == "defender"


@requires_db
async def test_intercept_victory_hits_faction_relations(session, seeded):
    """Перехват: победа одной из сторон ухудшает отношения фракций на 25 (ТЗ)."""
    from app import reputation as reputation_app
    from app.models_game import Faction

    a = await _character(session, seeded, faction="azimuth")
    b = await _character(session, seeded, faction="helion")
    fa = await session.scalar(sa.select(Faction).where(Faction.code == "azimuth"))
    fb = await session.scalar(sa.select(Faction).where(Faction.code == "helion"))
    before = await reputation_app.relation_value(session, fa.id, fb.id)

    await pvpreal.create_battle(session, a, b, source="intercept")
    await pvpreal.surrender(session, a)
    after = await reputation_app.relation_value(session, fa.id, fb.id)
    assert after == before - 25


@requires_db
async def test_arena_victory_keeps_faction_relations(session, seeded):
    """Арена: отношения фракций не меняются (тренировочный режим, ТЗ)."""
    from app import reputation as reputation_app
    from app.models_game import Faction

    a = await _character(session, seeded, faction="azimuth")
    b = await _character(session, seeded, faction="helion")
    fa = await session.scalar(sa.select(Faction).where(Faction.code == "azimuth"))
    fb = await session.scalar(sa.select(Faction).where(Faction.code == "helion"))
    before = await reputation_app.relation_value(session, fa.id, fb.id)

    await pvpreal.create_battle(session, a, b, source="arena")
    await pvpreal.surrender(session, a)
    after = await reputation_app.relation_value(session, fa.id, fb.id)
    assert after == before
