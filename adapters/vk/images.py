"""Attachment для VK-сообщений: случайная картинка пака → загрузка (с кэшем)."""
import asyncio
from pathlib import Path
from typing import Any

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import images
from app.db import transactional

log = structlog.get_logger(__name__)

_upload_api: Any = None


def _uploader() -> Any:
    """API загрузки картинок: пользовательский VK_UPLOAD_TOKEN, иначе токен бота.

    photos.saveMessagesPhoto VK отдаёт ошибку 200 с токенами сообщества —
    загружаем от лица пользователя (attachment-строка универсальна для отправки).
    """
    global _upload_api
    if _upload_api is None:
        from adapters.vk.api import VkApi
        from app.config import get_settings

        s = get_settings()
        _upload_api = VkApi(
            s.vk_upload_token or s.vk_bot_token or "",
            api_version=s.vk_api_version,
        )
    return _upload_api


async def _upload_and_cache(
    api: Any, sessions: async_sessionmaker[AsyncSession], path: Path, peer_id: int
) -> str | None:
    """Загрузка файла в VK с кэшем attachment; None — сбой (картинка опциональна)."""
    try:
        async with sessions() as session, transactional(session):
            cached = await images.cached_attachment(session, path)
        if cached:
            log.info("vk_image_attached", path=str(path), cached=True)
            return cached
        # ретрай: загрузчик VK иногда возвращает пустой photo (транзиентно)
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                attachment = await api.upload_message_photo(peer_id, path)
                break
            except Exception as exc:  # noqa: BLE001 — пробуем ещё раз
                last_exc = exc
                if attempt < 2:
                    log.warning(
                        "vk_image_retry", path=str(path),
                        attempt=attempt + 1, error=str(exc),
                    )
                    await asyncio.sleep(1.0 + attempt)
        else:
            raise last_exc or RuntimeError("upload failed")
        async with sessions() as session, transactional(session):
            await images.store_attachment(session, path, attachment)
        log.info("vk_image_attached", path=str(path), cached=False)
        return str(attachment)
    except Exception as exc:  # noqa: BLE001 — картинка опциональна, текст важнее
        log.warning("vk_image_failed", path=str(path), error=str(exc))
        return None


async def attachment_for(
    sessions: async_sessionmaker[AsyncSession], pack: str, peer_id: int
) -> str | None:
    """Случайное фото пака как VK-attachment. None — пак пуст или сбой (не роняем ответ)."""
    path = images.pick_random(pack)
    if path is None:
        return None
    return await _upload_and_cache(_uploader(), sessions, path, peer_id)
