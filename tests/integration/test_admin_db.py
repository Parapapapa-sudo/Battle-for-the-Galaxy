"""Этап 9: админ-панель — RBAC, аудит, модерация, конфигурация, контент, аналитика."""
import uuid
from typing import Any

import pytest
import sqlalchemy as sa

from app import admin, characters
from app.models import AuditLog
from app.models_game import AdminUser, Character, CharacterEffect
from core.errors import DomainError
from tests.conftest import requires_db

OWNER_KEY = "dev-only-owner-key"


async def _admins(session) -> tuple[AdminUser, AdminUser, AdminUser]:
    """owner (admin), moderator, content_manager."""
    mod = AdminUser(login="mod1", api_key_hash=admin.hash_key("mod-key"), role="moderator")
    cm = AdminUser(
        login="cm1", api_key_hash=admin.hash_key("cm-key"), role="content_manager"
    )
    session.add_all([mod, cm])
    await session.flush()
    owner = await session.scalar(sa.select(AdminUser).where(AdminUser.login == "owner"))
    assert owner is not None
    return owner, mod, cm


async def _character(session, seeded) -> Character:
    account, _ = await characters.get_or_create_account(
        session, platform="console", platform_user_id=f"user-{uuid.uuid4().hex[:12]}"
    )
    return await characters.create_character(
        session, account_id=account.id, name=f"Тестер{uuid.uuid4().hex[:6]}", faction_code="azimuth"
    )


@requires_db
async def test_authenticate_and_role_matrix(session, seeded):
    owner, mod, cm = await _admins(session)
    assert (await admin.authenticate(session, OWNER_KEY)).login == "owner"
    with pytest.raises(DomainError):
        await admin.authenticate(session, "wrong-key")

    character = await _character(session, seeded)
    # модератор: бан и эффекты — можно; конфиги — нельзя
    await admin.ban_account(session, mod, character.account_id, reason="тест")
    await admin.unban_account(session, mod, character.account_id)
    await admin.apply_effect(session, mod, character.id, "xp_boost", params={"power": 2})
    with pytest.raises(DomainError) as exc_info:
        await admin.set_config(session, mod, "inventory.base_size", 40)
    assert exc_info.value.code == "forbidden"

    # контент-менеджер: публикация в своей зоне — можно; бан — нельзя
    await admin.set_content_status(session, cm, "event_templates", "quiet_drift", "draft")
    with pytest.raises(DomainError) as exc_info:
        await admin.ban_account(session, cm, character.account_id, reason="x")
    assert exc_info.value.code == "forbidden"
    with pytest.raises(DomainError) as exc_info:
        await admin.set_config(session, cm, "inventory.base_size", 40)
    assert exc_info.value.code == "forbidden"


@requires_db
async def test_item_editor_create_update_validate(session, seeded):
    """Вкладка «Предметы»: создание, изменение, валидация, аудит."""
    owner, mod, cm = await _admins(session)

    # справочник: предметы + типы + редкости
    catalog = await admin.list_items(session, owner)
    assert catalog["items"] and "resource" in catalog["categories"]
    assert "common" in catalog["rarities"]
    with pytest.raises(DomainError) as exc_info:
        await admin.list_items(session, mod)  # предметы — зона админа
    assert exc_info.value.code == "forbidden"

    # создание
    created = await admin.create_item(session, owner, {
        "code": "test_crystal", "name": "Тестовый кристалл", "category": "resource",
        "rarity": "rare", "stack_limit": 5, "drop_weight": 50,
        "drop_qty_min": 1, "drop_qty_max": 3, "is_unique": False,
    })
    assert created["code"] == "test_crystal" and created["drop_weight"] == 50

    # дубликат кода — ошибка
    with pytest.raises(DomainError) as exc_info:
        await admin.create_item(session, owner, {
            "code": "test_crystal", "name": "Дубль", "category": "resource",
        })
    assert "уже существует" in exc_info.value.message

    # изменение параметров
    updated = await admin.update_item(session, owner, "test_crystal", {
        "name": "Кристалл глубин", "category": "special", "rarity": "epic",
        "stack_limit": 2, "drop_weight": 100, "drop_qty_min": 2, "drop_qty_max": 2,
        "is_unique": True, "sellable": False, "tradable": False,
        "losable_on_defeat": False, "description": "Редкий кристалл",
    })
    assert updated["name"] == "Кристалл глубин" and updated["is_unique"] is True
    assert updated["drop_qty_min"] == updated["drop_qty_max"] == 2

    # дробный процент дропа (0.001%) — допустим (ТЗ)
    updated = await admin.update_item(session, owner, "test_crystal", {
        "name": "Кристалл глубин", "category": "special", "drop_weight": 0.001,
        "battle_drop_weight": 0.5,
    })
    assert updated["drop_weight"] == 0.001 and updated["battle_drop_weight"] == 0.5

    # валидация: пустое название, кривой диапазон, плохая редкость, дроп > 100%
    for bad in (
        {"name": "", "category": "resource"},
        {"name": "X", "category": "resource", "drop_qty_min": 5, "drop_qty_max": 2},
        {"name": "X", "category": "resource", "rarity": "mythic"},
        {"name": "X", "category": "resource", "drop_weight": 150},
    ):
        with pytest.raises(DomainError) as exc_info:
            await admin.update_item(session, owner, "test_crystal", bad)
        assert exc_info.value.code == "bad_item"

    # аудит: create + update записаны
    actions = (
        await session.scalars(
            sa.select(AuditLog.action).where(AuditLog.target_id == "test_crystal")
        )
    ).all()
    assert "create_item" in actions and "update_item" in actions


@requires_db
async def test_expedition_bonus_drop(session, seeded):
    """drop_weight=100%: предмет гарантированно падает после события экспедиции."""
    import random

    from app import expeditions
    from app.models_game import ItemTemplate, Ship

    character = await _character(session, seeded)
    ship = await session.get(Ship, character.id)
    assert ship is not None
    ship.fuel = 50
    template = await session.scalar(
        sa.select(ItemTemplate).where(ItemTemplate.code == "scrap_metal")
    )
    assert template is not None
    template.drop_weight = 100
    template.drop_qty_min = template.drop_qty_max = 2
    await session.flush()

    expedition = await expeditions.launch_expedition(session, character)
    await expeditions.proceed(session, character, rng=random.Random(1))
    await session.refresh(expedition)
    from datetime import UTC, datetime, timedelta

    expedition.next_event_at = datetime.now(UTC) - timedelta(seconds=1)
    await session.flush()
    await expeditions.arrive_event(
        session, {"expedition_id": str(expedition.id)}, rng=random.Random(1)
    )
    # если событие интерактивное — закрываем БЕЗОПАСНЫМ выбором
    # (боевой исход не даёт бонусный дроп: у врагов свои таблицы добычи)
    offered = await expeditions._current_offered_event(session, expedition)
    if offered is not None:
        choices = offered.snapshot["script"]["choices"]
        safe = next(
            (
                c for c in choices
                if not {"battle", "dodge"} & set((c.get("outcome") or {}).keys())
            ),
            choices[0],
        )
        await expeditions.resolve_choice(session, character, str(safe["key"]), rng=random.Random(1))

    _, rows = await characters.list_inventory(session, character.id)
    scrap = next((r for r in rows if r.code == "scrap_metal"), None)
    assert scrap is not None and scrap.qty >= 12  # 10 стартовых + 2 бонусных

    template.drop_weight = 0  # откат, чтобы не влиять на другие тесты
    await session.flush()


@requires_db
async def test_audit_log_written(session, seeded):
    owner, mod, _ = await _admins(session)
    character = await _character(session, seeded)
    await admin.ban_account(session, mod, character.account_id, reason="нарушение")
    await admin.set_config(session, owner, "inventory.base_size", 35)

    rows = (
        await session.scalars(
            sa.select(AuditLog).where(AuditLog.actor_id.in_(["mod1", "owner"]))
        )
    ).all()
    actions = {r.action for r in rows}
    assert "ban_account" in actions
    assert "set_config" in actions
    ban = next(r for r in rows if r.action == "ban_account")
    assert ban.actor_role == "moderator"
    assert ban.before is not None and ban.after is not None  # diff (ТЗ: аудит)


@requires_db
async def test_ban_blocks_game_commands(session, seeded):
    _, mod, _ = await _admins(session)
    character = await _character(session, seeded)
    await admin.ban_account(session, mod, character.account_id, reason="тест")
    with pytest.raises(DomainError) as exc_info:
        await characters.ensure_account_active(session, character.account_id)
    assert exc_info.value.code == "banned"


@requires_db
async def test_config_hot_reload_applies(session, seeded):
    """ТЗ: баланс правится без кода и перезапуска — игра читает новое значение."""
    owner, _, _ = await _admins(session)
    await admin.set_config(session, owner, "inventory.base_size", 35)
    character = await _character(session, seeded)  # создаётся ПОСЛЕ правки
    assert character.inventory_size == 35


@requires_db
async def test_moderator_cannot_create_effects(session, seeded):
    """ТЗ: модератор применяет только существующие эффекты."""
    _, mod, _ = await _admins(session)
    character = await _character(session, seeded)
    with pytest.raises(DomainError) as exc_info:
        await admin.apply_effect(session, mod, character.id, "nonexistent_effect")
    assert exc_info.value.code == "no_effect"
    await admin.apply_effect(session, mod, character.id, "xp_boost")
    effects = (
        await session.scalars(
            sa.select(CharacterEffect).where(CharacterEffect.character_id == character.id)
        )
    ).all()
    assert len(effects) == 1


@requires_db
async def test_content_editor_modules(session, seeded):
    """Тип контента «Модуль»: список, правка params, удаление занятого — отказ."""
    owner, _, cm = await _admins(session)

    catalog = await admin.list_content(session, owner)
    codes = [m["code"] for m in catalog["modules"]]
    assert "aim_computer" in codes and catalog["module_options"]

    # контент-менеджер модули править не может
    with pytest.raises(DomainError):
        await admin.create_content(session, cm, "module", {
            "code": "test_mod", "name": "X", "kind": "skill",
        })

    # создание с фракцией и правка params
    mod = await admin.create_content(session, owner, "module", {
        "code": "test_mod", "name": "Тестовый модуль", "kind": "skill",
        "faction": "azimuth", "params": {"attack_bonus": {"base": 3, "per_level": 2}},
        "max_per_ship": 2,
    })
    assert mod["faction"] == "azimuth" and mod["params"]["attack_bonus"]["base"] == 3
    updated = await admin.update_content(session, owner, "module", "test_mod", {
        "params": {"attack_bonus": {"base": 5, "per_level": 2}},
    })
    assert updated["params"]["attack_bonus"]["base"] == 5

    # рецепт с модульным результатом: предмет результата — существующий предмет
    recipe = await admin.create_content(session, owner, "recipe", {
        "code": "test_craft_mod", "name": "Крафт тест-модуля",
        "result_item_code": "scrap_metal", "result_module_code": "test_mod",
        "materials": [{"code": "scrap_metal", "qty": 2}],
    })
    assert recipe["result_module_code"] == "test_mod"
    with pytest.raises(DomainError):
        await admin.create_content(session, owner, "recipe", {
            "code": "test_craft_bad", "name": "X",
            "result_item_code": "scrap_metal", "result_module_code": "no_such_module",
        })

    # удаление: занятый игроком (стартовый) — отказ; свободный — можно
    character = await _character(session, seeded)  # azimuth → aim_computer
    from app.models_game import ModuleInstance, ModuleTemplate

    tpl = await session.scalar(
        sa.select(ModuleTemplate).where(ModuleTemplate.code == "aim_computer")
    )
    session.add(ModuleInstance(character_id=character.id, template_id=tpl.id))
    await session.flush()
    with pytest.raises(DomainError) as exc_info:
        await admin.delete_content(session, owner, "module", "aim_computer")
    assert "есть у игроков" in exc_info.value.message
    result = await admin.delete_content(session, owner, "module", "test_mod")
    assert result["mode"] == "hard"


@requires_db
async def test_content_editor_ships(session, seeded):
    """Тип контента «Корабль»: создание, правка характеристик, удаление."""
    owner, _, cm = await _admins(session)

    catalog = await admin.list_content(session, cm)
    assert catalog["ships"] and catalog["factions"]  # стартовые корабли фракций

    # создание
    ship = await admin.create_content(session, owner, "ship", {
        "code": "test_barge", "name": "Тестовая баржа", "faction": "azimuth",
        "max_hull": 150, "fuel_capacity": 80, "attack": 3, "defense": 8,
        "module_slots": 4,
    })
    assert ship["max_hull"] == 150 and ship["faction"] == "azimuth"

    # правка
    updated = await admin.update_content(session, owner, "ship", "test_barge", {
        "name": "Баржа v2", "faction": "", "max_hull": 200, "fuel_capacity": 90,
        "attack": 4, "defense": 9, "module_slots": 5,
    })
    assert updated["name"] == "Баржа v2" and updated["faction"] == ""

    # валидация: несуществующая фракция, кривая прочность
    with pytest.raises(DomainError) as exc_info:
        await admin.create_content(session, owner, "ship", {
            "code": "bad_ship", "name": "X", "faction": "no_such_faction",
        })
    assert "фракция" in exc_info.value.message
    with pytest.raises(DomainError):
        await admin.update_content(session, owner, "ship", "test_barge", {
            "name": "X", "max_hull": 0,
        })

    # удаление: свободный корабль — можно; стартовый корабль игрока — нельзя
    result = await admin.delete_content(session, owner, "ship", "test_barge")
    assert result["mode"] == "hard"
    await _character(session, seeded)  # azimuth → владеет azimuth_probe
    with pytest.raises(DomainError) as exc_info:
        await admin.delete_content(session, owner, "ship", "azimuth_probe")
    assert "используется игроками" in exc_info.value.message


@requires_db
async def test_content_editor_enemies(session, seeded):
    """Тип контента «Враг»: числовые поля характеристик (здоровье/урон/опыт) вместо JSON-строки."""
    owner, _, cm = await _admins(session)

    catalog = await admin.list_content(session, cm)
    assert catalog["enemys"]  # сидовые враги
    seeded_enemy = catalog["enemys"][0]
    assert "hull" in seeded_enemy and "damage" in seeded_enemy and "xp" in seeded_enemy
    assert "stats" not in seeded_enemy  # заменено на плоские числовые поля

    # создание с явными числовыми полями
    enemy = await admin.create_content(session, owner, "enemy", {
        "code": "test_raider", "name": "Тестовый рейдер", "category": "normal",
        "faction": "pirates", "hull": 45, "damage": 9, "xp": 20,
    })
    assert enemy["hull"] == 45 and enemy["damage"] == 9 and enemy["xp"] == 20
    assert enemy["faction"] == "pirates"

    # правка характеристик
    updated = await admin.update_content(session, owner, "enemy", "test_raider", {
        "name": "Рейдер v2", "category": "dangerous", "faction": "",
        "hull": 60, "damage": 14, "xp": 35,
    })
    assert updated["hull"] == 60 and updated["damage"] == 14 and updated["xp"] == 35
    assert updated["faction"] == ""

    # валидация: здоровье и урон должны быть целыми числами от 1
    with pytest.raises(DomainError) as exc_info:
        await admin.create_content(session, owner, "enemy", {
            "code": "bad_enemy", "name": "X", "hull": 0, "damage": 5,
        })
    assert "hull" in exc_info.value.message
    with pytest.raises(DomainError):
        await admin.update_content(session, owner, "enemy", "test_raider", {
            "name": "X", "hull": 10, "damage": 0,
        })

    result = await admin.delete_content(session, owner, "enemy", "test_raider")
    assert result["mode"] == "hard"


@requires_db
async def test_admin_faction_editor(session, seeded):
    """Редактор фракций: создание нейтральной, правка, удаление; занятая — защищена."""
    owner, _, cm = await _admins(session)

    # фракции — админская зона: контент-менеджеру запись запрещена
    with pytest.raises(DomainError) as exc_info:
        await admin.create_content(session, cm, "faction", {
            "code": "cm_guild", "name": "Нельзя", "kind": "neutral",
        })
    assert exc_info.value.code == "forbidden"

    created = await admin.create_content(session, owner, "faction", {
        "code": "test_guild", "name": "Тестовая гильдия", "kind": "neutral",
        "description": "Проверка", "bonuses": {"xp_bonus_pct": 3},
    })
    assert created["kind"] == "neutral" and created["bonuses"]["xp_bonus_pct"] == 3

    updated = await admin.update_content(session, owner, "faction", "test_guild", {
        "name": "Гильдия v2", "kind": "main", "bonuses": {},
    })
    assert updated["name"] == "Гильдия v2" and updated["kind"] == "main"

    # валидация: кривой вид фракции
    with pytest.raises(DomainError):
        await admin.update_content(session, owner, "faction", "test_guild", {
            "name": "X", "kind": "evil",
        })

    # пираты заняты врагами — удаление запрещено; тестовая — удаляется
    with pytest.raises(DomainError) as exc_info:
        await admin.delete_content(session, owner, "faction", "pirates")
    assert "используется" in exc_info.value.message
    result = await admin.delete_content(session, owner, "faction", "test_guild")
    assert result["mode"] == "hard"


@requires_db
async def test_config_sections_save_and_validate(session, seeded):
    """Вкладки конфигурации: чтение, сохранение, парные валидации, фракции."""
    owner, mod, _ = await _admins(session)

    data = await admin.get_config_sections(session, owner)
    ids = [s["id"] for s in data["sections"]]
    assert ids == ["character", "expedition", "reputation", "workshop", "combat", "adaptive", "tips", "travel", "pvp", "pvp_rt", "weekly", "war", "economy", "factions"]
    with pytest.raises(DomainError) as exc_info:
        await admin.get_config_sections(session, mod)
    assert exc_info.value.code == "forbidden"

    character = next(s for s in data["sections"] if s["id"] == "character")
    values = {f["key"]: f["value"] for f in character["fields"]}
    assert values["inventory.base_size"] == 30

    # сохранение с изменением
    values["inventory.base_size"] = 35
    result = await admin.save_config_section(session, owner, "character", values)
    from app import stores

    assert await stores.get_param(session, "inventory.base_size") == 35

    # парная валидация: min > max
    values["names.min_length"] = 30
    values["names.max_length"] = 10
    with pytest.raises(DomainError) as exc_info:
        await admin.save_config_section(session, owner, "character", values)
    assert exc_info.value.code == "bad_config"

    # нечисловое значение
    values["names.min_length"] = "abc"
    with pytest.raises(DomainError):
        await admin.save_config_section(session, owner, "character", values)

    # фракции: меняем бонус азимута
    factions = next(s for s in data["sections"] if s["id"] == "factions")
    fvalues = {f["key"]: f["value"] for f in factions["fields"]}
    assert "azimuth.trade_fee_discount_pct" in fvalues
    fvalues["azimuth.trade_fee_discount_pct"] = 10
    result = await admin.save_config_section(session, owner, "factions", fvalues)
    factions2 = next(s for s in result["sections"] if s["id"] == "factions")
    updated = {f["key"]: f["value"] for f in factions2["fields"]}
    assert updated["azimuth.trade_fee_discount_pct"] == 10

    # неизвестная прибавка — ошибка
    with pytest.raises(DomainError):
        await admin.save_config_section(
            session, owner, "factions", {"azimuth.no_such_bonus": 5}
        )


@requires_db
async def test_content_editor_crud(session, seeded):
    """Редактор контента: создание/правка/удаление событий, заданий, рецептов."""
    owner, mod, cm = await _admins(session)

    # список: контент-менеджеру можно, модератору — нет
    catalog = await admin.list_content(session, cm)
    assert catalog["events"] and catalog["quests"] and catalog["recipes"]
    with pytest.raises(DomainError) as exc_info:
        await admin.list_content(session, mod)
    assert exc_info.value.code == "forbidden"

    # создание события (контент-менеджер — его зона)
    event = await admin.create_content(session, cm, "event", {
        "code": "test_event", "name": "Тестовое событие", "kind": "automatic",
        "fuel_cost": 2, "danger_min": 2, "danger_max": 4,
        "script": {"variants": [{"weight": 1, "outcome": {"message": "ок"}}]},
    })
    assert event["code"] == "test_event" and event["status"] == "published"

    # создание рецепта + валидация предмета результата
    recipe = await admin.create_content(session, owner, "recipe", {
        "code": "test_recipe", "name": "Тест-рецепт", "result_item_code": "scrap_metal",
        "materials": [{"code": "nano_patch", "qty": 1}], "duration_sec": 30,
    })
    assert recipe["result_qty"] == 1
    with pytest.raises(DomainError) as exc_info:
        await admin.create_content(session, owner, "recipe", {
            "code": "bad_recipe", "name": "X", "result_item_code": "no_such_item",
        })
    assert "не существует" in exc_info.value.message

    # валидация: interactive с непустым сценарием без choices; опасность наоборот; дубль кода
    for bad in (
        {"code": "e1", "name": "X", "kind": "interactive",
         "script": {"variants": [{"weight": 1}]}},
        {"code": "e2", "name": "X", "kind": "automatic", "danger_min": 5, "danger_max": 2,
         "script": {"variants": [{"weight": 1}]}},
        {"code": "test_event", "name": "Дубль", "kind": "automatic",
         "script": {"variants": [{"weight": 1}]}},
    ):
        with pytest.raises(DomainError) as exc_info:
            await admin.create_content(session, cm, "event", bad)
        assert exc_info.value.code == "bad_content"

    # правка задания
    updated = await admin.update_content(session, cm, "quest", "tutorial_1", {
        "name": "Первый вылет (обновлено)", "kind": "tutorial", "chain_order": 1,
        "objectives": [{"type": "expedition_start", "count": 1}],
        "rewards": {"quant": 200, "xp": 10},
    })
    assert updated["name"] == "Первый вылет (обновлено)"

    # удаление: без ссылок — жёсткое; задание с прогрессом игрока — архив
    result = await admin.delete_content(session, owner, "recipe", "test_recipe")
    assert result["mode"] == "hard"
    result = await admin.delete_content(session, owner, "event", "quiet_drift")
    assert result["mode"] == "hard"  # в тестовой БД истории по нему нет

    await _character(session, seeded)  # получает tutorial_1 автоматически
    result = await admin.delete_content(session, owner, "quest", "tutorial_1")
    assert result["mode"] == "archived"  # прогресс игроков не стираем
    catalog = await admin.list_content(session, owner)
    tutorial_1 = next(q for q in catalog["quests"] if q["code"] == "tutorial_1")
    assert tutorial_1["status"] == "archived"
    assert all(e["code"] != "quiet_drift" for e in catalog["events"])
    assert all(r["code"] != "test_recipe" for r in catalog["recipes"])

    # аудит
    actions = (
        await session.scalars(
            sa.select(AuditLog.action).where(AuditLog.target_id.in_(
                ["test_event", "test_recipe", "quiet_drift", "tutorial_1"]
            ))
        )
    ).all()
    assert {"create_content", "update_content", "delete_content"} <= set(actions)


@requires_db
async def test_server_load_and_audit_log_view(session, seeded):
    """Аналитика: нагрузка на сервер + журнал аудита (время МСК, ключ, суть)."""
    import re

    owner, mod, _ = await _admins(session)

    load = await admin.server_load(session, owner)
    assert load["cpu_cores"] >= 1
    assert load["db_size_mb"] > 0
    assert load["db_connections"] >= 1
    assert load["uptime_sec"] >= 0
    with pytest.raises(DomainError) as exc_info:
        await admin.server_load(session, mod)
    assert exc_info.value.code == "forbidden"

    # действие админа попадает в журнал: время МСК, ключ, суть
    await admin.set_config(session, owner, "inventory.base_size", 40)
    log = await admin.audit_log_view(session, owner)
    assert log["entries"]
    first = log["entries"][0]
    assert "owner (admin)" in first["actor"]
    assert "изменил конфиг" in first["summary"]
    assert "inventory.base_size" in first["summary"]
    assert re.fullmatch(r"\d{2}\.\d{2}\.\d{4} \d{2}:\d{2}:\d{2}", first["time_msk"])
    with pytest.raises(DomainError) as exc_info:
        await admin.audit_log_view(session, mod)
    assert exc_info.value.code == "forbidden"


@requires_db
async def test_analytics_mvp(session, seeded):
    owner, _, _ = await _admins(session)
    await _character(session, seeded)
    data = await admin.analytics(session, owner)
    assert data["total_characters"] >= 1
    assert "tutorial_funnel" in data


@requires_db
async def test_update_preserves_omitted_json_and_optional_fields(session, seeded):
    """Частичное обновление не должно молча стирать conditions/requirements/params."""
    owner, _, _ = await _admins(session)

    event = await admin.create_content(session, owner, "event", {
        "code": "keep_conditions", "name": "С условиями", "kind": "automatic",
        "script": {"variants": [{"message": "ок"}]},
        "conditions": {"min_depth": 3},
    })
    assert event["conditions"] == {"min_depth": 3}
    updated = await admin.update_content(
        session, owner, "event", "keep_conditions", {"name": "Новое имя"}
    )
    assert updated["name"] == "Новое имя"
    assert updated["conditions"] == {"min_depth": 3}  # не сброшено в {}
    assert updated["script"]["variants"]

    recipe = await admin.create_content(session, owner, "recipe", {
        "code": "keep_requirements", "name": "Рецепт", "result_item_code": "scrap_metal",
        "materials": [{"code": "nano_patch", "qty": 1}],
        "requirements": {"workshop_level": 2},
    })
    assert recipe["requirements"] == {"workshop_level": 2}
    updated = await admin.update_content(
        session, owner, "recipe", "keep_requirements", {"name": "Рецепт v2"}
    )
    assert updated["requirements"] == {"workshop_level": 2}
    assert updated["materials"] == [{"code": "nano_patch", "qty": 1}]

    item = await admin.create_item(session, owner, {
        "code": "keep_params", "name": "Предмет", "category": "consumable",
        "description": "Описание", "params": {"heal": 15},
    })
    assert item["params"] == {"heal": 15}
    updated_item = await admin.update_item(
        session, owner, "keep_params", {"name": "Предмет v2"}
    )
    assert updated_item["params"] == {"heal": 15}
    assert updated_item["description"] == "Описание"

    faction = await admin.create_content(session, owner, "faction", {
        "code": "keep_bonuses", "name": "Гильдия", "kind": "neutral",
        "bonuses": {"xp_bonus_pct": 3},
        "trader_offers": [{"code": "nano_patch", "qty": 1, "price": 10, "min_rep": 0}],
    })
    assert faction["bonuses"] == {"xp_bonus_pct": 3}
    updated_faction = await admin.update_content(
        session, owner, "faction", "keep_bonuses", {"name": "Гильдия v2"}
    )
    assert updated_faction["bonuses"] == {"xp_bonus_pct": 3}
    assert updated_faction["trader_offers"][0]["code"] == "nano_patch"


@requires_db
async def test_content_manager_zone_and_character_history_roles(session, seeded):
    """Контент-менеджер — только события/задания/рецепты; история — админ/модератор."""
    owner, mod, cm = await _admins(session)

    # Корабли/враги/фракции — админская зона: и создание, и правка, и удаление
    for kind, _code, payload in (
        ("ship", "cm_ship", {"code": "cm_ship", "name": "X"}),
        ("enemy", "cm_enemy", {"code": "cm_enemy", "name": "X"}),
        ("faction", "cm_faction", {"code": "cm_faction", "name": "X"}),
    ):
        with pytest.raises(DomainError) as exc_info:
            await admin.create_content(session, cm, kind, payload)
        assert exc_info.value.code == "forbidden"
    with pytest.raises(DomainError) as exc_info:
        await admin.update_content(session, cm, "ship", "azimuth_probe", {"name": "X"})
    assert exc_info.value.code == "forbidden"
    with pytest.raises(DomainError) as exc_info:
        await admin.delete_content(session, cm, "ship", "azimuth_probe")
    assert exc_info.value.code == "forbidden"

    # История чужого персонажа не должна учитывать баны другого аккаунта
    first = await _character(session, seeded)
    second = await _character(session, seeded)
    await admin.ban_account(session, mod, first.account_id, reason="тест")
    history = await admin.character_history(session, mod, second.id)
    assert history["bans_related"] == 0
    history_first = await admin.character_history(session, owner, first.id)
    assert history_first["bans_related"] == 1
    with pytest.raises(DomainError) as exc_info:
        await admin.character_history(session, cm, first.id)
    assert exc_info.value.code == "forbidden"


@requires_db
async def test_content_validators_reject_malformed_values(session, seeded):
    """Ошибки структуры — понятный DomainError, а не 500/ValueError."""
    owner, _, _ = await _admins(session)

    bad_events = [
        {"code": "bad_script_1", "name": "X", "kind": "interactive",
         "script": {"choices": [{"key": "1"}]}},  # нет text
        {"code": "bad_script_2", "name": "X", "kind": "interactive",
         "script": {"choices": [{"key": "1", "text": "ok"}]}},  # нет outcome/variants
        {"code": "bad_script_3", "name": "X", "kind": "automatic",
         "script": {"variants": []}},  # пустой variants
        {"code": "bad_script_4", "name": "X", "kind": "automatic",
         "script": {"variants": [{"grants": [{"code": "scrap_metal", "qty": "abc"}]}]}},
    ]
    for payload in bad_events:
        with pytest.raises(DomainError) as exc_info:
            await admin.create_content(session, owner, "event", payload)
        assert exc_info.value.code == "bad_content"

    with pytest.raises(DomainError) as exc_info:
        await admin.create_content(session, owner, "quest", {
            "code": "bad_objective", "name": "X",
            "objectives": [{}], "rewards": {"items": [{"qty": 1}]},
        })
    assert exc_info.value.code == "bad_content"

    with pytest.raises(DomainError) as exc_info:
        await admin.create_content(session, owner, "faction", {
            "code": "bad_bonus", "name": "X", "bonuses": {"hull_bonus_pct": "много"},
        })
    assert exc_info.value.code == "bad_content"

    with pytest.raises(DomainError) as exc_info:
        await admin.create_content(session, owner, "enemy", {
            "code": "bad_ability", "name": "X", "abilities": [123],
        })
    assert exc_info.value.code == "bad_content"


@requires_db
async def test_empty_interactive_script_is_allowed(session, seeded):
    """Служебная заготовка события (faction_quest_offer) хранит пустой сценарий:
    варианты собираются в рантайме, поэтому админ-панель не должна их требовать."""
    owner, _, manager = await _admins(session)

    created = await admin.create_content(
        session,
        owner,
        "event",
        {"code": "empty_interactive", "name": "Заготовка", "kind": "interactive", "script": {}},
    )
    assert created["kind"] == "interactive"
    assert created["script"] == {}

    # непустой сценарий без choices по-прежнему отвергается
    with pytest.raises(DomainError) as exc_info:
        await admin.create_content(
            session,
            owner,
            "event",
            {"code": "bad_no_choices", "name": "X", "kind": "interactive",
             "script": {"variants": [{"chance": 1}]}},
        )
    assert exc_info.value.code == "bad_content"

    # правка реально посеянной заготовки не блокируется пустым сценарием
    edited = await admin.update_content(
        session, manager, "event", "faction_quest_offer", {"description": "Шаблон предложения."}
    )
    assert edited["description"] == "Шаблон предложения."
    assert edited["script"] == {}


@requires_db
async def test_recipe_materials_are_validated_and_exist(session, seeded):
    """Материалы рецепта: числовое количество и существующие коды предметов."""
    owner, _, _ = await _admins(session)
    with pytest.raises(DomainError) as exc_info:
        await admin.create_content(session, owner, "recipe", {
            "code": "bad_material_qty", "name": "X", "result_item_code": "scrap_metal",
            "materials": [{"code": "nano_patch", "qty": "много"}],
        })
    assert exc_info.value.code == "bad_content"
    with pytest.raises(DomainError) as exc_info:
        await admin.create_content(session, owner, "recipe", {
            "code": "missing_material", "name": "X", "result_item_code": "scrap_metal",
            "materials": [{"code": "no_such_material", "qty": 1}],
        })
    assert "не существует" in exc_info.value.message


@requires_db
async def test_admin_input_guards(session, seeded):
    """Пустые/граничные значения API-усей: 400-совместимые DomainError."""
    owner, _, _ = await _admins(session)
    character = await _character(session, seeded)

    for login in ("", "ab", "bad login", "x" * 65):
        with pytest.raises(DomainError) as exc_info:
            await admin.create_admin(session, owner, login=login, role="moderator")
        assert exc_info.value.code == "bad_login"
    with pytest.raises(DomainError) as exc_info:
        await admin.create_admin(session, owner, login="mod1", role="moderator")
    assert exc_info.value.code == "admin_exists"
    key = await admin.create_admin(session, owner, login="new_mod", role="moderator")
    assert key.startswith("adm-")
    assert (await admin.authenticate(session, key)).login == "new_mod"

    bad_hours: list[Any] = ["abc", 0, -5]
    for hours in bad_hours:
        with pytest.raises(DomainError) as exc_info:
            await admin.ban_account(session, owner, character.account_id, reason="x", hours=hours)
        assert exc_info.value.code == "bad_hours"

    with pytest.raises(DomainError) as exc_info:
        await admin.apply_effect(
            session, owner, character.id, "xp_boost", params=[]  # type: ignore[arg-type]
        )
    assert exc_info.value.code == "bad_effect"
    with pytest.raises(DomainError) as exc_info:
        await admin.apply_effect(session, owner, character.id, "xp_boost", duration_sec=-1)
    assert exc_info.value.code == "bad_effect"

    # generic-конфиг не должен молча менять тип существующего JSON-значения
    with pytest.raises(DomainError) as exc_info:
        await admin.set_config(session, owner, "module.level_thresholds", "oops")
    assert exc_info.value.code == "bad_config"
    with pytest.raises(DomainError) as exc_info:
        await admin.set_config(session, owner, "inventory.base_size", "abc")
    assert exc_info.value.code == "bad_config"


@requires_db
async def test_delete_event_with_history_archives(session, seeded):
    """Событие с историей экспедиций архивируется, а не падает по FK."""
    from app.models_game import EventTemplate, Expedition, ExpeditionEvent

    owner, _, _ = await _admins(session)
    character = await _character(session, seeded)
    template = await session.scalar(
        sa.select(EventTemplate).where(EventTemplate.code == "quiet_drift")
    )
    assert template is not None
    expedition = Expedition(character_id=character.id, status="active")
    session.add(expedition)
    await session.flush()
    session.add(ExpeditionEvent(
        expedition_id=expedition.id, event_template_id=template.id, seq=1, snapshot={}
    ))
    await session.flush()

    result = await admin.delete_content(session, owner, "event", "quiet_drift")
    assert result["mode"] == "archived"
    await session.refresh(template)
    assert template.status == "archived"


@requires_db
async def test_lookup_partial_and_content_hints(session, seeded):
    """Поиск по подстроке + справочники для подсказок в редакторе."""
    owner, mod, cm = await _admins(session)
    character = await characters.create_character(
        session,
        account_id=(await characters.get_or_create_account(
            session, platform="console", platform_user_id=f"lookup-{uuid.uuid4().hex[:10]}"
        ))[0].id,
        name=f"Поиск{uuid.uuid4().hex[:6]}",
        faction_code="azimuth",
    )
    results = await admin.lookup_character(session, mod, "Поиск")
    assert any(r["character_id"] == str(character.id) for r in results)
    with pytest.raises(DomainError) as exc_info:
        await admin.lookup_character(session, owner, "   ")
    assert exc_info.value.code == "bad_query"

    catalog = await admin.list_content(session, cm)
    assert catalog["faction_options"]
    assert catalog["item_options"]
    assert catalog["ability_options"]
    assert catalog["bonus_options"]
    assert catalog["enemies"] and catalog["enemys"] == catalog["enemies"]
