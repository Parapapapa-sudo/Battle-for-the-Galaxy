"""Адаптивная сложность: гибель ослабляет врагов, серия побед усиливает (ТЗ)."""
import random
import uuid

import sqlalchemy as sa

from app import adaptive, battles, characters
from app.models_game import Character, EnemyTemplate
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
    await session.flush()
    return character


@requires_db
async def test_death_weakens_enemies_and_resets_streak(session, seeded):
    character = await _character(session, seeded)
    character.adaptive_pct = -5.0
    character.kill_streak = 7
    await session.flush()

    await adaptive.on_player_death(session, character)
    assert character.adaptive_pct == -7.5
    assert character.kill_streak == 0

    # враг в новом бою слабее базового: статы × 0.925
    template = await session.scalar(
        sa.select(EnemyTemplate).where(EnemyTemplate.code == "pirate_scout")
    )
    assert template is not None
    base_hull = int((template.stats or {})["hull"])
    battle = await battles.start_battle(session, character, enemy_code="pirate_scout")
    assert battle.enemy_snapshot["max_hull"] == round(base_hull * 0.925)
    assert battle.enemy_snapshot["adaptive_scale"] == 0.925
    # урон врага в раундах — тоже масштабированный
    loadout = await battles._battle_loadout(session, battle)
    assert loadout.damage == max(1, round(int((template.stats or {})["damage"]) * 0.925))


@requires_db
async def test_kills_recover_then_empower(session, seeded):
    character = await _character(session, seeded)
    character.adaptive_pct = -5.0
    await session.flush()

    await adaptive.on_enemy_killed(session, character)  # 1 — без шага
    assert character.adaptive_pct == -5.0 and character.kill_streak == 1
    await adaptive.on_enemy_killed(session, character)  # 2 — восстановление
    assert character.adaptive_pct == -2.5
    await adaptive.on_enemy_killed(session, character)  # 3
    await adaptive.on_enemy_killed(session, character)  # 4 — до нуля
    assert character.adaptive_pct == 0
    for _ in range(5):  # 5..9 — усиление на 5-м
        await adaptive.on_enemy_killed(session, character)
    assert character.adaptive_pct == 2.5 and character.kill_streak == 9


@requires_db
async def test_loot_chance_scales_with_offset(session, seeded):
    """Шанс дропа события множится на (1 + offset/100): −20% режет, +20% усиливает."""
    from app import expeditions
    from app.models_game import ItemTemplate as IT

    character = await _character(session, seeded)
    # только ion_gas с ненулевым шансом — rng-дро не смещается другими предметами
    await session.execute(sa.text("UPDATE item_templates SET drop_weight = 0"))
    ion_gas = await session.scalar(sa.select(IT).where(IT.code == "ion_gas"))
    assert ion_gas is not None
    ion_gas.drop_weight = 90  # порог: offset −20 → 72, offset 0 → 90
    await session.flush()

    seed_high = next(
        s for s in range(200) if 72 <= random.Random(s).random() * 100 < 90
    )
    character.adaptive_pct = -20.0
    await session.flush()
    lines = await expeditions._roll_expedition_drop(session, character, random.Random(seed_high))
    assert not any("Ионный газ" in line for line in lines)  # 72 < бросок < 90 — мимо

    character.adaptive_pct = 0.0
    await session.flush()
    lines = await expeditions._roll_expedition_drop(session, character, random.Random(seed_high))
    assert any("Ионный газ" in line for line in lines)  # тот же бросок — уже попадание

    ion_gas.drop_weight = 0  # откат
    await session.flush()
