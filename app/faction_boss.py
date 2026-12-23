"""Еженедельный босс фракции (0082, переделка 0091): вклад через движок событий.

- HP босса считается от суммарного боевого потенциала активных игроков
  фракции: цель — убийство за неделю при нормальной активности
- Атаки тратят энергию (boss.energy_max запас, boss.energy_recharge_sec
  восстановление одной единицы): чем чаще заходишь — тем больше атак и урона
- Бой: обычный пошаговый (крафт, стимы и способности решают), лимит раундов
  (boss.max_rounds); вклад = нанесённый урон, штрафов нет
- Личный урон и вехи — в event_contributions (движок вклада 0091);
  при убийстве босса все участники получают общую награду фракции
"""
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import contributions, economy, stores
from app.models_game import (
    Character,
    EnemyTemplate,
    Faction,
    FactionBoss,
    FactionBossHit,
)
from app.mutators import current_week
from core.errors import DomainError


def event_key_of(week: str, faction_code: str) -> str:
    """Ключ события вклада босса: "boss:<неделя>:<фракция>"."""
    return f"boss:{week}:{faction_code}"


async def _faction_potential(session: AsyncSession, faction_id: Any) -> tuple[int, int]:
    """Суммарный боевой потенциал активных игроков фракции и их число."""
    from app.modules import character_combat_potential

    chars = (
        await session.scalars(
            sa.select(Character).where(
                Character.faction_id == faction_id, Character.status == "active"
            )
        )
    ).all()
    total = 0
    for char in chars:
        total += await character_combat_potential(session, char)
    return total, len(chars)


async def _ensure_boss_template(
    session: AsyncSession, faction: Faction, hp_total: int, avg_potential: int
) -> EnemyTemplate:
    """Шаблон врага-босса на неделю: прочность = HP недели, урон умеренный."""
    code = f"boss_{current_week().replace('-', '_')}_{faction.code}"
    template = await session.scalar(
        sa.select(EnemyTemplate).where(EnemyTemplate.code == code)
    )
    if template is not None:
        return template
    divisor = max(1, int(await stores.get_param(session, "boss.damage_divisor", 3)))
    template = EnemyTemplate(
        code=code,
        name=f"Босс «{faction.name}»",
        category="boss",
        stats={
            "hull": int(hp_total),
            "damage": max(5, int(avg_potential / divisor)),
            "xp": 0,
        },
        abilities=[],
        passives={},
        weaknesses={},
        faction_id=None,
        reputation={},
        status="published",
    )
    session.add(template)
    await session.flush()
    return template


async def _previous_week_rewards(session: AsyncSession, faction: Faction) -> None:
    """При создании босса новой недели — награды топ-3 прошлой недели той же фракции."""
    prev = (datetime.now(UTC) - timedelta(days=7)).isocalendar()
    prev_week = f"{prev[0]}-W{prev[1]:02d}"
    old = await session.scalar(
        sa.select(FactionBoss).where(
            FactionBoss.faction_id == faction.id, FactionBoss.week == prev_week
        )
    )
    if old is None:
        return
    top = await contributions.top_players(
        session, event_key_of(prev_week, faction.code), limit=3
    )
    eons = [int(v) for v in (await stores.get_param(session, "boss.top_eons", [20, 10, 5]))]
    medals = ["🥇", "🥈", "🥉"]
    for place, (cid, damage) in enumerate(top):
        if int(damage) <= 0 or place >= len(eons):
            continue
        character = await session.get(Character, cid)
        if character is None:
            continue
        await economy.credit(
            session, character, economy.EON, eons[place], reason="boss_week_top"
        )
        await stores.add_outbox(
            session,
            character_id=cid,
            text=(
                f"{medals[place]} Топ-{place + 1} урона по боссу фракции за неделю "
                f"({int(damage):,} урона)! Награда: +{eons[place]} Эонов."
            ),
        )


async def current_boss(session: AsyncSession, faction_id: Any) -> FactionBoss:
    """Босс фракции текущей недели (создаётся лениво).

    HP = суммарный потенциал фракции × раунды × hp_factor/10 × атак в неделю / 7 —
    при нормальной активности фракция убивает босса к концу недели.
    """
    week = current_week()
    boss = await session.scalar(
        sa.select(FactionBoss).where(
            FactionBoss.faction_id == faction_id, FactionBoss.week == week
        )
    )
    if boss is not None:
        return boss
    sum_potential, players = await _faction_potential(session, faction_id)
    rounds = int(await stores.get_param(session, "boss.max_rounds", 10))
    factor = float(await stores.get_param(session, "boss.hp_factor", 10))
    attacks_per_week = float(await stores.get_param(session, "boss.attacks_per_week", 35))
    hp_total = max(
        int(await stores.get_param(session, "boss.hp_min", 100000)),
        int(sum_potential * rounds * factor / 10 * attacks_per_week / 7),
    )
    boss = FactionBoss(
        faction_id=faction_id, week=week, hp_total=hp_total, hp_left=hp_total
    )
    session.add(boss)
    await session.flush()
    faction = await session.get(Faction, faction_id)
    if faction is not None:
        avg = int(sum_potential / max(1, players))
        await _ensure_boss_template(session, faction, hp_total, avg)
        await _previous_week_rewards(session, faction)
    return boss


async def my_hit(session: AsyncSession, boss_id: Any, character_id: Any) -> FactionBossHit:
    row = await session.get(FactionBossHit, (boss_id, character_id))
    if row is None:
        max_energy = int(await stores.get_param(session, "boss.energy_max", 5))
        row = FactionBossHit(boss_id=boss_id, character_id=character_id, energy=max_energy)
        session.add(row)
        await session.flush()
    return row


async def _energy_params(session: AsyncSession) -> tuple[int, int]:
    max_energy = int(await stores.get_param(session, "boss.energy_max", 5))
    recharge = int(await stores.get_param(session, "boss.energy_recharge_sec", 10800))
    return max_energy, recharge


async def energy_state(
    session: AsyncSession, row: FactionBossHit
) -> tuple[int, int]:
    """(энергия, секунд до следующей единицы) с учётом восстановления."""
    max_energy, recharge = await _energy_params(session)
    energy = min(max_energy, int(row.energy))
    if row.energy_at is None:
        return energy, 0
    elapsed = (datetime.now(UTC) - row.energy_at).total_seconds()
    gained = max(0, int(elapsed // recharge)) if energy < max_energy else 0
    energy = min(max_energy, energy + gained)
    next_in = 0 if energy >= max_energy else int(recharge - (elapsed % recharge))
    return energy, next_in


async def attack(session: AsyncSession, character: Character) -> dict[str, Any]:
    """Начать бой с боссом: реальный пошаговый бой, лимит раундов, 1 энергия."""
    if character.faction_id is None:
        raise DomainError("no_faction", "Нужна фракция для битвы с боссом.")
    boss = await current_boss(session, character.faction_id)
    if boss.hp_left <= 0:
        raise DomainError(
            "boss_dead", "Босс этой недели уже повержен — новый появится в понедельник."
        )
    row = await my_hit(session, boss.id, character.id)
    max_energy, _ = await _energy_params(session)
    energy, next_in = await energy_state(session, row)
    if energy < 1:
        hours, rem = divmod(next_in, 3600)
        wait = f"{hours} ч {rem // 60} мин" if hours else f"{rem // 60} мин"
        raise DomainError("boss_no_energy", f"Энергия на исходе — следующая атака через {wait}.")
    row.energy = energy - 1
    if row.energy_at is None or energy >= max_energy:
        # запас был полным (или часы не заведены) — отсчёт восстановления с момента траты
        row.energy_at = datetime.now(UTC)

    faction = await session.get(Faction, character.faction_id)
    assert faction is not None
    template = await _ensure_boss_template(
        session, faction, int(boss.hp_total), avg_potential=0
    )
    # прочность шаблона = HP недели; при повторном входе в тот же бой недели
    # шаблон уже с полным HP — вклад считается по урону, а не по убийству.

    from app import battles

    row.last_attempt_at = datetime.now(UTC)
    row.hits = int(row.hits) + 1
    battle = await battles.start_battle(
        session,
        character,
        enemy_code=template.code,
        scale_to_player=False,
        boss=True,
    )
    rounds = int(battle.state.get("boss_max_rounds", 10))
    await session.flush()
    return {"battle_id": str(battle.id), "rounds": rounds}


async def record_damage(
    session: AsyncSession, character: Character, damage: int, *, killed: bool
) -> dict[str, Any]:
    """Зачесть урон по боссу фракции игрока: глобальный HP + вклад + вехи."""
    if character.faction_id is None or damage <= 0:
        return {"hp_left": 0, "hp_total": 0, "reward_lines": []}
    boss = await current_boss(session, character.faction_id)
    boss.hp_left = max(0, int(boss.hp_left) - int(damage))
    from app.quests import track

    await track(session, character, "boss_fight")  # цель разведки недели

    faction = await session.get(Faction, character.faction_id)
    key = event_key_of(boss.week, faction.code if faction else "?")
    milestones = [int(v) for v in (await stores.get_param(session, "boss.milestones", [10000, 50000, 150000]))]
    rewards = [int(v) for v in (await stores.get_param(session, "boss.milestone_rewards", [300, 600, 1200]))]
    items_cfg = (await stores.get_param(session, "boss.milestone_items", [])) or []
    result = await contributions.contribute(
        session, key, character, int(damage),
        milestones=milestones, milestone_rewards=rewards, milestone_items=items_cfg,
        reason="boss",
    )

    reward_lines: list[str] = []
    # гарантированная награда за попытку: даже без майлстоунов бой окупается
    attempt_reward = int(await stores.get_param(session, "boss.attempt_reward_quant", 75))
    if attempt_reward:
        await economy.credit(
            session, character, economy.QUANT, attempt_reward, reason="boss_attempt"
        )
        reward_lines.append(f"— 🪙 +{attempt_reward} квантов за атаку")
    reward_lines.extend(result["reward_lines"])

    if int(boss.hp_left) <= 0 and not killed:
        killed = True
    if killed:
        # общая награда фракции: всем, кто вносил урон
        kill_reward = int(await stores.get_param(session, "boss.kill_reward_quant", 500))
        await contributions.reward_all_contributors(
            session, key, kill_reward,
            message="💀 Фракция повергла босса недели! Ваш вклад в победу засчитан.",
            reason="boss_kill",
        )
    await session.flush()
    return {
        "hp_left": int(boss.hp_left),
        "hp_total": int(boss.hp_total),
        "reward_lines": reward_lines,
        "killed": int(boss.hp_left) <= 0,
    }


async def boss_status(session: AsyncSession, character: Character) -> dict[str, Any]:
    boss = await current_boss(session, character.faction_id)
    row = await my_hit(session, boss.id, character.id)
    faction = await session.get(Faction, boss.faction_id)
    rounds = int(await stores.get_param(session, "boss.max_rounds", 10))
    max_energy, _ = await _energy_params(session)
    energy, next_in = await energy_state(session, row)
    key = event_key_of(boss.week, faction.code if faction else "?")
    contribution = await contributions.player_row(session, key, character.id)
    milestones = [int(v) for v in (await stores.get_param(session, "boss.milestones", [10000, 50000, 150000]))]
    my_damage = int(contribution.points)
    next_milestone = next((m for m in milestones if my_damage < m), None)
    return {
        "faction": faction.name if faction else "?",
        "week": boss.week,
        "hp_left": int(boss.hp_left),
        "hp_total": int(boss.hp_total),
        "my_damage": my_damage,
        "my_hits": int(row.hits),
        "dead": int(boss.hp_left) <= 0,
        "rounds": rounds,
        "energy": energy,
        "energy_max": max_energy,
        "next_energy_in": next_in,
        "next_milestone": next_milestone,
    }


def _fmt_duration(seconds: int) -> str:
    hours, rem = divmod(int(seconds), 3600)
    return f"{hours} ч {rem // 60} мин" if hours else f"{rem // 60} мин"


def format_status(data: dict[str, Any], _limit: int = 0) -> str:
    pct = 100 * data["hp_left"] / max(1, data["hp_total"])
    bar = "■" * int(pct // 10) + "□" * (10 - int(pct // 10))
    lines = [
        f"👹 Босс фракции «{data['faction']}» (неделя {data['week']})",
        f"{'💀 ПОВЕРЖЕН' if data['dead'] else f'{data['hp_left']:,} / {data['hp_total']:,} HP'}",
    ]
    if not data["dead"]:
        lines.append(f"{bar} {pct:.0f}%")
        lines.append(
            f"Ваш урон за неделю: {data['my_damage']:,} ({data['my_hits']} атак)"
        )
        if data.get("next_milestone"):
            left = int(data["next_milestone"]) - int(data["my_damage"])
            lines.append(f"До следующей вехи ({int(data['next_milestone']):,}): {left:,} урона")
        lines.append(
            f"⚡ Энергия: {data['energy']}/{data['energy_max']}"
            + (f" (следующая через {_fmt_duration(data['next_energy_in'])})"
               if data["next_energy_in"] else "")
        )
        lines.append(
            f"Правила: реальный бой, лимит {data['rounds']} раундов — "
            "вливайте максимум урона. Штрафов нет."
        )
        lines.append(
            "Кнопка «Удар по боссу» — 1 энергия за атаку."
            if data["energy"] else "Энергия на исходе — загляните позже."
        )
    return "\n".join(lines)
