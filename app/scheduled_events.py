"""Планировщик событий (0099): анонсы строго по расписанию.

Таймер ходит раз в час и проверяет активные события фракций:
- босс недели (спавнит строку лениво — без поста — и тут публикует анонс);
- космоугроза (то же).
Публикация дедуплицируется меткой announcement_log — пост ровно один на
событие фракции за цикл, независимо от того, кто и когда открыл меню первым.
"""
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import cosmic_threat, neutral_boss
from app.models import Timer
from app.models_game import Faction


async def tick(session: AsyncSession) -> dict[str, int]:
    """Один прогон планировщика (и перепланировка на час вперёд)."""
    posted_boss, posted_threat = 0, 0
    main_ids = list(
        (
            await session.scalars(
                sa.select(Faction.id).where(Faction.kind == "main")
            )
        ).all()
    )
    for fid in main_ids:
        boss = await neutral_boss.current_boss(session, fid)
        if (
            boss is not None
            and boss.status == "active"
            and int(boss.hp_left) > 0
            and boss.ends_at > datetime.now(UTC)
            and await neutral_boss.announce_boss(session, boss)
        ):
            posted_boss += 1
        threat = await cosmic_threat.current_threat(session, fid)
        if (
            threat is not None
            and threat.status == "active"
            and await cosmic_threat.announce_threat(session, threat)
        ):
            posted_threat += 1

    # ровный час следующего тика: посты выходят в начале часа (босс — в 00:0x МСК среды)
    now = datetime.now(UTC)
    next_hour = (now + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
    session.add(
        Timer(
            type="scheduled_events",
            payload={},
            fires_at=next_hour,
        )
    )
    await session.flush()
    return {"boss": posted_boss, "threat": posted_threat}
