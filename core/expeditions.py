"""Чистая логика экспедиций и событий (без БД).

- roll_queue: взвешенная генерация последовательности событий; уникальные
  шаблоны — не более одного раза за экспедицию (ТЗ);
- pick_variant: выбор исхода по chance (последний вариант — без chance = остаток);
- danger_label: приблизительная оценка опасности для игрока (ТЗ: низкая/средняя/высокая).
"""
import random
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class QueueEntry:
    code: str
    weight: int
    is_unique: bool = False


def roll_queue(
    entries: list[QueueEntry],
    length: int,
    rng: random.Random | None = None,
    *,
    used_unique: set[str] | None = None,
) -> list[str]:
    """Взвешенный выбор с повторами; уникальные шаблоны выпадают <= 1 раза.

    used_unique — уже использованные уникальные коды (продление очереди
    экспедиции: правило «≤1 за экспедицию» держится между продлениями).
    """
    rng = rng or random.Random()
    if not entries or length <= 0:
        return []
    result: list[str] = []
    used: set[str] = set(used_unique or set())
    for _ in range(length):
        candidates = [e for e in entries if not (e.is_unique and e.code in used)]
        if not candidates:
            break
        total = sum(max(0, e.weight) for e in candidates)
        if total <= 0:
            break
        roll = rng.uniform(0, total)
        acc = 0.0
        for entry in candidates:
            acc += max(0, entry.weight)
            if roll <= acc:
                result.append(entry.code)
                if entry.is_unique:
                    used.add(entry.code)
                break
    return result


def pick_variant(
    variants: list[dict[str, Any]],
    rng: random.Random | None = None,
    luck: int = 0,
) -> dict[str, Any]:
    """Взвешенный выбор исхода. Удача сдвигает вероятности по полярности (ТЗ):
    positive × (1 + luck/100), negative × (1 − luck/100), neutral — как есть.
    Без luck=0 и без полярности эквивалентно прежним chance-весам."""
    if not variants:
        raise ValueError("variants must be non-empty")
    rng = rng or random.Random()
    explicit = sum(float(v["chance"]) for v in variants if "chance" in v)
    remainder = max(0.0, 1.0 - explicit)
    implicit = sum(1 for v in variants if "chance" not in v)
    weights: list[float] = []
    for variant in variants:
        # chance=0 → вес 0; вариант без chance делит остаток вероятности
        weight = float(variant["chance"]) if "chance" in variant else remainder / max(1, implicit)
        polarity = variant.get("polarity")
        if polarity == "positive":
            weight *= 1 + luck / 100
        elif polarity == "negative":
            weight *= max(0.05, 1 - luck / 100)
        weights.append(weight)
    return dict(rng.choices(variants, weights=weights, k=1)[0])


def danger_label(
    danger_min: int, danger_max: int, *, low_max: int = 3, high_min: int = 7
) -> str:
    """Средняя опасность → приблизительная метка (ТЗ: точная скрыта от игрока)."""
    avg = (danger_min + danger_max) / 2
    if avg <= low_max:
        return "низкая"
    if avg >= high_min:
        return "высокая"
    return "средняя"
