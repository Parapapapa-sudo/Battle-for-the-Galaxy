"""Этап 9: HTTP — Admin API (RBAC + аудит) и Mini App API (dev-auth).

HTTP-эндпоинты используют db.session_factory с настоящими коммитами. Фикстура
`http_seeded` засевает контент коммитом (эндпоинты его не увидят иначе) и
подчищает за собой TRUNCATE'ом — иначе закоммиченные сиды ломают тесты,
считающие «первичность» сидов, а незакоммиченные фикстурные транзакции
блокируют вставки тех же ключей (deadlock по уникальному индексу).
"""
import uuid
from collections.abc import AsyncIterator

import pytest
import sqlalchemy as sa
from httpx import ASGITransport, AsyncClient

from app.db import session_factory
from app.models_game import Account, Character, Faction
from tests.conftest import requires_db

OWNER_KEY = "dev-only-owner-key"

CONTENT_TABLES = [
    "shop_offers", "quest_templates", "recipe_templates", "module_templates",
    "loot_entries", "loot_tables", "enemy_abilities", "enemy_templates",
    "event_table_entries", "event_tables", "event_templates",
    "ship_templates", "factions", "item_templates",
]


@pytest.fixture
async def http_seeded() -> AsyncIterator[None]:
    from app.seeds import ensure_seeds

    async with session_factory() as s, s.begin():
        await ensure_seeds(s)
    try:
        yield
    finally:
        async with session_factory() as s, s.begin():
            await s.execute(sa.text(f"TRUNCATE TABLE {', '.join(CONTENT_TABLES)} CASCADE"))


async def _client() -> AsyncClient:
    from adapters.http.app_factory import create_app_from_settings

    return AsyncClient(
        transport=ASGITransport(app=create_app_from_settings()), base_url="http://t"
    )


@requires_db
async def test_admin_api_auth_and_config(http_seeded):
    async with await _client() as client:
        r = await client.get("/admin/config/inventory.base_size")
        assert r.status_code == 401

        r = await client.get(
            "/admin/config/inventory.base_size", headers={"X-Admin-Key": OWNER_KEY}
        )
        assert r.status_code == 200
        assert int(r.json()["value"]) == 30

        r = await client.put(
            "/admin/config/inventory.base_size",
            json={"value": 33},
            headers={"X-Admin-Key": OWNER_KEY},
        )
        assert r.status_code == 200
        try:
            r = await client.get(
                "/admin/config/inventory.base_size", headers={"X-Admin-Key": OWNER_KEY}
            )
            assert int(r.json()["value"]) == 33
        finally:
            await client.put(
                "/admin/config/inventory.base_size",
                json={"value": 30},
                headers={"X-Admin-Key": OWNER_KEY},
            )


@requires_db
async def test_admin_api_content_publish(http_seeded):
    async with await _client() as client:
        r = await client.post(
            "/admin/content/event_templates/quiet_drift/status",
            json={"status": "draft"},
            headers={"X-Admin-Key": OWNER_KEY},
        )
        assert r.status_code == 200
        r = await client.post(
            "/admin/content/event_templates/quiet_drift/status",
            json={"status": "published"},
            headers={"X-Admin-Key": OWNER_KEY},
        )
        assert r.status_code == 200


@requires_db
async def test_miniapp_sections_api(http_seeded):
    """Разделы мини-аппа: карточка предмета, оснащение, магазин, журнал, статистика, действия."""
    from app import characters
    from app.models_game import AccountIdentity

    char_id = uuid.uuid4()
    vk_user = f"998{uuid.uuid4().int % 10**9}"
    async with session_factory() as s, s.begin():
        account = Account()
        s.add(account)
        await s.flush()
        s.add(
            AccountIdentity(
                account_id=account.id, platform="vk", platform_user_id=vk_user
            )
        )
        char = await characters.create_character(
            s, account_id=account.id, name=f"Мини{uuid.uuid4().hex[:6]}",
            faction_code="azimuth",
        )
        char_id = char.id
    try:
        async with await _client() as client:
            h = {"X-Character-Id": str(char_id)}

            r = await client.get("/api/items/scrap_metal", headers=h)
            assert r.status_code == 200
            d = r.json()
            assert d["name"] == "Металлолом" and d["owned"] >= 10
            assert d["category"] == "resource" and d["actions"] == []

            r = await client.get("/api/items/nano_patch", headers=h)
            assert any(a["cmd"] == "use nano_patch" for a in r.json()["actions"])

            r = await client.get("/api/items/no_such_item", headers=h)
            assert r.status_code == 404

            r = await client.get("/api/equipment", headers=h)
            assert r.status_code == 200
            assert {"passive_modules", "active_modules", "storage"} <= set(r.json())

            r = await client.get("/api/shop", headers=h)
            shop = r.json()
            titles = [o["title"] for o in shop["offers"]]
            assert any("Подписка на 7 дн." in t for t in titles)
            assert any("Набор снабжения" in t for t in titles)  # наборы предметов (ТЗ)
            assert any("Инвентарь +5" in t for t in titles)  # улучшения (ТЗ)
            assert shop["eon_rate"] == 1 and "eon_balance" in shop

            r = await client.get("/api/journal", headers=h)
            j = r.json()
            assert any(q["name"] == "Первый вылет" for q in j["quests"])
            assert "achievements" in j and "reputation" in j
            # взаимоотношения своей фракции с остальными основными
            assert j["own_faction"] == "Вольная Лига"
            assert len(j["faction_relations"]) == 3  # 4 основных − своя
            assert all("stage" in rel for rel in j["faction_relations"])

            r = await client.get("/api/stats", headers=h)
            st = r.json()
            assert st["faction"] == "Вольная Лига" and st["expeditions_total"] == 0

            # валюта в /api/me (панель трат) и графический крафт
            r = await client.get("/api/me", headers=h)
            assert "eon" in r.json() and "quant" in r.json()
            r = await client.get("/api/recipes", headers=h)
            rc = r.json()
            nano = next(x for x in rc["recipes"] if x["code"] == "craft_nano_patch")
            assert nano["can_craft"] is True  # стартового лома хватает
            assert nano["materials"][0]["name"] == "Металлолом"
            assert rc["jobs"] == [] and rc["slots_total"] >= 1

            # действие из мини-аппа идёт через игровой конвейер команд
            r = await client.post("/api/action", json={"cmd": "me"}, headers=h)
            assert r.status_code == 200 and "👤" in r.json()["message"]
    finally:
        async with session_factory() as s, s.begin():
            await s.execute(
                sa.delete(Account).where(
                    Account.id.in_(
                        sa.select(Character.account_id).where(Character.id == char_id)
                    )
                )
            )


async def test_miniapp_quest_accept_requires_hq(http_seeded):
    """Принятие задания в Mini App (ТЗ): только из Штаба; вне Штаба — 400."""
    from app import characters
    from app.models_game import AccountIdentity

    vk_user = f"997{uuid.uuid4().int % 10**9}"
    async with session_factory() as s, s.begin():
        account = Account()
        s.add(account)
        await s.flush()
        s.add(
            AccountIdentity(
                account_id=account.id, platform="vk", platform_user_id=vk_user
            )
        )
        char = await characters.create_character(
            s, account_id=account.id, name=f"Мини{uuid.uuid4().hex[:6]}",
            faction_code="azimuth",
        )
        char_id = char.id
        # tutorial_1 авто-активен; для теста принятия делаем tutorial_2 доступным
        from app.models_game import CharacterQuest, QuestTemplate

        quest2 = await s.scalar(
            sa.select(QuestTemplate).where(QuestTemplate.code == "tutorial_2")
        )
        assert quest2 is not None
        s.add(CharacterQuest(character_id=char_id, quest_id=quest2.id, status="available"))
    try:
        async with await _client() as client:
            h = {"X-Character-Id": str(char_id)}

            r = await client.get("/api/journal", headers=h)
            assert r.json()["in_hq"] is False
            r = await client.post(
                "/api/quests/accept", headers=h, json={"code": "tutorial_2"}
            )
            assert r.status_code == 400  # не в Штабе

            async with session_factory() as s, s.begin():
                from app.models_game import Character

                row = await s.get(Character, char_id)
                assert row is not None
                row.hall = "hq"
            r = await client.get("/api/journal", headers=h)
            assert r.json()["in_hq"] is True
            r = await client.post(
                "/api/quests/accept", headers=h, json={"code": "tutorial_2"}
            )
            assert r.status_code == 200 and r.json()["accepted"] == "tutorial_2"

            r = await client.get("/api/journal", headers=h)
            statuses = {q["code"]: q["status"] for q in r.json()["quests"]}
            assert statuses["tutorial_2"] == "active"
    finally:
        async with session_factory() as s, s.begin():
            await s.execute(
                sa.text("DELETE FROM accounts WHERE id IN "
                        "(SELECT account_id FROM characters WHERE id = :cid)"),
                {"cid": char_id},
            )


@requires_db
async def test_miniapp_vk_launch_params_auto_account(http_seeded):
    """Мини-апп: валидная подпись VK → аккаунт создаётся сам; без персонажа — 404 с подсказкой."""
    import base64
    import hashlib
    import hmac
    from urllib.parse import urlencode

    from app.config import get_settings

    secret = get_settings().vk_app_secret
    if not secret:
        pytest.skip("VK_APP_SECRET не задан")
    vk_user = f"999{uuid.uuid4().int % 10**9}"
    params = {"vk_app_id": "512000", "vk_ts": "1700000000", "vk_user_id": vk_user}
    data = urlencode(sorted(params.items()))
    sign = (
        base64.urlsafe_b64encode(
            hmac.new(secret.encode(), data.encode(), hashlib.sha256).digest()
        )
        .decode()
        .rstrip("=")
    )
    query = urlencode(params) + "&sign=" + sign
    try:
        async with await _client() as client:
            r = await client.get("/api/me", headers={"X-VK-Launch-Params": query})
            assert r.status_code == 404
            assert "Персонаж ещё не создан" in r.json()["detail"]
        # аккаунт с привязкой VK создан автоматически (не «аккаунт не привязан»)
        async with session_factory() as s:
            from app.models_game import AccountIdentity

            identity = await s.scalar(
                sa.select(AccountIdentity).where(
                    AccountIdentity.platform == "vk",
                    AccountIdentity.platform_user_id == vk_user,
                )
            )
            assert identity is not None
    finally:
        from app.models_game import AccountIdentity as _AccountIdentity

        async with session_factory() as s, s.begin():
            await s.execute(
                sa.delete(Account).where(
                    Account.id.in_(
                        sa.select(_AccountIdentity.account_id).where(
                            _AccountIdentity.platform_user_id == vk_user
                        )
                    )
                )
            )


@requires_db
async def test_miniapp_api_me(http_seeded):
    char_id = uuid.uuid4()
    async with session_factory() as s, s.begin():
        account = Account()
        s.add(account)
        await s.flush()
        faction_id = await s.scalar(
            sa.select(Faction.id).where(Faction.code == "azimuth")
        )
        s.add(
            Character(
                id=char_id,
                account_id=account.id,
                name=f"API{uuid.uuid4().hex[:6]}",
                name_normalized=f"api{uuid.uuid4().hex[:6]}",
                faction_id=faction_id,
            )
        )
    try:
        async with await _client() as client:
            r = await client.get("/api/me", headers={"X-Character-Id": str(char_id)})
            assert r.status_code == 200
            assert r.json()["ship"] is None  # персонаж создан без стартового набора

            r = await client.get("/api/me")
            assert r.status_code == 401
    finally:
        async with session_factory() as s, s.begin():
            await s.execute(sa.delete(Character).where(Character.id == char_id))
            await s.execute(
                sa.delete(Account).where(
                    Account.id.not_in(sa.select(Character.account_id))
                )
            )


@requires_db
async def test_admin_api_bad_bodies_return_400_not_500(http_seeded):
    """Пустые/некорректные тела — понятная 400, а не KeyError/TypeError → 500."""
    async with await _client() as client:
        h = {"X-Admin-Key": OWNER_KEY}
        r = await client.post(f"/admin/characters/{uuid.uuid4()}/effects", json={}, headers=h)
        assert r.status_code == 400
        assert "code" in r.json()["detail"]

        r = await client.post("/admin/admins", json={}, headers=h)
        assert r.status_code == 400

        r = await client.put("/admin/config/inventory.base_size", json={}, headers=h)
        assert r.status_code == 400

        r = await client.post(
            "/admin/content/event",
            json={"code": "bad_http_event", "name": "X", "kind": "automatic"},
            headers=h,
        )
        assert r.status_code == 400
        assert "script.variants" in r.json()["detail"]


@requires_db
async def test_admin_panel_page_has_safe_editors(http_seeded):
    """Страница отдаётся без кеша; формы используют уникальные id и экранирование."""
    async with await _client() as client:
        r = await client.get("/admin-panel")
        assert r.status_code == 200
        assert "no-store" in r.headers["cache-control"]
        page = r.text
        assert 'id="ce-type"' in page
        assert 'id="ce-kind"' not in page  # не конфликтует с полем «тип события»
        assert "const esc = " in page
        assert "function apiErrorText" in page  # 422 от FastAPI — читаемый текст, не [object Object]
        assert 'data-json-template' in page
        assert '<datalist id="dl-items">' in page
