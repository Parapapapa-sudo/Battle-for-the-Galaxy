"""0090: разведка недели, чёрный ящик, сюжет (показ/выбор/бой/глава)."""
import random
import uuid
from typing import Any

import pytest
import sqlalchemy as sa

from app import battles, economy, mystery_box, story, weekly_goals
from tests.conftest import requires_db


async def _character(session, seeded, name: str | None = None):
    from app import characters

    account, _ = await characters.get_or_create_account(
        session, platform="console", platform_user_id=f"user-{uuid.uuid4().hex[:12]}"
    )
    character = await characters.create_character(
        session, account_id=account.id,
        name=name or f"Тестер{uuid.uuid4().hex[:6]}", faction_code="azimuth",
    )
    await session.flush()
    return character


@requires_db
async def test_weekly_goals_progress_and_milestone_rewards(session, seeded):
    character = await _character(session, seeded)
    state = await weekly_goals.ensure_week(session, character)
    assert len(state["goals"]) == 3
    codes = [g["code"] for g in state["goals"]]
    assert len(set(codes)) == 3

    # форсируем цель «5 побед» и крутим события
    character.weekly = {
        "week": state["week"],
        "goals": [{"code": "wg_battles5", "progress": 0, "done": False}],
        "claimed": [],
    }
    await session.flush()
    wallet_before = (await economy.get_wallet(session, character.id, economy.QUANT)).balance
    for _ in range(5):
        await weekly_goals.track_event(session, character, "battle_won", {})
    state = dict(character.weekly or {})
    assert state["goals"][0]["done"] is True
    assert state["claimed"] == [1]  # веха 1 — кванты
    wallet_after = (await economy.get_wallet(session, character.id, economy.QUANT)).balance
    assert wallet_after == wallet_before + 150


@requires_db
async def test_mystery_box_open_loot_and_early_price(session, seeded):
    from app import characters as characters_app

    character = await _character(session, seeded)
    await characters_app.grant_items(session, character, code="black_box", qty=1, allow_loss=True)
    await economy.credit(session, character, economy.EON, 50, reason="test")

    real_weekday = mystery_box._weekday
    try:
        mystery_box._weekday = lambda: 3  # четверг: досрочное вскрытие за Эоны
        text = await mystery_box.open_box(session, character, random.Random(1))
        assert "🎁" in text
        eon = await economy.get_wallet(session, character.id, economy.EON)
        assert eon.balance == 40  # 10 Эонов за досрочное

        # в пятницу бесплатно
        await characters_app.grant_items(session, character, code="black_box", qty=1, allow_loss=True)
        mystery_box._weekday = lambda: 4
        text = await mystery_box.open_box(session, character, random.Random(2))
        assert "🎁" in text
        assert (await economy.get_wallet(session, character.id, economy.EON)).balance == 40
    finally:
        mystery_box._weekday = real_weekday


@requires_db
async def test_story_full_chapter_flow_with_battle(session, seeded):
    character = await _character(session, seeded, "Читатель")
    data = await story.show(session, character)
    assert "Сигнал" in data["header"] and len(data["choices"]) == 2
    assert story.awaiting_choice(character)

    # шаг 1: выбор с квантами
    text = await story.choose(session, character, "1", random.Random(1))
    assert "Шаг пройден" in text
    # шаг 2: сюжетный бой
    await story.show(session, character)
    text = await story.choose(session, character, "1", random.Random(1))
    assert "Сюжетный бой" in text
    fight = await battles.get_active_battle(session, character.id)
    assert fight is not None
    # завершаем бой — сюжет продолжается автоматически
    while fight.status == "active":
        await battles.player_attack(session, character, rng=random.Random(1))
    state = dict(character.story_state or {})
    assert state.get("step") == 3 and not state.get("pending_battle")
    # шаг 3: завершение главы
    await story.show(session, character)
    text = await story.choose(session, character, "1", random.Random(1))
    assert "Глава завершена" in text
    assert int(character.story_chapter) == 2
    # кулдаун до 2-й главы
    from core.errors import DomainError

    with pytest.raises(DomainError):
        await story.show(session, character)


@requires_db
async def test_story_steps_editable_via_admin_content(session, seeded):
    """Админ-редактор: создание шага сюжета подхватывается рантаймом."""
    from app import admin as admin_app
    from app.models_game import StoryStep

    owner, _, _ = await _admins(session)
    row = await admin_app.create_content(session, owner, "story", {
        "code": "story_custom_1", "name": "Пробный шаг", "chapter": 1, "step": 1,
        "script": {"text": "Кастомный текст.", "choices": [{"key": "1", "text": "Далее"}]},
    })
    assert row["chapter"] == 1
    count = await session.scalar(
        sa.select(sa.func.count()).select_from(StoryStep)
        .where(StoryStep.chapter == 1, StoryStep.status == "published")
    )
    assert int(count or 0) == 1
    # рантайм читает БД: глава 1 теперь из одного кастомного шага
    await _character(session, seeded)
    steps = await story._steps(session, 1)
    assert len(steps) == 1 and steps[0].code == "story_custom_1"


async def _admins(session) -> Any:
    from tests.integration.test_admin_db import _admins as real

    return await real(session)


@requires_db
async def test_story_exit_hides_choice_buttons_in_port(session, seeded):
    """После «выход в космопорт» кнопки выборов шага не прилипают к меню порта."""
    from app.keyboards import keyboard_for_character

    character = await _character(session, seeded, "Выходец")
    await story.show(session, character)
    assert story.awaiting_choice(character)  # внутри сюжета кнопки есть

    await story.exit_story(session, character)
    assert story.awaiting_choice(character) is None  # флаг awaiting сохранён…
    assert (character.story_state or {}).get("awaiting") is True  # …прогресс шага
    assert not story.in_story(character)

    kb = await keyboard_for_character(session, character.id)
    assert kb is not None
    import json as _json

    commands = [
        _json.loads(b["action"].get("payload", "{}")).get("cmd", "")
        for row in kb["buttons"]
        for b in row
        if b["action"].get("type") == "text"
    ]
    assert not any(cmd.startswith("story ") for cmd in commands)  # выборов шага нет
    assert "story" in commands  # кнопка входа «📖 Сюжет» на месте

    # возврат в сюжет — кнопки снова на месте
    await story.show(session, character)
    assert story.awaiting_choice(character)
