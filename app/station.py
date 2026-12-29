"""Строительство станции фракции (0083): еженедельное кооп-событие.

Паттерн «зашёл раз в день — внёс вклад — пошёл дальше»: игрок улетает на
стройку на смену (station.shift_hours, максимум station.max_shift_hours),
отмена в любой момент — часы засчитываются пропорционально отработанному.
Станция требует человеко-часы от числа игроков фракции; по завершении все
вкладчики получают: гарантированные модульные ядра + награды от вклада
(кванты за час, реагент ветеранам с большим вкладом).
"""
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import characters, economy, stores
from app.models import Timer
from app.models_game import (
    Character,
    Faction,
    FactionStation,
    FactionStationWork,
)
from app.mutators import current_week
from core.errors import DomainError


def is_working(character: Character) -> bool:
    ends = (character.construction or {}).get("ends_at")
    return bool(ends) and datetime.fromisoformat(str(ends)) > datetime.now(UTC)


def _ends_at(construction: dict[str, Any]) -> datetime:
    return datetime.fromisoformat(str(construction.get("ends_at")))


async def current_station(session: AsyncSession, faction_id: Any) -> FactionStation:
    """Станция фракции недели (лениво): цель = игроки × часы на игрока."""
    week = current_week()
    station = await session.scalar(
        sa.select(FactionStation).where(
            FactionStation.faction_id == faction_id, FactionStation.week == week
        )
    )
    if station is not None:
        return station
    players = int(
        await session.scalar(
            sa.select(sa.func.count())
            .select_from(Character)
            .where(Character.faction_id == faction_id, Character.status == "active")
        )
        or 0
    )
    per_player = float(await stores.get_param(session, "station.hours_per_player", 6))
    station = FactionStation(
        faction_id=faction_id,
        week=week,
        hours_total=max(1.0, players * per_player),
    )
    session.add(station)
    await session.flush()
    return station


async def my_work(session: AsyncSession, station_id: Any, character_id: Any) -> FactionStationWork:
    row = await session.get(FactionStationWork, (station_id, character_id))
    if row is None:
        row = FactionStationWork(station_id=station_id, character_id=character_id)
        session.add(row)
        await session.flush()
    return row


async def start_shift(session: AsyncSession, character: Character) -> dict[str, Any]:
    """Улететь на стройку: смена (shift_hours), отмена — в любой момент."""
    if character.faction_id is None:
        raise DomainError("no_faction", "Нужна фракция для стройки станции.")
    if is_working(character):
        raise DomainError("already_working", "Вы уже на стройке.")
    if await _expedition_active(session, character):
        raise DomainError("expedition_ongoing", "Сначала завершите экспедицию.")
    station = await current_station(session, character.faction_id)
    if station.completed_at is not None:
        raise DomainError("station_done", "Станция уже достроена — новая появится в понедельник.")

    shift = float(await stores.get_param(session, "station.shift_hours", 4))
    cap = float(await stores.get_param(session, "station.max_shift_hours", 12))
    shift = min(shift, cap)
    now = datetime.now(UTC)
    character.construction = {
        "started_at": now.isoformat(),
        "ends_at": (now + timedelta(hours=shift)).isoformat(),
        "shift_sec": int(shift * 3600),
        "station_id": str(station.id),
    }
    session.add(
        Timer(
            type="station_shift",
            character_id=character.id,
            payload={"character_id": str(character.id)},
            fires_at=_ends_at(character.construction),
        )
    )
    await session.flush()
    return {"hours": shift, "ends_at": character.construction["ends_at"]}


async def _expedition_active(session: AsyncSession, character: Character) -> bool:
    from app.expeditions import get_ongoing_expedition

    expedition = await get_ongoing_expedition(session, character.id)
    return expedition is not None and expedition.status == "active"


async def _credit_hours(
    session: AsyncSession, character: Character, hours: float
) -> dict[str, Any]:
    from app import perks as perks_app

    hours = round(hours * perks_app.station_hours_mult(character), 2)  # перк «Прораб»
    station = await current_station(session, character.faction_id)
    if station.completed_at is None:
        station.hours_done = float(station.hours_done) + hours
    row = await my_work(session, station.id, character.id)
    row.hours = float(row.hours) + hours
    completed = station.completed_at is None and float(station.hours_done) >= float(station.hours_total)
    if completed:
        station.completed_at = datetime.now(UTC)
        await _grant_completion_rewards(session, station)
    await session.flush()
    return {
        "station": station,
        "my_hours": float(row.hours),
        "completed": completed,
    }


async def _grant_completion_rewards(session: AsyncSession, station: FactionStation) -> None:
    """Станция достроена: награды всем вкладчикам по вкладу (ядра гарантированы)."""
    faction = await session.get(Faction, station.faction_id)
    fname = faction.name if faction else "вашей фракции"
    cores_base = int(await stores.get_param(session, "station.cores_base", 3))
    cores_per_hour = float(await stores.get_param(session, "station.cores_per_hour", 1))
    quant_per_hour = int(await stores.get_param(session, "station.quant_per_hour", 200))
    veteran_hours = float(await stores.get_param(session, "station.veteran_hours", 8))
    veteran_item = str(await stores.get_param(session, "station.veteran_item", "titanostal"))
    veteran_qty = int(await stores.get_param(session, "station.veteran_item_qty", 1))

    rows = (
        await session.scalars(
            sa.select(FactionStationWork).where(
                FactionStationWork.station_id == station.id,
                FactionStationWork.hours > 0,
            )
        )
    ).all()
    for work in rows:
        if work.rewards_granted:
            continue
        character = await session.get(Character, work.character_id)
        if character is None:
            continue
        hours = float(work.hours)
        cores = cores_base + int(hours * cores_per_hour)
        quants = int(hours * quant_per_hour)
        await economy.credit(session, character, economy.QUANT, quants, reason="station_reward")
        await characters.grant_items(
            session, character, code="module_core", qty=cores, allow_loss=True
        )
        lines = [
            f"🏗 Станция «{fname}» достроена!",
            f"Ваш вклад: {hours:.1f} ч. Награды:",
            f"— 🔧 {cores}× модульных ядер (гарантированно)",
            f"— 🪙 +{quants} квантов",
        ]
        if hours >= veteran_hours:
            given = await characters.grant_items(
                session, character, code=veteran_item, qty=veteran_qty, allow_loss=True
            )
            if given:
                name = await characters.item_name(session, veteran_item)
                lines.append(f"— 🎖 Ветеран стройки ({hours:.0f}+ ч): {given}× {name}")
        await stores.add_outbox(session, character_id=character.id, text="\n".join(lines))
        work.rewards_granted = True
    await session.flush()


async def complete_shift(session: AsyncSession, payload: dict[str, Any]) -> None:
    """Таймер station_shift: смена отработана — полные часы, возврат в порт."""
    character = await session.get(Character, uuid.UUID(str(payload["character_id"])))
    # таймер срабатывает ПОСЛЕ ends_at — is_working там уже False; признак смены — запись construction
    if character is None or not (character.construction or {}).get("ends_at"):
        return
    shift_sec = int((character.construction or {}).get("shift_sec", 0))
    hours = shift_sec / 3600.0
    character.construction = {}
    result = await _credit_hours(session, character, hours)
    left = max(0.0, float(result["station"].hours_total) - float(result["station"].hours_done))
    note = "" if result["completed"] else (
        f"\nОсталось до завершения: {left:.1f} ч (вся фракция)."
    )
    await stores.add_outbox(
        session,
        character_id=character.id,
        text=(
            f"🏗 Смена на стройке окончена: +{hours:.1f} ч вклада "
            f"(всего {result['my_hours']:.1f} ч).{note}"
        ),
    )
    await session.flush()


async def cancel_shift(session: AsyncSession, character: Character) -> dict[str, Any]:
    """Отмена в любой момент: часы пропорционально отработанному времени."""
    if not is_working(character):
        raise DomainError("not_working", "Вы не на стройке.")
    construction = dict(character.construction or {})
    started = datetime.fromisoformat(str(construction.get("started_at")))
    shift_sec = max(1, int(construction.get("shift_sec", 1)))
    elapsed = (datetime.now(UTC) - started).total_seconds()
    hours = shift_sec / 3600.0 * min(1.0, elapsed / shift_sec)
    character.construction = {}
    await stores.cancel_timer(
        session, timer_type="station_shift",
        payload_id_key="character_id", payload_id=str(character.id),
    )
    result = await _credit_hours(session, character, round(hours, 2))
    await session.flush()
    return {"hours": round(hours, 2), "my_hours": result["my_hours"], "completed": result["completed"]}


async def station_status(session: AsyncSession, character: Character) -> dict[str, Any]:
    station = await current_station(session, character.faction_id)
    row = await my_work(session, station.id, character.id)
    faction = await session.get(Faction, station.faction_id)
    working = is_working(character)
    return {
        "faction": faction.name if faction else "?",
        "week": station.week,
        "hours_total": float(station.hours_total),
        "hours_done": float(station.hours_done),
        "my_hours": float(row.hours),
        "completed": station.completed_at is not None,
        "working": working,
        "shift_hours": float(await stores.get_param(session, "station.shift_hours", 4)),
    }


def format_status(data: dict[str, Any]) -> str:
    pct = 100 * data["hours_done"] / max(1.0, data["hours_total"])
    bar = "■" * int(pct // 10) + "□" * (10 - int(pct // 10))
    lines = [
        f"🏗 Станция фракции «{data['faction']}» (неделя {data['week']})",
        f"{'✅ ДОСТРОЕНА' if data['completed'] else f'{data['hours_done']:.1f} / {data['hours_total']:.0f} ч'}",
    ]
    if not data["completed"]:
        lines.append(f"{bar} {pct:.0f}%")
        lines.append(
            f"Ваш вклад: {data['my_hours']:.1f} ч. Смена: {data['shift_hours']:.0f} ч "
            "(отмена в любой момент — часы пропорционально)."
        )
        lines.append(
            "Награды при достройке: ядра гарантированно всем, кванты и реагенты — по вкладу."
        )
        lines.append("Кнопка «На стройку» улетает помогать.")
    return "\n".join(lines)
