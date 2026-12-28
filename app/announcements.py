"""Анонсы событий в группу ВК: спавн босса (среда), космоугроза (чт–сб).

Публикация — ленивая: при первом обращении игрока к событию (спавн создаётся
тогда же). Сбой VK не должен ломать игру — ошибки глотаются, анонс просто
не выйдет.

Картинки анонсов кладутся в assets/images/announcements/<код>/ (boss, threat,
коды будущих событий) — прогрев warm_images.py подхватывает их автоматически
(attachment кэшируется по хэшу содержимого, в пост уходит готовое фото).
"""
import asyncio
from pathlib import Path
from typing import Any

import httpx
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import images
from app.config import get_settings

ANNOUNCEMENTS_DIR = "announcements"


async def mark_posted(event_key: str) -> bool:
    """Отметить анонс отправленным. True — первый раз (постим), иначе False.

    Отдельная короткая транзакция: метка переживает откат игровой команды,
    поэтому повторный спавн после отката не постит снова.
    """
    from app.db import session_factory, transactional

    async with session_factory() as session, transactional(session):
        row = await session.execute(
            sa.text(
                "INSERT INTO announcement_log (event_key) VALUES (:key) "
                "ON CONFLICT (event_key) DO NOTHING RETURNING event_key"
            ),
            {"key": event_key},
        )
        return row.first() is not None


def announcement_image(event_code: str) -> Path | None:
    """Случайная картинка анонса события; None — папки/файлов нет (пост без фото)."""
    return images.pick_random(f"{ANNOUNCEMENTS_DIR}/{event_code}")


async def _wall_attachment(session: AsyncSession, path: Path) -> str | None:
    """Attachment для стены: из кэша (прогрев) или загрузка на лету с кэшированием."""
    cached = await images.cached_attachment(session, path)
    if cached:
        return cached
    from adapters.vk.api import VkApi

    settings = get_settings()
    token = settings.vk_upload_token or settings.vk_bot_token
    if not token:
        return None
    try:
        api = VkApi(token=token)
        attachment = await api.upload_wall_photo(path)
    except Exception:  # noqa: BLE001 — анонс не должен ломать игровую команду
        return None
    await images.store_attachment(session, path, attachment)
    return attachment


async def post_wall(
    session: AsyncSession, text: str, image: Path | None = None
) -> bool:
    """Опубликовать пост на стене сообщества. True — опубликован.

    image — путь к картинке; None или отсутствующий файл — пост без фото.
    """
    settings = get_settings()
    token = settings.vk_upload_token or settings.vk_bot_token
    group_id = settings.vk_group_id
    if not token or not group_id:
        return False
    attachment: str | None = None
    if image is not None and await asyncio.to_thread(image.is_file):
        attachment = await _wall_attachment(session, image)
    payload: dict[str, Any] = {
        "access_token": token,
        "v": settings.vk_api_version,
        "owner_id": -int(group_id),
        "from_group": 1,
        "message": text,
    }
    if attachment:
        payload["attachments"] = attachment
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(
                "https://api.vk.com/method/wall.post", data=payload
            )
            return "response" in resp.json()
    except Exception:  # noqa: BLE001 — анонс не должен ломать игровую команду
        return False
