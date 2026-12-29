"""Война фракций — неделя фронта (0100).

Цикл — календарная неделя (понедельник 00:00 Europe/Moscow). Стадии по дате МСК:
supply «Снабжение» (Пн–Вт), scout «Разведка и столкновения» (Ср),
fire «Огонь фронта» (Чт–Вс). Итоги и награды — лениво при первом обращении
за новой неделей.

Стороны: основные фракции разбиваются на две пары (стороны) по балансу
суммарного боевого потенциала активных игроков (перебор разбиений, минимум
разницы потенциалов сторон). Счёт стороны — сумма вклада её фракций.

Вклад игроков — единый движок contributions (0091): личный ключ
"war2:<неделя ISO>", фракционный "war2:<неделя>:<faction_id>" (суммы сторон
и топ фракций считаются через event_total/top_players). Поверх движка —
дневной мягкий потолок: первые war2.daily_cap сырых очков весят 100%,
следующие столько же — 50%, свыше — 25%; сырой дневной объём хранится
в front_daily_contrib (идемпотентно, без двойного счёта).

Способы вклада: сдача военных припасов (вес зависит от стадии), победа
в PvE-событии «Прорыв военного патруля противника» (scout/fire), победа
в PvP (scout/fire — полные очки, supply — меньше). За каждое сырое очко
— мгновенные кванты (war2.quant_per_point). Дневная планка (сырой объём
≥ war2.daily_cap) — единожды за день бонус квантов.
"""
import random
import uuid
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import characters, contributions, economy, stores
from app.models_game import (
    Character,
    EventContribution,
    Faction,
    FrontDailyContrib,
    FrontWar,
)
from core.errors import DomainError

MSK = timezone(timedelta(hours=3))  # Europe/Moscow без DST (ТЗ: фиксированный UTC+3)

STAGE_SUPPLY = "supply"
STAGE_SCOUT = "scout"
STAGE_FIRE = "fire"

STAGE_NAMES = {
    STAGE_SUPPLY: "Снабжение",
    STAGE_SCOUT: "Разведка и столкновения",
    STAGE_FIRE: "Огонь фронта",
}

# военные припасы: код предмета → суффикс параметра очков (war2.points.<suffix>)
SUPPLY_ITEMS = {"war_ration": "ration", "war_ammo": "ammo", "war_fuel": "fuel"}

_ACTIVE_DAYS = 7  # окно «активных» игроков для баланса силы


# --- время и стадии -------------------------------------------------------------


def now_msk() -> datetime:
    return datetime.now(UTC).astimezone(MSK)


def current_week() -> str:
    iso = now_msk().isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def today_msk() -> str:
    return now_msk().date().isoformat()


def stage_now() -> str:
    weekday = now_msk().weekday()  # 0 = понедельник
    if weekday < 2:
        return STAGE_SUPPLY
    if weekday == 2:
        return STAGE_SCOUT
    return STAGE_FIRE


# --- стороны и баланс силы --------------------------------------------------------


def sides_for(war: FrontWar, faction_id: Any) -> tuple[list[str], list[str]] | None:
    """Пара фракций игрока и пара противника (стороны фронта)."""
    fid = str(faction_id)
    pairs = war.pairs or []
    for idx, pair in enumerate(pairs):
        members = [str(p) for p in pair]
        if fid in members:
            others = [str(p) for p in pairs[1 - idx]] if len(pairs) == 2 else []
            return members, others
    return None


async def _faction_potential(session: AsyncSession, faction_id: uuid.UUID) -> int:
    """Суммарный боевой потенциал активных игроков фракции (7 дней; если
    таких нет — по всем активным игрокам фракции)."""
    from app.modules import character_combat_potential

    players = (
        await session.scalars(
            sa.select(Character).where(
                Character.faction_id == faction_id, Character.status == "active"
            )
        )
    ).all()
    cutoff = datetime.now(UTC) - timedelta(days=_ACTIVE_DAYS)
    recent = [
        c for c in players if c.last_seen_at is not None and c.last_seen_at >= cutoff
    ]
    pool = recent or list(players)
    total = 0
    for player in pool:
        total += await character_combat_potential(session, player)
    return total


async def _build_pairs(session: AsyncSession) -> list[list[str]] | None:
    """Разбиение основных фракций на две пары-стороны с минимальной разницей
    суммарного боевого потенциала (для 4 фракций — 3 варианта, перебором)."""
    mains = (
        await session.scalars(
            sa.select(Faction).where(Faction.kind == "main").order_by(Faction.code)
        )
    ).all()
    if len(mains) < 4 or len(mains) % 2:
        return None  # модель фронта рассчитана на 4 основные фракции
    ids = [str(f.id) for f in mains]
    potentials = {fid: await _faction_potential(session, uuid.UUID(fid)) for fid in ids}
    best: list[list[str]] | None = None
    best_diff: int | None = None
    first = ids[0]
    for partner in ids[1:]:  # идемпотентный перебор: пару первой фракции фиксируем
        pair_a = [first, partner]
        pair_b = [fid for fid in ids if fid not in pair_a]
        diff = abs(
            sum(potentials[fid] for fid in pair_a)
            - sum(potentials[fid] for fid in pair_b)
        )
        if best_diff is None or diff < best_diff:
            best_diff = diff
            best = [pair_a, pair_b]
    return best


# --- неделя фронта ----------------------------------------------------------------


async def current_war(session: AsyncSession) -> FrontWar | None:
    """Текущая неделя фронта: ленивое создание при первом обращении.
    Висящие активные записи прошлых недель закрываются с выдачей итогов."""
    week = current_week()
    war = await session.scalar(sa.select(FrontWar).where(FrontWar.week == week))
    if war is None:
        stale = (
            await session.scalars(
                sa.select(FrontWar).where(
                    FrontWar.status == "active", FrontWar.week != week
                )
            )
        ).all()
        for old in stale:
            await finalize_war(session, old)
        pairs = await _build_pairs(session)
        if pairs is None:
            return None
        war = FrontWar(week=week, pairs=pairs)
        session.add(war)
        await session.flush()
    return war


async def side_scores(session: AsyncSession, war: FrontWar) -> list[int]:
    """Счёт сторон пары: сумма вклада фракций стороны (движок contributions)."""
    scores: list[int] = []
    for pair in war.pairs or []:
        total = 0
        for fid in pair:
            total += await contributions.event_total(
                session, f"war2:{war.week}:{fid}"
            )
        scores.append(total)
    return scores


async def finalize_war(session: AsyncSession, war: FrontWar) -> None:
    """Итоги недели: награды сторонам (вклад ≥ war2.week_min_points) и топ-1
    каждой фракции. Защита от повторной выдачи — rewards_given."""
    if war.rewards_given:
        war.status = "finished"
        await session.flush()
        return
    min_points = int(await stores.get_param(session, "war2.week_min_points", 50))
    winner_cores = int(await stores.get_param(session, "war2.winner_cores", 8))
    winner_quant = int(await stores.get_param(session, "war2.winner_quant", 200))
    loser_cores = int(await stores.get_param(session, "war2.loser_cores", 4))
    loser_quant = int(await stores.get_param(session, "war2.loser_quant", 100))
    top_eons = int(await stores.get_param(session, "war2.top_eons", 15))
    top_cores = int(await stores.get_param(session, "war2.top_cores", 5))

    scores = await side_scores(session, war)
    winning_sides: set[int] = set()
    if len(scores) == 2:
        if scores[0] >= scores[1]:
            winning_sides.add(0)
        if scores[1] >= scores[0]:
            winning_sides.add(1)  # ничья: победителями считаются обе стороны

    for idx, pair in enumerate(war.pairs or []):
        won = idx in winning_sides
        cores = winner_cores if won else loser_cores
        quant = winner_quant if won else loser_quant
        result_line = (
            "Победившая сторона фронта" if won else "Сторона фронта проиграла"
        )
        for fid in pair:
            key = f"war2:{war.week}:{fid}"
            for character_id in await contributions.contributor_ids(session, key):
                row = await session.get(EventContribution, (key, character_id))
                if row is None or int(row.points) < min_points:
                    continue
                character = await session.get(Character, character_id)
                if character is None or character.status != "active":
                    continue
                await economy.credit(
                    session, character, economy.QUANT, quant,
                    reason="front_war_week",
                )
                await characters.grant_items(
                    session, character, code="module_core", qty=cores, allow_loss=True
                )
                await stores.add_outbox(
                    session,
                    character_id=character.id,
                    text=(
                        f"⚔️ Неделя фронта {war.week} завершена.\n"
                        f"{result_line}. Ваш вклад: {int(row.points)} очков.\n"
                        f"— 🪙 +{quant} квантов\n— 🔧 +{cores} модульных ядер"
                    ),
                )
            # топ-1 фракции по вкладу недели
            top = await contributions.top_players(session, key, limit=1)
            if top:
                top_id, top_points = top[0]
                top_character = await session.get(Character, top_id)
                if top_character is not None and top_points > 0:
                    await economy.credit(
                        session, top_character, economy.EON, top_eons,
                        reason="front_war_top",
                    )
                    await characters.grant_items(
                        session, top_character, code="module_core", qty=top_cores,
                        allow_loss=True,
                    )
                    await stores.add_outbox(
                        session,
                        character_id=top_character.id,
                        text=(
                            f"🎖 Вы — лучший капитан недели фронта {war.week} "
                            f"по вкладу фракции ({top_points} очков)!\n"
                            f"— 💎 +{top_eons} Эонов\n— 🔧 +{top_cores} модульных ядер"
                        ),
                    )
    war.status = "finished"
    war.rewards_given = True
    await session.flush()


# --- дневной потолок и вклад --------------------------------------------------------


def _weighted(points: int, cap: int) -> int:
    """Ступенчатый вес сырого объёма: первая ступень (cap) ×100%, вторая ×50%,
    всё свыше ×25%. Целочисленно (дроби — вниз)."""
    if cap <= 0:
        return points
    first = min(points, cap)
    second = min(max(points - cap, 0), cap)
    rest = max(points - 2 * cap, 0)
    return first + second // 2 + rest // 4


async def _daily_row(
    session: AsyncSession, week: str, character_id: Any
) -> FrontDailyContrib:
    row = await session.get(FrontDailyContrib, (week, character_id, today_msk()))
    if row is None:
        row = FrontDailyContrib(week=week, character_id=character_id, day=today_msk())
        session.add(row)
        await session.flush()
    return row


async def add_raw_points(
    session: AsyncSession, character: Character, raw: int, *, source: str
) -> dict[str, Any]:
    """Сырой вклад фронта: дневной потолок (ступени 100/50/25%), движок
    contributions (личный + фракционный ключи), мгновенные кванты за сырой
    объём (war2.quant_per_point), дневная планка — единожды за день."""
    if raw <= 0:
        return {"raw": 0, "points": 0, "quants": 0, "raw_total": 0}
    war = await current_war(session)
    if war is None or sides_for(war, character.faction_id) is None:
        raise DomainError("not_in_front", "Ваша фракция не участвует во фронте этой недели.")
    cap = int(await stores.get_param(session, "war2.daily_cap", 100))
    row = await _daily_row(session, war.week, character.id)
    before = int(row.raw_points)
    row.raw_points = before + raw
    points = _weighted(int(row.raw_points), cap) - _weighted(before, cap)

    if points > 0:
        await contributions.contribute(
            session, f"war2:{war.week}", character, points, reason=f"front_{source}"
        )
        await contributions.contribute(
            session, f"war2:{war.week}:{character.faction_id}", character, points,
            reason=f"front_{source}",
        )
    quant_per = int(await stores.get_param(session, "war2.quant_per_point", 2))
    quants = raw * quant_per
    if quants:
        await economy.credit(
            session, character, economy.QUANT, quants, reason=f"front_{source}"
        )
    if int(row.raw_points) >= cap and not row.bonus_given:
        row.bonus_given = True
        bonus = int(await stores.get_param(session, "war2.daily_bonus_quant", 150))
        await economy.credit(
            session, character, economy.QUANT, bonus, reason="front_daily_goal"
        )
        await stores.add_outbox(
            session,
            character_id=character.id,
            text=f"🎖 Дневная планка фронта закрыта! +{bonus} квантов.",
        )
    await session.flush()
    return {
        "raw": raw,
        "points": points,
        "quants": quants,
        "raw_total": int(row.raw_points),
        "week": war.week,
    }


# --- снабжение: сдача припасов ------------------------------------------------------


async def deliver_supplies(session: AsyncSession, character: Character, code: str) -> dict[str, Any]:
    """Сдача военных припасов на фронт: все имеющиеся выбранного вида (или all).
    Сырой объём за единицу — war2.points.<вид>, вес стадии — на сырой объём."""
    code = code.strip().lower()
    code = {
        "1": "war_ration", "ration": "war_ration", "концентрат": "war_ration",
        "2": "war_ammo", "ammo": "war_ammo", "кассета": "war_ammo",
        "3": "war_fuel", "fuel": "war_fuel", "топливо": "war_fuel",
    }.get(code, code)
    if code in ("all", "всё", "все"):
        targets = list(SUPPLY_ITEMS)
    elif code in SUPPLY_ITEMS:
        targets = [code]
    else:
        raise DomainError(
            "bad_supply",
            "Фронт принимает только припасы фронта (пищевой концентрат, кассету боезапаса, топливную кассету) — выберите вид кнопкой.",
        )
    war = await current_war(session)
    if war is None or sides_for(war, character.faction_id) is None:
        raise DomainError("not_in_front", "Ваша фракция не участвует во фронте этой недели.")
    stage = stage_now()
    mult = float(await stores.get_param(session, f"war2.supply_mult_{stage}", 1.0))
    _, inv_rows = await characters.list_inventory(session, character.id)
    owned = {r.code: int(r.qty) for r in inv_rows if r.code in SUPPLY_ITEMS}

    lines: list[str] = []
    total_raw = total_points = total_quants = 0
    for item_code in targets:
        qty = owned.get(item_code, 0)
        if qty <= 0:
            continue
        removed = await characters.remove_items(
            session, character, code=item_code, qty=qty
        )
        if removed <= 0:
            continue
        base = int(
            await stores.get_param(session, f"war2.points.{SUPPLY_ITEMS[item_code]}", 0)
        )
        result = await add_raw_points(
            session, character, int(removed * base * mult), source="supply"
        )
        name = await characters.item_name(session, item_code)
        lines.append(
            f"— 📦 {removed}× {name}: +{result['points']} очков фронта, "
            f"+{result['quants']} квантов"
        )
        total_raw += result["raw"]
        total_points += result["points"]
        total_quants += result["quants"]
    if lines:
        from app.quests import track

        await track(session, character, "war_donate", {"points": total_points})
    if not lines:
        raise DomainError(
            "no_supplies",
            "Припасов фронта нет в инвентаре — скрафтите их в Мастерской (рецепты «Пищевой концентрат», «Кассета боезапаса», «Топливная кассета»).",
        )
    return {
        "lines": lines,
        "raw": total_raw,
        "points": total_points,
        "quants": total_quants,
        "stage": stage,
    }


async def supply_menu_text(session: AsyncSession, character: Character) -> str:
    """Меню сдачи припасов: состав инвентаря и вес сдачи текущей стадии."""
    war = await current_war(session)
    if war is None or sides_for(war, character.faction_id) is None:
        return "Ваша фракция не участвует во фронте этой недели."
    stage = stage_now()
    mult = float(await stores.get_param(session, f"war2.supply_mult_{stage}", 1.0))
    _, inv_rows = await characters.list_inventory(session, character.id)
    owned = {r.code: int(r.qty) for r in inv_rows if r.code in SUPPLY_ITEMS}
    price_lines: list[str] = []
    for code, suffix in SUPPLY_ITEMS.items():
        name = await characters.item_name(session, code)
        base = int(await stores.get_param(session, f"war2.points.{suffix}", 0))
        price_lines.append(f"{name} — {base}")
    lines = [
        f"📦 Сдача припасов (стадия «{STAGE_NAMES[stage]}», вес ×{mult:g}).",
        "Очки за единицу: " + ", ".join(price_lines) + ".",
    ]
    for code in SUPPLY_ITEMS:
        name = await characters.item_name(session, code)
        lines.append(f"— {name}: {owned.get(code, 0)} шт.")
    lines.append("Сдача — кнопками ниже (сдаётся весь запас выбранного вида) или командой «сдать all». Назад к статусу — «война».")
    return "\n".join(lines)


# --- PvE и PvP вклад -----------------------------------------------------------------


async def pve_event_available(session: AsyncSession, character: Character) -> bool:
    """«Прорыв военного патруля противника» — в стадиях scout/fire, игрок на фронте."""
    if stage_now() not in (STAGE_SCOUT, STAGE_FIRE):
        return False
    war = await current_war(session)
    return war is not None and sides_for(war, character.faction_id) is not None


async def offer_pve_event(
    session: AsyncSession,
    character: Character,
    expedition: Any,
    rng: random.Random,
) -> Any:
    """Событие экспедиции: патруль фракции противника из пары фронта."""
    from app import neutral_events

    war = await current_war(session)
    if war is None:
        return None
    sides = sides_for(war, character.faction_id)
    if sides is None or not sides[1]:
        return None
    enemy_faction = await session.get(Faction, uuid.UUID(rng.choice(sides[1])))
    if enemy_faction is None:
        return None
    codes, weights = await neutral_events._faction_enemy_pool(session, enemy_faction)
    if not codes:
        return None
    snapshot: dict[str, Any] = {
        "code": "war2_patrol",
        "name": "Прорыв военного патруля противника",
        "description": (
            f"На курсе — патруль фронта «{enemy_faction.name}»: боевой корабль "
            "идёт перехватом, сканеры уже целятся. Это противник вашей пары этой "
            "недели — победа над ним пойдёт в зачёт фронта."
        ),
        "kind": "interactive",
        "danger_min": 3,
        "danger_max": 6,
        "can_refuse": False,
        "script": {
            "choices": [
                {
                    "key": "1",
                    "text": "Атаковать",
                    "outcome": {
                        "message": "Вы разворачиваетесь навстречу: патруль противника открывает огонь!",
                        "battle": {"enemies": codes, "weights": weights},
                        "war_pve": True,
                    },
                },
                {
                    "key": "2",
                    "text": "Отойти",
                    "outcome": {
                        "message": "Вы глушите двигатели и уходите в хвост кометы. Патруль не преследует."
                    },
                },
            ]
        },
    }
    return await neutral_events._emit(session, character, expedition, snapshot)


async def on_pve_victory(session: AsyncSession, character: Character) -> int:
    """Победа в событийном бое фронта (war_pve): сырые очки вклада."""
    if stage_now() not in (STAGE_SCOUT, STAGE_FIRE):
        return 0
    war = await current_war(session)
    if war is None or sides_for(war, character.faction_id) is None:
        return 0
    points = int(await stores.get_param(session, "war2.points.pve", 25))
    result = await add_raw_points(session, character, points, source="pve")
    await stores.add_outbox(
        session,
        character_id=character.id,
        text=(
            f"⚔️ Патруль противника уничтожен: +{result['points']} очков фронта, "
            f"+{result['quants']} квантов."
        ),
    )
    return int(result["points"])


async def on_pvp_victory(session: AsyncSession, character: Character) -> int:
    """Победа в PvP (арена, личный вызов, перехват — реальный и симуляционный):
    полные очки в scout/fire, меньшие в supply, чтобы PvP не решало подготовку."""
    war = await current_war(session)
    if war is None or sides_for(war, character.faction_id) is None:
        return 0
    stage = stage_now()
    if stage == STAGE_SUPPLY:
        points = int(await stores.get_param(session, "war2.points.pvp_supply", 10))
    else:
        points = int(await stores.get_param(session, "war2.points.pvp", 30))
    result = await add_raw_points(session, character, points, source="pvp")
    return int(result["points"])


# --- сводки для чата и мини-аппа ------------------------------------------------------


async def status(session: AsyncSession, character: Character) -> dict[str, Any] | None:
    """Состояние фронта для игрока (None — фронт не сформирован)."""
    war = await current_war(session)
    if war is None:
        return None
    sides = sides_for(war, character.faction_id)
    scores = await side_scores(session, war)
    week_key = f"war2:{war.week}"
    my_row = await session.get(EventContribution, (week_key, character.id))
    my_week_points = int(my_row.points) if my_row is not None else 0
    daily = await session.get(
        FrontDailyContrib, (war.week, character.id, today_msk())
    )
    today_raw = int(daily.raw_points) if daily is not None else 0
    cap = int(await stores.get_param(session, "war2.daily_cap", 100))
    _, inv_rows = await characters.list_inventory(session, character.id)
    supplies = [
        {"code": r.code, "name": r.name, "qty": int(r.qty)}
        for r in inv_rows
        if r.code in SUPPLY_ITEMS and int(r.qty) > 0
    ]

    async def _names(fids: list[str]) -> list[str]:
        names: list[str] = []
        for fid in fids:
            faction = await session.get(Faction, uuid.UUID(fid))
            names.append(faction.name if faction else "?")
        return names

    stage = stage_now()
    return {
        "week": war.week,
        "stage": stage,
        "stage_name": STAGE_NAMES[stage],
        "in_front": sides is not None,
        "my_side": await _names(sides[0]) if sides else [],
        "enemy_side": await _names(sides[1]) if sides else [],
        "scores": scores,
        "my_week_points": my_week_points,
        "today_raw": today_raw,
        "today_points": _weighted(today_raw, cap),
        "daily_cap": cap,
        "daily_left": max(0, cap - today_raw),
        "bonus_given": bool(daily.bonus_given) if daily is not None else False,
        "supplies": supplies,
    }


async def status_text(session: AsyncSession, character: Character) -> str:
    """Человекочитаемая сводка фронта (команда «война»)."""
    data = await status(session, character)
    if data is None:
        return (
            "⚔️ Война фракций: фронт этой недели ещё не сформирован "
            "(недостаточно основных фракций)."
        )
    lines = [
        f"⚔️ Война фракций — неделя фронта {data['week']}",
        f"Стадия: «{data['stage_name']}».",
    ]
    if not data["in_front"]:
        lines.append("Ваша фракция не участвует во фронте этой недели.")
        return "\n".join(lines)
    my_side = " + ".join(f"«{n}»" for n in data["my_side"])
    enemy_side = " + ".join(f"«{n}»" for n in data["enemy_side"])
    score_a, score_b = (data["scores"] + [0, 0])[:2]
    lines.append(f"Ваша пара: {my_side} против {enemy_side}.")
    lines.append(f"Счёт сторон: {score_a} : {score_b}.")
    lines.append(
        f"Ваш вклад: неделя {data['my_week_points']} очков, "
        f"сегодня {data['today_raw']} сырых ({data['today_points']} в зачёт)."
    )
    if data["daily_left"] > 0:
        lines.append(f"До дневной планки: {data['daily_left']} сырых очков.")
    else:
        lines.append("Дневная планка закрыта. 🎖")
    stage = data["stage"]
    if stage == STAGE_SUPPLY:
        lines.append(
            "Снабжение: крафтите и сдавайте припасы (×1.5 к очкам) — кнопка «📦 Сдать припасы» ниже."
        )
    elif stage == STAGE_SCOUT:
        lines.append("Разведка: сдача припасов (×1.0), патрули противника в экспедициях, PvP.")
    else:
        lines.append("Огонь фронта: сдача припасов (×0.7), бои с патрулями, PvP.")
    return "\n".join(lines)
