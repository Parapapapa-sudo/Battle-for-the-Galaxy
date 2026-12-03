"""Адаптивная сложность (ТЗ): игра помогает погибающим и усиливает врагов для успешных.

Смещение offset (%) в диапазоне [-cap, +cap] умножает характеристики противников
и вероятность выпадения лута: множитель = 1 + offset/100.

- гибель игрока: offset −= step (помощь), лут тоже реже — смерть не поощряется;
- каждые recover_kills убийств без смерти: offset += step, пока offset < 0;
- каждые empower_kills убийств без смерти: offset += step выше нуля (вызов + лут).
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class AdaptiveRules:
    step_pct: float = 2.5
    cap_pct: float = 20.0
    recover_kills: int = 2
    empower_kills: int = 5


def clamp_offset(offset: float, cap_pct: float) -> float:
    return max(-cap_pct, min(cap_pct, offset))


def on_death(offset: float, rules: AdaptiveRules) -> float:
    """Гибель игрока: ослабление противников на шаг (не ниже −cap)."""
    return clamp_offset(offset - rules.step_pct, rules.cap_pct)


def on_kill(offset: float, streak: int, rules: AdaptiveRules) -> float:
    """Убийство без смерти; streak — серия убийств, включая текущее.

    Ниже нуля восстановление идёт каждые recover_kills убийств, выше нуля
    усиление — каждые empower_kills.
    """
    if offset < 0:
        if streak % rules.recover_kills == 0:
            return clamp_offset(offset + rules.step_pct, rules.cap_pct)
        return offset
    if streak % rules.empower_kills == 0:
        return clamp_offset(offset + rules.step_pct, rules.cap_pct)
    return offset


def multiplier(offset: float) -> float:
    """Множитель характеристик противников и вероятности лута."""
    return 1 + offset / 100
