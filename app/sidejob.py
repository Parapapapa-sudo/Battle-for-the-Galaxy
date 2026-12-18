"""Подработка в Штабе (ТЗ): анти-тупик для игроков без ремкомплектов.

Смена 6 часов (таймер, идёт офлайн): награда — 1-3 ремкомплекта, 150-250
квантов и случайные ресурсы (те же drop_weight-шансы, что в событиях).
Прервать можно в любой момент — тогда награда не выдаётся. Во время смены
экспедиция недоступна.
"""
import random
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app import characters, economy, stores
from app.models import Timer
from app.models_game import Character
from core.errors import DomainError


def is_active(character: Character) -> bool:
    return (
        character.side_job_ends_at is not None
        and character.side_job_ends_at > datetime.now(UTC)
    )


async def start(session: AsyncSession, character: Character) -> datetime:
    """Начать смену: только из Штаба, вне экспедиции/боя, одна за раз (ТЗ)."""
    from app.battles import get_active_battle
    from app.expeditions import get_ongoing_expedition

    if character.hall != "hq":
        raise DomainError("not_in_hq", "Подработка доступна только в Штабе.")
    if is_active(character):
        raise DomainError("sidejob_active", "Вы уже на подработке.")
    if await get_ongoing_expedition(session, character.id) is not None:
        raise DomainError("expedition_ongoing", "Сначала завершите экспедицию.")
    if await get_active_battle(session, character.id) is not None:
        raise DomainError("battle_active", "Сначала завершите бой.")

    duration = int(await stores.get_param(session, "sidejob.duration_sec", 21600))
    ends_at = datetime.now(UTC) + timedelta(seconds=duration)
    character.side_job_ends_at = ends_at
    session.add(
        Timer(
            type="side_job_done",
            character_id=character.id,
            payload={"character_id": str(character.id)},
            fires_at=ends_at,
        )
    )
    await session.flush()
    return ends_at


async def abort(session: AsyncSession, character: Character) -> None:
    """Прервать смену: награда не выдаётся (ТЗ)."""
    if not is_active(character):
        raise DomainError("no_sidejob", "Вы не на подработке.")
    character.side_job_ends_at = None
    await stores.cancel_timer(
        session, timer_type="side_job_done", payload_id_key="character_id",
        payload_id=str(character.id),
    )
    await session.flush()


async def complete(session: AsyncSession, payload: dict[str, Any]) -> None:
    """Таймер: смена отработана — награды (ТЗ)."""
    character = await session.get(Character, uuid.UUID(str(payload["character_id"])))
    if character is None or character.side_job_ends_at is None:
        return
    character.side_job_ends_at = None
    rng = random.Random()

    kit_min = int(await stores.get_param(session, "sidejob.kit_min", 1))
    kit_max = int(await stores.get_param(session, "sidejob.kit_max", 2))
    kits = rng.randint(min(kit_min, kit_max), max(kit_min, kit_max))
    await characters.grant_items(
        session, character, code="repair_kit", qty=kits, allow_loss=True
    )
    quant_min = int(await stores.get_param(session, "sidejob.quant_min", 150))
    quant_max = int(await stores.get_param(session, "sidejob.quant_max", 250))
    from app import mutators

    _mut = await mutators.active(session)
    quants = int(round(
        rng.randint(min(quant_min, quant_max), max(quant_min, quant_max))
        * mutators.mult(_mut, "sidejob_quant_mult")
    ))
    await economy.credit(session, character, economy.QUANT, quants, reason="side_job")

    # случайные ресурсы — те же шансы drop_weight, что в событиях (ТЗ)
    from app.expeditions import _roll_expedition_drop

    drop_lines = await _roll_expedition_drop(session, character, rng)

    text = (
        "💼 Смена отработана!\n\n"
        f"— 🔧 {kits}× Ремкомплект\n"
        f"— 🪙 +{quants} квантов"
    )
    if drop_lines:
        text += "\n" + "\n".join(f"— {line}" for line in drop_lines)
    await stores.add_outbox(session, character_id=character.id, text=text)
    from app.quests import track

    await track(session, character, "sidejob_done")
    await session.flush()
