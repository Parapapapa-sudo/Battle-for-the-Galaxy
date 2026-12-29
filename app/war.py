"""Циклическая война фракций (ТЗ: docs/04-faction-war.md).

Стадии: tension (отношения падают до порога) → prep (сбор ресурсов, 72ч) →
war (операции, 48ч) → finished (награды + баффы победителя). Одна активная
запись FactionWar за раз. Вклад: сдача ресурсов (donation), PvE-операции
(operation), задел под PvP (pvp, war.pvp_enabled).

Таймер war_phase: один на цикл, пересоздаётся на каждой смене стадии;
начало следующего цикла — по понедельникам (первый запуск — сразу после деплоя).
"""
import random
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import economy, stores
from app.models import Timer
from app.models_game import (
    Character,
    CharacterTitle,
    Faction,
    FactionWar,
    FactionWarParticipant,
)
from core.errors import DomainError

STAGE_TENSION = "tension"
STAGE_PREP = "prep"
STAGE_WAR = "war"
STAGE_FINISHED = "finished"

_SIDE_A = "a"
_SIDE_B = "b"


# --- чтение состояния -----------------------------------------------------------


async def legacy_enabled(session: AsyncSession) -> bool:
    """Старый цикл tension/prep/war выведен из активной игры (0100):
    флаг war.legacy_enabled, по умолчанию выключен. Неделя фронта — в front_war."""
    return bool(await stores.get_param(session, "war.legacy_enabled", False))


async def active_war(session: AsyncSession) -> FactionWar | None:
    if not await legacy_enabled(session):
        return None
    return await session.scalar(
        sa.select(FactionWar).where(FactionWar.stage != STAGE_FINISHED)
        .order_by(FactionWar.cycle_no.desc()).limit(1)
    )


def side_of(war: FactionWar, faction_id: uuid.UUID) -> str | None:
    if war.faction_a_id == faction_id:
        return _SIDE_A
    if war.faction_b_id == faction_id:
        return _SIDE_B
    return None


async def relations_frozen(
    session: AsyncSession, faction_a_id: uuid.UUID, faction_b_id: uuid.UUID
) -> bool:
    """Отношения пары не двигаются на стадиях prep/war (ТЗ)."""
    war = await active_war(session)
    if war is None or war.stage == STAGE_TENSION:
        return False
    pair = {war.faction_a_id, war.faction_b_id}
    return faction_a_id in pair and faction_b_id in pair


async def active_buff_pct(session: AsyncSession, faction_id: uuid.UUID) -> float:
    """Действующий бафф фракции (+кванты/ядра за бой), % — из последней войны."""
    war = await session.scalar(
        sa.select(FactionWar).where(
            FactionWar.stage == STAGE_FINISHED,
            FactionWar.winner_id.isnot(None),
            sa.or_(
                FactionWar.faction_a_id == faction_id,
                FactionWar.faction_b_id == faction_id,
            ),
        ).order_by(FactionWar.finished_at.desc()).limit(1)
    )
    if war is None or war.finished_at is None:
        return 0.0
    days = int(await stores.get_param(session, "war.buff_days", 7))
    finished = war.finished_at
    if finished.tzinfo is None:
        finished = finished.replace(tzinfo=UTC)
    if (datetime.now(UTC) - finished).total_seconds() > days * 86400:
        return 0.0
    pct = await stores.get_param(
        session,
        "war.winner_buff_pct" if war.winner_id == faction_id else "war.loser_buff_pct",
        10 if war.winner_id == faction_id else 5,
    )
    return float(pct)


# --- цикл и стадии --------------------------------------------------------------


def _next_monday() -> datetime:
    now = datetime.now(UTC)
    days = (7 - now.weekday()) % 7 or 7
    nxt = now + timedelta(days=days)
    return nxt.replace(hour=0, minute=0, second=0, microsecond=0)


async def _schedule_phase_timer(session: AsyncSession, war: FactionWar) -> None:
    # один таймер на цикл: гасим старые pending war_phase безусловно
    await session.execute(
        sa.update(Timer)
        .where(Timer.type == "war_phase", Timer.status == "pending")
        .values(status="cancelled")
    )
    session.add(
        Timer(type="war_phase", payload={"war_id": str(war.id)}, fires_at=war.phase_ends_at)
    )


async def _notify_factions(
    session: AsyncSession, war: FactionWar, text: str, *, both: bool = True
) -> None:
    faction_ids = [war.faction_a_id, war.faction_b_id] if both else [war.faction_a_id]
    characters = (
        await session.scalars(
            sa.select(Character.id).where(
                Character.faction_id.in_(faction_ids), Character.status == "active"
            )
        )
    ).all()
    for cid in characters:
        await stores.add_outbox(session, character_id=cid, text=text)


async def _faction_names(session: AsyncSession, war: FactionWar) -> tuple[str, str]:
    fa = await session.get(Faction, war.faction_a_id)
    fb = await session.get(Faction, war.faction_b_id)
    return (fa.name if fa else "?", fb.name if fb else "?")


async def start_cycle(session: AsyncSession, *, rng: random.Random | None = None) -> FactionWar:
    """Начать новый цикл: пара основных фракций с наихудшими отношениями."""
    if not await legacy_enabled(session):
        raise DomainError("legacy_disabled", "Старый цикл войны выведен из игры.")
    if await active_war(session) is not None:
        raise DomainError("war_active", "Цикл войны уже идёт.")
    from app import reputation as reputation_app

    mains = (
        await session.scalars(sa.select(Faction).where(Faction.kind == "main"))
    ).all()
    worst: tuple[Faction, Faction, int] | None = None
    for i, fa in enumerate(mains):
        for fb in mains[i + 1 :]:
            value = await reputation_app.relation_value(session, fa.id, fb.id)
            if worst is None or value < worst[2]:
                worst = (fa, fb, value)
    if worst is None:
        raise DomainError("no_pair", "Недостаточно основных фракций для войны.")
    fa, fb, _ = worst
    max_cycle = await session.scalar(sa.select(sa.func.max(FactionWar.cycle_no))) or 0
    tension_days = float(await stores.get_param(session, "war.tension_max_days", 5))
    war = FactionWar(
        cycle_no=int(max_cycle) + 1,
        faction_a_id=fa.id,
        faction_b_id=fb.id,
        stage=STAGE_TENSION,
        phase_ends_at=datetime.now(UTC) + timedelta(days=tension_days),
    )
    session.add(war)
    await session.flush()
    await _schedule_phase_timer(session, war)
    await _notify_factions(
        session, war,
        f"⚔️ Напряжение нарастает: отношения «{fa.name}» и «{fb.name}\" катятся к войне. "
        "Провокации на границах и стычки ухудшают положение — война начнётся, "
        "когда отношения достигнут точки невозврата.",
    )
    await session.flush()
    return war


async def _relation_value(
    session: AsyncSession, war: FactionWar
) -> int:
    from app import reputation as reputation_app

    return await reputation_app.relation_value(session, war.faction_a_id, war.faction_b_id)


async def _enter_prep(session: AsyncSession, war: FactionWar) -> None:
    war.stage = STAGE_PREP
    prep_days = float(await stores.get_param(session, "war.prep_days", 3))
    war.phase_ends_at = datetime.now(UTC) + timedelta(days=prep_days)
    await _schedule_phase_timer(session, war)
    goal = int(await stores.get_param(session, "war.prep_goal_points", 100000))
    name_a, name_b = await _faction_names(session, war)
    await _notify_factions(
        session, war,
        f"⚔️ ВОЙНА НЕИЗБЕЖНА: «{name_a}» против «{name_b}\"!\n\n"
        f"Стадия подготовки: сдайте ресурсы фракции (команда «сдать»). "
        f"Цель каждой стороны — {goal} очков снабжения. "
        "Вклад каждого фракционера усилит факцию на стадии войны.",
    )
    await session.flush()


def _milestone_buffs(war: FactionWar, goal: int, pct_per: float) -> tuple[float, float]:
    goal = max(1, goal)

    def buff(done: int) -> float:
        return sum(pct_per for mark in (0.25, 0.5, 0.75, 1.0) if done >= goal * mark)

    return buff(war.prep_a), buff(war.prep_b)


async def _enter_war(session: AsyncSession, war: FactionWar) -> None:
    goal = int(await stores.get_param(session, "war.prep_goal_points", 100000))
    pct_per = float(await stores.get_param(session, "war.prep_buff_per_milestone", 5))
    war.buff_a, war.buff_b = _milestone_buffs(war, goal, pct_per)
    overflow_rate = float(await stores.get_param(session, "war.overflow_rate", 0.5))
    war.score_a = int(max(0, war.prep_a - goal) * overflow_rate)
    war.score_b = int(max(0, war.prep_b - goal) * overflow_rate)
    war.stage = STAGE_WAR
    war_days = float(await stores.get_param(session, "war.war_days", 2))
    war.phase_ends_at = datetime.now(UTC) + timedelta(days=war_days)
    await _schedule_phase_timer(session, war)
    name_a, name_b = await _faction_names(session, war)
    await _notify_factions(
        session, war,
        f"🔥 ВОЙНА: «{name_a}» против «{name_b}\"!\n\n"
        f"Счёт: {name_a} {war.score_a} : {war.score_b} {name_b}.\n"
        "Очки приносят победы над силами противника в экспедициях, оборонные "
        "операции и уклонение от роя. Усиление от снабжения: "
        f"+{war.buff_a:.0f}% / +{war.buff_b:.0f}%.",
    )
    await session.flush()


async def _finish(session: AsyncSession, war: FactionWar) -> None:
    war.stage = STAGE_FINISHED
    war.finished_at = datetime.now(UTC)
    if war.score_a > war.score_b:
        war.winner_id = war.faction_a_id
    elif war.score_b > war.score_a:
        war.winner_id = war.faction_b_id
    # ничья: winner NULL — обеим «утешение»
    await _grant_rewards(session, war)
    # следующий цикл — по понедельнику
    session.add(Timer(type="war_phase", payload={}, fires_at=_next_monday()))
    name_a, name_b = await _faction_names(session, war)
    if war.winner_id is not None:
        winner_name = name_a if war.winner_id == war.faction_a_id else name_b
        result = f"🏆 Победила фракция «{winner_name}»!"
    else:
        result = "🤝 Война завершилась вничью."
    await _notify_factions(
        session, war,
        f"⚔️ Война «{name_a}» — «{name_b}\" окончена.\n{result}\n"
        f"Итоговый счёт: {name_a} {war.score_a} : {war.score_b} {name_b}.\n"
        "Личные награды начислены по вкладу. Бафф фракции действует 7 дней.",
    )
    await session.flush()


async def phase_tick(session: AsyncSession, payload: dict[str, Any]) -> None:
    """Таймер смены стадии (+ старт цикла по расписанию, + дрейф отношений).

    Старый цикл выключен флагом war.legacy_enabled — таймер гасится без ошибок."""
    if not await legacy_enabled(session):
        return
    war_id = payload.get("war_id")
    war = None
    if war_id:
        war = await session.get(FactionWar, uuid.UUID(str(war_id)))
    if war is None:
        # стартовый/недельный таймер: начинаем цикл, если нет активного
        if await active_war(session) is None:
            try:
                await start_cycle(session)
            except DomainError:
                # контент не готов (нет пары основных фракций) — пробуем позже
                session.add(
                    Timer(
                        type="war_phase",
                        payload={},
                        fires_at=datetime.now(UTC) + timedelta(hours=1),
                    )
                )
                await session.flush()
        return
    if war.stage == STAGE_FINISHED:
        return
    await _drift_relations(session, war)
    threshold = int(await stores.get_param(session, "war.relation_threshold", -20000))
    if war.stage == STAGE_TENSION:
        if (await _relation_value(session, war)) <= threshold:
            await _enter_prep(session, war)
        else:
            # таймаут: война объявляется принудительно (цикл предсказуем — ТЗ)
            await _enter_prep(session, war)
    elif war.stage == STAGE_PREP:
        await _enter_war(session, war)
    elif war.stage == STAGE_WAR:
        await _finish(session, war)


async def _drift_relations(session: AsyncSession, war: FactionWar) -> None:
    """Восстановление отношений у пар вне активного цикла (+recovery/день)."""
    from app import reputation as reputation_app

    recovery = int(await stores.get_param(session, "war.relation_recovery_per_day", 100))
    war_pair = {war.faction_a_id, war.faction_b_id}
    mains = (await session.scalars(sa.select(Faction).where(Faction.kind == "main"))).all()
    for i, fa in enumerate(mains):
        for fb in mains[i + 1 :]:
            if {fa.id, fb.id} == war_pair:
                continue
            value = await reputation_app.relation_value(session, fa.id, fb.id)
            if value < 0:
                await reputation_app.adjust_relation(session, fa.id, fb.id, min(recovery, -value))


# --- вклад ----------------------------------------------------------------------


async def _participant(
    session: AsyncSession, war: FactionWar, character: Character
) -> FactionWarParticipant | None:
    side = side_of(war, character.faction_id)
    if side is None:
        return None
    row = await session.get(FactionWarParticipant, (war.id, character.id))
    if row is None:
        row = FactionWarParticipant(
            war_id=war.id, character_id=character.id, faction_id=character.faction_id
        )
        session.add(row)
        await session.flush()
    return row


async def _underdog_multiplier(session: AsyncSession, war: FactionWar, side: str) -> float:
    """Паритет: у меньшей фракции очки весом больше (макс +50%, ТЗ)."""
    counts = dict(
        (
            await session.execute(
                sa.select(FactionWarParticipant.faction_id, sa.func.count())
                .where(FactionWarParticipant.war_id == war.id)
                .group_by(FactionWarParticipant.faction_id)
            )
        ).all()
    )
    a = counts.get(war.faction_a_id, 0)
    b = counts.get(war.faction_b_id, 0)
    if a == 0 or b == 0:
        return 1.0
    hi, lo = (a, b) if a >= b else (b, a)
    deficit = (hi - lo) / max(hi, 1)
    cap = float(await stores.get_param(session, "war.underdog_bonus_cap", 50)) / 100
    bonus = min(deficit, cap) if (side == _SIDE_B) == (b <= a) else 0.0
    return 1.0 + bonus


async def add_points(
    session: AsyncSession,
    war: FactionWar,
    character: Character,
    *,
    source: str,
    points: int,
) -> None:
    """Очки операции/pvp: личный вклад + счёт фракции (с underdog и баффом)."""
    side = side_of(war, character.faction_id)
    if side is None or points <= 0:
        return
    row = await _participant(session, war, character)
    if row is None:
        return
    setattr(row, f"{source}_points", int(getattr(row, f"{source}_points")) + points)
    buff = war.buff_a if side == _SIDE_A else war.buff_b
    adjusted = int(points * (1 + buff / 100) * await _underdog_multiplier(session, war, side))
    if side == _SIDE_A:
        war.score_a += adjusted
    else:
        war.score_b += adjusted
    await session.flush()


async def donate(
    session: AsyncSession, character: Character, code: str, qty: int
) -> dict[str, Any]:
    """Сдача ресурсов фракции (стадия подготовки): очки = референс-цена в квантах."""
    war = await active_war(session)
    if war is None or war.stage != STAGE_PREP:
        raise DomainError("no_war_prep", "Сдача ресурсов доступна на стадии подготовки к войне.")
    side = side_of(war, character.faction_id)
    if side is None:
        raise DomainError("not_in_war", "Ваша фракция не участвует в текущем цикле войны.")
    from app import characters as characters_app

    if qty <= 0:
        raise DomainError("bad_qty", "Количество: не меньше 1.")
    from app.models_game import ItemTemplate

    item = await session.scalar(sa.select(ItemTemplate).where(ItemTemplate.code == code))
    if item is None or not item.sellable:
        raise DomainError("no_price", f"«{code}» не принимается фракцией.")
    price = int(
        await stores.get_param(session, f"war.donate_points_{item.rarity}", 1)
    )
    if price <= 0:
        raise DomainError("no_price", f"«{item.name}» не принимается фракцией.")
    removed = await characters_app.remove_items(session, character, code=code, qty=qty)
    if removed <= 0:
        raise DomainError("no_item", f"Нет «{code}» в инвентаре.")
    points = removed * price
    from app import perks as perks_app

    points = max(1, int(round(points * perks_app.donate_points_mult(character))))  # «Снабженец»
    row = await _participant(session, war, character)
    assert row is not None
    row.donation_points = int(row.donation_points) + points
    if side == _SIDE_A:
        war.prep_a += points
    else:
        war.prep_b += points
    goal = int(await stores.get_param(session, "war.prep_goal_points", 100000))
    from app.quests import track

    await track(session, character, "war_donate")
    # репутация с фракцией: сдача ресурсов — основной источник (корабли гейтуются по ней)
    from app import reputation as reputation_app

    rep_gain = points // 50
    if rep_gain > 0:
        faction = await session.get(Faction, character.faction_id)
        if faction is not None:
            await reputation_app.apply_deltas(
                session, character, {faction.code: rep_gain}, character.lang
            )
    await session.flush()
    return {
        "points": points,
        "qty": removed,
        "progress": war.prep_a if side == _SIDE_A else war.prep_b,
        "goal": goal,
    }


async def on_provocation(session: AsyncSession, character: Character) -> None:
    """Исход «провокации»: ухудшение отношений войны на стадии напряжения."""
    war = await active_war(session)
    if war is None or war.stage != STAGE_TENSION:
        return
    if side_of(war, character.faction_id) is None:
        return
    delta = int(await stores.get_param(session, "war.provocation_relation", -100))
    from app import reputation as reputation_app

    await reputation_app.adjust_relation(
        session, war.faction_a_id, war.faction_b_id, delta
    )


async def on_battle_won(
    session: AsyncSession,
    character: Character,
    *,
    enemy_faction: str | None,
    enemy_code: str | None = None,
    category: str,
) -> int:
    """Победа в бою на стадии войны: очки, если враг — противник по циклу
    (или флагман противника, у которого faction_id NULL)."""
    war = await active_war(session)
    if war is None or war.stage != STAGE_WAR:
        return 0
    if side_of(war, character.faction_id) is None:
        return 0
    is_flagship = enemy_faction is None and enemy_code == "war_flagship"
    if not is_flagship:
        if enemy_faction is None:
            return 0
        enemy = await session.scalar(
            sa.select(Faction).where(Faction.code == enemy_faction)
        )
        if enemy is None or side_of(war, enemy.id) is None:
            return 0
    base = int(await stores.get_param(session, f"war.points_{category}", 100))
    if is_flagship:
        base += int(await stores.get_param(session, "war.points_flagship_kill", 2000))
    await add_points(session, war, character, source="operation", points=base)
    return base


async def on_operation_done(
    session: AsyncSession, character: Character, *, kind: str
) -> None:
    """Оборонные операции (dodge/search) на стадии войны."""
    war = await active_war(session)
    if war is None or war.stage != STAGE_WAR:
        return
    if side_of(war, character.faction_id) is None:
        return
    points = int(await stores.get_param(session, f"war.points_{kind}", 150))
    await add_points(session, war, character, source="operation", points=points)


# --- флагман --------------------------------------------------------------------


async def flagship_pending(session: AsyncSession, character: Character) -> bool:
    """Доступна ли встреча с флагманом противника (1 раз за цикл на сторону)."""
    war = await active_war(session)
    if war is None or war.stage != STAGE_WAR:
        return False
    side = side_of(war, character.faction_id)
    if side is None:
        return False
    return not (war.flagship_a_done if side == _SIDE_A else war.flagship_b_done)


async def mark_flagship_done(session: AsyncSession, war: FactionWar, side: str) -> None:
    if side == _SIDE_A:
        war.flagship_a_done = True
    else:
        war.flagship_b_done = True
    await session.flush()


# --- награды --------------------------------------------------------------------


async def _grant_rewards(session: AsyncSession, war: FactionWar) -> None:
    tier2_eons = int(await stores.get_param(session, "war.tier2_eons", 10))
    tier3_eons = int(await stores.get_param(session, "war.tier3_eons", 30))
    top10_eons = int(await stores.get_param(session, "war.top10_eons", 20))
    rows = (
        await session.scalars(
            sa.select(FactionWarParticipant).where(FactionWarParticipant.war_id == war.id)
        )
    ).all()
    totals: list[tuple[FactionWarParticipant, int]] = [
        (r, int(r.donation_points) + int(r.operation_points) + int(r.pvp_points)) for r in rows
    ]
    winner_top = sorted(
        (t for t in totals if t[0].faction_id == war.winner_id),
        key=lambda t: t[1], reverse=True,
    )[:10]
    winner_top_ids = {t[0].character_id for t in winner_top}
    for row, total in totals:
        if row.rewards_granted or total <= 0:
            continue
        character = await session.get(Character, row.character_id)
        if character is None:
            continue
        quants = total
        cores = total // 100
        await economy.credit(session, character, economy.QUANT, quants, reason="war_reward")
        # ядра — предметом
        from app import characters as characters_app

        await characters_app.grant_items(
            session, character, code="module_core", qty=cores, allow_loss=True
        )
        eons = 0
        titles: list[str] = []
        if total >= 500:
            titles.append("war_veteran")
        if total >= 2000:
            titles.append("war_hero")
            eons += tier2_eons
        if total >= 5000:
            titles.append("war_legend")
            eons += tier3_eons
        if row.character_id in winner_top_ids:
            titles.append("war_cycle_legend")
            eons += top10_eons
        if eons:
            await economy.credit(session, character, economy.EON, eons, reason="war_reward")
        owned = set(
            (await session.scalars(
                sa.select(CharacterTitle.title_code).where(
                    CharacterTitle.character_id == character.id
                )
            )).all()
        )
        new_titles = [t for t in titles if t not in owned]
        for code in new_titles:
            session.add(CharacterTitle(character_id=character.id, title_code=code))
        name_a, name_b = await _faction_names(session, war)
        lines = [
            f"⚔️ Война «{name_a}» — «{name_b}\" завершена.",
            f"Ваш вклад: {total} очков.",
            f"— 🪙 +{quants} квантов",
        ]
        if cores:
            lines.append(f"— 🔧 +{cores} модульных ядер")
        if eons:
            lines.append(f"— 💎 +{eons} Эонов")
        if new_titles:
            lines.append("— 🏅 новые титулы: " + ", ".join(new_titles))
        await stores.add_outbox(session, character_id=character.id, text="\n".join(lines))
        row.rewards_granted = True
    await session.flush()


# --- сводка для UI ---------------------------------------------------------------


_STAGE_NAMES = {
    STAGE_TENSION: "напряжение",
    STAGE_PREP: "подготовка",
    STAGE_WAR: "война",
    STAGE_FINISHED: "завершена",
}


async def war_summary_text(session: AsyncSession, character: Character) -> str:
    """Человекочитаемая сводка цикла войны для чата (команда «война»)."""
    war = await active_war(session)
    if war is None:
        return (
            "⚔️ Сейчас войны нет. Отношения между фракциями постепенно восстанавливаются."
        )
    name_a, name_b = await _faction_names(session, war)
    goal = int(await stores.get_param(session, "war.prep_goal_points", 100000))
    lines = [
        f"⚔️ Война фракций (цикл №{war.cycle_no}): «{name_a}» против «{name_b}»",
        f"Стадия: {_STAGE_NAMES.get(war.stage, war.stage)}.",
    ]
    if war.stage == STAGE_TENSION:
        threshold = int(await stores.get_param(session, "war.relation_threshold", -20000))
        value = await _relation_value(session, war)
        lines.append(f"Отношения фракций: {value} (точка невозврата: {threshold}).")
        lines.append("Провокации на границах приближают войну.")
    elif war.stage == STAGE_PREP:
        lines.append(
            f"Снабжение: «{name_a}» {war.prep_a}/{goal} · «{name_b}» {war.prep_b}/{goal}"
        )
        lines.append("Сдайте ресурсы фракции: команда «сдать <код> [количество|all]».")
    elif war.stage == STAGE_WAR:
        lines.append(f"Счёт: «{name_a}» {war.score_a} : {war.score_b} «{name_b}»")
        lines.append(
            f"Усиление от снабжения: +{war.buff_a:.0f}% / +{war.buff_b:.0f}%."
        )
        lines.append(
            "Очки приносят победы над силами противника, оборонные операции "
            "и уничтожение флагмана."
        )
    row = await session.get(FactionWarParticipant, (war.id, character.id))
    if row is not None:
        total = (
            int(row.donation_points) + int(row.operation_points) + int(row.pvp_points)
        )
        lines.append(f"Ваш вклад: {total} очков.")
    elif side_of(war, character.faction_id) is None:
        lines.append("Ваша фракция не участвует в этом цикле.")
    return "\n".join(lines)


async def war_status(session: AsyncSession, character: Character) -> dict[str, Any]:
    war = await active_war(session)
    if war is None:
        last = await session.scalar(
            sa.select(FactionWar).where(FactionWar.stage == STAGE_FINISHED)
            .order_by(FactionWar.cycle_no.desc()).limit(1)
        )
        return {"active": False, "last": await _war_public(session, last)}
    row = await session.get(FactionWarParticipant, (war.id, character.id))
    goal = int(await stores.get_param(session, "war.prep_goal_points", 100000))
    return {
        "active": True,
        "war": await _war_public(session, war),
        "goal": goal,
        "my_donation": int(row.donation_points) if row else 0,
        "my_operations": int(row.operation_points) if row else 0,
    }


async def _war_public(
    session: AsyncSession, war: FactionWar | None
) -> dict[str, Any] | None:
    if war is None:
        return None
    fa = await session.get(Faction, war.faction_a_id)
    fb = await session.get(Faction, war.faction_b_id)
    return {
        "cycle_no": war.cycle_no,
        "stage": war.stage,
        "faction_a": fa.name if fa else "?",
        "faction_b": fb.name if fb else "?",
        "prep_a": war.prep_a,
        "prep_b": war.prep_b,
        "score_a": war.score_a,
        "score_b": war.score_b,
        "buff_a": war.buff_a,
        "buff_b": war.buff_b,
        "winner_id": str(war.winner_id) if war.winner_id else None,
        "phase_ends_at": str(war.phase_ends_at),
    }


# --- патруль границы (стадия напряжения) ------------------------------------------


async def patrol_available(session: AsyncSession, character: Character) -> bool:
    """Патруль доступен: стадия напряжения, игрок в паре войны, кулдаун истёк."""
    if character.last_patrol_at is None:
        cooldown_ok = True
    else:
        cooldown = int(await stores.get_param(session, "war.patrol_cooldown_sec", 72000))
        from datetime import UTC as _UTC

        elapsed = (datetime.now(_UTC) - character.last_patrol_at).total_seconds()
        cooldown_ok = elapsed >= cooldown
    if not cooldown_ok:
        return False
    war = await active_war(session)
    return (
        war is not None
        and war.stage == STAGE_TENSION
        and side_of(war, character.faction_id) is not None
    )


async def patrol(session: AsyncSession, character: Character, rng: random.Random) -> str:
    """Пограничный патруль: ежедневное дело на стадии напряжения.

    Исходы: спокойный рейс (кванты) / встреча с противником (бой) / провокация
    (отношения пары −50). Возвращает текст результата; бой начинается отдельно.
    """
    if not await patrol_available(session, character):
        war = await active_war(session)
        if war is None or war.stage != STAGE_TENSION:
            raise DomainError("no_patrol", "Патруль доступен на стадии напряжения между фракциями.")
        raise DomainError("patrol_cooldown", "Следующий патруль — завтра. Граница под наблюдением.")
    war = await active_war(session)
    assert war is not None
    side = side_of(war, character.faction_id)
    assert side is not None
    enemy_faction_id = war.faction_b_id if side == _SIDE_A else war.faction_a_id
    character.last_patrol_at = datetime.now(UTC)

    roll = rng.uniform(0, 100)
    if roll < 50:
        q = [int(v) for v in (await stores.get_param(session, "war.patrol_quant", [80, 150]))]
        quants = rng.randint(min(q), max(q))
        await economy.credit(session, character, economy.QUANT, quants, reason="war_patrol")
        return (
            f"🛡 Патруль прошёл спокойно: граница чиста, доклады засекречены. "
            f"+{quants} квантов за смену."
        )
    if roll < 80:
        # бой с кораблём противника по циклу
        from app.models_game import EnemyTemplate

        template = await session.scalar(
            sa.select(EnemyTemplate)
            .where(
                EnemyTemplate.faction_id == enemy_faction_id,
                EnemyTemplate.status == "published",
            )
            .order_by(sa.func.random())
            .limit(1)
        )
        if template is None:
            quants = 100
            await economy.credit(session, character, economy.QUANT, quants, reason="war_patrol")
            return f"🛡 Патруль без происшествий. +{quants} квантов."
        from app import battles

        await battles.start_battle(session, character, enemy_code=template.code)
        return (
            f"⚔ Патруль перехватил корабль противника: «{template.name}» идёт на абордаж! "
            "Бой начался — защищайте сектор."
        )
    # провокация удалась
    delta = int(await stores.get_param(session, "war.provocation_relation", -100)) // 2
    from app import reputation as reputation_app

    await reputation_app.adjust_relation(
        session, war.faction_a_id, war.faction_b_id, delta
    )
    await session.flush()
    return (
        "💥 Патрульная стычка вышла из-под контроля: пострадали обе стороны. "
        f"Напряжение между фракциями выросло ({delta})."
    )
