"""VK Bots API клиент (async httpx) + отправитель outbox.

Ошибки VK маппятся так, чтобы диспетчер outbox применял retry с бэкоффом:
код 6 (too many requests per second) → VkRateLimited. Остальные — VkApiError
(без ретрая: отправка бессмысленна, запись уйдёт в failed и заметит алерт).
"""
import asyncio
import json
import random
import uuid
from pathlib import Path
from typing import Any

import httpx
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models_game import AccountIdentity, Character


class VkApiError(Exception):
    def __init__(self, code: int, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(f"VK error {code}: {message}")


class VkRateLimited(VkApiError):
    def __init__(self, message: str = "too many requests") -> None:
        super().__init__(6, message)


class VkApi:
    BASE = "https://api.vk.com/method/"

    def __init__(
        self,
        token: str,
        *,
        api_version: str = "5.199",
        http: httpx.AsyncClient | None = None,
    ) -> None:
        self._token = token
        self._version = api_version
        self._http = http or httpx.AsyncClient(timeout=30)

    async def call(self, method: str, **params: Any) -> Any:
        payload = {k: v for k, v in params.items() if v is not None}
        payload["access_token"] = self._token
        payload["v"] = self._version
        resp = await self._http.post(f"{self.BASE}{method}", data=payload)
        data = resp.json()
        if "error" in data:
            error = data["error"]
            code = int(error.get("error_code", -1))
            if code == 6:
                raise VkRateLimited(error.get("error_msg", "rate limited"))
            raise VkApiError(code, error.get("error_msg", "unknown"))
        return data["response"]

    async def get_long_poll_server(self, group_id: int) -> dict[str, Any]:
        response = await self.call("groups.getLongPollServer", group_id=group_id)
        assert isinstance(response, dict)
        return response

    async def poll(self, server: str, key: str, ts: str | int) -> dict[str, Any] | None:
        """Long poll: сервер держит соединение до событий (wait=25c)."""
        resp = await self._http.get(
            server,
            params={"act": "a_check", "key": key, "ts": ts, "wait": 25},
            timeout=35,
        )
        data = resp.json()
        if "failed" in data:  # 1=ts устарел, 2=key, 3=key истёк, 4=переполнение
            return {"failed": data["failed"], "ts": data.get("ts")}
        assert isinstance(data, dict)
        return data

    async def send_message(
        self,
        user_id: int,
        text: str,
        *,
        keyboard: dict[str, Any] | None = None,
        attachment: str | None = None,
    ) -> int:
        params: dict[str, Any] = {
            "user_id": user_id,
            "message": text,
            "random_id": random.randint(-(2**31), 2**31 - 1),
        }
        if keyboard is not None:
            params["keyboard"] = json.dumps(keyboard, ensure_ascii=False)
        if attachment:
            params["attachment"] = attachment
        response = await self.call("messages.send", **params)
        return int(response)

    async def upload_message_photo(self, peer_id: int, path: Path) -> str:
        """Загрузка фото для сообщений: upload-сервер → файл → saveMessagesPhoto.

        Возвращает attachment-строку «photo<owner>_<id>» — её можно переиспользовать
        в любых сообщениях сообщества (кэшируется в app.images).
        Фолбэк: VK отдаёт 200/2222 на сохранение фото у части токенов —
        тогда грузим как документ (превью в сообщении сохраняется).
        """
        content = await asyncio.to_thread(path.read_bytes)
        try:
            server = await self.call("photos.getMessagesUploadServer", peer_id=peer_id)
            resp = await self._http.post(
                server["upload_url"], files={"photo": (path.name, content)}
            )
            uploaded = resp.json()
            if not uploaded.get("photo"):
                raise VkApiError(
                    -1,
                    f"upload server returned no photo: {resp.text[:200]}",
                )
            saved = await self.call(
                "photos.saveMessagesPhoto",
                server=uploaded["server"],
                photo=uploaded["photo"],
                hash=uploaded["hash"],
            )
        except VkApiError as exc:
            # 200 — VK не даёт сохранять фото части токенов; 2222 — квота
            # сторонних клиентов: грузим документом (превью сохраняется)
            if exc.code not in (200, 2222):
                raise
            return await self._upload_as_doc(peer_id, path, content)
        photo = saved[0]
        return f"photo{photo['owner_id']}_{photo['id']}"

    async def _upload_as_doc(
        self, peer_id: int, path: Path, content: bytes
    ) -> str:
        """Фолбэк-загрузка картинки как документа (работает с ключами сообщества)."""
        server = await self.call(
            "docs.getMessagesUploadServer", type="doc", peer_id=peer_id
        )
        resp = await self._http.post(
            server["upload_url"],
            files={"file": (path.name, content, "image/png")},
        )
        uploaded = resp.json()
        if not uploaded.get("file"):
            raise VkApiError(
                -1, f"docs upload server returned no file: {resp.text[:200]}"
            )
        saved = await self.call("docs.save", file=uploaded["file"], title=path.stem)
        doc = saved["doc"]
        return f"doc{doc['owner_id']}_{doc['id']}"

    async def upload_wall_photo(self, path: Path) -> str:
        """Загрузка фото для поста на стене: upload-сервер → файл → saveWallPhoto.

        Возвращает attachment «photo<owner>_<id>» — его же кэшируем в images.cache
        и переиспользуем в wall.post (как и message-фото из прогрева паков).
        """
        content = await asyncio.to_thread(path.read_bytes)
        server = await self.call("photos.getWallUploadServer")
        resp = await self._http.post(
            server["upload_url"], files={"photo": (path.name, content)}
        )
        uploaded = resp.json()
        if not uploaded.get("photo"):
            raise VkApiError(
                -1, f"wall upload server returned no photo: {resp.text[:200]}"
            )
        saved = await self.call(
            "photos.saveWallPhoto",
            server=uploaded["server"],
            photo=uploaded["photo"],
            hash=uploaded["hash"],
        )
        photo = saved[0]
        return f"photo{photo['owner_id']}_{photo['id']}"


    async def get_chat_invite_link(self, peer_id: int) -> str:
        """Invite-ссылка мультичата (бот — участник чата)."""
        response = await self.call("messages.getInviteLink", peer_id=peer_id, reset=0)
        return str(response["link"])

    async def chat_member_ids(self, peer_id: int) -> list[int]:
        """Участники мультичата (member_id из items; профили могут быть закрыты)."""
        response = await self.call("messages.getConversationMembers", peer_id=peer_id)
        return [int(item["member_id"]) for item in response.get("items", [])]

    async def remove_chat_user(self, chat_id: int, user_id: int) -> None:
        """Исключить пользователя из мультичата (бот — админ чата)."""
        await self.call("messages.removeChatUser", chat_id=chat_id, user_id=user_id)


class VkSender:
    """Отправитель outbox: персонаж → его VK-привязки → messages.send."""

    def __init__(
        self, sessions: async_sessionmaker[AsyncSession], api: VkApi
    ) -> None:
        self._sessions = sessions
        self._api = api

    async def send(
        self,
        *,
        character_id: str,
        text: str,
        platform: str | None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        # уведомление приходит с АКТУАЛЬНОЙ клавиатурой — меню обновляется без команд от игрока
        keyboard: dict[str, Any] | None = None
        async with self._sessions() as session:
            character = await session.get(Character, uuid.UUID(character_id))
            if character is not None:
                from app.keyboards import keyboard_for_character

                keyboard = await keyboard_for_character(session, character.id)
        async with self._sessions() as session:
            rows = (
                await session.scalars(
                    sa.select(AccountIdentity.platform_user_id)
                    .join(Character, Character.account_id == AccountIdentity.account_id)
                    .where(
                        Character.id == sa.cast(character_id, sa.Uuid),
                        AccountIdentity.platform == "vk",
                    )
                )
            ).all()
        image_pack = (payload or {}).get("image_pack")
        for user_id in rows:
            from adapters.vk.images import attachment_for

            attachment = None
            if image_pack:
                attachment = await attachment_for(
                    self._sessions, str(image_pack), int(user_id)
                )
            await self._api.send_message(
                int(user_id), text, keyboard=keyboard, attachment=attachment
            )
