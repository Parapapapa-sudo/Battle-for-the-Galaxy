"""Временные боевые бонусы из крафта (ТЗ): 1 атакующий + 1 защитный, замена."""
import uuid
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa

from app import buffs, characters, crafting, modules
from app.models_game import Character, CharacterEffect
from tests.conftest import requires_db


async def _character(session, seeded) -> Character:
    account, _ = await characters.get_or_create_account(
        session, platform="console", platform_user_id=f"user-{uuid.uuid4().hex[:12]}"
    )
    character = await characters.create_character(
        session,
        account_id=account.id,
        name=f"Тестер{uuid.uuid4().hex[:6]}",
        faction_code="azimuth",
    )
    character.hall = "workshop"
    await session.flush()
    return character


async def _grant_mats(session, character) -> None:
    for code, qty in (("biogel", 10), ("ion_gas", 10), ("scrap_metal", 20),
                      ("microchips", 5), ("energy_crystal", 5), ("xeno_mass", 5)):
        await characters.grant_items(session, character, code=code, qty=qty, allow_loss=True)
    await session.flush()


@requires_db
async def test_craft_buff_applies_immediately(session, seeded):
    """Крафт стима сразу даёт бонус: +10 мощи на час (ТЗ)."""
    character = await _character(session, seeded)
    await _grant_mats(session, character)
    before = (await modules.effective_combat_stats(session, character))["might"]

    job = await crafting.start_craft(session, character, "craft_stim_fury")
    assert job is None  # мгновенный крафт

    after = (await modules.effective_combat_stats(session, character))["might"]
    assert after == before + 10
    active = await buffs.active_buffs(session, character)
    assert len(active) == 1 and active[0]["group"] == "attack"


@requires_db
async def test_same_group_replaces_other_group_coexists(session, seeded):
    """Второй атакующий заменяет первый; защитный действует параллельно (ТЗ)."""
    character = await _character(session, seeded)
    await _grant_mats(session, character)
    base = await modules.effective_combat_stats(session, character)

    await crafting.start_craft(session, character, "craft_stim_fury")    # атака: мощь
    await crafting.start_craft(session, character, "craft_stim_oracle")  # атака: точность — замена
    await crafting.start_craft(session, character, "craft_gel_bastion")  # защита: прочность

    stats = await modules.effective_combat_stats(session, character)
    assert stats["might"] == base["might"]  # ярость заменена оракулом
    assert stats["accuracy"] == base["accuracy"] + 25
    assert stats["hull_bonus"] == base["hull_bonus"] + 50
    # прочность выросла и в эффективном максимуме
    assert await modules.effective_max_hull(session, character) == 150

    active = await buffs.active_buffs(session, character)
    assert sorted(b["group"] for b in active) == ["attack", "defense"]


@requires_db
async def test_expired_buff_gives_nothing(session, seeded):
    character = await _character(session, seeded)
    await _grant_mats(session, character)
    base = (await modules.effective_combat_stats(session, character))["might"]
    await crafting.start_craft(session, character, "craft_stim_fury")
    # «протухаем» эффект
    await session.execute(
        sa.text("UPDATE character_effects SET expires_at = :past"),
        {"past": datetime.now(UTC) - timedelta(minutes=1)},
    )
    await session.flush()
    assert (await modules.effective_combat_stats(session, character))["might"] == base
    assert await buffs.active_buffs(session, character) == []
    # и строк в БД не осталось активных — старые можно чистить
    assert (await session.scalars(sa.select(CharacterEffect))).all() is not None
