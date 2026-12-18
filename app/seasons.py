"""Сезоны PvP (0080): софт-резет рейтинга и награды по итогам сезона.

Сезон = блоки по season.length_weeks недель. При первом обращении после смены
сезона рейтинг сжимается к 1000 (×0.5 отклонения) — новички не встречают
стену из ветеранов, ветеранам есть где разгоняться заново. По итогам
прошлого сезона — Эоны за пороги рейтинга.
"""
import time

from sqlalchemy.ext.asyncio import AsyncSession

from app import economy, stores
from app.models_game import Character


def current_season(length_weeks: int) -> int:
    week = int(time.time() // 604800)
    return week // max(1, int(length_weeks))


async def ensure_season(session: AsyncSession, character: Character) -> None:
    """Ролловер сезона для персонажа (лениво, при первом PvP/рейтинге сезона)."""
    length = int(await stores.get_param(session, "season.length_weeks", 4))
    season = current_season(length)
    if int(character.pvp_season) == season:
        return
    prev = int(character.pvp_rating)
    if int(character.pvp_season) != 0:
        # награды по итогам завершившегося сезона (пороги рейтинга ДО сжатия)
        thresholds = [int(v) for v in (await stores.get_param(session, "season.reward_thresholds", [1600, 1300, 1100]))]
        eons = [int(v) for v in (await stores.get_param(session, "season.reward_eons", [30, 15, 5]))]
        for threshold, reward in zip(thresholds, eons, strict=False):
            if prev >= threshold:
                await economy.credit(
                    session, character, economy.EON, reward, reason="pvp_season_reward"
                )
                await stores.add_outbox(
                    session,
                    character_id=character.id,
                    text=(
                        f"🏁 Сезон PvP завершён! Итоговый рейтинг {prev} → "
                        f"награда +{reward} Эонов. Новый сезон — новая гонка!"
                    ),
                )
                break
    character.pvp_prev_rating = prev
    character.pvp_rating = 1000 + int((prev - 1000) * 0.5)
    character.pvp_season = season
    await session.flush()
