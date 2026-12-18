"""Долгоживущие события экспедиции (ТЗ): «Ожидание» и «Поиск на планете».

Оба типа — интерактивные события, которые НЕ закрываются сразу: состояние
живёт в event.resolution, прогресс двигают таймеры и команды игрока.
- Ожидание: смена N минут ради существенной награды; прерывание — без награды.
- Поиск: ограниченные попытки; «Искать» → случайный таймер (5–60с) → окно
  реакции (10с): успел нажать — награда (+шанс бонусных попыток), нет — попытка
  сгорела. Событие заканчивается, когда попытки исчерпаны или игрок ушёл.
"""
import random
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app import characters, economy, stores
from app.models import Timer
from app.models_game import Character, Expedition, ExpeditionEvent
from core.errors import DomainError

# --- общие помощники -----------------------------------------------------------


def wait_pending(event: ExpeditionEvent) -> dict[str, Any] | None:
    pending = (event.resolution or {}).get("wait_pending")
    return dict(pending) if isinstance(pending, dict) else None


def search_state(event: ExpeditionEvent) -> dict[str, Any] | None:
    state = (event.resolution or {}).get("search")
    return dict(state) if isinstance(state, dict) else None


async def _event_owner(session: AsyncSession, event: ExpeditionEvent) -> Character:
    expedition = await session.get(Expedition, event.expedition_id)
    assert expedition is not None
    character = await session.get(Character, expedition.character_id)
    assert character is not None
    return character


async def _finish(
    session: AsyncSession,
    event: ExpeditionEvent,
    *,
    result_key: str,
    effects: list[str],
    notify: str | None = None,
) -> None:
    """Закрыть событие с итогом и (опционально) уведомлением игроку."""
    event.status = "resolved"
    event.resolved_at = datetime.now(UTC)
    event.resolution = {
        **(event.resolution or {}),
        "game_result": result_key,
        "effects": effects,
    }
    if notify:
        character = await _event_owner(session, event)
        await stores.add_outbox(session, character_id=character.id, text=notify)
    await session.flush()


async def _current_event_for(
    session: AsyncSession, character: Character
) -> ExpeditionEvent | None:
    from app.expeditions import _current_offered_event, get_ongoing_expedition

    expedition = await get_ongoing_expedition(session, character.id)
    if expedition is None or expedition.status != "active":
        return None
    return await _current_offered_event(session, expedition)


# --- «Ожидание» -----------------------------------------------------------------


async def start_wait(
    session: AsyncSession,
    character: Character,
    expedition: Expedition,
    event: ExpeditionEvent,
    spec: dict[str, Any],
) -> None:
    """Исход «wait»: игрок занят до ends_at; награда — только за полное ожидание."""
    duration = int(spec.get("duration_sec", 1200))
    ends_at = datetime.now(UTC) + timedelta(seconds=duration)
    event.resolution = {
        "outcome": {"wait": spec},
        "wait_pending": {"ends_at": ends_at.isoformat(), "spec": spec},
    }
    session.add(
        Timer(
            type="event_wait",
            character_id=character.id,
            payload={"event_id": str(event.id)},
            fires_at=ends_at,
        )
    )
    await session.flush()


async def abort_wait(session: AsyncSession, character: Character) -> str:
    """Прервать ожидание: награда не выдаётся (ТЗ)."""
    event = await _current_event_for(session, character)
    if event is None or wait_pending(event) is None:
        raise DomainError("no_wait", "Нет активного ожидания.")
    await stores.cancel_timer(
        session, timer_type="event_wait", payload_id_key="event_id", payload_id=str(event.id)
    )
    await _finish(
        session, event, result_key="wait_aborted",
        effects=["⏳ Ожидание прервано — награда не выдана."],
    )
    from app.expeditions import _queue_status

    await _queue_status(session, character)
    return "⏳ Ожидание прервано — награда не выдана."


async def complete_wait(session: AsyncSession, payload: dict[str, Any]) -> None:
    """Таймер ожидания: награда по спецификации исхода."""
    event = await session.get(ExpeditionEvent, uuid.UUID(str(payload["event_id"])))
    if event is None or event.status != "offered":
        return
    pending = wait_pending(event)
    if pending is None:
        return
    character = await _event_owner(session, event)
    spec = dict(pending.get("spec") or {})
    rng = random.Random()
    lines: list[str] = []
    kits = spec.get("kits")
    if kits:
        lo, hi = int(kits[0]), int(kits[1])
        qty = rng.randint(min(lo, hi), max(lo, hi))
        if qty > 0:
            await characters.grant_items(
                session, character, code="repair_kit", qty=qty, allow_loss=True
            )
            lines.append(f"— 🔧 {qty}× Ремкомплект")
    quant = spec.get("quant")
    if quant:
        lo, hi = int(quant[0]), int(quant[1])
        amount = rng.randint(min(lo, hi), max(lo, hi))
        await economy.credit(session, character, economy.QUANT, amount, reason="event_wait")
        lines.append(f"— 🪙 +{amount} квантов")
    if spec.get("drops"):
        from app.expeditions import _roll_expedition_drop

        lines.extend(f"— {line}" for line in await _roll_expedition_drop(session, character, rng))
    if spec.get("war_convoy"):
        from app import war as war_app

        war = await war_app.active_war(session)
        if war is not None and war.stage == war_app.STAGE_WAR:
            await war_app.on_operation_done(session, character, kind="convoy")
            lines.append("— ⚔️ Эскорт засчитан как вклад в войну.")
    await _finish(
        session, event, result_key="wait_done",
        effects=["⏳ Ожидание завершено."] + lines,
        notify="⏳ Ожидание завершено!\n\n" + "\n".join(lines),
    )
    # событие завершилось по таймеру — «Состояние корабля» как после любого события
    from app.expeditions import _queue_status

    await _queue_status(session, character)


# --- «Поиск на планете» ----------------------------------------------------------


async def start_search(
    session: AsyncSession,
    character: Character,
    expedition: Expedition,
    event: ExpeditionEvent,
    spec: dict[str, Any],
) -> None:
    """Исход «search»: инициализация попыток; дальше — команды searchgo/take/leave."""
    attempts = int(spec.get("attempts", 3))
    event.resolution = {
        "outcome": {"search": spec},
        "search": {"attempts_left": attempts, "phase": "idle", "deadline": None, "found": 0},
    }
    await session.flush()


async def _save_search(event: ExpeditionEvent, state: dict[str, Any]) -> None:
    event.resolution = {**(event.resolution or {}), "search": state}


async def search_go(session: AsyncSession, character: Character) -> str:
    """Кнопка «Искать»: запуск попытки со случайным таймером (ТЗ)."""
    event = await _current_event_for(session, character)
    state = search_state(event) if event is not None else None
    if event is None or state is None:
        raise DomainError("no_search", "Нет активных поисков.")
    if state["phase"] != "idle":
        raise DomainError("search_busy", "Поиск уже идёт — дождитесь сигнала.")
    if int(state["attempts_left"]) <= 0:
        raise DomainError("no_attempts", "Попытки закончились.")
    min_sec = int(await stores.get_param(session, "search.min_sec", 5))
    max_sec = int(await stores.get_param(session, "search.max_sec", 60))
    delay = random.randint(min(min_sec, max_sec), max(min_sec, max_sec))
    state["phase"] = "searching"
    await _save_search(event, state)
    session.add(
        Timer(
            type="event_search_react",
            character_id=character.id,
            payload={"event_id": str(event.id)},
            fires_at=datetime.now(UTC) + timedelta(seconds=delay),
        )
    )
    await session.flush()
    return f"🔍 Поиски начались (попыток осталось: {state['attempts_left']}). Ждите сигнала!"


async def search_signal(session: AsyncSession, payload: dict[str, Any]) -> None:
    """Таймер поиска: найдено! Открывается окно реакции (ТЗ)."""
    event = await session.get(ExpeditionEvent, uuid.UUID(str(payload["event_id"])))
    if event is None or event.status != "offered":
        return
    state = search_state(event)
    if state is None or state["phase"] != "searching":
        return
    window = int(await stores.get_param(session, "search.react_window_sec", 10))
    deadline = datetime.now(UTC) + timedelta(seconds=window)
    state["phase"] = "react"
    state["deadline"] = deadline.isoformat()
    await _save_search(event, state)
    character = await _event_owner(session, event)
    session.add(
        Timer(
            type="event_search_expire",
            character_id=character.id,
            payload={"event_id": str(event.id)},
            fires_at=deadline,
        )
    )
    await stores.add_outbox(
        session,
        character_id=character.id,
        text=f"❗ Сигнал! Что-то найдено — у вас {window} сек, чтобы взять!",
    )
    await session.flush()


async def _end_search(
    session: AsyncSession, event: ExpeditionEvent, state: dict[str, Any], reason: str
) -> str:
    found = int(state.get("found", 0))
    summary = (
        f"🪐 Поиски завершены ({reason}). Находок: {found}."
        if found
        else f"🪐 Поиски завершены ({reason}). Ничего не нашли."
    )
    # репутация из спецификации поиска (например, благодарность Синода за зонд)
    character = await _event_owner(session, event)
    spec = ((event.resolution or {}).get("outcome") or {}).get("search") or {}
    rep_deltas = spec.get("reputation") or {}
    if rep_deltas:
        from app import reputation as reputation_app

        summary += "\n" + "\n".join(
            await reputation_app.apply_deltas(session, character, rep_deltas, character.lang)
        )
    await _finish(session, event, result_key=f"search_{reason}", effects=[summary])
    if found > 0:
        from app import war as war_app

        await war_app.on_operation_done(session, character, kind="search")
    from app.expeditions import _queue_status

    await _queue_status(session, character)
    return summary


async def search_expire(session: AsyncSession, payload: dict[str, Any]) -> None:
    """Окно реакции истекло: попытка сгорела (ТЗ)."""
    event = await session.get(ExpeditionEvent, uuid.UUID(str(payload["event_id"])))
    if event is None or event.status != "offered":
        return
    state = search_state(event)
    if state is None or state["phase"] != "react":
        return
    deadline = datetime.fromisoformat(str(state["deadline"]))
    if deadline > datetime.now(UTC):
        return  # гонка: окно ещё не закрылось
    state["attempts_left"] = int(state["attempts_left"]) - 1
    if int(state["attempts_left"]) > 0:
        state["phase"] = "idle"
        state["deadline"] = None
        await _save_search(event, state)
        character = await _event_owner(session, event)
        await stores.add_outbox(
            session,
            character_id=character.id,
            text=(
                "⌛ Не успели — находка потеряна. "
                f"Попыток осталось: {state['attempts_left']}."
            ),
        )
        await session.flush()
        return
    character = await _event_owner(session, event)
    summary = await _end_search(session, event, state, "попытки исчерпаны")
    await stores.add_outbox(session, character_id=character.id, text="⌛ " + summary)


async def search_take(session: AsyncSession, character: Character) -> str:
    """Кнопка реакции: успел в окно — награда; шанс бонусных попыток (ТЗ)."""
    event = await _current_event_for(session, character)
    state = search_state(event) if event is not None else None
    if event is None or state is None:
        raise DomainError("no_search", "Нет активных поисков.")
    if state["phase"] != "react":
        raise DomainError("not_ready", "Сигнала ещё нет — ждите.")
    deadline = datetime.fromisoformat(str(state["deadline"]))
    if deadline < datetime.now(UTC):
        raise DomainError("too_late", "Опоздали — находка потеряна.")

    rng = random.Random()
    quant_min = int(await stores.get_param(session, "search.quant_min", 50))
    quant_max = int(await stores.get_param(session, "search.quant_max", 150))
    quants = rng.randint(min(quant_min, quant_max), max(quant_min, quant_max))
    await economy.credit(session, character, economy.QUANT, quants, reason="event_search")
    from app.expeditions import _roll_expedition_drop

    lines = [f"— 🪙 +{quants} квантов"]
    lines.extend(f"— {line}" for line in await _roll_expedition_drop(session, character, rng))

    state["found"] = int(state.get("found", 0)) + 1
    state["attempts_left"] = int(state["attempts_left"]) - 1
    bonus_chance = int(await stores.get_param(session, "search.bonus_chance_pct", 30))
    bonus = 0
    if rng.random() * 100 < bonus_chance:
        b_min = int(await stores.get_param(session, "search.bonus_min", 1))
        b_max = int(await stores.get_param(session, "search.bonus_max", 3))
        bonus = rng.randint(min(b_min, b_max), max(b_min, b_max))
        state["attempts_left"] = int(state["attempts_left"]) + bonus

    header = "✅ Находка взята!"
    if bonus:
        header += f" Бонус: +{bonus} попыток!"
    if int(state["attempts_left"]) > 0:
        state["phase"] = "idle"
        state["deadline"] = None
        await _save_search(event, state)
        await session.flush()
        return (
            header + "\n" + "\n".join(lines)
            + f"\n\nПопыток осталось: {state['attempts_left']}."
        )
    summary = await _end_search(session, event, state, "попытки исчерпаны")
    return header + "\n" + "\n".join(lines) + "\n\n" + summary


async def search_leave(session: AsyncSession, character: Character) -> str:
    """Уйти с планеты: событие заканчивается с текущим результатом (ТЗ)."""
    event = await _current_event_for(session, character)
    state = search_state(event) if event is not None else None
    if event is None or state is None:
        raise DomainError("no_search", "Нет активных поисков.")
    if state["phase"] == "searching":
        await stores.cancel_timer(
            session, timer_type="event_search_react",
            payload_id_key="event_id", payload_id=str(event.id),
        )
    if state["phase"] == "react":
        await stores.cancel_timer(
            session, timer_type="event_search_expire",
            payload_id_key="event_id", payload_id=str(event.id),
        )
    return await _end_search(session, event, state, "вы ушли")


# --- «Уклонение от астероидов» (ТЗ) -----------------------------------------------
#
# Механика: серия волн (8–15). Каждая волна — скрытая пауза 5–20 сек без единой
# кнопки, затем сигнал: кнопка «Уклониться!» и окно реакции 5 сек. Не успел —
# урон 10% от макс. прочности. Отказ от события невозможен.


def dodge_state(event: ExpeditionEvent) -> dict[str, Any] | None:
    state = (event.resolution or {}).get("dodge")
    return dict(state) if isinstance(state, dict) else None


async def _dodge_wait_delay(session: AsyncSession) -> int:
    lo = int(await stores.get_param(session, "dodge.wait_min_sec", 5))
    hi = int(await stores.get_param(session, "dodge.wait_max_sec", 20))
    return random.randint(min(lo, hi), max(lo, hi))


def _add_dodge_timer(
    session: AsyncSession, character: Character, event: ExpeditionEvent,
    *, timer_type: str, fires_at: datetime,
) -> None:
    session.add(
        Timer(
            type=timer_type,
            character_id=character.id,
            payload={"event_id": str(event.id)},
            fires_at=fires_at,
        )
    )


async def start_dodge(
    session: AsyncSession,
    character: Character,
    expedition: Expedition,
    event: ExpeditionEvent,
    spec: dict[str, Any],
) -> int:
    """Исход «dodge»: случайное число волн; старт — скрытая пауза (кнопок нет)."""
    lo = int(spec.get("waves_min", await stores.get_param(session, "dodge.waves_min", 8)))
    hi = int(spec.get("waves_max", await stores.get_param(session, "dodge.waves_max", 15)))
    waves = random.randint(min(lo, hi), max(lo, hi))
    delay = await _dodge_wait_delay(session)
    event.resolution = {
        "outcome": {"dodge": spec},
        "dodge": {
            "waves_left": waves,
            "phase": "wait",
            "deadline": None,
            "hits": 0,
        },
    }
    _add_dodge_timer(
        session, character, event,
        timer_type="event_dodge_signal",
        fires_at=datetime.now(UTC) + timedelta(seconds=delay),
    )
    await session.flush()
    return waves


async def dodge_signal(session: AsyncSession, payload: dict[str, Any]) -> None:
    """Пауза прошла: ВОЛНА. Открывается окно реакции с кнопкой (ТЗ)."""
    event = await session.get(ExpeditionEvent, uuid.UUID(str(payload["event_id"])))
    if event is None or event.status != "offered":
        return
    state = dodge_state(event)
    if state is None or state.get("phase") != "wait":
        return
    window = int(await stores.get_param(session, "dodge.window_sec", 5))
    deadline = datetime.now(UTC) + timedelta(seconds=window)
    state["phase"] = "alert"
    state["deadline"] = deadline.isoformat()
    await _save_dodge(event, state)
    character = await _event_owner(session, event)
    _add_dodge_timer(
        session, character, event,
        timer_type="event_dodge_expire", fires_at=deadline,
    )
    await stores.add_outbox(
        session,
        character_id=character.id,
        text=(
            f"☄️ ВОЛНА! Жмите «Уклониться» — {window} сек! "
            f"Осталось волн: {state['waves_left']}."
        ),
    )
    await session.flush()


async def dodge_evade(session: AsyncSession, character: Character) -> str:
    """Кнопка «Уклониться!» в окне реакции: волна пройдена (ТЗ)."""
    event = await _current_event_for(session, character)
    state = dodge_state(event) if event is not None else None
    if event is None or state is None:
        raise DomainError("no_dodge", "Нет активного уклонения.")
    if state.get("phase") != "alert":
        raise DomainError("not_ready", "Волны ещё нет — ждите сигнала.")
    deadline = datetime.fromisoformat(str(state["deadline"]))
    if deadline < datetime.now(UTC):
        raise DomainError("too_late", "Опоздали — астероид уже рядом!")

    state["waves_left"] = int(state["waves_left"]) - 1
    if int(state["waves_left"]) > 0:
        delay = await _dodge_wait_delay(session)
        state["phase"] = "wait"
        state["deadline"] = None
        await _save_dodge(event, state)
        _add_dodge_timer(
            session, character, event,
            timer_type="event_dodge_signal",
            fires_at=datetime.now(UTC) + timedelta(seconds=delay),
        )
        await session.flush()
        return f"🚀 Уклонились! Впереди ещё волн: {state['waves_left']}."
    summary = await _finish_dodge(session, event, state)
    return "🚀 Последняя волна позади!" + "\n\n" + summary


async def _save_dodge(event: ExpeditionEvent, state: dict[str, Any]) -> None:
    event.resolution = {**(event.resolution or {}), "dodge": state}


async def _finish_dodge(session: AsyncSession, event: ExpeditionEvent, state: dict[str, Any]) -> str:
    hits = int(state.get("hits", 0))
    character = await _event_owner(session, event)
    if hits == 0:
        # чистое прохождение — награда (ТЗ)
        rng = random.Random()
        q_min = int(await stores.get_param(session, "dodge.quant_min", 80))
        q_max = int(await stores.get_param(session, "dodge.quant_max", 150))
        quants = rng.randint(min(q_min, q_max), max(q_min, q_max))
        await economy.credit(session, character, economy.QUANT, quants, reason="event_dodge")
        from app.expeditions import _roll_expedition_drop

        lines = [f"— 🪙 +{quants} квантов"]
        lines.extend(f"— {line}" for line in await _roll_expedition_drop(session, character, rng))
        summary = "☄️ Астероидное поле пройдено без царапин!" + "\n" + "\n".join(lines)
    else:
        summary = f"☄️ Астероидное поле позади. Попаданий: {hits}."
    await _finish(session, event, result_key="dodge_done", effects=[summary])
    if hits == 0:
        from app import war as war_app

        await war_app.on_operation_done(session, character, kind="dodge")
    from app.expeditions import _queue_status

    await _queue_status(session, character)
    return summary


async def dodge_expire(session: AsyncSession, payload: dict[str, Any]) -> None:
    """Окно реакции истекло: астероид бьёт по корпусу (10% макс.), волна засчитана (ТЗ)."""
    event = await session.get(ExpeditionEvent, uuid.UUID(str(payload["event_id"])))
    if event is None or event.status != "offered":
        return
    state = dodge_state(event)
    if state is None or state.get("phase") != "alert":
        return
    deadline = datetime.fromisoformat(str(state["deadline"]))
    if deadline > datetime.now(UTC):
        return  # гонка: окно ещё открыто
    character = await _event_owner(session, event)
    from app.expeditions import get_ship
    from app.modules import effective_max_hull

    ship = await get_ship(session, character.id)
    cap = await effective_max_hull(session, character)
    dmg_pct = int(await stores.get_param(session, "dodge.damage_pct", 10))
    damage = max(1, cap * dmg_pct // 100)
    damage = min(damage, max(0, ship.current_hull - 1))  # поле не добивает корабль
    ship.current_hull -= damage
    state["hits"] = int(state.get("hits", 0)) + 1
    state["waves_left"] = int(state["waves_left"]) - 1
    if int(state["waves_left"]) > 0:
        delay = await _dodge_wait_delay(session)
        state["phase"] = "wait"
        state["deadline"] = None
        await _save_dodge(event, state)
        _add_dodge_timer(
            session, character, event,
            timer_type="event_dodge_signal",
            fires_at=datetime.now(UTC) + timedelta(seconds=delay),
        )
        await stores.add_outbox(
            session,
            character_id=character.id,
            text=(f"☄️ Не уклонились: −{damage} прочности! "
                  f"Впереди ещё волн: {state['waves_left']}."),
        )
        await session.flush()
        return
    await _save_dodge(event, state)
    summary = await _finish_dodge(session, event, state)
    await stores.add_outbox(
        session, character_id=character.id,
        text=f"☄️ Не уклонились: −{damage} прочности!" + "\n" + summary,
    )
