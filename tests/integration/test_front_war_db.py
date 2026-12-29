"""Война фракций — неделя фронта (0100): пары по балансу силы, дневной
ступенчатый потолок, мгновенные кванты, дневная планка, веса припасов,
итоги недели и защита от повторной выдачи наград."""
import uuid
from typing import Any

import pytest
import sqlalchemy as sa

from app import characters, contributions, economy, front_war
from app.market import _set_param
from app.models_game import EventContribution, Faction, FrontDailyContrib, FrontWar
from tests.conftest import requires_db

MAIN_CODES = ("azimuth", "helion", "cinder", "lumen")


async def _character(session: Any, seeded: bool, faction: str, name: str) -> Any:
    account, _ = await characters.get_or_create_account(
        session, platform="console", platform_user_id=f"user-{uuid.uuid4().hex[:12]}"
    )
    character = await characters.create_character(
        session,
        account_id=account.id,
        name=f"{name}{uuid.uuid4().hex[:6]}",
        faction_code=faction,
    )
    await session.flush()
    return character


async def _faction_ids(session: Any) -> dict[str, Any]:
    rows = (
        await session.execute(
            sa.select(Faction.code, Faction.id).where(Faction.kind == "main")
        )
    ).all()
    return {code: fid for code, fid in rows}


async def _week_points(session: Any, week: str, character_id: Any) -> int:
    row = await session.get(EventContribution, (f"war2:{week}", character_id))
    return int(row.points) if row is not None else 0


@requires_db
async def test_week_creation_and_pairs_by_balance(session, seeded):
    ids = await _faction_ids(session)
    assert set(ids) == set(MAIN_CODES)
    # игроки с разной «силой»: двое в azimuth, по одному в остальные — потенциалы различны
    await _character(session, seeded, "azimuth", "Сильный")
    await _character(session, seeded, "azimuth", "ЕщёАзимут")
    await _character(session, seeded, "helion", "Гелион")
    await _character(session, seeded, "cinder", "Синдер")
    await _character(session, seeded, "lumen", "Люмен")

    war = await front_war.current_war(session)
    assert war is not None and war.status == "active"
    assert war.week == front_war.current_week()
    assert war == await front_war.current_war(session)  # ленивое создание идемпотентно

    pairs = [[str(p) for p in pair] for pair in war.pairs]
    flat = [fid for pair in pairs for fid in pair]
    assert sorted(flat) == sorted(str(fid) for fid in ids.values())  # все основные, по разу

    # разбиение минимально по балансу силы (перебор всех 3 вариантов в тесте)
    potentials = {
        fid: await front_war._faction_potential(session, fid) for fid in ids.values()
    }
    all_ids = [str(fid) for fid in ids.values()]
    best_diff: int | None = None
    first = all_ids[0]
    for partner in all_ids[1:]:
        pair_a = [first, partner]
        pair_b = [fid for fid in all_ids if fid not in pair_a]
        diff = abs(sum(potentials[uuid.UUID(f)] for f in pair_a)
                   - sum(potentials[uuid.UUID(f)] for f in pair_b))
        if best_diff is None or diff < best_diff:
            best_diff = diff
    actual_diff = abs(
        sum(potentials[uuid.UUID(f)] for f in pairs[0])
        - sum(potentials[uuid.UUID(f)] for f in pairs[1])
    )
    assert actual_diff == best_diff


@requires_db
async def test_daily_cap_steps_and_no_double_count(session, seeded, monkeypatch):
    monkeypatch.setattr(front_war, "stage_now", lambda: front_war.STAGE_SUPPLY)
    await _set_param(session, "war2.daily_cap", 100)
    player = await _character(session, seeded, "azimuth", "Гранит")
    war = await front_war.current_war(session)
    assert war is not None

    r1 = await front_war.add_raw_points(session, player, 100, source="supply")
    assert (r1["points"], r1["raw_total"]) == (100, 100)  # первая ступень ×100%
    r2 = await front_war.add_raw_points(session, player, 100, source="supply")
    assert (r2["points"], r2["raw_total"]) == (50, 200)  # вторая ступень ×50%
    r3 = await front_war.add_raw_points(session, player, 100, source="supply")
    assert (r3["points"], r3["raw_total"]) == (25, 300)  # свыше — ×25%
    # без двойного счёта: вклад в движке ровно сумма ступеней
    assert await _week_points(session, war.week, player.id) == 175
    row = await session.get(
        FrontDailyContrib, (war.week, player.id, front_war.today_msk())
    )
    assert row is not None and int(row.raw_points) == 300
    # повторный вызов с тем же сырым объёмом даёт детерминированный же результат
    r4 = await front_war.add_raw_points(session, player, 100, source="supply")
    assert r4["points"] == 25


@requires_db
async def test_supply_delivery_quants_and_weights(session, seeded, monkeypatch):
    player = await _character(session, seeded, "azimuth", "Снабженец")
    await front_war.current_war(session)
    await characters.grant_items(session, player, code="war_ration", qty=5, allow_loss=True)
    await characters.grant_items(session, player, code="war_ammo", qty=2, allow_loss=True)

    # изолируем награду фронта от возможной авто-награды ежедневки war_donate
    from app import dailies as dailies_app

    player.daily_state = {
        "date": dailies_app._today(),
        "quests": [{"code": "d_battles3", "progress": 0, "done": False}],
    }
    await session.flush()
    wallet0 = (await economy.get_wallet(session, player.id, economy.QUANT)).balance
    monkeypatch.setattr(front_war, "stage_now", lambda: front_war.STAGE_SUPPLY)
    result = await front_war.deliver_supplies(session, player, "war_ration")
    # supply: 5 × 10 очков × 1.5 = 75 сырая, кванты 2/сырое очко — мгновенно
    assert result["raw"] == 75 and result["points"] == 75 and result["quants"] == 150
    wallet1 = (await economy.get_wallet(session, player.id, economy.QUANT)).balance
    assert wallet1 - wallet0 == 150
    _, inv = await characters.list_inventory(session, player.id)
    assert sum(int(r.qty) for r in inv if r.code == "war_ration") == 0

    # веса стадий: scout ×1.0, fire ×0.7
    monkeypatch.setattr(front_war, "stage_now", lambda: front_war.STAGE_SCOUT)
    r_scout = await front_war.deliver_supplies(session, player, "war_ammo")
    assert r_scout["raw"] == 2 * 20  # ×1.0
    monkeypatch.setattr(front_war, "stage_now", lambda: front_war.STAGE_FIRE)
    await characters.grant_items(session, player, code="war_ammo", qty=2, allow_loss=True)
    r_fire = await front_war.deliver_supplies(session, player, "war_ammo")
    assert r_fire["raw"] == int(2 * 20 * 0.7)  # ×0.7

    # чужой код не принимается
    from core.errors import DomainError

    with pytest.raises(DomainError):
        await front_war.deliver_supplies(session, player, "scrap_metal")


@requires_db
async def test_daily_goal_bonus_granted_once(session, seeded, monkeypatch):
    monkeypatch.setattr(front_war, "stage_now", lambda: front_war.STAGE_FIRE)
    await _set_param(session, "war2.daily_cap", 100)
    await _set_param(session, "war2.daily_bonus_quant", 150)
    player = await _character(session, seeded, "azimuth", "Планка")
    await front_war.current_war(session)

    await front_war.add_raw_points(session, player, 60, source="pvp")
    from app.models import Outbox

    texts = [m.text for m in (await session.scalars(sa.select(Outbox))).all()]
    assert not any("Дневная планка" in t for t in texts)
    await front_war.add_raw_points(session, player, 40, source="pvp")
    texts = [m.text for m in (await session.scalars(sa.select(Outbox))).all()]
    assert any("Дневная планка фронта закрыта" in t for t in texts)
    wallet = (await economy.get_wallet(session, player.id, economy.QUANT)).balance
    # 100 сырых × 2 кванта + бонус 150
    assert wallet == 100 * 2 + 150
    # повторные вклады в тот же день не дают второй планки
    await front_war.add_raw_points(session, player, 50, source="pvp")
    texts = [m.text for m in (await session.scalars(sa.select(Outbox))).all()]
    assert sum("Дневная планка фронта закрыта" in t for t in texts) == 1


@requires_db
async def test_pvp_victory_points_by_stage(session, seeded, monkeypatch):
    player = await _character(session, seeded, "helion", "Ас")
    war = await front_war.current_war(session)
    assert war is not None
    monkeypatch.setattr(front_war, "stage_now", lambda: front_war.STAGE_SCOUT)
    gained = await front_war.on_pvp_victory(session, player)
    assert gained == 30
    assert await _week_points(session, war.week, player.id) == 30
    monkeypatch.setattr(front_war, "stage_now", lambda: front_war.STAGE_SUPPLY)
    gained_supply = await front_war.on_pvp_victory(session, player)
    assert gained_supply == 10  # в снабжении PvP даёт меньше


@requires_db
async def test_weekly_rewards_and_idempotency(session, seeded):
    ids = await _faction_ids(session)
    war = await front_war.current_war(session)
    assert war is not None and len(war.pairs) == 2
    sides = front_war.sides_for(war, ids["azimuth"])
    assert sides is not None
    mine = [uuid.UUID(fid) for fid in sides[0]]
    enemy = [uuid.UUID(fid) for fid in sides[1]]

    winner = await _character(session, seeded, "azimuth", "Победитель")
    winner_lo = await _character(session, seeded, "azimuth", "Мало")
    # side-фракции: azimuth в одной паре; игрок проигравшей стороны — из пары противника
    loser_faction = await session.get(Faction, enemy[0])
    assert loser_faction is not None
    loser = await _character(session, seeded, loser_faction.code, "Проигравший")
    assert winner.faction_id in mine

    # сторона azimuth набирает больше: победа её пары
    for _ in range(6):
        await contributions.contribute(
            session, f"war2:{war.week}:{winner.faction_id}", winner, 10,
            reason="front_test",
        )
    await contributions.contribute(
        session, f"war2:{war.week}:{winner.faction_id}", winner_lo, 20,
        reason="front_test",
    )
    await contributions.contribute(
        session, f"war2:{war.week}:{loser.faction_id}", loser, 50,
        reason="front_test",
    )
    scores = await front_war.side_scores(session, war)
    assert scores[0] > scores[1]

    wallet_w0 = (await economy.get_wallet(session, winner.id, economy.QUANT)).balance
    eon_w0 = (await economy.get_wallet(session, winner.id, economy.EON)).balance
    await front_war.finalize_war(session, war)
    assert war.status == "finished" and war.rewards_given

    wallet_w1 = (await economy.get_wallet(session, winner.id, economy.QUANT)).balance
    assert wallet_w1 - wallet_w0 == 200  # победившая сторона, вклад ≥ 50
    _, inv = await characters.list_inventory(session, winner.id)
    cores = sum(int(r.qty) for r in inv if r.code == "module_core")
    # топ-1 фракции: +15 Эонов и +5 ядер
    eon_w1 = (await economy.get_wallet(session, winner.id, economy.EON)).balance
    assert eon_w1 - eon_w0 == 15
    assert cores == 8 + 5
    # проигравшая сторона: 100 квантов + 4 ядра
    wallet_l1 = (await economy.get_wallet(session, loser.id, economy.QUANT)).balance
    assert wallet_l1 == 100
    # вклад < 50 — без наград недели
    wallet_lo = (await economy.get_wallet(session, winner_lo.id, economy.QUANT)).balance
    assert wallet_lo == 0

    # повторная выдача ничего не начисляет
    await front_war.finalize_war(session, war)
    wallet_w2 = (await economy.get_wallet(session, winner.id, economy.QUANT)).balance
    assert wallet_w2 == wallet_w1


@requires_db
async def test_lazy_close_of_previous_week(session, seeded):
    """Первое обращение за новой неделей закрывает прошлую и выдаёт итоги."""
    ids = await _faction_ids(session)
    all_ids = [str(fid) for fid in ids.values()]
    old = FrontWar(
        week="2020-W01",
        pairs=[[all_ids[0], all_ids[1]], [all_ids[2], all_ids[3]]],
    )
    session.add(old)
    await session.flush()
    player = await _character(session, seeded, "azimuth", "Ветеран")
    for _ in range(6):
        await contributions.contribute(
            session, "war2:2020-W01:" + all_ids[0], player, 10, reason="front_test"
        )
    war = await front_war.current_war(session)
    assert war is not None and war.week == front_war.current_week()
    old = await session.get(FrontWar, old.id)
    assert old is not None
    assert old.status == "finished" and old.rewards_given
    wallet = (await economy.get_wallet(session, player.id, economy.QUANT)).balance
    assert wallet == 200  # итоги прошлой недели выданы при ленивом закрытии
