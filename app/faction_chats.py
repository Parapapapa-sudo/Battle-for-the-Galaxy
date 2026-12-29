"""Чаты фракций (0097): invite-ссылки только своим + автоматическая чистка.

Чаты создаются вручную (VK не даёт сообществам создавать чаты через API):
в каждый добавляется бот с правами администратора, peer_id чата вписывается
в конфиг (chat.<код фракции>, раздел «Нейральные события/прочее» админки).
Бот выдаёт invite-ссылку игроку своей фракции и раз в час сверяет состав
чатов с фракциями игроков, исключая чужаков и неиграющих.
"""
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import characters, stores
from app.models_game import AccountIdentity, Character, Faction

MAIN_FACTIONS = ("azimuth", "helion", "cinder", "lumen")
PEER_OFFSET = 2_000_000_000  # peer_id мультичата = 2000000000 + chat_id


def chat_param(faction_code: str) -> str:
    return f"chat.{faction_code}"


async def configured_chats(session: AsyncSession) -> dict[str, int]:
    """peer_id чатов по фракциям (пустой конфиг — чат не настроен)."""
    out: dict[str, int] = {}
    for code in MAIN_FACTIONS:
        raw = str(await stores.get_param(session, chat_param(code), "") or "").strip()
        if raw.isdigit() and int(raw) > 0:
            out[code] = int(raw)
    return out


async def faction_of_vk_user(session: AsyncSession, vk_user_id: int) -> str | None:
    """Фракция активного персонажа владельца vk-id (None — не играет)."""
    identity = await session.scalar(
        sa.select(AccountIdentity).where(
            AccountIdentity.platform == "vk",
            AccountIdentity.platform_user_id == str(vk_user_id),
        )
    )
    if identity is None:
        return None
    character = await characters.get_active_character(session, identity.account_id)
    if character is None or character.faction_id is None:
        return None
    faction = await session.get(Faction, character.faction_id)
    return faction.code if faction is not None else None


async def invite_for(
    session: AsyncSession, character: Character, api: Any
) -> tuple[str | None, str | None]:
    """Invite-ссылка чата фракции игрока: (ссылка, название фракции)."""
    from core.errors import DomainError

    if character.faction_id is None:
        raise DomainError("no_faction", "Нужна фракция.")
    faction = await session.get(Faction, character.faction_id)
    if faction is None or faction.kind != "main":
        raise DomainError("no_faction", "Нужна фракция.")
    chats = await configured_chats(session)
    peer = chats.get(faction.code)
    if peer is None:
        return None, faction.name
    link = await api.get_chat_invite_link(peer)
    return link, faction.name


async def sweep(session: AsyncSession, api: Any) -> dict[str, int]:
    """Сверка участников чатов с фракциями: чужаки исключаются. Раз в час."""
    results: dict[str, int] = {}
    # модераторы (vk id через запятую) — не исключаются из чатов
    mods = {
        v.strip()
        for v in str(await stores.get_param(session, "chat.moderators", "") or "").split(",")
        if v.strip()
    }
    for code, peer in (await configured_chats(session)).items():
        kicked = 0
        try:
            members = await api.chat_member_ids(peer)
        except Exception:  # noqa: BLE001 — чат мог быть удалён/заблокирован
            continue
        for member_id in members:
            if member_id < 0:  # сообщества (сам бот) — пропускаем
                continue
            try:
                member_faction = await faction_of_vk_user(session, member_id)
            except Exception:  # noqa: BLE001 — не мешаем чистке остальных
                continue
            if member_faction == code or str(member_id) in mods:
                continue
            try:
                await api.remove_chat_user(peer - PEER_OFFSET, member_id)
                kicked += 1
            except Exception:  # noqa: BLE001 — нет прав/уже вышел
                continue
        results[code] = kicked
    return results


async def sweep_once(session: AsyncSession) -> dict[str, int]:
    """Один прогон чистки со своим VK-клиентом + перепланировка на час."""
    from adapters.vk.api import VkApi
    from app.config import get_settings
    from app.models import Timer

    settings = get_settings()
    token = settings.vk_bot_token or settings.vk_upload_token
    results: dict[str, int] = {}
    if token:
        api = VkApi(token=token)
        results = await sweep(session, api)
    # гигиена: удаляем отработанные/отменённые таймеры старше 14 дней
    await session.execute(
        sa.delete(Timer).where(
            Timer.status.in_(("fired", "cancelled")),
            Timer.fires_at < datetime.now(UTC) - timedelta(days=14),
        )
    )
    # дублей не плодим: схлопываем лишние pending, при отсутствии ставим ровно один
    from sqlalchemy import func as _func

    await session.execute(
        sa.text(
            "UPDATE timers SET status='cancelled' WHERE type='faction_chat_sweep' "
            "AND status='pending' AND id NOT IN ("
            "SELECT id FROM timers WHERE type='faction_chat_sweep' AND status='pending' "
            "ORDER BY fires_at LIMIT 1)"
        )
    )
    pending_now = await session.scalar(
        sa.select(_func.count()).select_from(Timer).where(
            Timer.type == "faction_chat_sweep", Timer.status == "pending"
        )
    )
    if not pending_now:
        now = datetime.now(UTC)
        next_hour = (now + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
        session.add(
            Timer(
                type="faction_chat_sweep",
                payload={},
                fires_at=next_hour,
            )
        )
    await session.flush()
    return results
