"""Use cases этапа 4: пошаговой бой.

ТЗ-критерии:
- базовый порядок: игрок, затем противник; эффекты могут менять порядок (этап 5+);
- при бездействии игрока ход противника НЕ исполняется автоматически (нет таймеров в бою);
- игрок не может пропустить ход добровольно (нет команды «пропустить»);
- в бою нельзя менять модули (смена только вне боя — проверка на этапе 5);
- игрок видит текущую прочность/эффекты противника, но не скрытые параметры;
- расходники за ход: лимит из config; ремкомплект лечит не в бою, а текущую прочность — нанопластырь;
- отступление: одна попытка; успех = противник исчезает, наград нет, возможны повреждение/поломка;
- опыт за противника только за победу; награды начисляются атомарно с победой;
- поражение = автовозврат + потеря доли добычи (переиспользуем логику поражения экспедиции).
"""
import random
import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import characters, expeditions, stores
from app.locale import t
from app.models_game import (
    Battle,
    BattleTurn,
    Character,
    EnemyAbility,
    EnemyTemplate,
    Expedition,
    Faction,
    ItemTemplate,
    LootEntry,
    ShipTemplate,
)
from core.battle import (
    EnemyLoadout,
    apply_incoming_modifiers,
    crit_multiplier,
    enemy_choose_action,
    hp_bar,
    roll_crit,
    roll_damage,
    roll_hit,
    roll_loot,
    roll_retreat,
    scaled_enemy_stats,
)
from core.errors import DomainError


async def get_active_battle(session: AsyncSession, character_id: uuid.UUID) -> Battle | None:
    return await session.scalar(
        sa.select(Battle).where(Battle.character_id == character_id, Battle.status == "active")
    )


async def battle_image_pack(session: AsyncSession, battle: Battle) -> str:
    """Пак картинок боя: enemies/<код врага>, если папка непуста, иначе общий battle.

    Паки пополняются файлами в assets/images/enemies/<код>/ (ТЗ: свои картинки
    у каждого противника)."""
    from app.images import list_pack_files

    template = await session.get(EnemyTemplate, battle.enemy_template_id)
    if template is not None:
        pack = f"enemies/{template.code}"
        if list_pack_files(pack):
            return pack
    return "battle"


async def _load_enemy(session: AsyncSession, enemy_code: str) -> EnemyTemplate:
    template = await session.scalar(
        sa.select(EnemyTemplate).where(
            EnemyTemplate.code == enemy_code, EnemyTemplate.status == "published"
        )
    )
    if template is None:
        raise DomainError("unknown_enemy", f"Неизвестный противник: {enemy_code}")
    return template


async def _loadout(session: AsyncSession, template: EnemyTemplate) -> EnemyLoadout:
    stats = template.stats or {}
    abilities: list[dict[str, Any]] = []
    for code in template.abilities or []:
        ability = await session.scalar(
            sa.select(EnemyAbility).where(EnemyAbility.code == code)
        )
        if ability is not None:
            abilities.append({"code": ability.code, "name": ability.name, **ability.params})
    return EnemyLoadout(
        code=template.code,
        name=template.name,
        category=template.category,
        hull=int(stats.get("hull", 10)),
        damage=int(stats.get("damage", 5)),
        xp=int(stats.get("xp", 0)),
        abilities=abilities,
        passives=dict(template.passives or {}),
        weaknesses=dict(template.weaknesses or {}),
        accuracy=int(stats.get("accuracy", 0)),
        evasion=int(stats.get("evasion", 0)),
        crit_chance_pct=int(stats.get("crit_chance", 20)),
        crit_damage_pct=int(stats.get("crit_damage", 20)),
    )


async def start_battle(
    session: AsyncSession,
    character: Character,
    *,
    enemy_code: str,
    expedition: Expedition | None = None,
    scale_to_player: bool = True,
    boss: bool = False,
) -> Battle:
    if await get_active_battle(session, character.id) is not None:
        raise DomainError("battle_active", "Бой уже идёт.")
    template = await _load_enemy(session, enemy_code)
    loadout = await _loadout(session, template)
    # подгонка под боевой потенциал игрока (ТЗ): целевой БП = БП игрока × фактор тира;
    # шаблон задаёт пропорцию прочность/урон, потенциал — размер
    from app import adaptive
    from app.modules import character_combat_potential

    potential_scale = 1.0
    # scale_to_player=False — боссы фракций: HP глобальный, считается от фракции.
    if scale_to_player and int(await stores.get_param(session, "enemy.scale_enabled", 1)):
        tier_defaults = {"normal": 80, "dangerous": 100, "elite": 125, "boss": 150}
        tier_pct = int(
            await stores.get_param(
                session,
                f"enemy.tier_factor_{loadout.category}",
                tier_defaults.get(loadout.category, 100),
            )
        )
        target_bp = await character_combat_potential(session, character) * tier_pct / 100
        hull, damage, potential_scale = scaled_enemy_stats(
            loadout.hull,
            loadout.damage,
            target_bp,
            loadout.crit_chance_pct,
            loadout.crit_damage_pct,
        )
        import dataclasses

        loadout = dataclasses.replace(
            loadout,
            hull=hull,
            damage=damage,
            xp=max(0, round(loadout.xp * potential_scale)),
        )
    # адаптивная сложность (ТЗ): статы врага масштабируются смещением игрока;
    # множители фиксируются в снапшоте — бой не меняется при сдвиге сложности
    scale = await adaptive.stat_multiplier(session, character)
    loadout = _scaled_loadout(loadout, scale)

    ship = await expeditions.get_ship(session, character.id)
    ship_template = await session.get(ShipTemplate, ship.template_id)
    assert ship_template is not None

    from app.modules import effective_combat_stats

    combat_stats = await effective_combat_stats(session, character)
    battle = Battle(
        character_id=character.id,
        expedition_id=expedition.id if expedition else None,
        enemy_template_id=template.id,
        enemy_snapshot={
            "code": loadout.code,
            "name": loadout.name,
            "category": loadout.category,
            "max_hull": loadout.hull,
            "passives": loadout.passives,
            "weaknesses": loadout.weaknesses,
            "reputation": dict(template.reputation or {}),
            "adaptive_scale": scale,
            "potential_scale": potential_scale,
            "damage": loadout.damage,
            "accuracy": loadout.accuracy,
            "evasion": loadout.evasion,
            "crit_chance_pct": loadout.crit_chance_pct,
            "crit_damage_pct": loadout.crit_damage_pct,
            "boss": boss,
        },
        player_snapshot={
            "attack": combat_stats["might"],  # мощь — базовый урон (ТЗ)
            "crit_chance_pct": combat_stats["crit_chance_pct"],
            "crit_damage_pct": combat_stats["crit_damage_pct"],
            "accuracy": combat_stats["accuracy"],
            "evasion": combat_stats["evasion"],
        },
        state={
            "enemy_hull": loadout.hull,
            "turn_no": 1,
            "cooldowns": {},
            "consumables_used_turn": 0,
        },
        status="active",
    )
    session.add(battle)
    ship.status = "battle"
    if boss:
        battle.state["boss_max_rounds"] = int(
            await stores.get_param(session, "boss.max_rounds", 10)
        )
    await session.flush()
    return battle


# --- раунд ---------------------------------------------------------------------


async def _write_turn(
    session: AsyncSession,
    battle: Battle,
    *,
    actor: str,
    action: dict[str, Any],
    summary: str,
    log: list[str],
) -> None:
    session.add(
        BattleTurn(
            battle_id=battle.id,
            turn_no=int(battle.state.get("turn_no", 1)),
            actor=actor,
            action=action,
            summary=summary,
            log=log,
        )
    )


async def _enemy_round(
    session: AsyncSession,
    character: Character,
    battle: Battle,
    loadout: EnemyLoadout,
    rng: random.Random,
    *,
    lang: str = "ru",
) -> str:
    """Ход противника; возвращает краткий итог."""
    state = battle.state
    turn_no = int(state.get("turn_no", 1))
    cooldowns: dict[str, int] = dict(state.get("cooldowns", {}))
    action = enemy_choose_action(loadout, cooldowns, turn_no, rng)

    ship = await expeditions.get_ship(session, character.id)
    min_hit = int(await stores.get_param(session, "combat.min_hit_pct", 25))
    player_evasion = int(battle.player_snapshot.get("evasion", 0))
    # уклонение игрока против точности врага (ТЗ)
    if not roll_hit(loadout.accuracy, player_evasion, rng, min_hit_pct=min_hit):
        summary = t("sum_enemy_miss", lang, name=loadout.name)
        await _write_turn(
            session, battle, actor="enemy", action={**action, "miss": True},
            summary=summary, log=["промах: уклонение игрока"],
        )
        return summary

    spread = int(await stores.get_param(session, "combat.damage_spread_pct", 10))
    base = roll_damage(loadout.damage, rng, spread_pct=spread)
    crit = roll_crit(loadout.crit_chance_pct, rng)
    crit_mult = crit_multiplier(loadout.crit_damage_pct) if crit else 1.0
    damage = max(1, round(base * float(action.get("damage_mult", 1.0)) * crit_mult))

    ship.current_hull = max(0, ship.current_hull - damage)

    if action["kind"] == "ability" and int(action.get("cooldown", 0)) > 0:
        cooldowns[action["code"]] = turn_no + int(action["cooldown"])
    state["cooldowns"] = cooldowns

    if action["kind"] == "ability":
        summary = t(
            "sum_enemy_ability", lang, name=loadout.name, ability=action.get("name", ""), damage=damage
        )
    elif crit:
        summary = t("sum_enemy_crit", lang, name=loadout.name, damage=damage)
    else:
        summary = t("sum_enemy_attack", lang, name=loadout.name, damage=damage)
    await _write_turn(
        session, battle, actor="enemy", action=action, summary=summary,
        log=[f"базовый урон {base}", f"множитель {action.get('damage_mult', 1.0)}",
             f"крит: {crit}", f"итог {damage}"],
    )
    return summary


async def _finish_boss(
    session: AsyncSession,
    character: Character,
    battle: Battle,
    rng: random.Random,
    *,
    killed: bool = False,
    defeated: bool = False,
) -> str:
    """Завершение боя с боссом фракции: вклад = нанесённый урон, без штрафов
    (без поломок, потерь и адаптивных сдвигов — босс это гонка урона)."""
    snap = battle.enemy_snapshot
    damage = max(0, int(snap.get("max_hull", 0)) - int(battle.state.get("enemy_hull", 0)))
    battle.status = "won" if killed else ("lost" if defeated else "timeout")
    ship = await expeditions.get_ship(session, character.id)
    ship.status = "expedition" if battle.expedition_id else "dock"
    if defeated:
        ship.current_hull = max(1, ship.current_hull)  # без поломок и потерь добычи

    from app import neutral_boss

    result = await neutral_boss.record_damage(
        session, character, damage, killed=killed,
        rounds=int(battle.state.get("turn_no", 0)),
    )
    killed = killed or bool(result.get("killed"))
    battle.status = "won" if killed else battle.status
    if killed:
        head = "💀 БОСС ПОВЕРЖЕН! Фракция празднует победу!"
    elif defeated:
        head = "💀 Корабль выведен из боя — ремонт не требуется, вклад засчитан."
    else:
        head = "⏱ Лимит раундов исчерпан — время вышло, вклад зафиксирован."
    summary = (
        f"{head}\nВаш урон за бой: {damage:,} · боссу осталось "
        f"{result['hp_left']:,} / {result['hp_total']:,} HP."
    )
    if result.get("reward_lines"):
        summary += "\n" + "\n".join(result["reward_lines"])
    battle.state["outcome_message"] = summary
    await _write_turn(
        session, battle, actor="player",
        action={"kind": "boss_end", "killed": killed, "damage": damage},
        summary=summary, log=["вклад в босса фракции зафиксирован"],
    )
    await session.flush()
    return summary


async def _finish_win(
    session: AsyncSession,
    character: Character,
    battle: Battle,
    loadout: EnemyLoadout,
    rng: random.Random,
) -> str:
    """Победа (ТЗ): награды атомарно, опыт только за победу."""
    if battle.enemy_snapshot.get("boss"):
        return await _finish_boss(session, character, battle, rng, killed=True)
    lang = character.lang
    battle.status = "won"
    ship = await expeditions.get_ship(session, character.id)
    ship.status = "expedition" if battle.expedition_id else "dock"

    from app import adaptive, mutators
    from app import luck as luck_app
    from app import perks as perks_app

    await adaptive.on_enemy_killed(session, character)
    _mut = await mutators.active(session)
    loot_mult = (
        await adaptive.loot_multiplier(session, character)
        * await luck_app.loot_factor(session, character)
        * perks_app.loot_mult_bonus(character)
    )

    from app import war as war_app

    buff_pct = 0.0
    if character.faction_id is not None:
        buff_pct = await war_app.active_buff_pct(session, character.faction_id)

    template = await session.get(EnemyTemplate, battle.enemy_template_id)
    faction_code: str | None = None
    if template is not None and template.faction_id is not None:
        faction = await session.get(Faction, template.faction_id)
        faction_code = faction.code if faction is not None else None

    from app.quests import track

    await track(session, character, "battle_won", {"enemy": loadout.code, "faction": faction_code, "category": loadout.category})

    gained_map: dict[str, tuple[str, int]] = {}  # имя -> (иконка, суммарное количество)

    def add_drop(icon: str, name: str, qty: int) -> None:
        # один предмет — одна строка: дроп из разных источников суммируется (ТЗ)
        prev_icon, prev_qty = gained_map.get(name, (icon, 0))
        gained_map[name] = (prev_icon, prev_qty + qty)

    if template is not None and template.loot_table_id is not None:
        rows = (
            await session.execute(
                sa.select(LootEntry.qty_min, LootEntry.qty_max, LootEntry.weight, LootEntry.chance,
                          ItemTemplate.code)
                .join(ItemTemplate, ItemTemplate.id == LootEntry.item_template_id)
                .where(LootEntry.table_id == template.loot_table_id)
            )
        ).all()
        entries = [
            {"qty_min": r.qty_min, "qty_max": r.qty_max, "weight": r.weight,
             "chance": min(1.0, float(r.chance) * loot_mult), "code": r.code}
            for r in rows
        ]
        for grant in roll_loot(entries, rng):
            given = await characters.grant_items(
                session, character, code=grant["code"], qty=grant["qty"], allow_loss=True
            )
            loot_tpl = await session.scalar(
                sa.select(ItemTemplate).where(ItemTemplate.code == grant["code"])
            )
            loot_name = loot_tpl.name if loot_tpl else grant["code"]
            add_drop("📦", loot_name, given)

    # модульные ядра (ТЗ заказчика): 1-3 базово + 1-2 за каждые 50 боевого
    # потенциала противника (потенциал после адаптивного масштабирования)
    from core.battle import combat_potential

    bp = combat_potential(
        loadout.hull, loadout.damage, loadout.crit_chance_pct, loadout.crit_damage_pct
    )
    core_qty = rng.randint(1, 3) + sum(rng.randint(1, 2) for _ in range(bp // 50))
    if buff_pct > 0:
        core_qty = max(1, int(round(core_qty * (1 + buff_pct / 100))))
    add_drop("🔧", "Модульное ядро", core_qty)
    await characters.grant_items(
        session, character, code="module_core", qty=core_qty, allow_loss=True
    )
    # награда за победу (ТЗ): PvP — трофей с кошелька соперника; PvE — кванты,
    # с шансом 1% — 1-3 Эона вместо них
    from app import economy, stores

    pvp_battle = bool(battle.enemy_snapshot.get("pvp"))
    arena_bot_battle = bool(battle.state.get("arena_bot"))
    if pvp_battle:
        from app import pvp as pvp_app

        trophy, opponent_name = await pvp_app.trophy_quant(session, character, battle)
        money_line = f"🏴‍☠️ +{trophy} квантов (трофей за перехват «{opponent_name}»)"
        defender = await pvp_app.defender_of(session, battle)
        await pvp_app.apply_rating(session, character, defender)
        if defender is not None:
            await stores.add_outbox(
                session,
                character_id=defender.id,
                text=(
                    f"⚔ Капитан {character.name} перехватил ваш корабль и победил. "
                    "Ваши ресурсы в безопасности — но рейтинг капитана снижен."
                ),
            )
            from app import achievements

            await achievements.check(session, defender, "pvp_won")
        from app.quests import track

        await track(session, character, "pvp_won")
    elif not arena_bot_battle and rng.random() * 100 < int(
        await stores.get_param(session, "combat.eon_reward_chance_pct", 1)
    ):
        eon_min = int(await stores.get_param(session, "combat.eon_reward_min", 1))
        eon_max = int(await stores.get_param(session, "combat.eon_reward_max", 3))
        eons = rng.randint(min(eon_min, eon_max), max(eon_min, eon_max))
        await economy.credit(
            session, character, economy.EON, eons, reason="battle_victory_eon"
        )
        money_line = f"💎 +{eons} Эонов"
    else:
        q_min = int(await stores.get_param(session, "combat.victory_quant_min", 15))
        q_max = int(await stores.get_param(session, "combat.victory_quant_max", 25))
        quant_reward = rng.randint(min(q_min, q_max), max(q_min, q_max))
        if buff_pct > 0:
            quant_reward = max(1, int(round(quant_reward * (1 + buff_pct / 100))))
        quant_reward = max(1, int(round(quant_reward * mutators.mult(_mut, "battle_quant_mult"))))
        from app import cosmic_threat

        quant_reward = max(1, int(round(quant_reward * await cosmic_threat.threat_debuff_mult(session, character, "quant"))))
        await economy.credit(
            session, character, economy.QUANT, quant_reward, reason="battle_victory"
        )
        money_line = f"🪙 +{quant_reward} квантов"
    # боевой дроп предметов: % каждого предмета настраивается в редакторе предметов
    for item_tpl in (
        await session.scalars(
            sa.select(ItemTemplate)
            .where(ItemTemplate.battle_drop_weight > 0)
            .order_by(ItemTemplate.code)
        )
    ).all():
        if rng.random() * 100 >= item_tpl.battle_drop_weight * loot_mult:
            continue
        qty = rng.randint(item_tpl.drop_qty_min, max(item_tpl.drop_qty_min, item_tpl.drop_qty_max))
        given = await characters.grant_items(
            session, character, code=item_tpl.code, qty=qty, allow_loss=True
        )
        if given > 0:
            add_drop("📦", item_tpl.name, given)
    gained = [f"{icon} {qty}× {name}" for name, (icon, qty) in gained_map.items()]
    # репутация за убийство врага: прибавка одним фракциям, минус другим (ТЗ)
    from app import reputation as reputation_app

    rep_lines = await reputation_app.apply_deltas(
        session, character, battle.enemy_snapshot.get("reputation") or {}, lang
    )
    if pvp_battle:
        # PvP-победа (ТЗ): минус репутация у фракции соперника, плюс у своей
        rep_deltas: dict[str, int] = {}
        own = (
            await session.get(Faction, character.faction_id)
            if character.faction_id
            else None
        )
        enemy_faction = battle.enemy_snapshot.get("faction")
        if enemy_faction and (own is None or str(enemy_faction) != own.code):
            rep_deltas[str(enemy_faction)] = int(
                await stores.get_param(session, "pvp.win_rep_enemy", -100)
            )
        if own is not None:
            rep_deltas[own.code] = int(
                await stores.get_param(session, "pvp.win_rep_own", 50)
            )
        if rep_deltas:
            rep_lines.extend(
                await reputation_app.apply_deltas(session, character, rep_deltas, lang)
            )
    rewards = (
        [money_line]
        + gained
        + [f"⭐ {line}" for line in rep_lines]
    )
    ship_inv, inv_rows = await characters.list_inventory(session, character.id)
    free = (ship_inv.size_limit or 0) - len(inv_rows)
    final_message = "\n\n".join(
        [
            t("victory_title", lang),
            t("victory_reward", lang, list="\n".join(rewards)),
            t("victory_space", lang, free=max(0, free), size=ship_inv.size_limit or 0),
        ]
    )
    battle.state["outcome_message"] = final_message
    loot = t("sum_victory_loot", lang, list=", ".join(gained)) if gained else ""
    summary = t("sum_victory", lang, xp=loadout.xp, loot=loot)
    # цикл войны фракций: очки за победу над силами противника (PvE)
    if not pvp_battle:
        await war_app.on_battle_won(
            session,
            character,
            enemy_faction=faction_code,
            enemy_code=loadout.code,
            category=loadout.category,
        )
        if battle.state.get("war_pve"):
            # неделя фронта (0100): победа над патрулем противника из пары
            from app import front_war

            await front_war.on_pve_victory(session, character)
    else:
        # неделя фронта (0100): PvP-победа (симуляционный перехват) — вклад
        from app import front_war

        await front_war.on_pvp_victory(session, character)
    await _write_turn(
        session, battle, actor="player", action={"kind": "victory"},
        summary=summary, log=["награды начислены атомарно с победой"],
    )
    from app import story as story_app

    await story_app.on_battle_end(session, character)
    from app import arena_bot as arena_bot_app

    await arena_bot_app.on_battle_finish(session, character, battle, won=True)
    await session.flush()
    return summary


async def _finish_loss(
    session: AsyncSession,
    character: Character,
    battle: Battle,
    rng: random.Random,
) -> str:
    """Поражение (ТЗ): автовозврат, поломки, потеря доли добычи экспедиции."""
    if battle.enemy_snapshot.get("boss"):
        return await _finish_boss(session, character, battle, rng, defeated=True)
    lang = character.lang
    battle.status = "lost"
    from app import adaptive

    await adaptive.on_player_death(session, character)  # адаптивная сложность (ТЗ)
    # PvP: защитник отбился — он победил в рейтинге; уведомляем (ТЗ)
    if battle.enemy_snapshot.get("pvp"):
        from app import pvp as pvp_app

        defender = await pvp_app.defender_of(session, battle)
        if defender is not None:
            await pvp_app.apply_rating(session, defender, character)
            await stores.add_outbox(
                session,
                character_id=defender.id,
                text=(
                    f"🛡 Капитан {character.name} попытался перехватить вас, "
                    "но ваш корабль отбился! Рейтинг капитана повышен."
                ),
            )
            from app import achievements

            await achievements.check(session, defender, "pvp_won")
    repair_delay = int(await stores.get_param(session, "expedition.return_delay_sec", 30))
    outcome_message = t("defeat_title", lang, delay=repair_delay)
    # негативный исход боя: шанс дополнительной поломки (ТЗ)
    mal_chance = int(await stores.get_param(session, "malfunction.negative_chance_pct", 33))
    if rng.random() * 100 < mal_chance:
        ship = await expeditions.get_ship(session, character.id)
        ship.malfunctions += 1
        outcome_message += "\n\n" + t("effect_malfunction", lang)
    # маршрутизатор: после поражения клавиатура и подсказка ведут в Мастерскую
    outcome_message += "\n\n" + t("defeat_repair_hint", lang)
    character.hall = "workshop"
    character.hall_page = 0
    battle.state["outcome_message"] = outcome_message
    summary = t("sum_defeat", lang)
    await _write_turn(
        session, battle, actor="enemy", action={"kind": "defeat"},
        summary=summary, log=["прочность игрока достигла нуля"],
    )
    if battle.expedition_id is not None:
        expedition = await session.get(Expedition, battle.expedition_id)
        if expedition is not None and expedition.status == "active":
            await expeditions._apply_defeat(session, character, expedition, rng)
    from app import story as story_app

    await story_app.on_battle_end(session, character)
    from app import arena_bot as arena_bot_app

    await arena_bot_app.on_battle_finish(session, character, battle, won=False)
    await session.flush()
    return summary


async def _player_attack_round(
    session: AsyncSession,
    character: Character,
    battle: Battle,
    loadout: EnemyLoadout,
    rng: random.Random,
    *,
    lang: str = "ru",
) -> str:
    state = battle.state
    snap = battle.player_snapshot
    spread = int(await stores.get_param(session, "combat.damage_spread_pct", 10))
    min_hit = int(await stores.get_param(session, "combat.min_hit_pct", 25))
    # периодический урон (коррозия): тикает в начале каждого вашего хода
    dot_note = ""
    dot = state.get("dot")
    if isinstance(dot, dict) and int(dot.get("turns_left", 0)) > 0:
        dot_damage = int(dot.get("damage", 0))
        state["enemy_hull"] = max(0, int(state.get("enemy_hull", 0)) - dot_damage)
        dot = {**dot, "turns_left": int(dot["turns_left"]) - 1}
        if int(dot["turns_left"]) <= 0:
            state.pop("dot", None)
        else:
            state["dot"] = dot  # фиксация вложенного изменения (MutDict)
        dot_note = t("sum_dot_tick", lang, damage=dot_damage) + " "
        if int(state.get("enemy_hull", 0)) <= 0:
            summary = dot_note + t("sum_dot_kill", lang)
            await _write_turn(
                session, battle, actor="player", action={"kind": "dot"}, summary=summary,
                log=[f"DoT {dot_damage}: противник уничтожен"],
            )
            return summary
    # точность против уклонения (ТЗ); промах — ход потерян
    if not roll_hit(int(snap.get("accuracy", 0)), loadout.evasion, rng, min_hit_pct=min_hit):
        summary = dot_note + t("sum_player_miss", lang)
        await _write_turn(
            session, battle, actor="player", action={"kind": "attack", "miss": True},
            summary=summary, log=["промах: уклонение противника"],
        )
        return summary
    base = roll_damage(int(snap.get("attack", 5)), rng, spread_pct=spread)
    # крит-стимулятор: разовый бонус к шансу крита следующего удара
    crit_bonus = int(state.pop("next_crit_bonus", 0))
    crit = roll_crit(int(snap.get("crit_chance_pct", 20)) + crit_bonus, rng)
    if crit:
        base = max(1, round(base * crit_multiplier(int(snap.get("crit_damage_pct", 20)))))
    damage = apply_incoming_modifiers(base, loadout.passives, loadout.weaknesses)
    state["enemy_hull"] = max(0, int(state.get("enemy_hull", loadout.hull)) - damage)
    summary = dot_note + t("sum_player_crit" if crit else "sum_player_attack", lang, damage=damage)
    await _write_turn(
        session, battle, actor="player",
        action={"kind": "attack", "crit": crit}, summary=summary,
        log=[f"базовая атака {base}", f"крит: {crit} (бонус {crit_bonus})",
             f"после пассивов/слабостей {damage}"],
    )
    return summary


async def _next_turn(state: dict[str, Any]) -> None:
    state["turn_no"] = int(state.get("turn_no", 1)) + 1
    state["consumables_used_turn"] = 0
    # босс фракции: лимит раундов — бой обрывается, вклад фиксируется
    max_rounds = int(state.get("boss_max_rounds") or 0)
    if max_rounds and int(state["turn_no"]) > max_rounds:
        state["boss_timeout"] = True


async def player_attack(
    session: AsyncSession, character: Character, *, rng: random.Random | None = None
) -> Battle:
    rng = rng or random.Random()
    battle = await _require_active_battle(session, character)
    loadout = await _battle_loadout(session, battle)

    parts = [await _player_attack_round(session, character, battle, loadout, rng, lang=character.lang)]
    if int(battle.state["enemy_hull"]) <= 0:
        parts.append(await _finish_win(session, character, battle, loadout, rng))
    else:
        parts.append(await _enemy_round(session, character, battle, loadout, rng, lang=character.lang))
        ship = await expeditions.get_ship(session, character.id)
        if ship.current_hull <= 0:
            parts.append(await _finish_loss(session, character, battle, rng))
        else:
            await _next_turn(battle.state)
            if battle.state.get("boss_timeout"):
                parts.append(await _finish_boss(session, character, battle, rng))
                await session.flush()
                return battle
    await session.flush()
    return battle


async def player_use_item(
    session: AsyncSession, character: Character, code: str, *, rng: random.Random | None = None
) -> Battle:
    rng = rng or random.Random()
    battle = await _require_active_battle(session, character)
    loadout = await _battle_loadout(session, battle)

    allowed = list(await stores.get_param(session, "combat.allowed_consumables", []))
    if code not in allowed:
        raise DomainError("not_allowed_in_combat", f"«{code}» нельзя использовать в бою.")
    state = battle.state
    limit = int(await stores.get_param(session, "combat.consumables_per_turn", 2))
    if int(state.get("consumables_used_turn", 0)) >= limit:
        raise DomainError("consumable_limit", f"Лимит расходников за ход: {limit}.")

    lang = character.lang
    template = await session.scalar(sa.select(ItemTemplate).where(ItemTemplate.code == code))
    if template is None:
        raise DomainError("unknown_item", f"Неизвестный предмет: {code}")
    removed = await characters.remove_items(session, character, code=code, qty=1)
    if removed == 0:
        raise DomainError("no_item", f"Нет «{code}» в инвентаре.")

    ship = await expeditions.get_ship(session, character.id)
    params = template.params or {}
    notes: list[str] = []
    heal_flat = int(params.get("heal", 0))
    heal_pct = int(params.get("heal_pct", 0))
    if heal_flat > 0 or heal_pct > 0:
        from app.modules import effective_max_hull

        cap = await effective_max_hull(session, character)
        heal = heal_flat + cap * heal_pct // 100  # нано-боты: % от максимума + фикс (ТЗ)
        before = ship.current_hull
        ship.current_hull = min(cap, before + heal)
        notes.append(t("sum_use_heal", lang, name=template.name, healed=ship.current_hull - before))

    # коррозионная граната: периодический урон по противнику (тикает в начале ходов игрока)
    dot_damage = int(params.get("dot_damage", 0))
    dot_turns = int(params.get("dot_turns", 0))
    if dot_damage > 0 and dot_turns > 0:
        state["dot"] = {"damage": dot_damage, "turns_left": dot_turns}
        notes.append(
            t("sum_use_dot", lang, name=template.name, damage=dot_damage, turns=dot_turns)
        )

    # крит-стимулятор: +N% к шансу крита следующего удара
    next_crit_pct = int(params.get("next_crit_pct", 0))
    if next_crit_pct > 0:
        state["next_crit_bonus"] = next_crit_pct
        notes.append(t("sum_use_crit_stim", lang, name=template.name, pct=next_crit_pct))

    # гарпун добивания: урон = % от недостающей прочности противника
    missing_pct = int(params.get("missing_hull_pct", 0))
    if missing_pct > 0:
        max_hull = int(battle.enemy_snapshot.get("max_hull", 0))
        enemy_hull = int(state.get("enemy_hull", max_hull))
        damage = max(1, (max_hull - enemy_hull) * missing_pct // 100)
        state["enemy_hull"] = max(0, enemy_hull - damage)
        notes.append(t("sum_use_finisher", lang, name=template.name, damage=damage))

    summary = " ".join(notes) if notes else t("sum_use_plain", lang, name=template.name)
    state["consumables_used_turn"] = int(state.get("consumables_used_turn", 0)) + 1
    await _write_turn(
        session, battle, actor="player", action={"kind": "use", "code": code},
        summary=summary, log=[n for n in notes],
    )

    # гарпун мог добить противника — бой завершается до ответного хода
    if int(state.get("enemy_hull", 0)) <= 0:
        await _finish_win(session, character, battle, loadout, rng)
        await session.flush()
        return battle

    # расходник не отнимает ход: противник отвечает
    parts_enemy = await _enemy_round(session, character, battle, loadout, rng, lang=character.lang)
    ship = await expeditions.get_ship(session, character.id)
    if ship.current_hull <= 0:
        await _finish_loss(session, character, battle, rng)
    else:
        await _next_turn(state)
        if battle.state.get("boss_timeout"):
            await _finish_boss(session, character, battle, rng)
            await session.flush()
            return battle
    battle.state["last_enemy_summary"] = parts_enemy
    await session.flush()
    return battle


async def player_retreat(
    session: AsyncSession, character: Character, *, rng: random.Random | None = None
) -> Battle:
    """Отступление (ТЗ): одна попытка за бой; успех = противник исчезает, наград нет."""
    rng = rng or random.Random()
    lang = character.lang
    battle = await _require_active_battle(session, character)
    if battle.enemy_snapshot.get("boss"):
        raise DomainError("boss_no_retreat", "От босса не отступают — только урон или капитуляция корпуса.")
    if battle.retreat_used:
        raise DomainError("retreat_spent", "Попытка отступления уже израсходована.")
    loadout = await _battle_loadout(session, battle)

    result = roll_retreat(
        chance_pct=int(await stores.get_param(session, "combat.retreat_chance_pct", 60)),
        damage_chance_pct=int(
            await stores.get_param(session, "combat.retreat_damage_chance_pct", 30)
        ),
        damage_amount=int(await stores.get_param(session, "combat.retreat_damage_amount", 10)),
        malfunction_chance_pct=int(
            await stores.get_param(session, "combat.retreat_malfunction_chance_pct", 10)
        ),
        rng=rng,
    )
    battle.retreat_used = True

    if not result.success:
        summary = t("sum_retreat_fail", lang)
        await _write_turn(
            session, battle, actor="player", action={"kind": "retreat", "success": False},
            summary=summary, log=["попытка отступления израсходована"],
        )
        enemy_summary = await _enemy_round(session, character, battle, loadout, rng, lang=character.lang)
        ship = await expeditions.get_ship(session, character.id)
        if ship.current_hull <= 0:
            await _finish_loss(session, character, battle, rng)
        else:
            await _next_turn(battle.state)
            if battle.state.get("boss_timeout"):
                await _finish_boss(session, character, battle, rng)
                await session.flush()
                return battle
        battle.state["last_enemy_summary"] = enemy_summary
        await session.flush()
        return battle

    battle.status = "retreated"
    ship = await expeditions.get_ship(session, character.id)
    notes = [t("sum_retreat_ok", lang)]
    if result.damage > 0:
        ship.current_hull = max(1, ship.current_hull - result.damage)
        notes.append(t("sum_retreat_damage", lang, damage=result.damage))
    if result.malfunction:
        ship.malfunctions += 1
        notes.append(t("sum_retreat_mal", lang))
    ship.status = "expedition" if battle.expedition_id else "dock"
    await _write_turn(
        session, battle, actor="player", action={"kind": "retreat", "success": True},
        summary=" ".join(notes), log=notes,
    )
    await session.flush()
    return battle


async def player_ability(
    session: AsyncSession, character: Character, combat_cmd: str, *, rng: random.Random | None = None
) -> Battle:
    """Активная способность установленного модуля (ТЗ): множитель урона, кулдаун."""
    rng = rng or random.Random()
    from app.modules import ability_for_cmd

    battle = await _require_active_battle(session, character)
    ability = await ability_for_cmd(session, character, combat_cmd)
    if ability is None:
        raise DomainError("no_ability", f"Нет установленной способности «{combat_cmd}».")
    loadout = await _battle_loadout(session, battle)
    state = battle.state
    # периодический урон (коррозия) тикает в начале каждого вашего хода
    dot = state.get("dot")
    if isinstance(dot, dict) and int(dot.get("turns_left", 0)) > 0:
        dot_damage = int(dot.get("damage", 0))
        state["enemy_hull"] = max(0, int(state.get("enemy_hull", 0)) - dot_damage)
        dot = {**dot, "turns_left": int(dot["turns_left"]) - 1}
        if int(dot["turns_left"]) <= 0:
            state.pop("dot", None)
        else:
            state["dot"] = dot
        await _write_turn(
            session, battle, actor="player", action={"kind": "dot"},
            summary=t("sum_dot_tick", character.lang, damage=dot_damage),
            log=[f"DoT {dot_damage}, осталось ходов: {dot['turns_left']}"],
        )
        if int(state.get("enemy_hull", 0)) <= 0:
            await _finish_win(session, character, battle, loadout, rng)
            await session.flush()
            return battle
    turn_no = int(state.get("turn_no", 1))
    cooldowns: dict[str, int] = dict(state.get("player_cooldowns", {}))
    ready_at = int(cooldowns.get(str(ability.get("combat_cmd")), 0))
    if ready_at > turn_no:
        raise DomainError(
            "on_cooldown", f"Способность «{ability.get('name', combat_cmd)}» на кулдауне."
        )

    spread = int(await stores.get_param(session, "combat.damage_spread_pct", 10))
    heal_pct = float(ability.get("heal_pct", 0))
    if heal_pct > 0:
        # лечебная способность (ТЗ: ремонтный дрон): % от эффективного максимума
        from app.modules import effective_max_hull

        ship = await expeditions.get_ship(session, character.id)
        cap = await effective_max_hull(session, character)
        before = ship.current_hull
        ship.current_hull = min(cap, before + max(1, round(cap * heal_pct / 100)))
        summary = f"«{ability.get('name', combat_cmd)}»: +{ship.current_hull - before} прочности."
    else:
        base = roll_damage(int(battle.player_snapshot.get("attack", 5)), rng, spread_pct=spread)
        damage = apply_incoming_modifiers(
            max(1, round(base * float(ability.get("damage_mult", 1.0)))),
            loadout.passives,
            loadout.weaknesses,
        )
        state["enemy_hull"] = max(0, int(state.get("enemy_hull", loadout.hull)) - damage)
        summary = f"«{ability.get('name', combat_cmd)}»: -{damage} прочности противнику."
    cooldown = int(ability.get("cooldown", 0))
    if cooldown > 0:
        cooldowns[str(ability.get("combat_cmd"))] = turn_no + cooldown
    state["player_cooldowns"] = cooldowns

    await _write_turn(
        session, battle, actor="player",
        action={"kind": "ability", "code": ability.get("combat_cmd")},
        summary=summary,
        log=[f"лечение {heal_pct}%" if heal_pct > 0 else f"множитель {ability.get('damage_mult', 1.0)}"],
    )
    if int(state["enemy_hull"]) <= 0:
        await _finish_win(session, character, battle, loadout, rng)
    else:
        await _enemy_round(session, character, battle, loadout, rng, lang=character.lang)
        ship = await expeditions.get_ship(session, character.id)
        if ship.current_hull <= 0:
            await _finish_loss(session, character, battle, rng)
        else:
            await _next_turn(state)
            if battle.state.get("boss_timeout"):
                await _finish_boss(session, character, battle, rng)
                await session.flush()
                return battle
    await session.flush()
    return battle


async def _require_active_battle(session: AsyncSession, character: Character) -> Battle:
    battle = await get_active_battle(session, character.id)
    if battle is None:
        raise DomainError("no_battle", "Нет активного боя.")
    return battle


def _scaled_loadout(loadout: EnemyLoadout, scale: float) -> EnemyLoadout:
    """Статы противника × адаптивный множитель (ТЗ); минимум 1."""
    if scale == 1.0:
        return loadout
    import dataclasses

    return dataclasses.replace(
        loadout,
        hull=max(1, round(loadout.hull * scale)),
        damage=max(1, round(loadout.damage * scale)),
    )


async def _battle_loadout(session: AsyncSession, battle: Battle) -> EnemyLoadout:
    snap = battle.enemy_snapshot
    if snap.get("pvp"):
        # PvP (ТЗ): противник — снапшот игрока, все статы из снапшота
        return EnemyLoadout(
            code=str(snap.get("code", "pvp")),
            name=str(snap.get("name", "соперник")),
            category="pvp",
            hull=int(snap.get("max_hull", 1)),
            damage=int(snap.get("damage", 1)),
            xp=max(10, int(snap.get("bp", 100)) // 10),
            accuracy=int(snap.get("accuracy", 0)),
            evasion=int(snap.get("evasion", 0)),
            crit_chance_pct=int(snap.get("crit_chance_pct", 20)),
            crit_damage_pct=int(snap.get("crit_damage_pct", 20)),
        )
    template = await session.get(EnemyTemplate, battle.enemy_template_id)
    assert template is not None
    loadout = await _loadout(session, template)
    # те же множители, что при старте боя: подгонка под потенциал, затем адаптивный
    p_scale = float(snap.get("potential_scale", 1.0))
    if p_scale != 1.0:
        import dataclasses

        loadout = dataclasses.replace(
            loadout,
            hull=max(1, round(loadout.hull * p_scale)),
            damage=max(1, round(loadout.damage * p_scale)),
            xp=max(0, round(loadout.xp * p_scale)),
        )
    return _scaled_loadout(loadout, float(snap.get("adaptive_scale", 1.0)))


# --- представление --------------------------------------------------------------


async def _hp_block(
    session: AsyncSession, battle: Battle, lang: str, *, with_stats: bool = False
) -> str:
    """HP сторон в новом стиле (ТЗ): ❤️ противник первым, 💚 игрок ниже.

    with_stats=True — добавить строки характеристик значками (только вступление
    в бой); в раундах статы не повторяются."""
    snap = battle.enemy_snapshot
    state = battle.state
    ship = await expeditions.get_ship(session, battle.character_id)
    character = await session.get(Character, battle.character_id)
    assert character is not None
    from app.modules import effective_max_hull

    cap = await effective_max_hull(session, character)
    enemy_cur = int(state.get("enemy_hull", 0))
    enemy_max = int(snap.get("max_hull", 0))
    bar_e, pct_e = hp_bar(enemy_cur, enemy_max)
    enemy = f"❤️ {snap.get('name', '?')}: {enemy_cur}/{enemy_max}\n{bar_e} {pct_e}%"
    bar_p, pct_p = hp_bar(ship.current_hull, cap)
    player = f"💚 {character.name}: {ship.current_hull}/{cap}\n{bar_p} {pct_p}%"
    if with_stats:
        enemy += "\n" + _stats_line(
            int(snap.get("damage", 0)),
            int(snap.get("crit_chance_pct", 20)),
            int(snap.get("crit_damage_pct", 20)),
            int(snap.get("accuracy", 0)),
            int(snap.get("evasion", 0)),
        )
        player += "\n" + _stats_line(
            int(battle.player_snapshot.get("attack", 5)),
            int(battle.player_snapshot.get("crit_chance_pct", 20)),
            int(battle.player_snapshot.get("crit_damage_pct", 20)),
            int(battle.player_snapshot.get("accuracy", 0)),
            int(battle.player_snapshot.get("evasion", 0)),
        )
    return enemy + "\n\n" + player


async def describe_hp_block(
    session: AsyncSession, battle: Battle, lang: str, *, enemy_first: bool = False
) -> str:
    """Публичная обёртка HP-блока (совместимость; порядок всегда «враг первым»)."""
    return await _hp_block(session, battle, lang)


def _stats_line(
    might: int, crit_chance: int, crit_damage: int, accuracy: int, evasion: int
) -> str:
    """Характеристики значками (ТЗ): ⚔️ мощь · 💥 крит · 🎯 точность · 💨 уклонение."""
    return f"⚔️ {might} · 💥 {crit_chance}% (+{crit_damage}%) · 🎯 {accuracy} · 💨 {evasion}"


async def describe_battle_intro(session: AsyncSession, battle: Battle, lang: str) -> str:
    """Вступительная карточка боя (ТЗ): HP-полосы + характеристики значками.

    Показывается один раз при вступлении в бой; в раундах — тот же стиль,
    но без строк характеристик."""
    return await _hp_block(session, battle, lang, with_stats=True)


async def describe_battle(session: AsyncSession, battle: Battle, *, lang: str = "ru") -> str:
    """Вступительный экран боя: характеристики сторон. Это ещё не ход 1 —
    бой начинается с первого действия игрока."""
    snap = battle.enemy_snapshot
    passives = snap.get("passives") or {}
    weaknesses = snap.get("weaknesses") or {}
    header = [t("intro_fight", lang, name=snap.get("name", "?"), category=snap.get("category", "?"))]
    if passives:
        header.append(t("battle_passives", lang, list=", ".join(passives)))
    if weaknesses:
        header.append(t("battle_weaknesses", lang, list=", ".join(weaknesses)))
    return "\n".join(header) + "\n\n" + await _hp_block(session, battle, lang)


async def describe_round_result(session: AsyncSession, battle: Battle, *, lang: str = "ru") -> str:
    """Итог раунда: сначала действия (сводки журнала), ниже — HP сторон и номер хода.
    Без заголовка боя, без подсказок отступления/команд."""
    # только раунд, который только что прошёл (2 строки: игрок + противник)
    turns = await battle_journal(session, battle, limit=2)
    actions = "\n".join(f"[{tr.actor}] {tr.summary}" for tr in turns)
    blocks = [actions, await _hp_block(session, battle, lang)]
    if battle.status == "active":
        blocks.append(t("battle_turn", lang, n=int(battle.state.get("turn_no", 1))))
    return "\n\n".join(blocks)


async def _queue_status_delayed(session: AsyncSession, character: Character) -> None:
    """Состояние корабля — отдельным сообщением с задержкой после финала боя (ТЗ)."""
    from app import stores
    from app.expeditions import describe_ship_status

    delay = float(await stores.get_param(session, "messages.status_delay_sec", 2))
    await stores.add_outbox(
        session,
        character_id=character.id,
        text=await describe_ship_status(session, character),
        delay_sec=delay,
    )


async def describe_battle_outcome(session: AsyncSession, battle: Battle, lang: str) -> str:
    """Отдельное финальное сообщение: победа (награда + место) или поражение (ремонт).

    Состояние корабля уходит отдельным сообщением с задержкой (ТЗ) — не сливается
    с наградами; урон наносится в бою, а событие-источник завершилось при его старте.
    """
    character = await session.get(Character, battle.character_id)
    outcome = battle.state.get("outcome_message")
    if outcome:
        if character is not None:
            await _queue_status_delayed(session, character)
        return str(outcome)
    result = await describe_round_result(session, battle, lang=lang)
    if battle.status != "active" and character is not None:  # отступление
        await _queue_status_delayed(session, character)
    return result


async def battle_journal(session: AsyncSession, battle: Battle, *, limit: int = 5) -> list[BattleTurn]:
    """Подробный журнал по запросу (ТЗ) — последние ходы."""
    return list(
        (
            await session.scalars(
                sa.select(BattleTurn)
                .where(BattleTurn.battle_id == battle.id)
                .order_by(BattleTurn.id.desc())
                .limit(limit)
            )
        ).all()
    )[::-1]
