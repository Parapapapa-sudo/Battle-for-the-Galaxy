"""Боевые рейтинги (ТЗ): мощь, крит, точность/уклонение в бою; боевой потенциал."""
import random
import uuid

import sqlalchemy as sa

from app import battles, characters, modules
from app.models_game import Character, Ship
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
async def test_effective_stats_defaults_and_module_might(session, seeded):
    character = await _character(session, seeded)
    stats = await modules.effective_combat_stats(session, character)
    assert stats["might"] == 5  # база стартового корабля
    assert stats["crit_chance_pct"] == 20 and stats["crit_damage_pct"] == 20
    assert stats["accuracy"] == 0 and stats["evasion"] == 0

    # модуль с attack_bonus увеличивает мощь
    character.hall = "workshop"
    await modules.grant_module(session, character, "aim_computer")
    await modules.install_module(session, character, "aim_computer")
    stats = await modules.effective_combat_stats(session, character)
    assert stats["might"] == 5 + 2  # aim_computer: attack_bonus base 2


@requires_db
async def test_crit_always_when_chance_100(session, seeded):
    character = await _character(session, seeded)
    await session.execute(
        sa.text("UPDATE config_params SET value='100' WHERE key='combat.crit_chance_base'")
    )
    battle = await battles.start_battle(session, character, enemy_code="pirate_captain")
    assert battle.player_snapshot["crit_chance_pct"] == 100

    hull_before = int(battle.state["enemy_hull"])
    summary = await battles._player_attack_round(
        session, character, battle, await battles._battle_loadout(session, battle),
        random.Random(1), lang="ru",
    )
    assert "Критический удар" in summary
    assert int(battle.state["enemy_hull"]) < hull_before


@requires_db
async def test_player_misses_unhittable_enemy(session, seeded):
    """Уклонение врага выше точности: с полом 0% игрок промахивается всегда."""
    character = await _character(session, seeded)
    await session.execute(
        sa.text("UPDATE config_params SET value='0' WHERE key='combat.min_hit_pct'")
    )
    battle = await battles.start_battle(session, character, enemy_code="pirate_scout")
    battle.enemy_snapshot = {**battle.enemy_snapshot, "evasion": 1000}
    # loadout для раунда строится из шаблона: подменяем напрямую
    loadout = await battles._battle_loadout(session, battle)
    import dataclasses

    loadout = dataclasses.replace(loadout, evasion=1000)
    hull_before = int(battle.state["enemy_hull"])
    summary = await battles._player_attack_round(
        session, character, battle, loadout, random.Random(1), lang="ru"
    )
    assert "промах" in summary.lower()
    assert int(battle.state["enemy_hull"]) == hull_before  # урона нет
    await session.execute(
        sa.text("UPDATE config_params SET value='25' WHERE key='combat.min_hit_pct'")
    )


@requires_db
async def test_enemy_misses_evasive_player(session, seeded):
    """Уклонение игрока выше точности врага: с полом 0% враг промахивается всегда."""
    character = await _character(session, seeded)
    await session.execute(
        sa.text("UPDATE config_params SET value='0' WHERE key='combat.min_hit_pct'")
    )
    battle = await battles.start_battle(session, character, enemy_code="pirate_scout")
    battle.player_snapshot = {**battle.player_snapshot, "evasion": 1000}
    await session.flush()
    ship = await session.get(Ship, character.id)
    assert ship is not None
    hull_before = ship.current_hull
    loadout = await battles._battle_loadout(session, battle)
    summary = await battles._enemy_round(
        session, character, battle, loadout, random.Random(1), lang="ru"
    )
    assert "промахивается" in summary
    await session.refresh(ship)
    assert ship.current_hull == hull_before  # уклонился — урона нет
    await session.execute(
        sa.text("UPDATE config_params SET value='25' WHERE key='combat.min_hit_pct'")
    )


@requires_db
async def test_combat_potential_shown_and_positive(session, seeded):
    character = await _character(session, seeded)
    potential = await modules.character_combat_potential(session, character)
    # старт: прочность 100, мощь 5, крит 20/20 → √(100 × 5.2) ≈ 23
    assert potential == 23
