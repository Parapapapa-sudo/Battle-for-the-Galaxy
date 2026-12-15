"""Чистая логика развития: бесконечные уровни модулей за «модульные ядра»,
значения эффектов, стоимость сброса сборки (формула повторных сбросов — ТЗ).

Прокачка (ТЗ заказчика):
- апгрейд с уровня L на L+1 стоит base × 1.5^(L−1) ядер (округление вверх);
- с 10 уровня добавляется редкий ресурс, каждые 10 уровней — больше;
- с 100 уровня — 1-2 эпических ресурса, редкие продолжают расти;
- с 500 уровня — эпические и редкие вперемешку, большими партиями;
- с 1000 уровня — легендарный ресурс.
"""
import math
from collections.abc import Sequence
from typing import Any


def level_for_xp(xp: int, thresholds: Sequence[int]) -> int:
    """Уровень = число порогов, достигнутых xp (пороги по возрастанию, [0]=1 уровень)."""
    if not thresholds:
        return 1
    level = 0
    for threshold in thresholds:
        if xp >= threshold:
            level += 1
        else:
            break
    return max(1, level)


def upgrade_core_cost(base_qty: int, level: int) -> int:
    """Ядра для апгрейда с уровня `level` на level+1: base × 1.5^(level−1), минимум 1."""
    return max(1, math.ceil(base_qty * (1.5 ** (level - 1))))


def level_for_cores(cores: int, base_qty: int) -> int:
    """Уровень по вложенным ядрам (инверсия накопительной стоимости).

    Рост экспоненциальный — практический потолок ~60 уровней, формально бесконечно.
    """
    level = 1
    spent = 0
    while level < 100000:  # недостижимый порог против зацикливания
        cost = upgrade_core_cost(base_qty, level)
        if spent + cost > cores:
            break
        spent += cost
        level += 1
    return level


def upgrade_resources(
    new_level: int, *, rare: str, epic: str, legendary: str
) -> list[dict[str, Any]]:
    """Рег-ресурсы для апгрейда ДО уровня `new_level` (помимо ядер)."""
    mats: list[dict[str, Any]] = []
    if new_level >= 1000:
        mats.append({"code": legendary, "qty": 1 + (new_level - 1000) // 200})
    if new_level >= 500:
        mats.append({"code": epic, "qty": 2 + (new_level - 500) // 100})
        mats.append({"code": rare, "qty": 10 + (new_level - 500) // 50})
    elif new_level >= 100:
        mats.append({"code": epic, "qty": 1 + (new_level - 100) // 300})
        mats.append({"code": rare, "qty": 1 + (new_level - 10) // 10})
    elif new_level >= 10:
        mats.append({"code": rare, "qty": 1 + (new_level - 10) // 10})
    return mats


def effect_value(base: int, per_level: int, level: int) -> int:
    """Значение эффекта на уровне: base + per_level × (level−1)."""
    return base + per_level * max(0, level - 1)


def leveled_effect(base: int, per_level: int, level: int, bonus_pct: int) -> int:
    """Эффект модуля: уровни 1-3 — по шаблону (base + per_level×(L−1)),
    далее каждый уровень даёт bonus_pct% от базы (маленькая прибавка, ТЗ)."""
    if level <= 3:
        return effect_value(base, per_level, level)
    tail = max(1, round(base * bonus_pct / 100))
    return effect_value(base, per_level, 3) + tail * (level - 3)


def reset_cost(base_qty: int, resets_done: int, *, formula: str = "linear") -> int:
    """Стоимость полного сброса прокачки.

    linear: base × (resets_done + 1). Вложенные ядра возвращаются (ТЗ).
    """
    if formula != "linear":
        raise ValueError(f"unknown reset formula: {formula}")
    return base_qty * (resets_done + 1)


def ship_upgrade_cost(base: int, growth: int, upgrades_done: int) -> int:
    """Стоимость следующей прокачки корабля: base × growth^(сделано улучшений)."""
    return max(1, round(base * (float(growth) ** upgrades_done)))
