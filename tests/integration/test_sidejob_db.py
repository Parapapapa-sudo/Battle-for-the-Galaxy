"""Подработка в Штабе (ТЗ): смена 6ч, награды, прерывание, блокировки."""
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from app import characters, economy, expeditions, sidejob
from app.models import Outbox, Timer
from app.models_game import Character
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
    character.hall = "hq"
    await session.flush()
    return character


@requires_db
async def test_sidejob_start_abort_no_reward(session, seeded):
    character = await _character(session, seeded)
    ends_at = await sidejob.start(session, character)
    assert sidejob.is_active(character)
    assert ends_at > datetime.now(UTC) + timedelta(hours=5)
    timer = await session.scalar(
        sa.select(Timer).where(Timer.type == "side_job_done", Timer.status == "pending")
    )
    assert timer is not None

    kits_before = await _kits(session, character)
    quants_before = (await economy.get_wallet(session, character.id, economy.QUANT)).balance
    await sidejob.abort(session, character)
    assert not sidejob.is_active(character)
    await session.refresh(timer)
    assert timer.status == "cancelled"
    assert await _kits(session, character) == kits_before  # награды нет (ТЗ)
    assert (await economy.get_wallet(session, character.id, economy.QUANT)).balance == quants_before


async def _kits(session, character) -> int:
    _, rows = await characters.list_inventory(session, character.id)
    return sum(r.qty for r in rows if r.code == "repair_kit")


@requires_db
async def test_sidejob_complete_rewards(session, seeded, bus):
    character = await _character(session, seeded)
    # нейтральная ежедневка (не sidejob_done) — проверяем только выплату подработки
    from app import dailies as dailies_app

    character.daily_state = {
        "date": dailies_app._today(),
        "quests": [{"code": "d_battles3", "progress": 0, "done": False}],
    }
    await sidejob.start(session, character)
    # доводим таймер до срабатывания
    timer = await session.scalar(
        sa.select(Timer).where(Timer.type == "side_job_done", Timer.status == "pending")
    )
    assert timer is not None
    timer.fires_at = datetime.now(UTC) - timedelta(seconds=1)
    await session.flush()
    handlers = await build_timer_handlers()
    assert await bus.run_due_timers(timer_handlers=handlers, session=session) >= 1

    assert not sidejob.is_active(character)
    kits = await _kits(session, character)
    assert 5 + 1 <= kits <= 5 + 3  # стартовые 5 + награда 1-3 (ТЗ)
    wallet = await economy.get_wallet(session, character.id, economy.QUANT)
    assert 150 <= wallet.balance <= 250
    texts = [m.text for m in (await session.scalars(
        sa.select(Outbox).where(Outbox.character_id == character.id)
    )).all()]
    assert any("Смена отработана" in t for t in texts)


@requires_db
async def test_sidejob_blocks_and_requires(session, seeded):
    character = await _character(session, seeded)
    # вне Штаба — нельзя
    character.hall = "main"
    await session.flush()
    with pytest.raises(DomainError) as exc_info:
        await sidejob.start(session, character)
    assert exc_info.value.code == "not_in_hq"

    # в Штабе — можно; повторно — нельзя; экспедиция заблокирована
    character.hall = "hq"
    await session.flush()
    await sidejob.start(session, character)
    with pytest.raises(DomainError) as exc_info:
        await sidejob.start(session, character)
    assert exc_info.value.code == "sidejob_active"
    with pytest.raises(DomainError) as exc_info:
        await expeditions.launch_expedition(session, character)
    assert exc_info.value.code == "sidejob_active"

    # во время смены в экспедицию нельзя — а после прерывания можно
    await sidejob.abort(session, character)
    expedition = await expeditions.launch_expedition(session, character)
    assert expedition.status == "active"
    # и на подработку из экспедиции нельзя
    character.hall = "hq"
    await session.flush()
    with pytest.raises(DomainError) as exc_info:
        await sidejob.start(session, character)
    assert exc_info.value.code == "expedition_ongoing"
