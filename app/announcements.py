"""Анонсы событий в группу ВК: спавн босса (среда), космоугроза (чт–сб).

Публикация — ленивая: при первом обращении игрока к событию (спавн создаётся
тогда же). Сбой VK не должен ломать игру — ошибки глотаются, анонс просто
не выйдет.
"""
import httpx

from app.config import get_settings


async def post_wall(text: str) -> bool:
    """Опубликовать пост на стене сообщества. True — опубликован."""
    settings = get_settings()
    token = settings.vk_upload_token or settings.vk_bot_token
    group_id = settings.vk_group_id
    if not token or not group_id:
        return False
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.post(
                "https://api.vk.com/method/wall.post",
                data={
                    "access_token": token,
                    "v": settings.vk_api_version,
                    "owner_id": -int(group_id),
                    "from_group": 1,
                    "message": text,
                },
            )
            return "response" in resp.json()
    except Exception:  # noqa: BLE001 — анонс не должен ломать игровую команду
        return False
