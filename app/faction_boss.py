"""Еженедельный босс фракции (0080): общая кооперативная цель без одновременного онлайна.

У каждой основной фракции раз в неделю — гигантский босс с общим пулом HP.
Капитан тратит атаки (лимит в день); урон = боевой потенциал × разброс.
Личный урон даёт майлстоуны (кванты); топ-3 недели при смене недели —
Эоны. Корабль не страдает: босс — тренировочная гонка фракции.
"""
import random
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import economy, stores
from app.models_game import (
    Character,
    Faction,
    FactionBoss,
    FactionBossHit,
)
from app.mutators import current_week
from core.errors import DomainError


async def _previous_week_rewards(session: AsyncSession, faction_id: Any) -> None:
    """При создании босса новой недели — награды топ-3 прошлой недели той же фракции."""
    from datetime import UTC, datetime, timedelta

    prev = (datetime.now(UTC) - timedelta(days=7)).isocalendar()
    prev_week = f"{prev[0]}-W{prev[1]:02d}"
    old = await session.scalar(
        sa.select(FactionBoss).where(
            FactionBoss.faction_id == faction_id, FactionBoss.week == prev_week
        )
    )
    if old is None:
        return
    top = (
        await session.execute(
            sa.select(FactionBossHit.character_id, FactionBossHit.damage)
            .where(FactionBossHit.boss_id == old.id)
            .order_by(FactionBossHit.damage.desc())
            .limit(3)
        )
    ).all()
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
                f"({int(damage)} урона)! Награда: +{eons[place]} Эонов."
            ),
        )


async def current_boss(session: AsyncSession, faction_id: Any) -> FactionBoss:
    """Босс фракции текущей недели (создаётся лениво; HP от числа игроков фракции)."""
    week = current_week()
    boss = await session.scalar(
        sa.select(FactionBoss).where(
            FactionBoss.faction_id == faction_id, FactionBoss.week == week
        )
    )
    if boss is not None:
        return boss
    players = int(
        await session.scalar(
            sa.select(sa.func.count())
            .select_from(Character)
            .where(Character.faction_id == faction_id, Character.status == "active")
        )
        or 0
    )
    hp_total = max(
        int(await stores.get_param(session, "boss.hp_min", 100000)),
        players * int(await stores.get_param(session, "boss.hp_per_player", 25000)),
    )
    boss = FactionBoss(
        faction_id=faction_id, week=week, hp_total=hp_total, hp_left=hp_total
    )
    session.add(boss)
    await session.flush()
    await _previous_week_rewards(session, faction_id)
    return boss


async def my_hit(session: AsyncSession, boss_id: Any, character_id: Any) -> FactionBossHit:
    row = await session.get(FactionBossHit, (boss_id, character_id))
    if row is None:
        row = FactionBossHit(boss_id=boss_id, character_id=character_id)
        session.add(row)
        await session.flush()
    return row


async def attack(session: AsyncSession, character: Character, rng: random.Random) -> dict[str, Any]:
    """Атака босса фракции: урон = боевой потенциал × разброс; лимит атак в день."""
    if character.faction_id is None:
        raise DomainError("no_faction", "Нужна фракция для битвы с боссом.")
    boss = await current_boss(session, character.faction_id)
    if boss.hp_left <= 0:
        raise DomainError("boss_dead", "Босс этой недели уже повержен — ждите нового по понедельнику.")

    day_key = f"boss_day_{current_week()}"
    state = dict(character.daily_state or {})
    if state.get("boss_day") != day_key:
        state = {**state, "boss_day": day_key, "boss_hits": 0}
    limit = int(await stores.get_param(session, "boss.attacks_per_day", 3))
    if int(state.get("boss_hits", 0)) >= limit:
        raise DomainError("boss_limit", f"Атаки на сегодня исчерпаны (лимит {limit}). Завтра — новые.")

    from app.modules import character_combat_potential

    potential = await character_combat_potential(session, character)
    damage = max(1, int(potential * rng.uniform(0.9, 1.2)))
    boss.hp_left = max(0, int(boss.hp_left) - damage)
    state["boss_hits"] = int(state.get("boss_hits", 0)) + 1
    character.daily_state = state

    row = await my_hit(session, boss.id, character.id)
    row.hits = int(row.hits) + 1
    row.damage = int(row.damage) + damage

    lines = [f"⚔️ Удар по боссу: {damage} урона."]
    # майлстоуны личного урона
    milestones = [int(v) for v in (await stores.get_param(session, "boss.milestones", [10000, 50000, 150000]))]
    rewards = [int(v) for v in (await stores.get_param(session, "boss.milestone_rewards", [300, 600, 1200]))]
    claimed = list(row.claimed or [])
    for idx, threshold in enumerate(milestones):
        if int(row.damage) >= threshold and idx not in claimed and idx < len(rewards):
            claimed.append(idx)
            await economy.credit(
                session, character, economy.QUANT, rewards[idx], reason="boss_milestone"
            )
            lines.append(f"🏆 Личный урон {threshold}+: +{rewards[idx]} квантов!")
    row.claimed = claimed
    if boss.hp_left <= 0:
        lines.append("💀 БОСС ПОВЕРЖЕН! Фракция празднует победу.")
    await session.flush()
    return {"damage": damage, "hp_left": int(boss.hp_left), "hp_total": int(boss.hp_total),
            "damage_total": int(row.damage)}


async def boss_status(session: AsyncSession, character: Character) -> dict[str, Any]:
    boss = await current_boss(session, character.faction_id)
    row = await my_hit(session, boss.id, character.id)
    faction = await session.get(Faction, boss.faction_id)
    return {
        "faction": faction.name if faction else "?",
        "week": boss.week,
        "hp_left": int(boss.hp_left),
        "hp_total": int(boss.hp_total),
        "my_damage": int(row.damage),
        "my_hits": int(row.hits),
        "dead": int(boss.hp_left) <= 0,
    }


def format_status(data: dict[str, Any], limit: int) -> str:
    pct = 100 * data["hp_left"] / max(1, data["hp_total"])
    bar = "■" * int(pct // 10) + "□" * (10 - int(pct // 10))
    lines = [
        f"👹 Босс фракции «{data['faction']}» (неделя {data['week']})",
        f"{'ПОВЕРЖЕН' if data['dead'] else f'{data['hp_left']:,} / {data['hp_total']:,} HP'}",
    ]
    if not data["dead"]:
        lines.append(f"{bar} {pct:.0f}%")
        lines.append(f"Ваш урон за неделю: {data['my_damage']:,} ({data['my_hits']} атак)")
        lines.append(f"Атаки сегодня: лимит {limit} — урон равен боевому потенциалу капитана.")
    return "\n".join(lines)
