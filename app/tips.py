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
    """Случайная подсказка или None (выключено/список пуст).

    Элементы списка дополнительно режем по пустым строкам: в админке подсказки
    вводятся каждая с новой строки, а старые значения могли сохраниться одной
    многострочной строкой — всё равно должен получиться пул.
    """
    if not int(await stores.get_param(session, "tips.enabled", 1)):
        return None
    tips: Any = await stores.get_param(session, "tips.list", [])
    if not isinstance(tips, list):
        return None
    texts: list[str] = []
    for entry in tips:
        raw = str(entry)
        # приоритет: разделитель «пустая строка»; иначе каждая строка — подсказка
        chunks = raw.split("\n\n") if "\n\n" in raw else raw.splitlines()
        for chunk in chunks:
            chunk = " ".join(chunk.split())
            if chunk:
                texts.append(chunk)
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
