"""Чистые функции прочности корабля.

ТЗ (ред.): поломки НЕ снижают максимальную прочность. Вместо этого
«Залатать» восстанавливает ХП лишь до потолка: максимум − 5% за поломку;
полный ремонт — только ремкомплектами (снимают поломки).
"""


def max_hull(base_max: int, malfunctions: int = 0) -> int:
    """Максимальная прочность: поломки максимум не снижают (ТЗ).

    Параметр malfunctions сохранён для совместимости сигнатур.
    """
    if base_max < 0:
        raise ValueError("base_max must be >= 0")
    if malfunctions < 0:
        raise ValueError("malfunctions must be >= 0")
    return max(1, base_max)


def patch_ceiling(max_hull_value: int, malfunctions: int, *, penalty_pct: int = 5) -> int:
    """Потолок восстановления «Залатать»: максимум − n × penalty_pct % (ТЗ)."""
    if malfunctions < 0:
        raise ValueError("malfunctions must be >= 0")
    if not 0 <= penalty_pct <= 100:
        raise ValueError("penalty_pct must be in [0, 100]")
    return max(1, max_hull_value * max(0, 100 - malfunctions * penalty_pct) // 100)
