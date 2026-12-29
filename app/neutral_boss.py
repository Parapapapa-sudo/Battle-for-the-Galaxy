"""Нейтральный босс фракции (0092): цикл среда→вторник, Вклад, энергия.

Цикл: каждую среду у фракции появляется босс нейтральной фракции с
наихудшими отношениями (копилка faction_neutral_relations); убить до вторника.
HP считается от боевого потенциала фракции — сложность одинакова при любом
числе игроков. Базовый урон — половина среднего корпуса игроков (смерть за
2 хода); модули/стимы позволяют продержаться дольше.

Вклад: 4 объекта с геометрической стоимостью уровней —
  siege     −1% прочности босса за уровень      (металлолом)
  dome      −1% урона босса за уровень           (компоненты)
  targeting +1% урона игрока за уровень          (ресурсы common/rare)
  reactors  +1 к запасу энергии всех за уровень  (ресурсы common/rare)

Награды: за попытку (ходы + урон, кванты); за убийство — две таблицы
(урон/вклад): базовые ядра с понижающимся коэффициентом + бонус топ-3/10/25.
"""
import math
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import characters, contributions, economy, stores
from app.models_game import (
    BossSystem,
    Character,
    EnemyTemplate,
    Faction,
    FactionNeutralRelation,
    NeutralBoss,
    NeutralBossPlayer,
    Ship,
    ShipTemplate,
)
from core.errors import DomainError

# --- цикл среда→вторник --------------------------------------------------------

SYSTEM_ORDER = ("siege", "dome", "targeting", "reactors")
SYSTEMS: dict[str, dict[str, Any]] = {
    "siege": {
        "name": "Осадные сооружения",
        "desc": "−1% прочности босса за уровень",
        "accept": "scrap",
    },
    "dome": {
        "name": "Щитовой купол",
        "desc": "−1% урона босса за уровень",
        "accept": "component",
    },
    "targeting": {
        "name": "Сеть наведения",
        "desc": "+1% вашего урона за уровень",
        "accept": "resource",
    },
    "reactors": {
        "name": "Реакторы зарядки",
        "desc": "+1 к запасу энергии всех капитанов за уровень",
        "accept": "resource",
    },
}


def current_cycle() -> str:
    """Идентификатор цикла: ISO-неделя даты, сдвинутой на 2 дня (якорь — среда)."""
    d = datetime.now(UTC) - timedelta(days=2)
    iso = d.isocalendar()
    return f"{iso[0]}-W{iso[1]:02d}"


def cycle_ends_at() -> datetime:
    """Ближайшая среда 00:00 (Europe/Moscow = UTC+3) — конец цикла."""
    now = datetime.now(UTC)
    days_ahead = (2 - now.weekday()) % 7  # среда = 2
    if days_ahead == 0:
        days_ahead = 7
    wed = (now + timedelta(days=days_ahead)).date()
    return datetime(wed.year, wed.month, wed.day, tzinfo=UTC) - timedelta(hours=3)


def event_keys(cycle: str, faction_code: str) -> tuple[str, str]:
    """(ключ урона, ключ вклада) в движке событий."""
    return (f"nboss:{cycle}:{faction_code}:dmg", f"nboss:{cycle}:{faction_code}:contrib")


# --- спавн и статы ---------------------------------------------------------------


async def _faction_members(session: AsyncSession, faction_id: Any) -> list[Character]:
    return list(
        (
            await session.scalars(
                sa.select(Character).where(
                    Character.faction_id == faction_id, Character.status == "active"
                )
            )
        ).all()
    )


async def _spawn(session: AsyncSession, faction: Faction) -> NeutralBoss:
    """Создать босса цикла: нейтральная фракция с наихудшими отношениями."""
    from app.modules import character_combat_potential

    neutrals = (
        await session.scalars(
            sa.select(Faction).where(Faction.kind == "neutral").order_by(Faction.code)
        )
    ).all()
    if not neutrals:
        raise DomainError("no_neutral", "Нет нейтральных фракций — босс недоступен.")
    relations = {
        row.neutral_id: int(row.value)
        for row in (
            await session.scalars(
                sa.select(FactionNeutralRelation).where(
                    FactionNeutralRelation.faction_id == faction.id
                )
            )
        ).all()
    }
    # наихудшие отношения = минимальное значение; при равенстве — по коду
    worst = min(neutrals, key=lambda n: (relations.get(n.id, 0), n.code))

    members = await _faction_members(session, faction.id)
    total_potential = 0
    total_hull = 0
    for char in members:
        total_potential += await character_combat_potential(session, char)
        ship = await _ship(session, char.id)
        if ship is not None:
            tpl = await session.get(ShipTemplate, ship.template_id)
            if tpl is not None:
                total_hull += int((tpl.base_stats or {}).get('hull', 0))
    players = max(1, len(members))
    rounds = float(await stores.get_param(session, "nboss.max_rounds", 10))
    factor = float(await stores.get_param(session, "nboss.hp_factor", 10))
    attacks = float(await stores.get_param(session, "nboss.attacks_per_week", 35))
    hp_total = max(
        int(await stores.get_param(session, "nboss.hp_min", 100000)),
        int(total_potential * rounds * factor / 10 * attacks / 7),
    )
    # смерть за ~2 хода: урон = половина среднего корпуса игроков фракции
    avg_hull = max(20, total_hull // players)
    base_damage = max(5, int(avg_hull / 2))

    boss = NeutralBoss(
        faction_id=faction.id,
        cycle=current_cycle(),
        neutral_id=worst.id,
        hp_total=hp_total,
        hp_left=hp_total,
        base_damage=base_damage,
        ends_at=cycle_ends_at(),
    )
    session.add(boss)
    await session.flush()
    return boss


async def announce_boss(session: AsyncSession, boss: NeutralBoss) -> bool:
    """Анонс спавна в группу ВК (ровно один раз — метка в announcement_log)."""
    from app import announcements

    faction = await _faction(session, boss.faction_id)
    neutral = await _faction(session, boss.neutral_id)
    if faction is None:
        return False
    if not await announcements.mark_posted(f"boss:{boss.cycle}:{faction.code}"):
        return False
    await announcements.post_wall(
        session,
        "⚔️ НАПАДЕНИЕ НА ФРАКЦИЮ\n\n"
        f"Флотилия «{neutral.name if neutral else '?'}» вторглась в сектор "
        f"фракции «{faction.name}». Уничтожьте её до вторника!\n\n"
        "Чтобы вступить в сражение: Космопорт → «Операции» → «Босс».",
        announcements.announcement_image("boss"),
    )
    return True


async def current_boss(session: AsyncSession, faction_id: Any) -> NeutralBoss | None:
    """Босс фракции текущего цикла (ленивый спавн). None — нет фракции."""
    if faction_id is None:
        return None
    cycle = current_cycle()
    boss = await session.scalar(
        sa.select(NeutralBoss).where(
            NeutralBoss.faction_id == faction_id, NeutralBoss.cycle == cycle
        )
    )
    if boss is not None:
        return boss
    faction = await session.get(Faction, faction_id)
    if faction is None or faction.kind != "main":
        return None
    return await _spawn(session, faction)


async def _ship(session: AsyncSession, character_id: Any) -> Ship | None:
    return await session.scalar(
        sa.select(Ship).where(Ship.character_id == character_id)
    )


async def _template_code(session: AsyncSession, boss: NeutralBoss) -> str:
    faction = await _faction(session, boss.faction_id)
    return f"nboss_{boss.cycle.replace('-', '_')}_{faction.code if faction else 'x'}"


async def _faction(session: AsyncSession, faction_id: Any) -> Faction | None:
    return await session.get(Faction, faction_id)


async def system_level(session: AsyncSession, boss: NeutralBoss, code: str) -> int:
    row = await session.get(BossSystem, (boss.id, code))
    if row is None:
        return 0
    base = float(await stores.get_param(session, "nboss.sys_base_cost", 50))
    growth = float(await stores.get_param(session, "nboss.sys_growth", 1.4))
    points = max(0.0, float(row.points))
    if points < base:
        return 0
    return int(math.log(points * (growth - 1) / base + 1) / math.log(growth))


async def next_level_cost(session: AsyncSession, boss: NeutralBoss, code: str) -> int:
    lvl = await system_level(session, boss, code)
    base = float(await stores.get_param(session, "nboss.sys_base_cost", 50))
    growth = float(await stores.get_param(session, "nboss.sys_growth", 1.4))
    return int(base * (growth ** lvl))


async def systems_overview(session: AsyncSession, boss: NeutralBoss) -> list[dict[str, Any]]:
    base = float(await stores.get_param(session, "nboss.sys_base_cost", 50))
    growth = float(await stores.get_param(session, "nboss.sys_growth", 1.4))
    out = []
    for code in SYSTEM_ORDER:
        row = await session.get(BossSystem, (boss.id, code))
        points = int(row.points) if row is not None else 0
        lvl = await system_level(session, boss, code)
        cur_thr = base * (growth ** lvl - 1) / (growth - 1) if lvl > 0 else 0.0
        next_thr = base * (growth ** (lvl + 1) - 1) / (growth - 1)
        span = max(1.0, next_thr - cur_thr)
        into = min(span, max(0.0, points - cur_thr))
        out.append({
            "code": code,
            "name": SYSTEMS[code]["name"],
            "desc": SYSTEMS[code]["desc"],
            "level": lvl,
            "points": points,
            "next_cost": await next_level_cost(session, boss, code),
            "remaining": max(0, int(math.ceil(next_thr - points))),
            "pct": int(100 * into / span),
        })
    return out


async def effective_damage_pct(session: AsyncSession, boss: NeutralBoss) -> int:
    return await system_level(session, boss, "dome")


async def _sync_template(session: AsyncSession, boss: NeutralBoss) -> EnemyTemplate:
    """Шаблон боя: прочность/урон с учётом уровней осадных сооружений и купола."""
    code = await _template_code(session, boss)
    siege = await system_level(session, boss, "siege")
    dome = await system_level(session, boss, "dome")
    hull = max(1, int(boss.hp_total * (0.99 ** siege)))
    damage = max(1, int(boss.base_damage * (0.99 ** dome)))
    template = await session.scalar(
        sa.select(EnemyTemplate).where(EnemyTemplate.code == code)
    )
    if template is None:
        neutral = await _faction(session, boss.neutral_id)
        template = EnemyTemplate(
            code=code,
            name=f"Флотилия «{neutral.name if neutral else '?'}»",
            category="boss",
            stats={},
            abilities=[],
            passives={},
            weaknesses={},
            faction_id=None,
            reputation={},
            status="published",
        )
        session.add(template)
    template.stats = {
        "hull": hull,
        "damage": damage,
        "xp": 0,
        "crit_chance": 0,  # детерминированный «2 хода до гибели» без случайных критов
    }
    await session.flush()
    return template


# --- энергия ---------------------------------------------------------------------


async def _max_energy(session: AsyncSession, boss: NeutralBoss) -> int:
    base = int(await stores.get_param(session, "nboss.energy_max", 3))
    return base + await system_level(session, boss, "reactors")


async def my_row(
    session: AsyncSession, boss_id: Any, character_id: Any
) -> NeutralBossPlayer:
    row = await session.get(NeutralBossPlayer, (boss_id, character_id))
    if row is None:
        row = NeutralBossPlayer(boss_id=boss_id, character_id=character_id)
        session.add(row)
        await session.flush()
    return row


async def energy_state(
    session: AsyncSession, boss: NeutralBoss, row: NeutralBossPlayer
) -> tuple[int, int, int]:
    """(энергия, максимум, секунд до следующей единицы)."""
    max_energy = await _max_energy(session, boss)
    energy = min(max_energy, int(row.energy))
    if row.energy_at is None or energy >= max_energy:
        return energy, max_energy, 0
    recharge = int(await stores.get_param(session, "nboss.energy_recharge_sec", 10800))
    elapsed = (datetime.now(UTC) - row.energy_at).total_seconds()
    gained = max(0, int(elapsed // recharge))
    energy = min(max_energy, energy + gained)
    next_in = 0 if energy >= max_energy else int(recharge - (elapsed % recharge))
    return energy, max_energy, next_in


# --- бой -------------------------------------------------------------------------


async def attack(session: AsyncSession, character: Character) -> dict[str, Any]:
    """В сражение: 1 энергии, реальный бой с ослабленным боссом."""
    boss = await current_boss(session, character.faction_id)
    if boss is None:
        raise DomainError("no_faction", "Нужна фракция для битвы с боссом.")
    if boss.status != "active" or int(boss.hp_left) <= 0:
        raise DomainError("boss_dead", "Босс уже повержен — новый появится в среду.")
    if boss.ends_at <= datetime.now(UTC):
        raise DomainError("boss_ended", "Цикл окончен — босс ушёл. Новый — в среду.")

    row = await my_row(session, boss.id, character.id)
    energy, max_energy, next_in = await energy_state(session, boss, row)
    if energy < 1:
        hours, rem = divmod(next_in, 3600)
        wait = f"{hours} ч {rem // 60} мин" if hours else f"{rem // 60} мин"
        raise DomainError("boss_no_energy", f"Энергия на исходе — следующая атака через {wait}.")
    row.energy = energy - 1
    if row.energy_at is None or energy >= max_energy:
        row.energy_at = datetime.now(UTC)
    row.hits = int(row.hits) + 1

    template = await _sync_template(session, boss)
    from app import battles

    battle = await battles.start_battle(
        session, character, enemy_code=template.code, scale_to_player=False, boss=True
    )
    # сеть наведения: +1% урона игрока за уровень
    targeting = await system_level(session, boss, "targeting")
    if targeting:
        snap = dict(battle.player_snapshot)
        snap["attack"] = max(1, int(int(snap.get("attack", 5)) * (1 + 0.01 * targeting)))
        battle.player_snapshot = snap
    rounds = int(battle.state.get("boss_max_rounds", 10))
    await session.flush()
    return {"battle_id": str(battle.id), "rounds": rounds}


async def record_damage(
    session: AsyncSession,
    character: Character,
    damage: int,
    *,
    killed: bool,
    rounds: int = 0,
) -> dict[str, Any]:
    """Зачесть урон: глобальный HP + награда попытки; при убийстве — итоговые топы."""
    boss = await current_boss(session, character.faction_id)
    if boss is None or damage <= 0:
        return {"hp_left": 0, "hp_total": 0, "reward_lines": []}
    boss.hp_left = max(0, int(boss.hp_left) - int(damage))
    from app.quests import track

    await track(session, character, "boss_fight")  # цель разведки недели

    faction = await _faction(session, boss.faction_id)
    dmg_key, contrib_key = event_keys(boss.cycle, faction.code if faction else "?")
    await contributions.contribute(session, dmg_key, character, int(damage), reason="nboss")

    reward_lines: list[str] = []
    per_100 = int(await stores.get_param(session, "nboss.reward_per_100dmg", 2))
    per_round = int(await stores.get_param(session, "nboss.reward_per_round", 15))
    quant = int(damage // 100) * per_100 + int(rounds) * per_round
    if quant:
        await economy.credit(session, character, economy.QUANT, quant, reason="nboss_attempt")
        reward_lines.append(f"— 🪙 +{quant} квантов за бой ({rounds} ходов, {damage:,} урона)")

    if int(boss.hp_left) <= 0 and boss.status == "active":
        boss.status = "defeated"
        await _finalize(session, boss, dmg_key, contrib_key)
    await session.flush()
    return {
        "hp_left": int(boss.hp_left),
        "hp_total": int(boss.hp_total),
        "reward_lines": reward_lines,
        "killed": boss.status == "defeated",
    }


async def _finalize(
    session: AsyncSession, boss: NeutralBoss, dmg_key: str, contrib_key: str
) -> None:
    """Итоги победы: две таблицы (урон/вклад), ядра + ресурсы редкие и выше."""
    cores_per_point = float(await stores.get_param(session, "nboss.cores_per_point", 0.2))
    threshold = float(await stores.get_param(session, "nboss.cores_threshold", 500))
    reduced = float(await stores.get_param(session, "nboss.cores_per_point_reduced", 0.05))
    rank_cores = [int(v) for v in (await stores.get_param(session, "nboss.rank_bonus_cores", [50, 25, 10]))]
    rank_limits = [int(v) for v in (await stores.get_param(session, "nboss.rank_limits", [3, 10, 25]))]
    # ресурсы редкие и выше за рейтинг
    rank_items: list[list[dict[str, Any]]] = [
        [{"code": "psi_crystal", "qty": 1}, {"code": "durastal", "qty": 3}],
        [{"code": "energy_crystal", "qty": 2}],
        [{"code": "cobalt_ore", "qty": 2}],
    ]
    faction = await _faction(session, boss.faction_id)
    faction_name = faction.name if faction else "?"
    neutral = await _faction(session, boss.neutral_id)

    rewarded: set[Any] = set()
    for table_name, key in (("урону", dmg_key), ("вкладу", contrib_key)):
        top = await contributions.top_players(session, key, limit=max(rank_limits, default=25))
        for place, (character_id, points) in enumerate(top):
            character = await session.get(Character, character_id)
            if character is None or int(points) <= 0:
                continue
            base_cores = int(
                points * cores_per_point
                if points <= threshold
                else threshold * cores_per_point + (points - threshold) * reduced
            )
            bonus = next(
                (rank_cores[i] for i, lim in enumerate(rank_limits) if place < lim), 0
            )
            cores = base_cores + bonus
            if cores:
                await characters.grant_items(
                    session, character, code="module_core", qty=cores, allow_loss=True
                )
            item_lines: list[str] = []
            for i, lim in enumerate(rank_limits):
                if place < lim and i < len(rank_items):
                    for spec in rank_items[i]:
                        given = await characters.grant_items(
                            session, character, code=str(spec["code"]),
                            qty=int(spec.get("qty", 1)), allow_loss=True,
                        )
                        if given:
                            name = await characters.item_name(session, str(spec["code"]))
                            item_lines.append(f"📦 {given}× {name}")
                    break
            await stores.add_outbox(
                session, character_id=character.id,
                text=(
                    f"🏆 Фракция «{faction_name}» повергла флотилию "
                    f"«{neutral.name if neutral else '?'}»!\n"
                    f"Место в топе по {table_name}: {place + 1} ({int(points):,} очков).\n"
                    f"Награда: {cores} модульных ядер."
                    + ("\n" + "\n".join(item_lines) if item_lines else "")
                ),
            )
            rewarded.add(character.id)
    await contributions.reward_all_contributors(
        session, dmg_key, 0,
        message=(
            f"💀 Флотилия «{neutral.name if neutral else '?'}» разгромлена! "
            f"Общая победа фракции «{faction_name}»."
        ),
        reason="nboss_kill",
    )


# --- вклад -----------------------------------------------------------------------


async def available_amount(session: AsyncSession, character: Character, system_code: str) -> int:
    """Сколько подходящих предметов у игрока для вложения в систему (для кнопок)."""
    spec = SYSTEMS[system_code]["accept"]
    _, rows = await characters.list_inventory(session, character.id)
    from app.models_game import ItemTemplate

    total = 0
    for row in rows:
        if int(row.qty) <= 0:
            continue
        tpl = await session.scalar(sa.select(ItemTemplate).where(ItemTemplate.code == row.code))
        if tpl is None:
            continue
        if spec == "scrap" and row.code != "scrap_metal":
            continue
        if spec == "component" and tpl.category != "component":
            continue
        if spec == "resource" and (tpl.category != "resource" or tpl.rarity not in ("common", "rare")):
            continue
        total += int(row.qty)
    return total


async def invest(
    session: AsyncSession,
    character: Character,
    system_code: str,
    qty: int,
) -> dict[str, Any]:
    """Вложить предметы в объект вклада: списание → очки → уровни → ослабление."""
    if system_code not in SYSTEMS:
        raise DomainError("bad_system", "Неизвестный объект вклада.")
    boss = await current_boss(session, character.faction_id)
    if boss is None:
        raise DomainError("no_faction", "Нужна фракция для вклада.")
    if boss.status != "active" or boss.ends_at <= datetime.now(UTC):
        raise DomainError("boss_ended", "Босс недоступен — цикл окончен.")

    spec = SYSTEMS[system_code]["accept"]
    _, rows = await characters.list_inventory(session, character.id)
    candidates: list[tuple[str, int]] = []
    for row in rows:
        if int(row.qty) <= 0:
            continue
        from app.models_game import ItemTemplate

        tpl = await session.scalar(
            sa.select(ItemTemplate).where(ItemTemplate.code == row.code)
        )
        if tpl is None:
            continue
        if spec == "scrap" and row.code != "scrap_metal":
            continue
        if spec == "component" and tpl.category != "component":
            continue
        if spec == "resource" and (
            tpl.category != "resource" or tpl.rarity not in ("common", "rare")
        ):
            continue
        candidates.append((row.code, int(row.qty)))
    total = sum(q for _, q in candidates)
    if total < 1:
        raise DomainError("nothing_to_give", "Нет подходящих предметов для этого объекта.")
    qty = max(1, min(int(qty), total))

    # списание: равномерно с начала списка (стаки)
    left = qty
    given: list[tuple[str, int]] = []
    for code, have in candidates:
        take = min(have, left)
        if take <= 0:
            continue
        spent = await characters.remove_items(session, character, code=code, qty=take)
        if spent:
            given.append((code, take))
            left -= take
        if left <= 0:
            break
    invested = qty - max(0, left)

    sys_row = await session.get(BossSystem, (boss.id, system_code))
    if sys_row is None:
        sys_row = BossSystem(boss_id=boss.id, system_code=system_code, points=0)
        session.add(sys_row)
    old_level = await system_level(session, boss, system_code)
    sys_row.points = int(sys_row.points) + invested
    new_level = await system_level(session, boss, system_code)

    # осадные сооружения: живое снижение прочности босса при повышении уровня
    if system_code == "siege" and new_level > old_level:
        factor = 0.99 ** (new_level - old_level)
        boss.hp_total = max(1, int(int(boss.hp_total) * factor))
        boss.hp_left = min(int(boss.hp_total), max(1, int(int(boss.hp_left) * factor)))
        await _sync_template(session, boss)

    faction = await _faction(session, boss.faction_id)
    _, contrib_key = event_keys(boss.cycle, faction.code if faction else "?")
    await contributions.contribute(session, contrib_key, character, invested, reason="nboss_contrib")

    await session.flush()
    spent_lines = [
        f"— {take}× {await characters.item_name(session, code)}" for code, take in given
    ]
    return {
        "invested": invested,
        "level": new_level,
        "leveled_up": new_level > old_level,
        "spent_lines": spent_lines,
        "boss": boss,
    }


# --- статус ----------------------------------------------------------------------


async def _last_battle(session: AsyncSession, faction_id: Any) -> NeutralBoss | None:
    """Последняя завершённая битва фракции (идущая сейчас не считается)."""
    cycle = current_cycle()
    now = datetime.now(UTC)
    return await session.scalar(
        sa.select(NeutralBoss)
        .where(
            NeutralBoss.faction_id == faction_id,
            sa.or_(
                NeutralBoss.cycle < cycle,
                NeutralBoss.status != "active",
                NeutralBoss.ends_at <= now,
            ),
        )
        .order_by(NeutralBoss.cycle.desc(), NeutralBoss.created_at.desc())
        .limit(1)
    )


async def calm_status(session: AsyncSession, character: Character) -> dict[str, Any]:
    """Итоги последней битвы + «сейчас спокойно» (босс неактивен)."""
    last = await _last_battle(session, character.faction_id)
    if last is None:
        return {"calm": {"has_last": False}}
    faction = await _faction(session, last.faction_id)
    neutral = await _faction(session, last.neutral_id)
    defeated = last.status == "defeated" or int(last.hp_left) <= 0
    dmg_key, _ = event_keys(last.cycle, faction.code if faction else "?")
    top_raw = await contributions.top_players(session, dmg_key, limit=3)
    top: list[tuple[str, int]] = []
    for cid, points in top_raw:
        char = await session.get(Character, cid)
        top.append((char.name if char else "?", int(points)))
    return {
        "calm": {
            "has_last": True,
            "neutral_name": neutral.name if neutral else "?",
            "defeated": defeated,
            "hp_left": int(last.hp_left),
            "hp_total": int(last.hp_total),
            "top": top,
        }
    }


async def boss_status(session: AsyncSession, character: Character) -> dict[str, Any]:
    boss = await current_boss(session, character.faction_id)
    if boss is None:
        raise DomainError("no_faction", "Нужна фракция для битвы с боссом.")
    active = (
        boss.status == "active"
        and int(boss.hp_left) > 0
        and boss.ends_at > datetime.now(UTC)
    )
    if not active:
        return await calm_status(session, character)
    row = await my_row(session, boss.id, character.id)
    energy, max_energy, next_in = await energy_state(session, boss, row)
    faction = await _faction(session, boss.faction_id)
    neutral = await _faction(session, boss.neutral_id)
    dmg_key, contrib_key = event_keys(boss.cycle, faction.code if faction else "?")
    dmg = await contributions.player_row(session, dmg_key, character.id)
    contrib = await contributions.player_row(session, contrib_key, character.id)
    systems = await systems_overview(session, boss)
    return {
        "boss": boss,
        "neutral_name": neutral.name if neutral else "?",
        "faction_name": faction.name if faction else "?",
        "energy": energy,
        "energy_max": max_energy,
        "next_energy_in": next_in,
        "my_damage": int(dmg.points),
        "my_contrib": int(contrib.points),
        "my_hits": int(row.hits),
        "systems": systems,
        "systems_avail": {c: await available_amount(session, character, c) for c in SYSTEM_ORDER},
        "rounds": int(await stores.get_param(session, "nboss.max_rounds", 10)),
    }


def format_status(data: dict[str, Any]) -> str:
    if "calm" in data:
        return _format_calm(data["calm"])
    boss: NeutralBoss = data["boss"]
    hp_left, hp_total = int(boss.hp_left), int(boss.hp_total)
    pct = 100 * hp_left / max(1, hp_total)
    bar = "■" * int(pct // 10) + "□" * (10 - int(pct // 10))
    hours_left = max(0, int((boss.ends_at - datetime.now(UTC)).total_seconds()) // 3600)
    sys_by_code = {s["code"]: s for s in data["systems"]}
    siege = sys_by_code["siege"]["level"]
    dome = sys_by_code["dome"]["level"]
    targeting = sys_by_code["targeting"]["level"]
    reactors = sys_by_code["reactors"]["level"]
    divider = "▬▬▬▬▬▬▬▬▬▬▬▬▬▬"

    if boss.status != "active" or hp_left <= 0:
        body = f"Прочность: 0 / {hp_total:,}\n💀 Флотилия повержена — фракция празднует победу!"
    else:
        body = f"Прочность: {hp_left:,} / {hp_total:,}\n{bar} {pct:.0f}%"
    lines = [
        f"👹 Флотилия «{data['neutral_name']}» ⚔ «{data['faction_name']}»",
        divider,
        body,
        f"⏳ До конца цикла: ~{hours_left} ч",
        divider,
        "📊 Ваша статистика",
        f"▪ Урон: {data['my_damage']:,} ({data['my_hits']} атак)",
        f"▪ Вклад: {data['my_contrib']:,}",
        (
            f"▪ ⚡ Энергия: {data['energy']}/{data['energy_max']}"
            + (
                f" (след. через {_fmt_duration(data['next_energy_in'])})"
                if data["next_energy_in"]
                else ""
            )
        ),
        divider,
        "🏗 Ослабление от вклада фракции",
        f"▪ Прочность босса: −{siege}%",
        f"▪ Урон босса: −{dome}%",
        f"▪ Ваш урон: +{targeting}%",
        f"▪ Энергия всех: +{reactors}",
    ]
    if boss.status == "active" and hp_left > 0:
        lines += [
            divider,
            (
                f"⚔ «В сражение» — 1⚡ за атаку. Лимит: {data['rounds']} раундов. "
                "Вложите ресурсы во «Вклад», чтобы ослабить флотилию."
            ),
        ]
    return "\n".join(lines)


def _format_calm(calm: dict[str, Any]) -> str:
    """Раздел босса вне битвы: итоги последней + «сейчас спокойно»."""
    divider = "▬▬▬▬▬▬▬▬▬▬▬▬▬▬"
    lines = ["🕊 Сейчас спокойно — битва с боссом не идёт."]
    if not calm.get("has_last"):
        lines += [
            divider,
            "Битв ещё не было. Первый босс появится в среду.",
        ]
        return "\n".join(lines)
    lines += [
        divider,
        f"Последняя битва: флотилия «{calm['neutral_name']}»",
        (
            "Исход: 🏆 победа фракции"
            if calm["defeated"]
            else "Исход: 💀 босс ушёл непобеждённым"
        ),
        f"Прочность босса к концу: {calm['hp_left']:,} / {calm['hp_total']:,}",
    ]
    medals = ("🥇", "🥈", "🥉")
    for place, (name, damage) in enumerate(calm.get("top") or []):
        if place < len(medals):
            lines.append(f"{medals[place]} {name} — {damage:,} урона")
    lines += [divider, "⏳ Новый босс — в среду."]
    return "\n".join(lines)


def format_contrib_menu(
    systems: list[dict[str, Any]], data: dict[str, Any], lang: str = "ru"
) -> str:
    lines = [
        "🏗 Военные объекты фракции — вложите ресурсы, чтобы ослабить флотилию.",
        "Каждый уровень дорожает в геометрической прогрессии.",
        "",
    ]
    for s in systems:
        lines.append(
            f"{s['name']} — ур. {s['level']} ({s['points']} очков)"
            f"\n  {s['desc']}. Следующий уровень: {s['next_cost']} очков."
        )
    lines.append("")
    lines.append("Нажмите объект, затем введите количество (или шаг кнопкой).")
    return "\n".join(lines)


def _fmt_duration(seconds: int) -> str:
    hours, rem = divmod(int(seconds), 3600)
    return f"{hours} ч {rem // 60} мин" if hours else f"{rem // 60} мин"
