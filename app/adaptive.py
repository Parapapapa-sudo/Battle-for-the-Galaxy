"""Адаптивная сложность: состояние персонажа + конфиг (ТЗ).

characters.adaptive_pct — текущее смещение сложности (%), characters.kill_streak —
убийства без смерти. Множитель применяется к характеристикам противников при
старте боя и к вероятности выпадения лута (бой, лут-таблицы, дроп событий).
"""
from sqlalchemy.ext.asyncio import AsyncSession

from app import stores
from app.models_game import Character
from core import adaptive as core


async def rules(session: AsyncSession) -> core.AdaptiveRules:
    return core.AdaptiveRules(
        step_pct=float(await stores.get_param(session, "adaptive.step_pct", 2.5)),
        cap_pct=float(await stores.get_param(session, "adaptive.cap_pct", 20)),
        recover_kills=int(await stores.get_param(session, "adaptive.recover_kills", 2)),
        empower_kills=int(await stores.get_param(session, "adaptive.empower_kills", 5)),
    )


async def on_player_death(session: AsyncSession, character: Character) -> None:
    """Гибель: противники слабее, серия убийств обнуляется."""
    character.adaptive_pct = core.on_death(character.adaptive_pct, await rules(session))
    character.kill_streak = 0
    await session.flush()


async def on_enemy_killed(session: AsyncSession, character: Character) -> None:
    """Победа: серия растёт; каждые N убийств смещение шагает к усилению."""
    cfg = await rules(session)
    character.kill_streak += 1
    character.adaptive_pct = core.on_kill(character.adaptive_pct, character.kill_streak, cfg)
    await session.flush()


async def stat_multiplier(session: AsyncSession, character: Character) -> float:
    """Множитель характеристик противников (1.0 = база)."""
    return core.multiplier(character.adaptive_pct)


async def loot_multiplier(session: AsyncSession, character: Character) -> float:
    """Множитель вероятности выпадения лута — тот же, что у характеристик (ТЗ)."""
    return core.multiplier(character.adaptive_pct)
