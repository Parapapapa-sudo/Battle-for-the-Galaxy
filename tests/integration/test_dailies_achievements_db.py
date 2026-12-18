"""Ежедневные задания и достижения (ТЗ)."""
import random
import uuid

import sqlalchemy as sa

from app import achievements, battles, characters, dailies, economy
from app.models import Outbox
from app.models_game import Character, CharacterTitle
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


@requires_db
async def test_daily_state_deterministic_and_resets(session, seeded):
    character = await _character(session, seeded)
    state1 = await dailies.ensure_today(session, character)
    assert len(state1["quests"]) == 4
    state2 = await dailies.ensure_today(session, character)
    assert state1 == state2  # в течение дня набор не меняется

    # «вчерашнее» состояние → новая генерация
    character.daily_state = {"date": "2000-01-01", "quests": [{"code": "d_patch1", "progress": 1, "done": False}]}
    await session.flush()
    state3 = await dailies.ensure_today(session, character)
    assert state3["date"] != "2000-01-01" and len(state3["quests"]) == 4


@requires_db
async def test_daily_progress_and_auto_reward(session, seeded):
    character = await _character(session, seeded)
    # форсируем конкретный набор: одна ежедневка на 1 победу
    character.daily_state = {
        "date": dailies._today(),
        "quests": [{"code": "d_market1", "progress": 0, "done": False}],
    }
    await session.flush()
    wallet_before = (await economy.get_wallet(session, character.id, economy.QUANT)).balance

    await dailies.track_event(session, character, "market_sale")
    state = await dailies.ensure_today(session, character)
    assert state["quests"][0]["done"] is True
    wallet_after = (await economy.get_wallet(session, character.id, economy.QUANT)).balance
    assert wallet_after == wallet_before + 100
    texts = [m.text for m in (await session.scalars(sa.select(Outbox))).all()]
    assert any("Ежедневное задание выполнено" in t for t in texts)

    # повторное событие — награды больше нет
    await dailies.track_event(session, character, "market_sale")
    assert (await economy.get_wallet(session, character.id, economy.QUANT)).balance == wallet_after


@requires_db
async def test_daily_elite_match_filters_battles(session, seeded):
    """Ежедневка «элитный враг или босс» засчитывается только нужной категории."""
    character = await _character(session, seeded)
    character.daily_state = {
        "date": dailies._today(),
        "quests": [{"code": "d_elite1", "progress": 0, "done": False}],
    }
    await session.flush()
    wallet_before = (await economy.get_wallet(session, character.id, economy.QUANT)).balance

    await dailies.track_event(session, character, "battle_won", {"category": "normal"})
    state = await dailies.ensure_today(session, character)
    assert state["quests"][0]["done"] is False  # обычный враг не считается

    await dailies.track_event(session, character, "battle_won", {"category": "elite"})
    state = await dailies.ensure_today(session, character)
    assert state["quests"][0]["done"] is True
    wallet_after = (await economy.get_wallet(session, character.id, economy.QUANT)).balance
    assert wallet_after == wallet_before + 200


@requires_db
async def test_achievement_first_blood_on_battle_won(session, seeded):
    """Первая победа → титул first_blood + уведомление (через track)."""
    character = await _character(session, seeded)
    battle = await battles.start_battle(session, character, enemy_code="pirate_scout")
    loadout = await battles._battle_loadout(session, battle)
    await battles._finish_win(session, character, battle, loadout, random.Random(1))

    titles = {
        t.title_code
        for t in (await session.scalars(
            sa.select(CharacterTitle).where(CharacterTitle.character_id == character.id)
        )).all()
    }
    assert "first_blood" in titles
    texts = [m.text for m in (await session.scalars(sa.select(Outbox))).all()]
    assert any("Достижение «Первая кровь»" in t for t in texts)

    # повторная проверка не дублирует титул
    await achievements.check(session, character, "battle_won")
    count = await session.scalar(
        sa.select(sa.func.count()).select_from(CharacterTitle).where(
            CharacterTitle.character_id == character.id,
            CharacterTitle.title_code == "first_blood",
        )
    )
    assert count == 1


@requires_db
async def test_journal_api_shows_achievements_and_dailies(session, seeded):
    """describe: у достижений есть имя/описание, ежедневки — прогресс и награда."""
    character = await _character(session, seeded)
    session.add(CharacterTitle(character_id=character.id, title_code="first_blood"))
    await session.flush()
    info = achievements.describe("first_blood")
    assert info["name"] == "Первая кровь" and info["description"]
    dailies_list = await dailies.describe_dailies(session, character)
    assert len(dailies_list) == 4
    assert all({"name", "progress", "count", "done", "reward_quant"} <= set(d) for d in dailies_list)
