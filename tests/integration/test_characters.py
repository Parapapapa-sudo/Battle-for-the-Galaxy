"""Этап 1: аккаунты, создание персонажа, стартовая выдача, сиды."""
import uuid

import pytest
import sqlalchemy as sa

from app import characters
from app.models_game import (
    Account,
    Inventory,
    InventoryItem,
    ModerationName,
    Reputation,
    Ship,
)
from core.errors import DomainError
from tests.conftest import requires_db


async def _account(session) -> Account:
    account, _ = await characters.get_or_create_account(
        session, platform="console", platform_user_id=f"user-{uuid.uuid4().hex[:12]}"
    )
    return account


@requires_db
async def test_first_contact_creates_account(session):
    account, created = await characters.get_or_create_account(
        session, platform="vk", platform_user_id="111"
    )
    assert created is True
    again, created_again = await characters.get_or_create_account(
        session, platform="vk", platform_user_id="111"
    )
    assert created_again is False
    assert again.id == account.id


@requires_db
async def test_create_character_full_kit(session, seeded):
    account = await _account(session)
    character = await characters.create_character(
        session, account_id=account.id, name="Иван Грозный", faction_code="azimuth"
    )

    assert character.status == "active"
    assert character.inventory_size == 30  # config_params default

    ship = await session.get(Ship, character.id)
    assert ship is not None
    assert ship.current_hull == ship.base_max_hull == 100
    assert ship.fuel == 100
    assert ship.status == "dock"

    inventories = {
        i.kind: i
        for i in (
            await session.scalars(
                sa.select(Inventory).where(Inventory.character_id == character.id)
            )
        ).all()
    }
    assert set(inventories) == {"ship", "warehouse", "waiting"}
    assert inventories["ship"].size_limit == 30
    assert inventories["warehouse"].size_limit == 20
    assert inventories["waiting"].size_limit is None  # безлимитный раздел (ТЗ)

    # репутация со СВОЕЙ фракцией (строк с is_active несколько — по другим фракциям
    # стартовый штраф, scalar без фильтра флапал на порядке строк)
    rep = await session.scalar(
        sa.select(Reputation).where(
            Reputation.character_id == character.id,
            Reputation.faction_id == character.faction_id,
        )
    )
    assert rep is not None and rep.value == 0

    # стартовый набор: 10 металлолома + 2 ремкомплекта + 3 нанопластыря
    ship_inv = inventories["ship"]
    rows = (
        await session.execute(
            sa.select(InventoryItem.qty, InventoryItem.item_template_id).where(
                InventoryItem.inventory_id == ship_inv.id
            )
        )
    ).all()
    assert sum(r.qty for r in rows) == 18  # 10 лома + 5 ремкомплектов (ТЗ) + 3 нано-бота

    verdict = await session.scalar(
        sa.select(ModerationName.verdict).where(ModerationName.character_id == character.id)
    )
    assert verdict == "allowed"


@requires_db
async def test_duplicate_character_rejected(session, seeded):
    account = await _account(session)
    await characters.create_character(
        session, account_id=account.id, name="Первый", faction_code="helion"
    )
    with pytest.raises(DomainError) as exc_info:
        await characters.create_character(
            session, account_id=account.id, name="Второй", faction_code="helion"
        )
    assert exc_info.value.code == "character_exists"


@requires_db
@pytest.mark.parametrize(
    ("name", "code"),
    [("Аб", "name_too_short"), ("[Admin]Boss", "name_forbidden"), ("Нло!@#", "name_invalid_chars")],
)
async def test_name_rejections_logged(session, seeded, name, code):
    account = await _account(session)
    with pytest.raises(DomainError) as exc_info:
        await characters.create_character(
            session, account_id=account.id, name=name, faction_code="cinder"
        )
    assert exc_info.value.code == code
    verdict = await session.scalar(
        sa.select(ModerationName).where(ModerationName.verdict == "rejected")
    )
    assert verdict is not None and verdict.rule_hit is not None


@requires_db
async def test_unknown_faction(session, seeded):
    account = await _account(session)
    with pytest.raises(DomainError) as exc_info:
        await characters.create_character(
            session, account_id=account.id, name="Странник", faction_code="no_such"
        )
    assert exc_info.value.code == "unknown_faction"


@requires_db
async def test_seeds_idempotent(session):
    from app.seeds import ensure_seeds

    first = await ensure_seeds(session)
    assert first["factions"] == 9 and first["items"] in (28, 29, 31, 32)  # 0100: +3 припаса фронта
    # корабли: 12 сидами, 16 если test_admin_http до этого truncate'нул таблицы (миграционные +4 тоже пересоздадутся сидами)
    assert first["ships"] in (12, 16)
    # итог, а не счётчик созданных: fuel_cache могла вставить миграция 0037
    import sqlalchemy as sa

    from app.models_game import EventTemplate

    # считаем опубликованные: «Триниевая жила» снята с публикации (draft, ТЗ)
    total_events = await session.scalar(
        sa.select(sa.func.count()).select_from(EventTemplate).where(
            EventTemplate.status == "published"
        )
    )
    # 7 базовых + 8 патрулей + тайник + 8 жил + 2 долгоживущих + рой
    # (faction_quest_offer — draft)
    assert total_events == 36 and first["event_tables"] == 1
    # флагман войны фракций (war_flagship) — без фракции, лут war_flagship_loot
    assert first["enemies"] == 36 and first["enemy_abilities"] == 1 and first["loot_tables"] == 8
    from app.models_game import ModuleTemplate, RecipeTemplate

    # итог, а не счётчик: часть контента могла вставить миграция 0044
    total_modules = await session.scalar(sa.select(sa.func.count()).select_from(ModuleTemplate))
    total_recipes = await session.scalar(sa.select(sa.func.count()).select_from(RecipeTemplate))
    assert total_modules == 26 and total_recipes == 31  # 0081: +12 модулей, ловушки; 0100: +3 рецепта припасов фронта
    assert first["shop_offers"] == 15  # 0086: +2 набора, +6 титулов (7 прежних)
    assert first["quests"] == 4
    second = await ensure_seeds(session)
    assert second == {
        "factions": 0, "items": 0, "ships": 0, "events": 0, "event_tables": 0,
        "enemies": 0, "enemy_abilities": 0, "loot_tables": 0, "modules": 0, "recipes": 0,
        "shop_offers": 0, "quests": 0,
    }
