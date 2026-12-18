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


async def loot_factor(session: AsyncSession, character: Character) -> float:
    """Множитель шансов дропа: удача < 0 снижает выпадение предметов.

    Каждое очко ниже нуля штрафует дроп на luck.loot_penalty_per_pct %
    (потолок — luck.loot_penalty_cap_pct). Положительная удача не усиливает дроп.
    """
    luck = await effective_luck(session, character)
    if luck >= 0:
        return 1.0
    per = float(await stores.get_param(session, "luck.loot_penalty_per_pct", 2)) / 100
    cap = float(await stores.get_param(session, "luck.loot_penalty_cap_pct", 50)) / 100
    return max(1.0 - cap, 1.0 + luck * per)


async def negative_malfunction_roll(
    session: AsyncSession, character: Character, rng: random.Random
) -> bool:
    """Внеплановая поломка по итогам события при удаче < 0.

    Шанс = base + (−удача) × per, не выше cap. Удача 0 и выше — без влияния.
    """
    luck = await effective_luck(session, character)
    if luck >= 0:
        return False
    base = float(await stores.get_param(session, "luck.malfunction_base_pct", 15))
    per = float(await stores.get_param(session, "luck.malfunction_per_pct", 5))
    cap = float(await stores.get_param(session, "luck.malfunction_cap_pct", 40))
    from app import mutators

    add = float(mutators.mult(await mutators.active(session), "mal_add_pct", 0.0))
    return rng.uniform(0, 100) < min(90.0, min(cap, base + (-luck) * per) + add)


def event_gain_chance(base_pct: float, gains: int) -> float:
    """Вероятность (%) повышения удачи: каждое следующее в 3 раза реже (ТЗ)."""
    return base_pct / (3.0**gains)  # float: int**int в typeshed — Any (отриц. степень)


async def apply_luck_delta(
    session: AsyncSession, character: Character, delta: int, duration_sec: int
) -> None:
    """Временный бонус/проклятие удачи (character_effects, шаблон luck_boost)."""
    from datetime import timedelta

    template = await session.scalar(
        sa.select(EffectTemplate).where(EffectTemplate.code == EFFECT_CODE)
    )
    if template is None:  # самозащита: шаблон обязан создать alembic, но не мешаем событию
        template = EffectTemplate(code=EFFECT_CODE, scope="character")
        session.add(template)
        await session.flush()
    session.add(
        CharacterEffect(
            character_id=character.id,
            effect_template_id=template.id,
            source_type="event",
            params={"luck": int(delta)},
            expires_at=datetime.now(UTC) + timedelta(seconds=int(duration_sec)),
        )
    )
    await session.flush()


async def roll_event_luck_gain(
    session: AsyncSession, character: Character, rng: random.Random
) -> int:
    """Бросок на +1 удачу после положительного исхода события. Возвращает дельту."""
    base = float(await stores.get_param(session, "luck.event_gain_base_pct", 15))
    from app import mutators

    base *= mutators.mult(await mutators.active(session), "luck_gain_mult")
    if rng.uniform(0, 100) >= event_gain_chance(base, character.luck_gains):
        return 0
    character.luck += 1
    character.luck_gains += 1
    await session.flush()
    return 1
