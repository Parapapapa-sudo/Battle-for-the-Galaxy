"""Use cases этапа 5: модули (способности/навыки) и развитие.

ТЗ-критерии:
- способности активные, навыки пассивные; полученный модуль сразу доступен к установке;
- снятый модуль возвращается в инвентарь без потери прогресса;
- допустимое число одинаковых модулей — настройка модуля (max_per_ship);
- прокачка — «модульными ядрами» (падают с PvE-противников) + рег-ресурсы с
  высоких уровней; только в космопорту; уровней бесконечно много;
- сброс сборки — за спец. предмет/ресурс, вложенные ядра возвращаются;
- характеристики корабля пересчитываются: база + модули (+ эффекты — позже).
"""
import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import stores
from app.models_game import Character, ModuleInstance, ModuleTemplate
from core.battle import (
    DEFAULT_CRIT_CHANCE_PCT,
    DEFAULT_CRIT_DAMAGE_PCT,
    combat_potential,
)
from core.errors import DomainError
from core.hull import max_hull
from core.progression import (
    level_for_cores,
    leveled_effect,
    reset_cost,
    upgrade_core_cost,
    upgrade_resources,
)


async def _upgrade_cfg(session: AsyncSession) -> tuple[int, int, str, str, str]:
    """(base_qty ядер, bonus_pct, редкий, эпический, легендарный ресурсы)."""
    base = int(await stores.get_param(session, "module.upgrade_base_qty", 10))
    pct = int(await stores.get_param(session, "module.bonus_pct_per_level", 2))
    rare = str(await stores.get_param(session, "module.rare_resource", "durastal"))
    epic = str(await stores.get_param(session, "module.epic_resource", "titanostal"))
    legendary = str(await stores.get_param(session, "module.legendary_resource", "null_metal"))
    return base, pct, rare, epic, legendary


def module_level(cores: int, base_qty: int) -> int:
    return level_for_cores(cores, base_qty)


async def grant_module(
    session: AsyncSession, character: Character, module_code: str
) -> ModuleInstance:
    template = await session.scalar(
        sa.select(ModuleTemplate).where(ModuleTemplate.code == module_code)
    )
    if template is None:
        raise DomainError("unknown_module", f"Неизвестный модуль: {module_code}")
    instance = ModuleInstance(character_id=character.id, template_id=template.id)
    session.add(instance)
    await session.flush()
    return instance


async def _instances(
    session: AsyncSession, character_id: uuid.UUID
) -> list[tuple[ModuleInstance, ModuleTemplate]]:
    rows = (
        await session.execute(
            sa.select(ModuleInstance, ModuleTemplate)
            .join(ModuleTemplate, ModuleTemplate.id == ModuleInstance.template_id)
            .where(ModuleInstance.character_id == character_id)
            .order_by(ModuleInstance.created_at)
        )
    ).all()
    return [(i, t) for i, t in rows]


async def _require_dock(session: AsyncSession, character: Character) -> None:
    from app.expeditions import get_ship

    ship = await get_ship(session, character.id)
    if ship.status != "dock":
        raise DomainError(
            "not_in_port",
            "Модули можно улучшать только в космопорту.",
            details={"status": ship.status},
        )


async def list_modules(session: AsyncSession, character: Character) -> list[dict[str, Any]]:
    base, pct, rare, epic, legendary = await _upgrade_cfg(session)
    from app.characters import item_name, list_inventory

    _, inv = await list_inventory(session, character.id)
    owned: dict[str, int] = {}
    for row in inv:
        owned[row.code] = owned.get(row.code, 0) + int(row.qty)
    result = []
    for instance, template in await _instances(session, character.id):
        level = module_level(int(instance.cores_invested), base)
        attack_bonus = _skill_attack_bonus(template, level, pct)
        next_cost = upgrade_core_cost(base, level)
        next_resources = upgrade_resources(level + 1, rare=rare, epic=epic, legendary=legendary)
        for m_res in next_resources:
            m_res["name"] = await item_name(session, str(m_res["code"]))
        scaled_ab = (
            await _scaled_ability(session, template, level)
            if template.kind == "ability"
            else None
        )
        result.append(
            {
                "code": template.code,
                "name": template.name,
                "kind": template.kind,
                "level": level,
                "max_level": None,  # уровней бесконечно много (ТЗ)
                "cores_invested": instance.cores_invested,
                "next_level_cores": next_cost,
                "next_level_resources": next_resources,
                "owned_cores": owned.get("module_core", 0),
                "can_upgrade": owned.get("module_core", 0) >= next_cost
                and all(owned.get(str(m["code"]), 0) >= int(m["qty"]) for m in next_resources),
                "installed": instance.installed_slot is not None,
                "slot": instance.installed_slot,
                "attack_bonus": attack_bonus,
                "ability": scaled_ab if scaled_ab else (template.params or {}).get("ability"),
            }
        )
    return result


def _skill_stat_bonus(template: ModuleTemplate, level: int, key: str, bonus_pct: int) -> int:
    bonus = (template.params or {}).get(key)
    if not bonus:
        return 0
    return leveled_effect(
        int(bonus.get("base", 0)), int(bonus.get("per_level", 0)), level, bonus_pct
    )


def _skill_attack_bonus(template: ModuleTemplate, level: int, bonus_pct: int = 2) -> int:
    return _skill_stat_bonus(template, level, "attack_bonus", bonus_pct)


# характеристика → ключ бонуса в params модуля (ТЗ: мощь, крит, точность, уклонение)
_STAT_BONUS_KEYS = {
    "might": "attack_bonus",
    "crit_chance_pct": "crit_chance_bonus",
    "crit_damage_pct": "crit_damage_bonus",
    "accuracy": "accuracy_bonus",
    "evasion": "evasion_bonus",
    "hull_bonus": "hull_bonus",
}


async def effective_combat_stats(
    session: AsyncSession, character: Character
) -> dict[str, int]:
    """Боевые характеристики: база корабля + бонусы установленных модулей (ТЗ)."""
    from app.expeditions import get_ship

    ship = await get_ship(session, character.id)
    from app.ships import ship_base_stats

    base = await ship_base_stats(session, ship)
    crit_chance_base = int(
        await stores.get_param(session, "combat.crit_chance_base", DEFAULT_CRIT_CHANCE_PCT)
    )
    crit_damage_base = int(
        await stores.get_param(session, "combat.crit_damage_base", DEFAULT_CRIT_DAMAGE_PCT)
    )
    stats = {
        "might": int(base["attack"]),
        "crit_chance_pct": crit_chance_base + int(base["crit_chance"]),
        "crit_damage_pct": crit_damage_base,
        "accuracy": int(base["accuracy"]),
        "evasion": int(base["evasion"]),
        "hull_bonus": 0,
    }
    base_qty, pct, _rare, _epic, _legendary = await _upgrade_cfg(session)
    for instance, mod_template in await _instances(session, character.id):
        if instance.installed_slot is None:
            continue
        level = module_level(int(instance.cores_invested), base_qty)
        for stat, param_key in _STAT_BONUS_KEYS.items():
            stats[stat] += _skill_stat_bonus(mod_template, level, param_key, pct)
    # временные бонусы из расходников (ТЗ): 1 атакующий + 1 защитный
    from app.buffs import buff_stats

    for stat, value in (await buff_stats(session, character)).items():
        if stat in stats:
            stats[stat] += value
    return stats


async def effective_max_hull(session: AsyncSession, character: Character) -> int:
    """Макс. прочность: база корпуса + модули (hull_bonus).

    Поломки максимум не снижают (ТЗ) — они ограничивают потолок «Залатать»
    (core.hull.patch_ceiling) и снимаются ремкомплектами."""
    from app.expeditions import get_ship

    ship = await get_ship(session, character.id)
    stats = await effective_combat_stats(session, character)
    from app.ships import ship_base_stats

    return max_hull((await ship_base_stats(session, ship))["max_hull"] + stats["hull_bonus"])


async def character_combat_potential(session: AsyncSession, character: Character) -> int:
    """Боевой потенциал (ТЗ): √(эфф. прочность × средний урон за ход)."""
    stats = await effective_combat_stats(session, character)
    cap = await effective_max_hull(session, character)
    return combat_potential(
        cap, stats["might"], stats["crit_chance_pct"], stats["crit_damage_pct"]
    )


def _skill_luck_bonus(template: ModuleTemplate, level: int, bonus_pct: int) -> int:
    bonus = (template.params or {}).get("luck_bonus")
    if not bonus:
        return 0
    return leveled_effect(
        int(bonus.get("base", 0)), int(bonus.get("per_level", 0)), level, bonus_pct
    )


async def luck_from_modules(session: AsyncSession, character: Character) -> int:
    """Суммарный бонус удачи установленных модулей-навыков (ТЗ: источник удачи)."""
    base, pct, _rare, _epic, _legendary = await _upgrade_cfg(session)
    total = 0
    for instance, template in await _instances(session, character.id):
        if instance.installed_slot is None:
            continue
        total += _skill_luck_bonus(
            template, module_level(int(instance.cores_invested), base), pct
        )
    return total


async def install_module(session: AsyncSession, character: Character, module_code: str) -> None:
    await _require_dock(session, character)
    rows = await _instances(session, character.id)
    target: tuple[ModuleInstance, ModuleTemplate] | None = next(
        ((i, t) for i, t in rows if t.code == module_code and i.installed_slot is None), None
    )
    if target is None:
        raise DomainError("no_module", f"Нет свободного модуля «{module_code}» в инвентаре.")
    instance, template = target
    installed_same = sum(1 for i, t in rows if t.code == module_code and i.installed_slot is not None)
    if installed_same >= template.max_per_ship:
        raise DomainError(
            "max_per_ship", f"Лимит модулей «{module_code}» на корабле: {template.max_per_ship}."
        )
    used_slots = [i.installed_slot for i, _ in rows if i.installed_slot is not None]
    instance.installed_slot = (max(used_slots) + 1) if used_slots else 1
    await session.flush()


async def uninstall_module(session: AsyncSession, character: Character, module_code: str) -> None:
    # снятие модулей — только в Мастерской (ТЗ заказчика)
    from app.crafting import _require_workshop

    await _require_workshop(session, character)

    await _require_dock(session, character)
    rows = await _instances(session, character.id)
    target = next(
        ((i, t) for i, t in rows if t.code == module_code and i.installed_slot is not None), None
    )
    if target is None:
        raise DomainError("no_module", f"Модуль «{module_code}» не установлен.")
    target[0].installed_slot = None  # прогресс сохраняется (ТЗ)
    # снятие hull-модуля может опустить максимум ниже текущей прочности — клампим
    from app.expeditions import get_ship

    ship = await get_ship(session, character.id)
    cap = await effective_max_hull(session, character)
    ship.current_hull = min(ship.current_hull, cap)
    await session.flush()


async def upgrade_module(session: AsyncSession, character: Character, module_code: str) -> dict[str, Any]:
    """Апгрейд модуля на +1 уровень: модульные ядра + рег-ресурсы (ТЗ).

    Стоимость ядер растёт ×1.5 за уровень; с 10 уровня добавляются редкие,
    с 100 — эпические, с 500 — большими партиями, с 1000 — легендарные рег-ресурсы.
    """
    await _require_dock(session, character)
    base, _pct, rare, epic, legendary = await _upgrade_cfg(session)
    rows = await _instances(session, character.id)
    target = next((i for i, t in rows if t.code == module_code), None)
    if target is None:
        raise DomainError("no_module", f"Модуля «{module_code}» у вас нет.")
    instance = target
    level = module_level(int(instance.cores_invested), base)
    core_cost = upgrade_core_cost(base, level)
    res_cost = upgrade_resources(level + 1, rare=rare, epic=epic, legendary=legendary)

    from app.characters import list_inventory, remove_items

    _, inv = await list_inventory(session, character.id)
    owned: dict[str, int] = {}
    for row in inv:
        owned[row.code] = owned.get(row.code, 0) + int(row.qty)
    missing = []
    if owned.get("module_core", 0) < core_cost:
        missing.append(f"модульных ядер не хватает {core_cost - owned.get('module_core', 0)}")
    for mat in res_cost:
        lack = int(mat["qty"]) - owned.get(str(mat["code"]), 0)
        if lack > 0:
            missing.append(f"{mat['code']} не хватает {lack}")
    if missing:
        raise DomainError("not_enough_resources", "Не хватает материалов: " + ", ".join(missing))

    removed_cores = await remove_items(session, character, code="module_core", qty=core_cost)
    if removed_cores < core_cost:
        raise DomainError("not_enough_resources", "Не хватает модульных ядер.")
    for mat in res_cost:
        await remove_items(session, character, code=str(mat["code"]), qty=int(mat["qty"]))
    instance.cores_invested = int(instance.cores_invested) + core_cost
    from app.quests import track

    await track(session, character, "module_upgraded")
    await session.flush()
    return {
        "level": module_level(int(instance.cores_invested), base),
        "cores_cost": core_cost,
        "resources": res_cost,
    }


async def reset_build(session: AsyncSession, character: Character) -> int:
    """Полный сброс прокачки модулей (ТЗ): вложенные ядра возвращаются (не теряются),
    оплата спец. ресурсом по формуле повторных сбросов из config."""
    await _require_dock(session, character)
    from app.characters import grant_items, remove_items

    item = str(await stores.get_param(session, "progression.reset_item", "trinium_ore"))
    base_qty = int(await stores.get_param(session, "progression.reset_base_qty", 5))
    formula = str(await stores.get_param(session, "progression.reset_formula", "linear"))
    cost = reset_cost(base_qty, character.build_resets, formula=formula)

    removed = await remove_items(session, character, code=item, qty=cost)
    if removed < cost:
        raise DomainError(
            "not_enough_resources", f"Сброс сборки требует {cost}× {item}."
        )
    returned = 0
    for instance, _ in await _instances(session, character.id):
        returned += int(instance.cores_invested)
        instance.cores_invested = 0
    if returned:
        await grant_items(session, character, code="module_core", qty=returned, allow_loss=True)
    character.build_resets += 1
    await session.flush()
    return returned


async def effective_attack(session: AsyncSession, character: Character) -> int:
    """Мощь (базовый урон) — частный случай effective_combat_stats (ТЗ)."""
    return (await effective_combat_stats(session, character))["might"]


async def _scaled_ability(
    session: AsyncSession, template: Any, level: int
) -> dict[str, Any]:
    """Параметры способности модуля с учётом уровня (уровень 1 — как в шаблоне).

    Рост: +scale_pct% к множителю урона и лечению за каждый уровень выше первого.
    Раньше параметры брались из шаблона без уровня — прокачка активного модуля
    не усиливала способность (поймано симуляцией игрока).
    """
    from app import stores

    scale_pct = float(await stores.get_param(session, "ability.scale_pct_per_level", 8))
    factor = 1 + (scale_pct / 100.0) * max(0, level - 1)
    ability = dict((template.params or {}).get("ability") or {})
    if not ability:
        return {}
    ability = dict(ability)
    if "damage_mult" in ability:
        ability["damage_mult"] = round(float(ability["damage_mult"]) * factor, 3)
    if "heal_pct" in ability:
        ability["heal_pct"] = int(round(float(ability["heal_pct"]) * factor))
    ability["level"] = level
    return ability


async def installed_abilities(session: AsyncSession, character: Character) -> list[dict[str, Any]]:
    """Активные способности установленных модулей с учётом их уровня (для боя)."""
    base_qty, *_ = await _upgrade_cfg(session)
    abilities = []
    for instance, template in await _instances(session, character.id):
        if instance.installed_slot is None or template.kind != "ability":
            continue
        level = module_level(int(instance.cores_invested), base_qty)
        ability = await _scaled_ability(session, template, level)
        if ability:
            ability["module_code"] = template.code
            abilities.append(ability)
    return abilities


async def ability_for_cmd(
    session: AsyncSession, character: Character, combat_cmd: str
) -> dict[str, Any] | None:
    for ability in await installed_abilities(session, character):
        if ability.get("combat_cmd") == combat_cmd:
            return ability
    return None


# подписи бонусов навыков для игрока (рецепты/магазин — характеристики до владения)
_SKILL_LABELS = {
    "attack_bonus": "Мощь",
    "luck_bonus": "Удача",
    "crit_chance_bonus": "Шанс крита",
    "crit_damage_bonus": "Урон крита",
    "accuracy_bonus": "Точность",
    "evasion_bonus": "Уклонение",
    "hull_bonus": "Прочность",
}


def ability_effect_label(ability: dict[str, Any]) -> str:
    """Строка вида «Урон ×2.24 ...» или «Лечит N%» для масштабированной способности."""
    if ability.get("heal_pct"):
        return f"Лечит {ability['heal_pct']}% прочности (кд {ability.get('cooldown', '?')} х.)"
    mult = ability.get("damage_mult", 1)
    return (
        f"Урон ×{mult} «{ability.get('name', 'способность')}» "
        f"(кд {ability.get('cooldown', '?')} х.)"
    )


def module_effect_text(template: dict[str, Any]) -> str:
    """Человекочитаемый эффект модуля: «Мощь +2 (+1/ур)». Для витрин и рецептов."""
    params = template.get("params") or {}
    ability = params.get("ability")
    if ability:
        if ability.get("heal_pct"):
            return f"Лечит {ability['heal_pct']}% прочности (кд {ability.get('cooldown', '?')} х.)"
        return (
            f"Урон ×{ability.get('damage_mult', 1)} «{ability.get('name', 'способность')}» "
            f"(кд {ability.get('cooldown', '?')} х.)"
        )
    parts = []
    for key, label in _SKILL_LABELS.items():
        spec = params.get(key)
        if not spec:
            continue
        base, per = int(spec.get("base", 0)), int(spec.get("per_level", 0))
        text = f"{label} +{base}"
        if per:
            text += f" (+{per}/ур)"
        parts.append(text)
    return "; ".join(parts) if parts else "Пассивный эффект (без параметров)"
