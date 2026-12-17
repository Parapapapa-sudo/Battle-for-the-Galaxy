"""Циклическая война фракций (ТЗ): стадии, сдача, очки, баффы, награды, идемпотентность."""
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from app import characters, economy, reputation, war
from app.market import _set_param
from app.models_game import (
    Character,
    CharacterTitle,
    Faction,
    FactionWar,
    FactionWarParticipant,
)
from core.errors import DomainError
from tests.conftest import requires_db


async def _character(session, seeded, faction: str, name: str | None = None) -> Character:
    account, _ = await characters.get_or_create_account(
        session, platform="console", platform_user_id=f"user-{uuid.uuid4().hex[:12]}"
    )
    character = await characters.create_character(
        session,
        account_id=account.id,
        name=name or f"Воин{uuid.uuid4().hex[:6]}",
        faction_code=faction,
    )
    await session.flush()
    return character


async def _faction_id(session, code: str):
    fid = await session.scalar(sa.select(Faction.id).where(Faction.code == code))
    assert fid is not None
    return fid


async def _start_war(session, seeded) -> FactionWar:
    """Цикл между azimuth и helion: отношения хуже порога → после tick'а — prep."""
    az, he = await _faction_id(session, "azimuth"), await _faction_id(session, "helion")
    await reputation.adjust_relation(session, az, he, -50000)
    w = await war.start_cycle(session)
    assert {w.faction_a_id, w.faction_b_id} == {az, he}
    assert w.stage == war.STAGE_TENSION
    return w


@requires_db
async def test_tension_to_prep_by_threshold_and_provocation(session, seeded):
    w = await _start_war(session, seeded)
    # до порога: стадия не меняется без тика (отношения -50000 уже ниже порога)
    assert not await war.relations_frozen(session, w.faction_a_id, w.faction_b_id)
    az, he = await _faction_id(session, "azimuth"), await _faction_id(session, "helion")
    before = await reputation.relation_value(session, az, he)
    player = await _character(session, seeded, "azimuth")
    await war.on_provocation(session, player)
    assert await reputation.relation_value(session, az, he) == before - 100
    # тик: напряжение → подготовка
    await war.phase_tick(session, {"war_id": str(w.id)})
    assert w.stage == war.STAGE_PREP
    assert await war.relations_frozen(session, az, he)


@requires_db
async def test_donate_buffs_overflow_and_war_points(session, seeded):
    w = await _start_war(session, seeded)
    await war.phase_tick(session, {"war_id": str(w.id)})
    await _set_param(session, "war.prep_goal_points", 100)
    player = await _character(session, seeded, "azimuth")
    side = war.side_of(w, player.faction_id)
    assert side is not None
    enemy_code = (
        "helion" if side == war._SIDE_A else "azimuth"
    )
    await characters.grant_items(session, player, code="scrap_metal", qty=100, allow_loss=True)
    result = await war.donate(session, player, "scrap_metal", 100)
    assert result["points"] == 100  # common = 1 очко
    assert result["progress"] == 100 and result["goal"] == 100
    # сдача вне своей фракции / не тот этап — отказ
    outsider = await _character(session, seeded, "cinder")
    with pytest.raises(DomainError):
        await war.donate(session, outsider, "scrap_metal", 1)
    # подготовка → война: 4 вехи × 5% = +20%; перелива нет (ровно цель)
    await war.phase_tick(session, {"war_id": str(w.id)})
    assert w.stage == war.STAGE_WAR
    my_buff = w.buff_a if side == war._SIDE_A else w.buff_b
    assert my_buff == 20.0
    assert w.score_a == 0 and w.score_b == 0
    # очки за бой с противником цикла: 100 × (1 + 20%)
    gained = await war.on_battle_won(
        session, player, enemy_faction=enemy_code, category="normal"
    )
    assert gained == 100
    my_score = w.score_a if side == war._SIDE_A else w.score_b
    assert my_score == 120
    # флагман противника: boss 500 + бонус 2000, × 1.2
    gained_fs = await war.on_battle_won(
        session, player, enemy_faction=None, enemy_code="war_flagship", category="boss"
    )
    assert gained_fs == 2500
    # оборонные операции
    await war.on_operation_done(session, player, kind="dodge")
    await war.on_operation_done(session, player, kind="search")
    # посторонний враг циклу очков не даёт
    gained_none = await war.on_battle_won(
        session, player, enemy_faction="cinder", category="normal"
    )
    assert gained_none == 0


@requires_db
async def test_finish_rewards_atomic_and_idempotent(session, seeded):
    w = await _start_war(session, seeded)
    await war.phase_tick(session, {"war_id": str(w.id)})
    await _set_param(session, "war.prep_goal_points", 100)
    player = await _character(session, seeded, "azimuth")
    side = war.side_of(w, player.faction_id)
    assert side is not None
    enemy_code = "helion" if side == war._SIDE_A else "azimuth"
    await characters.grant_items(session, player, code="scrap_metal", qty=100, allow_loss=True)
    await war.donate(session, player, "scrap_metal", 100)
    await war.phase_tick(session, {"war_id": str(w.id)})
    await war.on_battle_won(session, player, enemy_faction=enemy_code, category="normal")
    await war.on_battle_won(
        session, player, enemy_faction=None, enemy_code="war_flagship", category="boss"
    )
    # перелив: ещё очков сверх цели не было; догоняем противника не будем — победа side A
    if side == war._SIDE_B:
        other = await _character(session, seeded, enemy_code)
        await war.add_points(session, w, other, source="operation", points=10000)
    await war.phase_tick(session, {"war_id": str(w.id)})
    assert w.stage == war.STAGE_FINISHED
    assert w.winner_id is not None
    row = await session.get(FactionWarParticipant, (w.id, player.id))
    assert row is not None and row.rewards_granted
    total = int(row.donation_points) + int(row.operation_points)
    wallet = await economy.get_wallet(session, player.id, economy.QUANT)
    assert wallet.balance == total  # 1 вклад = 1 квант
    _, inv = await characters.list_inventory(session, player.id)
    cores = sum(r.qty for r in inv if r.code == "module_core")
    assert cores == total // 100
    titles = set(
        (await session.scalars(
            sa.select(CharacterTitle.title_code).where(CharacterTitle.character_id == player.id)
        )).all()
    )
    assert "war_veteran" in titles  # вклад ≥ 500
    eon = await economy.get_wallet(session, player.id, economy.EON)
    assert eon.balance >= 10  # tier2 (≥2000) + топ-10 победителя
    # идемпотентность: повторная выдача ничего не начисляет
    await war._grant_rewards(session, w)
    wallet2 = await economy.get_wallet(session, player.id, economy.QUANT)
    assert wallet2.balance == total
    # бафф победителя действует; после buff_days — нет
    winner_faction = w.faction_a_id if w.winner_id == w.faction_a_id else w.faction_b_id
    assert await war.active_buff_pct(session, winner_faction) == 10.0
    w.finished_at = datetime.now(UTC) - timedelta(days=8)
    await session.flush()
    assert await war.active_buff_pct(session, winner_faction) == 0.0


@requires_db
async def test_phase_timer_starts_cycle_and_flagship_once(session, seeded):
    # пустой payload (стартовый таймер): цикл стартует, если нет активного
    await _start_war(session, seeded)
    with pytest.raises(DomainError):
        await war.start_cycle(session)  # вторая активная — запрещена
    # доводим до войны и проверяем флагман: 1 раз на сторону
    w = await war.active_war(session)
    assert w is not None
    await war.phase_tick(session, {"war_id": str(w.id)})  # prep
    await war.phase_tick(session, {"war_id": str(w.id)})  # war
    assert w.stage == war.STAGE_WAR
    player = await _character(session, seeded, "azimuth")
    if war.side_of(w, player.faction_id) is None:
        player = await _character(session, seeded, "helion")
    assert await war.flagship_pending(session, player)
    side = war.side_of(w, player.faction_id)
    assert side is not None
    await war.mark_flagship_done(session, w, side)
    assert not await war.flagship_pending(session, player)
