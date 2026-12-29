"""Космоугроза (0093): совместная оборона фракции от органики из космоса.

- Раз в неделю в случайный день чт–сб у каждой фракции появляется угроза;
  битва сессиями по 30 минут, одно действие игрока за сессию (повторное
  заменяет предыдущее). По окончании сессии действия суммируются: фракция
  бьёт и лечится, угроза отвечает.
- Типы: armored (броня ×0.5 урона, больше HP), regenerator (реген за сессию),
  parasite (поглощает часть урона, сильнее бьёт по корпусу фракции).
- Фазы 70/40/15%: на каждой угроза агрессивнее (+25% к урону по корпусу).
- Не отбита к дедлайну (или корпус фракции = 0) — дебафы: кванты ×0.75,
  ремонт ×1.5 до конца недели.
"""
import random
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import characters, contributions, economy, stores
from app.models_game import Character, CosmicThreat, CosmicThreatAction, Faction
from app.mutators import current_week
from core.errors import DomainError

TYPES: dict[str, dict[str, Any]] = {
    "armored": {
        "name": "Бронированный организм",
        "desc": "Высокая защита: получает 50% урона, огромная прочность.",
        "defense_mult": 0.5,
        "hp_mult": 1.5,
        "regen_pct": 0.0,
        "absorb_pct": 0.0,
        "hull_damage_mult": 1.0,
    },
    "regenerator": {
        "name": "Регенерирующий организм",
        "desc": "Восстанавливает прочность после каждой сессии — нужен высокий суммарный урон.",
        "defense_mult": 1.0,
        "hp_mult": 1.0,
        "regen_pct": 0.02,
        "absorb_pct": 0.0,
        "hull_damage_mult": 1.0,
    },
    "parasite": {
        "name": "Паразит",
        "desc": "Поглощает часть нанесённого урона и ослабляет корпус фракции.",
        "defense_mult": 1.0,
        "hp_mult": 1.0,
        "regen_pct": 0.0,
        "absorb_pct": 0.25,
        "hull_damage_mult": 1.25,
    },
}
PHASES = (70, 40, 15)

ACTIONS: dict[str, dict[str, Any]] = {
    "attack": {"name": "Атаковать", "mult": 1.0},
    "power": {"name": "Способность модуля", "mult": 1.5},
    "heal": {"name": "Нано-боты (лечение корпуса)", "mult": 1.0},
    "item": {"name": "Боевой стим", "mult": 1.5},
}


def _week_seed(week: str, faction_code: str) -> random.Random:
    return random.Random(f"threat:{week}:{faction_code}")


def spawn_day(week: str, faction_code: str) -> int:
    """День появления: четверг(3)…суббота(5), детерминировано по неделе."""
    return _week_seed(week, faction_code).randint(3, 5)


def spawn_type(week: str, faction_code: str) -> str:
    return _week_seed(week, faction_code).choice(list(TYPES))


def week_start(week: str) -> datetime:
    """Понедельник 00:00 UTC недели ГГГГ-Www."""
    year, wk = int(week[:4]), int(week[6:])
    monday = datetime.fromisocalendar(year, wk, 1)
    return datetime(monday.year, monday.month, monday.day, tzinfo=UTC)


async def _session_len(session: AsyncSession) -> int:
    return int(await stores.get_param(session, "threat.session_sec", 1800))


# --- спавн и доступ ---------------------------------------------------------------


async def current_threat(
    session: AsyncSession, faction_id: Any, *, for_view: bool = False
) -> CosmicThreat | None:
    """Угроза фракции текущей недели. None — до дня появления/нет фракции."""
    if faction_id is None:
        return None
    faction = await session.get(Faction, faction_id)
    if faction is None or faction.kind != "main":
        return None
    week = current_week()
    threat = await session.scalar(
        sa.select(CosmicThreat).where(
            CosmicThreat.faction_id == faction_id, CosmicThreat.week == week
        )
    )
    if threat is not None:
        return threat
    day = spawn_day(week, faction.code)
    start = week_start(week) + timedelta(days=day)
    if datetime.now(UTC) < start:
        return None
    return await _spawn(session, faction, week, start)


async def _spawn(
    session: AsyncSession, faction: Faction, week: str, start: datetime
) -> CosmicThreat:
    from app.modules import character_combat_potential

    members = list(
        (
            await session.scalars(
                sa.select(Character).where(
                    Character.faction_id == faction.id, Character.status == "active"
                )
            )
        ).all()
    )
    total_potential = 0
    for char in members:
        total_potential += await character_combat_potential(session, char)
    if total_potential < 1:
        total_potential = 10 * max(1, len(members))

    type_code = spawn_type(week, faction.code)
    spec = TYPES[type_code]
    base_hp = max(
        int(await stores.get_param(session, "threat.hp_min", 50000)),
        int(total_potential * float(await stores.get_param(session, "threat.hp_factor", 8))),
    )
    hull_total = max(
        100,
        int(total_potential * float(await stores.get_param(session, "threat.hull_factor", 2))),
    )
    threat = CosmicThreat(
        faction_id=faction.id,
        week=week,
        type_code=type_code,
        hp_total=int(base_hp * spec["hp_mult"]),
        hp_left=int(base_hp * spec["hp_mult"]),
        hull_total=hull_total,
        hull_left=hull_total,
        base_damage=max(1, int(total_potential / max(1, len(members)))),
        last_session=-1,
        ends_at=start + timedelta(days=4),
        status="active",
    )
    session.add(threat)
    await session.flush()
    return threat


async def announce_threat(session: AsyncSession, threat: CosmicThreat) -> bool:
    """Анонс угрозы в группу ВК (ровно один раз — метка в announcement_log)."""
    from app import announcements

    faction = await session.get(Faction, threat.faction_id)
    if faction is None:
        return False
    if not await announcements.mark_posted(f"threat:{threat.week}:{faction.code}"):
        return False
    await announcements.post_wall(
        session,
        "☄️ УГРОЗА ИЗ КОСМОСА\n\n"
        f"К фракции «{faction.name}» приближается "
        f"{TYPES[threat.type_code]['name'].lower()} — победить его можно только "
        "объединив усилия всей фракции!\n\n"
        "Чтобы вступить в сражение: Космопорт → «Операции» → «Космоугроза».",
        announcements.announcement_image("threat"),
    )
    return True


# --- сессии и резолв ---------------------------------------------------------------


async def _session_idx(threat: CosmicThreat, session: AsyncSession) -> int:
    start = threat.created_at or week_start(threat.week)
    if start.tzinfo is None:
        start = start.replace(tzinfo=UTC)
    length = await _session_len(session)
    return max(0, int((datetime.now(UTC) - start).total_seconds() // length))


async def session_left_sec(threat: CosmicThreat, session: AsyncSession) -> int:
    start = threat.created_at or week_start(threat.week)
    if start.tzinfo is None:
        start = start.replace(tzinfo=UTC)
    length = await _session_len(session)
    idx = await _session_idx(threat, session)
    end = start + timedelta(seconds=(idx + 1) * length)
    return max(0, int((end - datetime.now(UTC)).total_seconds()))


async def my_action(
    session: AsyncSession, threat: CosmicThreat, character_id: Any, idx: int
) -> CosmicThreatAction | None:
    return await session.get(CosmicThreatAction, (threat.id, idx, character_id))


async def choose_action(
    session: AsyncSession, character: Character, kind: str
) -> dict[str, Any]:
    """Выбрать действие на текущую сессию (повторный выбор заменяет)."""
    if kind not in ACTIONS:
        raise DomainError("bad_action", "Неизвестное действие.")
    threat = await current_threat(session, character.faction_id)
    if threat is None or threat.status != "active":
        raise DomainError("no_threat", "Угрозы сейчас нет — загляните в четверг–субботу.")
    if datetime.now(UTC) >= threat.ends_at:
        await _fail_threat(session, threat)
        raise DomainError("threat_ended", "Время битвы с угрозой вышло.")
    await _resolve_pending(session, threat)

    from app.modules import character_combat_potential, installed_abilities

    potential = await character_combat_potential(session, character)
    if kind == "power":
        abilities = await installed_abilities(session, character)
        if not any(a.get("combat_cmd") for a in abilities):
            raise DomainError(
                "no_ability",
                "Нет установленного боевого модуля — купите и установите модуль со способностью.",
            )
    if kind == "heal":
        spent = await characters.remove_items(session, character, code="nano_patch", qty=1)
        if not spent:
            raise DomainError("no_nanobot", "Нет нано-ботов — скрафтите их в мастерской.")
    if kind == "item":
        allowed = list(
            await stores.get_param(session, "combat.allowed_consumables", ["nano_patch"]) or []
        )
        _, inv = await characters.list_inventory(session, character.id)
        owned = {r.code: int(r.qty) for r in inv}
        picked = next((c for c in allowed if owned.get(c, 0) > 0), None)
        if picked is None:
            raise DomainError("no_consumable", "Нет боевых расходников в инвентаре.")
        await characters.remove_items(session, character, code=picked, qty=1)

    idx = await _session_idx(threat, session)
    row = await my_action(session, threat, character.id, idx)
    replaced = row is not None
    if row is None:
        row = CosmicThreatAction(
            threat_id=threat.id, session_idx=idx, character_id=character.id
        )
        session.add(row)
    row.kind = kind
    row.power = int(potential * ACTIONS[kind]["mult"])
    await session.flush()
    return {
        "threat": threat,
        "replaced": replaced,
        "name": ACTIONS[kind]["name"],
        "session_left": await session_left_sec(threat, session),
    }


def _phases_passed(threat: CosmicThreat) -> int:
    pct = 100 * int(threat.hp_left) / max(1, int(threat.hp_total))
    return sum(1 for p in PHASES if pct <= p)


async def _resolve_pending(session: AsyncSession, threat: CosmicThreat) -> None:
    """Досчитать завершённые сессии: суммарный урон/лечение → урон угрозы."""
    if threat.status != "active":
        return
    now = datetime.now(UTC)
    if now >= threat.ends_at:
        # досчитываем оставшиеся сессии по факту неактуальны — поражение
        await _fail_threat(session, threat)
        return
    current = await _session_idx(threat, session)
    while threat.last_session < current - 1:
        nxt = int(threat.last_session) + 1
        await _resolve_session(session, threat, nxt)
        threat.last_session = nxt
        if int(threat.hp_left) <= 0 and threat.status == "active":
            await _defeat_threat(session, threat)
            break
        if threat.status != "active":
            break
    if int(threat.hull_left) <= 0 and threat.status == "active":
        await _fail_threat(session, threat)
    await session.flush()


async def _resolve_session(
    session: AsyncSession, threat: CosmicThreat, idx: int
) -> None:
    spec = TYPES[threat.type_code]
    rows = (
        await session.scalars(
            sa.select(CosmicThreatAction).where(
                CosmicThreatAction.threat_id == threat.id,
                CosmicThreatAction.session_idx == idx,
            )
        )
    ).all()
    damage = 0
    heal = 0
    for row in rows:
        if row.kind == "heal":
            heal += int(row.power)
        else:
            damage += int(row.power)
    damage = int(damage * spec["defense_mult"])
    absorbed = int(damage * spec["absorb_pct"])
    damage -= absorbed
    threat.hp_left = max(0, int(threat.hp_left) - damage + absorbed)
    # поглощённое паразитом восстанавливает ему прочность
    if absorbed:
        threat.hp_left = min(int(threat.hp_total), int(threat.hp_left) + absorbed)
    threat.hull_left = min(int(threat.hull_total), int(threat.hull_left) + heal)

    # угроза бьёт по корпусу фракции; агрессия растёт на фазах 70/40/15%
    phases = _phases_passed(threat)
    regen_pct = spec["regen_pct"] * (2 if (threat.type_code == "regenerator" and 100 * int(threat.hp_left) / max(1, int(threat.hp_total)) <= 40) else 1)
    if regen_pct:
        threat.hp_left = min(int(threat.hp_total), int(threat.hp_left) + int(threat.hp_total * regen_pct))
    hull_damage = int(
        int(threat.base_damage)
        * spec["hull_damage_mult"]
        * (1 + 0.25 * phases)
    )
    threat.hull_left = max(0, int(threat.hull_left) - hull_damage)

    # очки в движок вклада (урон + лечение) участникам сессии
    faction = await session.get(Faction, threat.faction_id)
    key = _points_key(threat, faction.code if faction else "?")
    for row in rows:
        points = int(row.power) if row.kind != "heal" else int(row.power)
        if points > 0:
            char = await session.get(Character, row.character_id)
            if char is not None:
                await contributions.contribute(session, key, char, points, reason="threat")
    # ежедневная награда за участие считается по числу сессий за день
    _day_stats_note(threat, idx, rows)


def _day_stats_note(
    threat: CosmicThreat, idx: int, rows: Any
) -> None:
    stats = dict(threat.day_stats or {})
    day = str((threat.created_at + timedelta(seconds=idx * 1800)).date()) if threat.created_at else str(idx)
    day_row = dict(stats.get(day) or {})
    for row in rows:
        cid = str(row.character_id)
        day_row[cid] = int(day_row.get(cid) or 0) + 1
    stats[day] = day_row
    threat.day_stats = stats


def _points_key(threat: CosmicThreat, faction_code: str) -> str:
    return f"threat:{threat.week}:{faction_code}:pts"


# --- финалы -----------------------------------------------------------------------


async def _fail_threat(session: AsyncSession, threat: CosmicThreat) -> None:
    if threat.status != "active":
        return
    threat.status = "escaped"
    threat.debuff_until = threat.ends_at + timedelta(days=7)
    await _payout_days(session, threat)
    faction = await session.get(Faction, threat.faction_id)
    name = faction.name if faction else "?"
    for cid in await contributions.contributor_ids(
        session, _points_key(threat, faction.code if faction else "?")
    ):
        await stores.add_outbox(
            session, character_id=cid,
            text=(
                f"☄️ Фракция «{name}» не отбила космоугрозу "
                f"«{TYPES[threat.type_code]['name']}». До конца недели: добыча квантов −25%, "
                "ремонт кораблей дороже на 50%."
            ),
        )
    await session.flush()


async def _defeat_threat(session: AsyncSession, threat: CosmicThreat) -> None:
    threat.status = "defeated"
    await _payout_days(session, threat)
    faction = await session.get(Faction, threat.faction_id)
    fcode = faction.code if faction else "?"
    key = _points_key(threat, fcode)
    cores_per_point = float(await stores.get_param(session, "threat.cores_per_point", 0.1))
    threshold = float(await stores.get_param(session, "threat.cores_threshold", 1000))
    reduced = float(await stores.get_param(session, "threat.cores_per_point_reduced", 0.03))
    rank_cores = [int(v) for v in (await stores.get_param(session, "threat.rank_bonus_cores", [40, 20, 8]))]
    rank_limits = [int(v) for v in (await stores.get_param(session, "threat.rank_limits", [3, 10, 25]))]
    rank_items: list[list[dict[str, Any]]] = [
        [{"code": "psi_crystal", "qty": 1}, {"code": "energy_crystal", "qty": 2}],
        [{"code": "energy_crystal", "qty": 1}],
        [{"code": "cobalt_ore", "qty": 2}],
    ]
    top = await contributions.top_players(session, key, limit=max(rank_limits, default=25))
    for place, (cid, points) in enumerate(top):
        char = await session.get(Character, cid)
        if char is None or int(points) <= 0:
            continue
        base = int(
            points * cores_per_point
            if points <= threshold
            else threshold * cores_per_point + (points - threshold) * reduced
        )
        bonus = next((rank_cores[i] for i, lim in enumerate(rank_limits) if place < lim), 0)
        cores = base + bonus
        if cores:
            await characters.grant_items(
                session, char, code="module_core", qty=cores, allow_loss=True
            )
        item_lines: list[str] = []
        for i, lim in enumerate(rank_limits):
            if place < lim and i < len(rank_items):
                for spec_item in rank_items[i]:
                    given = await characters.grant_items(
                        session, char, code=str(spec_item["code"]),
                        qty=int(spec_item.get("qty", 1)), allow_loss=True,
                    )
                    if given:
                        nm = await characters.item_name(session, str(spec_item["code"]))
                        item_lines.append(f"📦 {given}× {nm}")
                break
        await stores.add_outbox(
            session, character_id=char.id,
            text=(
                f"🏆 Фракция «{faction.name if faction else '?'}» уничтожила "
                f"космоугрозу «{TYPES[threat.type_code]['name']}»!\n"
                f"Место в топе активности: {place + 1} ({int(points):,} очков).\n"
                f"Награда: {cores} модульных ядер."
                + ("\n" + "\n".join(item_lines) if item_lines else "")
            ),
        )
    await session.flush()


async def _payout_days(session: AsyncSession, threat: CosmicThreat) -> None:
    """Ежедневные награды за участие (кванты за число сессий за день)."""
    per_session = int(await stores.get_param(session, "threat.daily_reward_per_session", 25))
    rewarded = set(threat.rewarded_days or [])
    for day, day_row in dict(threat.day_stats or {}).items():
        if day in rewarded:
            continue
        for cid_str, sessions in day_row.items():
            char = await session.get(Character, cid_str)
            if char is None:
                continue
            quant = int(sessions) * per_session
            if quant:
                await economy.credit(
                    session, char, economy.QUANT, quant, reason="threat_daily"
                )
        rewarded.add(day)
    threat.rewarded_days = sorted(rewarded)
    await session.flush()


# --- дебафы и статус ----------------------------------------------------------------


async def threat_debuff_mult(session: AsyncSession, character: Character, kind: str) -> float:
    """Множитель дебафа угрозы: quant=0.75, repair=1.5, пока escaped-дебаф активен."""
    threat = await current_threat(session, character.faction_id)
    active = threat is not None and threat.status == "escaped" and (
        threat.debuff_until is None or threat.debuff_until > datetime.now(UTC)
    )
    if not active:
        return 1.0
    if kind == "quant":
        return float(await stores.get_param(session, "threat.debuff_quant_mult", 0.75))
    if kind == "repair":
        return float(await stores.get_param(session, "threat.debuff_repair_mult", 1.5))
    return 1.0


async def _last_threat(session: AsyncSession, faction_id: Any) -> CosmicThreat | None:
    """Последняя завершённая угроза фракции (активная не считается)."""
    return await session.scalar(
        sa.select(CosmicThreat)
        .where(CosmicThreat.faction_id == faction_id, CosmicThreat.status != "active")
        .order_by(CosmicThreat.week.desc(), CosmicThreat.created_at.desc())
        .limit(1)
    )


async def threat_status(session: AsyncSession, character: Character) -> dict[str, Any]:
    threat = await current_threat(session, character.faction_id, for_view=True)
    if threat is not None:
        await _resolve_pending(session, threat)
        if threat.status == "active":
            faction = await session.get(Faction, threat.faction_id)
            key = _points_key(threat, faction.code if faction else "?")
            mine = await contributions.player_row(session, key, character.id)
            idx = await _session_idx(threat, session)
            action = await my_action(session, threat, character.id, idx)
            return {
                "threat": threat,
                "type": TYPES[threat.type_code],
                "faction_name": faction.name if faction else "?",
                "phases_passed": _phases_passed(threat),
                "session_left": await session_left_sec(threat, session),
                "my_points": int(mine.points),
                "acted": action is not None,
                "session_idx": idx,
            }
    last = await _last_threat(session, character.faction_id)
    calm: dict[str, Any] = {"has_last": last is not None}
    if last is not None:
        calm.update(
            type_name=TYPES[last.type_code]["name"],
            defeated=last.status == "defeated",
            debuff_until=last.debuff_until.isoformat() if last.debuff_until else None,
        )
    return {"calm": calm}


def format_status(data: dict[str, Any]) -> str:
    threat: CosmicThreat | None = data.get("threat")
    divider = "▬▬▬▬▬▬▬▬▬▬▬▬▬▬"
    if "calm" in data:
        calm = data["calm"]
        lines = ["🕊 Сейчас спокойно — угрозы из космоса нет."]
        if not calm.get("has_last"):
            lines += [divider, "Атак ещё не было. Угроза приходит в случайный день четверга–субботы."]
        else:
            lines += [
                divider,
                f"Последняя угроза: {calm['type_name']}",
                (
                    "Исход: 🏆 уничтожена фракцией, награды выданы"
                    if calm["defeated"]
                    else "Исход: 💀 не отбита — фракция получила дебафы"
                    + (
                        f" (до {calm['debuff_until'][:10]})"
                        if calm.get("debuff_until")
                        else ""
                    )
                ),
                divider,
                "☄️ Следующая — в случайный день четверга–субботы.",
            ]
        return "\n".join(lines)
    assert threat is not None  # threat_status: либо "calm", либо активная угроза
    spec = data["type"]
    hp_left, hp_total = int(threat.hp_left), int(threat.hp_total)
    pct = 100 * hp_left / max(1, hp_total)
    bar = "■" * int(pct // 10) + "□" * (10 - int(pct // 10))
    left = max(0, int((threat.ends_at - datetime.now(UTC)).total_seconds()))
    days, rem = divmod(left, 86400)
    hours = rem // 3600
    sess_min = int(data["session_left"]) // 60
    phases = "⚠️" * data["phases_passed"] or "спокоен"
    lines = [
        f"☄️ {spec['name']} ⚔ «{data['faction_name']}»",
        spec["desc"],
        divider,
        f"Прочность: {hp_left:,} / {hp_total:,}\n{bar} {pct:.0f}%",
        f"Корпус флотилии: {int(threat.hull_left):,} / {int(threat.hull_total):,}",
        f"Агрессия (фазы 70/40/15%): {phases}",
        f"⏱ До конца сессии: {sess_min} мин · до конца битвы: {days} д {hours} ч",
        divider,
        "📊 Ваша статистика",
        f"▪ Вклад: {data['my_points']:,} очков",
        f"▪ Действие сессии: {'✅ выбрано' if data['acted'] else 'ещё нет'}",
    ]
    if threat.status == "defeated":
        lines += [divider, "🏆 Угроза уничтожена! Награды — по итогам топа активности."]
    elif threat.status == "escaped":
        lines += [divider, "💀 Угроза не отбита — фракция получила дебафы до конца недели."]
    else:
        lines += [
            divider,
            (
                "🎯 Кнопка «Выбрать действие» — один выбор на сессию 30 мин "
                "(повтор заменяет). Итоги сессии суммируются по всей фракции."
            ),
        ]
    return "\n".join(lines)
