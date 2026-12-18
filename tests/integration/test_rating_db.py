"""Публичный рейтинг капитанов: топ по PvP-рейтингу + позиция игрока."""
import uuid

from app import rating
from tests.conftest import requires_db


async def _character(session, seeded, name: str, rating_value: int = 1000, wins: int = 0):
    from app import characters

    account, _ = await characters.get_or_create_account(
        session, platform="console", platform_user_id=f"user-{uuid.uuid4().hex[:12]}"
    )
    character = await characters.create_character(
        session, account_id=account.id, name=name, faction_code="azimuth",
    )
    character.pvp_rating = rating_value
    character.pvp_wins = wins
    await session.flush()
    return character


@requires_db
async def test_top_captains_and_rank(session, seeded):
    await _character(session, seeded, "Альфа", 1200, wins=4)
    await _character(session, seeded, "Бета", 1100, wins=2)
    me = await _character(session, seeded, "Гамма", 1000, wins=1)

    data = await rating.top_captains(session, me)
    assert [r["name"] for r in data["top"]] == ["Альфа", "Бета", "Гамма"]
    assert data["top"][0]["rating"] == 1200 and data["top"][0]["faction"] == "Вольная Лига"
    assert data["top"][2]["me"] is True
    assert data["my_rank"] == 3 and data["my_rating"] == 1000

    text = rating.format_top(data)
    assert "Топ капитанов" in text and "Альфа" in text and "Ваша позиция: 3" in text


@requires_db
async def test_top_skips_blocked(session, seeded):
    blocked = await _character(session, seeded, "Забанен", 9999)
    blocked.status = "blocked"
    me = await _character(session, seeded, "Честный", 1000)
    await session.flush()
    data = await rating.top_captains(session, me)
    assert all(r["name"] != "Забанен" for r in data["top"])
    assert data["my_rank"] == 1
