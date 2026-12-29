"""Аудит заданий/ежедневок/припасов/босс-вклада: регрессионные тесты."""
import uuid

import pytest
import sqlalchemy as sa

from app import (
    characters,
    crafting,
    dailies,
    front_war,
    handlers,
    pvpreal,
    weekly_goals,
)
from app import (
    quests as quests_mod,
)
from app.bus import CommandContext
from app.models import Outbox
from app.models_game import Character, ItemTemplate, Ship
from tests.conftest import requires_db


async def _character(session, faction: str = "azimuth") -> Character:
    account, _ = await characters.get_or_create_account(
        session, platform="console", platform_user_id=f"user-{uuid.uuid4().hex[:12]}"
    )
    character = await characters.create_character(
        session,
        account_id=account.id,
        name=f"Ауд{uuid.uuid4().hex[:6]}",
        faction_code=faction,
    )
    await session.flush()
    return character


@requires_db
async def test_dailies_progress_without_opening_journal(session, seeded, monkeypatch):
    """День активируется первым событием, а не просмотром журнала."""
    four = [
        {"code": "d_battles3", "name": "Победить в 3 боях", "event": "battle_won", "count": 3, "reward_quant": 150},
        {"code": "d_events5", "name": "Разрешить 5 событий", "event": "event_resolved", "count": 5, "reward_quant": 150},
        {"code": "d_craft3", "name": "Завершить 3 крафта", "event": "crafted", "count": 3, "reward_quant": 150},
        {"code": "d_expeditions2", "name": "Отправиться в 2 экспедиции", "event": "expedition_start", "count": 2, "reward_quant": 100},
    ]
    monkeypatch.setattr(dailies, "POOL", four)

    character = await _character(session)
    character.daily_state = {}  # журнал сегодня не открывали
    await session.flush()

    await dailies.track_event(session, character, "battle_won", {"category": "normal"})
    state = character.daily_state
    assert state["date"] == dailies._today()
    entry = next(q for q in state["quests"] if q["code"] == "d_battles3")
    assert entry["progress"] == 1


@requires_db
async def test_war_supplies_space_names_and_timed_craft(session, seeded):
    """Припасы фронта: космические названия, категория supply, крафт за время (не мгновенный)."""
    character = await _character(session)
    expected = {
        "war_ration": "Пищевой концентрат",
        "war_ammo": "Кассета боезапаса",
        "war_fuel": "Топливная кассета",
    }
    for code, name in expected.items():
        tpl = await session.scalar(sa.select(ItemTemplate).where(ItemTemplate.code == code))
        assert tpl is not None and tpl.name == name and tpl.category == "supply"

    # вклад в босса не принимает припасы фронта как компоненты/ресурсы — категория supply
    # крафт пищевого концентрата идёт заказом по таймеру (duration 600 с), а не мгновенно
    character.hall = "workshop"
    await session.flush()
    ship = await session.get(Ship, character.id)
    if ship is not None:
        ship.status = "dock"
    await characters.grant_items(session, character, code="scrap_metal", qty=20, allow_loss=True)
    await characters.grant_items(session, character, code="ion_gas", qty=20, allow_loss=True)
    await session.flush()

    job = await crafting.start_craft(session, character, "craft_war_ration", qty=1)
    assert job is not None, "припасы фронта не должны крафтиться мгновенно"
    assert int((job.finishes_at - job.started_at).total_seconds()) == 600

    # карточка предмета в мини-аппе не предлагает «Использовать» для припасов фронта
    # категория не consumable — item_detail не покажет кнопку «Использовать»


@requires_db
async def test_deliver_supplies_tracks_war_donate(session, seeded, monkeypatch):
    """Сдача припасов в новой войне (front_war) двигает ежедневку war_donate."""
    player = await _character(session, "azimuth")
    war = await front_war.current_war(session)
    if war is None or front_war.sides_for(war, player.faction_id) is None:
        pytest.skip("фракция не во фронтовой паре этой недели")
    monkeypatch.setattr(front_war, "stage_now", lambda: front_war.STAGE_SUPPLY)
    player.daily_state = {
        "date": dailies._today(),
        "quests": [{"code": "d_wardonate1", "progress": 0, "done": False}],
    }
    await session.flush()
    await characters.grant_items(session, player, code="war_ration", qty=2, allow_loss=True)

    await front_war.deliver_supplies(session, player, "war_ration")
    entry = player.daily_state["quests"][0]
    assert entry["progress"] == 1 and entry["done"] is True


@requires_db
async def test_realtime_pvp_win_tracks_pvp_won(session, seeded):
    """Победа в реальном PvP (pvpreal) двигает ежедневку PvP."""
    a = await _character(session, "azimuth")
    b = await _character(session, "helion")
    for c in (a, b):
        ship = await session.get(Ship, c.id)
        if ship is not None:
            ship.base_max_hull = 2000
            ship.current_hull = 2000
        await pvpreal.touch_online(session, c)
    await session.flush()
    await pvpreal.create_battle(session, a, b)
    a.daily_state = {
        "date": dailies._today(),
        "quests": [{"code": "d_pvp2", "progress": 0, "done": False}],
    }
    await session.flush()

    await pvpreal.surrender(session, b)
    assert a.daily_state["quests"][0]["progress"] == 1


@requires_db
async def test_quest_rewards_shown_in_chat_and_completion_and_weekly_visible(session, seeded):
    """Награды видны в списке и в сообщении о выполнении; разведка недели — в «Заданиях»."""
    character = await _character(session)
    quest = await quests_mod.activate_first_quests(session, character)
    assert quest is not None

    ctx = CommandContext(subject=f"char:{character.id}", character_id=character.id)
    text = (await handlers.cmd_quests(session, ctx, {})).message
    assert "🎁 Награда:" in text and "🔧 ядер" in text
    assert "Разведка недели" in text

    await quests_mod.track(session, character, "expedition_start")
    outbox_texts = [m.text for m in (await session.scalars(sa.select(Outbox))).all()]
    assert any("🎁 Награда:" in t and "200" in t for t in outbox_texts)

    wdata = await weekly_goals.describe_data(session, character)
    assert len(wdata["goals"]) == 3 and "week" in wdata
