"""Подсказки (ТЗ): случайный совет во время ожиданий (перелёт, ремонт, возврат).

Список — config tips.list (JSON-массив строк, правится в админ-панели);
tips.enabled = 0 выключает показ. Пустой список — сообщения без подсказки.
"""
import random
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app import stores


async def random_tip(session: AsyncSession) -> str | None:
    """Случайная подсказка или None (выключено/список пуст)."""
    if not int(await stores.get_param(session, "tips.enabled", 1)):
        return None
    tips: Any = await stores.get_param(session, "tips.list", [])
    if not isinstance(tips, list):
        return None
    texts = [str(t).strip() for t in tips if str(t).strip()]
    if not texts:
        return None
    return random.choice(texts)


async def with_tip(session: AsyncSession, text: str) -> str:
    """Добавить блок «💡 Подсказка» к сообщению ожидания (если подсказки есть)."""
    tip = await random_tip(session)
    if tip is None:
        return text
    return text + f"\n\n💡 Подсказка: {tip}"
