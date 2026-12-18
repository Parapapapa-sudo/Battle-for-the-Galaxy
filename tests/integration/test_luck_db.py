"""Источники удачи: база + модули + баффы; рост из событий с затуханием ×3 (ТЗ)."""
import random
import uuid
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa

from app import characters, luck, modules
from app.models_game import Character, CharacterEffect, EffectTemplate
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


async def _grant_buff(session, character, luck_value: int, expires_at=None) -> None:
    template = await session.scalar(
        sa.select(EffectTemplate).where(EffectTemplate.code == "luck_boost")
    )
    assert template is not None
    session.add(
        CharacterEffect(
            character_id=character.id,
            effect_template_id=template.id,
            source_type="moderator",
            params={"luck": luck_value},
            expires_at=expires_at,
        )
    )
    await session.flush()


def test_event_gain_chance_decays_threefold():
    assert luck.event_gain_chance(15, 0) == 15
    assert luck.event_gain_chance(15, 1) == 5
    assert round(luck.event_gain_chance(15, 2), 2) == 1.67


@requires_db
async def test_effective_luck_sums_base_modules_and_buffs(session, seeded):
    character = await _character(session, seeded)
    character.luck = 3
    character.hall = "workshop"  # установка модулей — только в Мастерской
    await modules.grant_module(session, character, "fortuna_nav")
    await modules.install_module(session, character, "fortuna_nav")
    await _grant_buff(session, character, 5)
    assert await luck.effective_luck(session, character) == 3 + 2 + 5  # модуль 1 ур. = base 2


@requires_db
async def test_negative_luck_malfunction_and_loot_factor(session, seeded):
    """Удача ниже нуля: растущий шанс поломок и штраф к дропу; при удаче ≥ 0 — нейтрально."""
    import random as _random

    character = await _character(session, seeded)
    assert await luck.negative_malfunction_roll(session, character, _random.Random(1)) is False
    assert await luck.loot_factor(session, character) == 1.0
    # проклятие бездны: −5 удачи на час → шанс поломок гарантирован (base 15+25=40)
    await luck.apply_luck_delta(session, character, -6, 3600)
    assert await luck.effective_luck(session, character) == 1 - 6  # база 1 минус 6
    assert await luck.negative_malfunction_roll(session, character, _random.Random(1)) is True
    factor = await luck.loot_factor(session, character)
    assert 0.5 <= factor < 1.0  # штраф дропа ~10-12%
    # после истечения эффекта всё возвращается
    await session.execute(
        sa.text("UPDATE character_effects SET expires_at = now() - interval '1 minute'")
    )
    await session.flush()
    assert await luck.effective_luck(session, character) == 1
    assert await luck.loot_factor(session, character) == 1.0


@requires_db
async def test_expired_buff_gives_no_luck(session, seeded):
    character = await _character(session, seeded)
    await _grant_buff(
        session, character, 7, expires_at=datetime.now(UTC) - timedelta(minutes=1)
    )
    assert await luck.effective_luck(session, character) == 1  # базовая удача 1


@requires_db
async def test_event_gain_rolls_and_counts(session, seeded):
    character = await _character(session, seeded)
    await session.execute(
        sa.text("UPDATE config_params SET value='100' WHERE key='luck.event_gain_base_pct'")
    )
    # 100% на первом повышении — гарантированный рост
    gained = await luck.roll_event_luck_gain(session, character, random.Random(1))
    assert gained == 1
    assert character.luck == 2 and character.luck_gains == 1
    # затухание: при gains=1 шанс 33.(3)% — seed подобран под проигрышный бросок
    losing_seed = next(
        s for s in range(100) if random.Random(s).uniform(0, 100) >= 100 / 3
    )
    gained = await luck.roll_event_luck_gain(session, character, random.Random(losing_seed))
    assert gained == 0
    assert character.luck == 2 and character.luck_gains == 1
