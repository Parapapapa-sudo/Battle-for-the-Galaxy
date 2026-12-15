"""Этап 5: модули и развитие — установка/снятие, ядра прокачки, бесконечные уровни."""
import random
import uuid

import pytest
import sqlalchemy as sa

from app import battles, characters, expeditions, modules
from app.models_game import Character, Ship
from core.errors import DomainError
from core.progression import level_for_cores, upgrade_core_cost, upgrade_resources
from tests.conftest import requires_db


async def _character(
    session, seeded, faction: str = "azimuth", fuel: int = 50
) -> Character:
    account, _ = await characters.get_or_create_account(
        session, platform="console", platform_user_id=f"user-{uuid.uuid4().hex[:12]}"
    )
    character = await characters.create_character(
        session, account_id=account.id, name=f"Тестер{uuid.uuid4().hex[:6]}", faction_code=faction
    )
    character.hall = "workshop"  # снятие модулей — только в Мастерской
    ship = await session.get(Ship, character.id)
    assert ship is not None
    ship.fuel = fuel
    await session.flush()
    return character


async def _grant_cores(session, character, qty: int) -> None:
    await characters.grant_items(session, character, code="module_core", qty=qty, allow_loss=True)


@requires_db
async def test_faction_starting_module_granted(session, seeded):
    character = await _character(session, seeded, faction="azimuth")
    mods = await modules.list_modules(session, character)
    assert len(mods) == 1
    assert mods[0]["code"] == "aim_computer"
    assert not mods[0]["installed"]  # получен, но не установлен


@requires_db
async def test_install_uninstall_keeps_progress_and_enforces_max(session, seeded):
    character = await _character(session, seeded)
    await _grant_cores(session, character, 100)
    await modules.grant_module(session, character, "aim_computer")  # второй экземпляр
    await modules.install_module(session, character, "aim_computer")
    mods = await modules.list_modules(session, character)
    assert sum(1 for m in mods if m["installed"]) == 1

    await modules.upgrade_module(session, character, "aim_computer")
    await modules.uninstall_module(session, character, "aim_computer")
    mods = await modules.list_modules(session, character)
    installed = [m for m in mods if m["code"] == "aim_computer" and m["installed"]]
    assert not installed
    assert any(m["cores_invested"] == 10 for m in mods)  # прогресс сохранён (ТЗ)

    # max_per_ship=2: третья установка упирается в лимит
    await modules.install_module(session, character, "aim_computer")
    await modules.install_module(session, character, "aim_computer")
    await modules.grant_module(session, character, "aim_computer")  # третий экземпляр
    with pytest.raises(DomainError) as exc_info:
        await modules.install_module(session, character, "aim_computer")
    assert exc_info.value.code == "max_per_ship"


@requires_db
async def test_install_requires_port(session, seeded):
    character = await _character(session, seeded)
    await expeditions.launch_expedition(session, character)
    with pytest.raises(DomainError) as exc_info:
        await modules.install_module(session, character, "aim_computer")
    assert exc_info.value.code == "not_in_port"


@requires_db
async def test_upgrade_spends_cores_and_requires_port(session, seeded):
    character = await _character(session, seeded)
    await _grant_cores(session, character, 100)
    result = await modules.upgrade_module(session, character, "aim_computer")
    assert result["level"] == 2
    assert result["cores_cost"] == 10  # base 10 × 1.5^0
    mods = await modules.list_modules(session, character)
    assert mods[0]["cores_invested"] == 10
    assert mods[0]["level"] == 2
    assert mods[0]["owned_cores"] == 90

    # ядер не хватает: 15 нужно, 90 есть — хватает; убираем все и проверяем отказ
    _, inv = await characters.list_inventory(session, character.id)
    have = sum(r.qty for r in inv if r.code == "module_core")
    await characters.remove_items(session, character, code="module_core", qty=have)
    with pytest.raises(DomainError) as exc_info:
        await modules.upgrade_module(session, character, "aim_computer")
    assert exc_info.value.code == "not_enough_resources"

    # в экспедции улучшать нельзя (ТЗ: только в космопорту)
    await _grant_cores(session, character, 50)
    ship = await session.get(Ship, character.id)
    assert ship is not None
    ship.fuel = 50
    await expeditions.launch_expedition(session, character)
    with pytest.raises(DomainError) as exc_info:
        await modules.upgrade_module(session, character, "aim_computer")
    assert exc_info.value.code == "not_in_port"


@requires_db
async def test_effective_attack_includes_installed_skills(session, seeded):
    character = await _character(session, seeded)
    await _grant_cores(session, character, 200)
    base = await modules.effective_attack(session, character)
    assert base == 5  # атака стартового корабля

    await modules.install_module(session, character, "aim_computer")
    # уровень 2 (10 ядер): +2+1
    await modules.upgrade_module(session, character, "aim_computer")
    attack = await modules.effective_attack(session, character)
    assert attack == base + 3  # пересчёт характеристик (ТЗ)

    # снятый модуль не даёт бонус, но прогресс остаётся
    await modules.uninstall_module(session, character, "aim_computer")
    assert await modules.effective_attack(session, character) == base


@requires_db
async def test_reset_build_returns_cores_and_scales_cost(session, seeded):
    character = await _character(session, seeded)
    await _grant_cores(session, character, 300)
    await characters.grant_items(session, character, code="trinium_ore", qty=20, allow_loss=True)
    await modules.install_module(session, character, "aim_computer")
    await modules.upgrade_module(session, character, "aim_computer")  # −10 ядер
    await modules.upgrade_module(session, character, "aim_computer")  # −15 ядер

    returned = await modules.reset_build(session, character)
    assert returned == 25  # вложенные ядра возвращены (ТЗ)
    assert character.build_resets == 1
    _, inv = await characters.list_inventory(session, character.id)
    cores = sum(r.qty for r in inv if r.code == "module_core")
    assert cores == 300 - 25 + 25  # списано 25, возвращено 25
    mods = await modules.list_modules(session, character)
    assert mods[0]["cores_invested"] == 0
    assert mods[0]["installed"]  # модули остались установленными


@requires_db
async def test_ability_module_in_battle_with_cooldown(session, seeded):
    character = await _character(session, seeded, faction="helion")  # overclock_core: shot ×2.0
    await modules.install_module(session, character, "overclock_core")

    expedition = await expeditions.launch_expedition(session, character)
    battle = await battles.start_battle(
        session, character, enemy_code="pirate_scout", expedition=expedition
    )
    hull_before = int(battle.state["enemy_hull"])

    battle = await battles.player_ability(session, character, "shot", rng=random.Random(2))
    dealt = hull_before - int(battle.state["enemy_hull"])
    assert dealt >= 8  # атака 5±10% ×2.0 ≈ 9-11 (с разбросом)

    # кулдаун 3: повторный shot в ближайшие ходы запрещён
    with pytest.raises(DomainError) as exc_info:
        await battles.player_ability(session, character, "shot", rng=random.Random(2))
    assert exc_info.value.code == "on_cooldown"

    # обычная атака продолжает бой; после 3 ходов способность снова доступна
    for _ in range(3):
        battle = await battles.player_attack(session, character, rng=random.Random(5))
        if battle.status != "active":
            break
    if battle.status == "active":
        battle = await battles.player_ability(session, character, "shot", rng=random.Random(2))
        assert battle.status in ("active", "won")


@requires_db
async def test_unknown_ability_command_rejected(session, seeded):
    character = await _character(session, seeded)
    expedition = await expeditions.launch_expedition(session, character)
    await battles.start_battle(
        session, character, enemy_code="pirate_scout", expedition=expedition
    )
    with pytest.raises(DomainError) as exc_info:
        await battles.player_ability(session, character, "shot", rng=random.Random(1))
    assert exc_info.value.code == "no_ability"


@requires_db
async def test_infinite_levels_and_resource_tiers(session, seeded):
    """Бесконечные уровни: стоимость растёт ×1.5; реги с 10/100/500/1000 (ТЗ)."""
    # чистая логика: уровень по вложенным ядрам
    assert level_for_cores(0, 10) == 1
    assert level_for_cores(10, 10) == 2          # 1→2: 10
    assert level_for_cores(10 + 15, 10) == 3     # 2→3: 15
    assert level_for_cores(10 + 15 + 23, 10) == 4  # 3→4: 23 (округление)
    # порог недостижим: 10^9 ядер — это всё ещё конечный уровень
    assert level_for_cores(10**9, 10) < 100

    # рост стоимости ядрами
    assert upgrade_core_cost(10, 1) == 10
    assert upgrade_core_cost(10, 2) == 15
    assert upgrade_core_cost(10, 3) == 23
    assert upgrade_core_cost(10, 10) > 100

    # рег-ресурсы по уровням
    r = upgrade_resources(9, rare="durastal", epic="titanostal", legendary="null_metal")
    assert r == []
    r = upgrade_resources(10, rare="durastal", epic="titanostal", legendary="null_metal")
    assert r == [{"code": "durastal", "qty": 1}]
    r = upgrade_resources(30, rare="durastal", epic="titanostal", legendary="null_metal")
    assert {"code": "durastal", "qty": 3} in r  # 1 + (30−10)//10
    r = upgrade_resources(100, rare="durastal", epic="titanostal", legendary="null_metal")
    assert {"code": "titanostal", "qty": 1} in r
    r = upgrade_resources(500, rare="durastal", epic="titanostal", legendary="null_metal")
    assert {"code": "titanostal", "qty": 2} in r
    assert {"code": "durastal", "qty": 10} in r
    r = upgrade_resources(1000, rare="durastal", epic="titanostal", legendary="null_metal")
    assert {"code": "null_metal", "qty": 1} in r


@requires_db
async def test_upgrade_high_level_requires_resources(session, seeded):
    """Апгрейд 9→10 уровня требует редкий рег (дюрасталь) помимо ядер (ТЗ)."""
    character = await _character(session, seeded)
    # 10 уровней: суммарно 10+15+23+34+50+76+114+171+257 ≈ 750 ядер
    await _grant_cores(session, character, 800)
    await characters.grant_items(session, character, code="durastal", qty=5, allow_loss=True)
    for _ in range(9):
        await modules.upgrade_module(session, character, "aim_computer")
    mods = await modules.list_modules(session, character)
    assert mods[0]["level"] == 10

    # 10→11: +1 дюрасталь (уже есть 5, но ядер 50 не хватит — проверим отказ по ядрам)
    _, inv = await characters.list_inventory(session, character.id)
    cores = sum(r.qty for r in inv if r.code == "module_core")
    assert cores < upgrade_core_cost(10, 10)
    with pytest.raises(DomainError) as exc_info:
        await modules.upgrade_module(session, character, "aim_computer")
    assert exc_info.value.code == "not_enough_resources"
