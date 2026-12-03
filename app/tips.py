"""Подсказки (ТЗ): случайный совет ОТДЕЛЬНЫМ сообщением с задержкой.

Отправляется при старте ожидания (перелёт между событиями, «Залатать»,
возвращение в порт) через outbox с задержкой tips.delay_sec — приходит
после основного сообщения. Список — config tips.list (JSON, админ-панель);
tips.enabled = 0 выключает показ.
"""
import random
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app import stores
from app.models_game import Character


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


async def send_tip(session: AsyncSession, character: Character) -> None:
    """Отдельное сообщение-подсказка с задержкой (ТЗ)."""
    tip = await random_tip(session)
    if tip is None:
        return
    delay = float(await stores.get_param(session, "tips.delay_sec", 3))
    await stores.add_outbox(
        session,
        character_id=character.id,
        text=f"💡 Подсказка: {tip}",
        delay_sec=delay,
    )
