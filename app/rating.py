"""Публичный рейтинг капитанов: топ по PvP-рейтингу (Elo-lite) + позиция игрока.

Виден всем игрокам (команда «рейтинг») — социальный крючок удержания:
цель обогнать конкретных капитанов, а не абстрактную цифру.
"""
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.models_game import Character, Faction

PAGE_SIZE = 10


async def top_captains(
    session: AsyncSession, character: Character, *, limit: int = PAGE_SIZE
) -> dict[str, Any]:
    """Топ капитанов по PvP-рейтингу + позиция и рейтинг запросившего."""
    rows = (
        await session.execute(
            sa.select(
                Character.name,
                Character.pvp_rating,
                Character.pvp_wins,
                Character.pvp_losses,
                Faction.name,
            )
            .join(Faction, Faction.id == Character.faction_id)
            .where(Character.status == "active")
            .order_by(Character.pvp_rating.desc(), Character.pvp_wins.desc())
            .limit(limit)
        )
    ).all()

    my_rank, my_rating = None, int(character.pvp_rating)
    better = await session.scalar(
        sa.select(sa.func.count())
        .select_from(Character)
        .where(
            Character.status == "active",
            sa.or_(
                Character.pvp_rating > character.pvp_rating,
                sa.and_(
                    Character.pvp_rating == character.pvp_rating,
                    Character.pvp_wins > character.pvp_wins,
                ),
            ),
        )
    )
    my_rank = int(better or 0) + 1
    return {
        "top": [
            {
                "name": str(name),
                "rating": int(rating),
                "wins": int(wins),
                "losses": int(losses),
                "faction": str(faction_name),
                "me": name == character.name,
            }
            for name, rating, wins, losses, faction_name in rows
        ],
        "my_rank": my_rank,
        "my_rating": my_rating,
    }


def format_top(data: dict[str, Any]) -> str:
    lines = ["🏆 Топ капитанов (PvP-рейтинг)"]
    for i, row in enumerate(data["top"], 1):
        mark = " ← вы" if row["me"] else ""
        lines.append(
            f"{i}. {row['name']} — {row['rating']} "
            f"({row['wins']}п/{row['losses']}п) · {row['faction']}{mark}"
        )
    if not data["top"]:
        lines.append("Пока нет капитанов в рейтинге.")
    lines.append(
        f"\nВаша позиция: {data['my_rank']} (рейтинг {data['my_rating']}). "
        "Побеждайте в PvP — растите рейтинг!"
    )
    return "\n".join(lines)
