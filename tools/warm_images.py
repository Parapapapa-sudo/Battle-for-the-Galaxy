"""Прогрев VK-кэша картинок: загрузить все файлы паков, закэшировать attachment.

Запускается после деплоя (mtime файлов меняется → кэш по сигнатурам
инвалидируется). Дальше игровые сообщения используют готовые attachment —
никаких загрузок на лету в момент отправки.
"""
import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # запуск как скрипта

import sqlalchemy as sa

from adapters.vk.api import VkApi
from app import images
from app.db import session_factory, transactional
from app.models_game import AccountIdentity

PACKS_ROOT = Path("assets/images")


def _list_pack_files() -> list[Path]:
    files = sorted(
        p for p in PACKS_ROOT.rglob("*") if p.suffix.lower() in images.EXTENSIONS
    )
    # иконки фракций — тоже отправляемые вложения (значки в событиях с боем)
    icons_root = Path("assets/icons/factions")
    if icons_root.is_dir():
        files += sorted(
            p for p in icons_root.iterdir() if p.suffix.lower() in (".png", ".jpg")
        )
    return files


async def main() -> None:
    from app.config import get_settings

    async with session_factory() as session:
        peer = await session.scalar(
            sa.select(AccountIdentity.platform_user_id).where(
                AccountIdentity.platform == "vk"
            ).limit(1)
        )
    if peer is None:
        print("нет VK-привязок — прогрев пропущен")
        return
    peer_id = int(peer)
    token = get_settings().vk_bot_token
    if not token:
        print("VK-токен не настроен — прогрев пропущен")
        return
    api = VkApi(token=token)

    files = await asyncio.to_thread(_list_pack_files)
    ok, failed = 0, []
    for i, path in enumerate(files):
        rel = path.as_posix()
        for attempt in range(3):
            try:
                async with session_factory() as session, transactional(session):
                    cached = await images.cached_attachment(session, path)
                if cached:
                    ok += 1
                    break
                attachment = await api.upload_message_photo(peer_id, path)
                async with session_factory() as session, transactional(session):
                    await images.store_attachment(session, path, attachment)
                ok += 1
                break
            except Exception as exc:  # noqa: BLE001 — ретрай и фиксация в отчёте
                if attempt == 2:
                    failed.append(f"{rel}: {exc}")
                else:
                    await asyncio.sleep(1.5)
        if i % 10 == 9:
            await asyncio.sleep(0.4)  # щадим лимиты VK
    print(f"прогрев: {ok}/{len(files)} ок")
    for line in failed:
        print("FAIL:", line)


if __name__ == "__main__":
    t0 = time.time()
    asyncio.run(main())
    print(f"за {time.time() - t0:.0f}с")
