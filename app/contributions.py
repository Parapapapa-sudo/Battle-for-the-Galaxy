"""Движок вклада игроков в события (0091).

Единый скелет для босса, войны и будущих ивентов: событие адресуется
event_key ("boss:<неделя>:<фракция>", "war:<неделя>:<фаза>" и т.п.),
игрок копит points действиями, личные вехи выдаются автоматически
при пересечении порогов.

Поверх движка каждое событие добавляет своё: общий пул прогресса,
награды за вехи, видимость — в своём модуле (faction_boss, war, ...).
"""
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import characters, economy
from app.models_game import Character, EventContribution


async def player_row(
    session: AsyncSession, event_key: str, character_id: Any
) -> EventContribution:
    row = await session.get(EventContribution, (event_key, character_id))
    if row is None:
        row = EventContribution(event_key=event_key, character_id=character_id)
        session.add(row)
        await session.flush()
    return row


async def contribute(
    session: AsyncSession,
    event_key: str,
    character: Character,
    points: int,
    *,
    actions: int = 1,
    milestones: list[int] | None = None,
    milestone_rewards: list[int] | None = None,
    milestone_items: list[list[dict[str, Any]]] | None = None,
    reason: str = "event",
) -> dict[str, Any]:
    """Добавить вклад и выдать вновь пересечённые личные вехи.

    Возвращает {"points": итого, "reward_lines": [...]}.
    """
    row = await player_row(session, event_key, character.id)
    row.points = int(row.points) + int(points)
    row.actions = int(row.actions) + int(actions)
    row.updated_at = datetime.now(UTC)

    reward_lines: list[str] = []
    thresholds = milestones or []
    quant_rewards = milestone_rewards or []
    items_cfg = milestone_items or []
    claimed = list(row.claimed or [])
    for idx, threshold in enumerate(thresholds):
        if int(row.points) >= threshold and idx not in claimed and idx < len(quant_rewards):
            claimed.append(idx)
            if int(quant_rewards[idx]):
                await economy.credit(
                    session, character, economy.QUANT, int(quant_rewards[idx]),
                    reason=f"{reason}_milestone",
                )
                reward_lines.append(
                    f"🏆 Вклад {threshold:,}+: +{int(quant_rewards[idx]):,} квантов!"
                )
            if idx < len(items_cfg):
                for spec in items_cfg[idx]:
                    given = await characters.grant_items(
                        session, character, code=str(spec["code"]),
                        qty=int(spec.get("qty", 1)), allow_loss=True,
                    )
                    if given:
                        name = await characters.item_name(session, str(spec["code"]))
                        reward_lines.append(f"— 📦 {given}× {name}")
    row.claimed = claimed
    await session.flush()
    return {"points": int(row.points), "reward_lines": reward_lines}


async def event_total(session: AsyncSession, event_key: str) -> int:
    total = await session.scalar(
        sa.select(sa.func.coalesce(sa.func.sum(EventContribution.points), 0)).where(
            EventContribution.event_key == event_key
        )
    )
    return int(total or 0)


async def contributor_ids(
    session: AsyncSession, event_key: str
) -> list[Any]:
    """Все участники события (для общих наград, напр. бонуса за убийство босса)."""
    rows = (
        await session.scalars(
            sa.select(EventContribution.character_id).where(
                EventContribution.event_key == event_key
            )
        )
    ).all()
    return list(rows)


async def top_players(
    session: AsyncSession, event_key: str, limit: int = 10
) -> list[tuple[Any, int]]:
    rows = (
        await session.execute(
            sa.select(EventContribution.character_id, EventContribution.points)
            .where(EventContribution.event_key == event_key)
            .order_by(EventContribution.points.desc())
            .limit(limit)
        )
    ).all()
    return [(cid, int(points)) for cid, points in rows]


async def reward_all_contributors(
    session: AsyncSession,
    event_key: str,
    quant: int,
    *,
    message: str,
    reason: str = "event",
    min_points: int = 1,
) -> int:
    """Общая награда всем участникам с ненулевым вкладом (бонус фракции)."""
    rewarded = 0
    for character_id in await contributor_ids(session, event_key):
        row = await session.get(EventContribution, (event_key, character_id))
        if row is None or int(row.points) < min_points:
            continue
        character = await session.get(Character, character_id)
        if character is None or character.status != "active":
            continue
        if quant:
            await economy.credit(session, character, economy.QUANT, quant, reason=reason)
        from app import stores

        await stores.add_outbox(
            session, character_id=character.id,
            text=message + (f" Награда: +{quant} квантов." if quant else ""),
        )
        rewarded += 1
    return rewarded
