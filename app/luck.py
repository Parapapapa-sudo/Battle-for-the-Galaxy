"""Удача: эффективное значение и рост из событий (ТЗ).

Источники удачи:
- базовая (characters.luck) — растёт из положительных исходов событий;
- модули-навыки с params.luck_bonus (app.modules.luck_from_modules);
- эффекты-баффы luck_boost из белого списка модератора (app.admin).

Рост из событий затухает: вероятность каждого следующего повышения
в 3 раза ниже предыдущей (счётчик characters.luck_gains).
"""
import random
from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import stores
from app.models_game import Character, CharacterEffect, EffectTemplate
from app.modules import luck_from_modules

EFFECT_CODE = "luck_boost"


async def luck_from_effects(session: AsyncSession, character: Character) -> int:
    """Сумма бонусов активных (не истёкших) баффов luck_boost."""
    now = datetime.now(UTC)
    rows = await session.scalars(
        sa.select(CharacterEffect)
        .join(EffectTemplate, CharacterEffect.effect_template_id == EffectTemplate.id)
        .where(
            CharacterEffect.character_id == character.id,
            EffectTemplate.code == EFFECT_CODE,
            sa.or_(CharacterEffect.expires_at.is_(None), CharacterEffect.expires_at > now),
        )
    )
    return sum(int((effect.params or {}).get("luck", 0)) for effect in rows)


async def effective_luck(session: AsyncSession, character: Character) -> int:
    """Итоговая удача: базовая + модули + баффы."""
    return (
        character.luck
        + await luck_from_modules(session, character)
        + await luck_from_effects(session, character)
    )


def event_gain_chance(base_pct: float, gains: int) -> float:
    """Вероятность (%) повышения удачи: каждое следующее в 3 раза реже (ТЗ)."""
    return base_pct / (3.0**gains)  # float: int**int в typeshed — Any (отриц. степень)


async def roll_event_luck_gain(
    session: AsyncSession, character: Character, rng: random.Random
) -> int:
    """Бросок на +1 удачу после положительного исхода события. Возвращает дельту."""
    base = float(await stores.get_param(session, "luck.event_gain_base_pct", 15))
    if rng.uniform(0, 100) >= event_gain_chance(base, character.luck_gains):
        return 0
    character.luck += 1
    character.luck_gains += 1
    await session.flush()
    return 1
