"""Реестр обработчиков таймеров: общий для worker и команды sync (анти-застревание).

Локально worker может быть не запущен — команда sync обрабатывает просроченные
таймеры самого игрока, поэтому прогресс никогда не «зависает» без worker'а.
"""
import uuid
from typing import Any

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app import stores

log = structlog.get_logger(__name__)

TimerHandlers = dict[str, stores.TimerHandler]


async def build_timer_handlers() -> TimerHandlers:
    async def ping(session: AsyncSession, payload: stores.Params) -> None:
        log.info("timer_ping", payload=payload)

    async def exp_return_arrival(session: AsyncSession, payload: stores.Params) -> None:
        from app.expeditions import arrive_expedition

        await arrive_expedition(session, payload)

    async def craft_done(session: AsyncSession, payload: stores.Params) -> None:
        from app.crafting import craft_done_handler

        await craft_done_handler(session, payload)

    async def transfer_expiry(session: AsyncSession, payload: stores.Params) -> None:
        from app.economy import transfer_expiry_handler

        await transfer_expiry_handler(session, payload)

    async def auction_expiry(session: AsyncSession, payload: stores.Params) -> None:
        from app.market import auction_expiry_handler

        await auction_expiry_handler(session, payload)

    async def auction_return(session: AsyncSession, payload: stores.Params) -> None:
        from app.market import auction_return_handler

        await auction_return_handler(session, payload)

    async def subscription_expiry(session: AsyncSession, payload: stores.Params) -> None:
        from app.market import subscription_expiry_handler

        await subscription_expiry_handler(session, payload)

    async def faction_event_start(session: AsyncSession, payload: stores.Params) -> None:
        from app.quests import faction_event_start_handler

        await faction_event_start_handler(session, payload)

    async def faction_event_end(session: AsyncSession, payload: stores.Params) -> None:
        from app.quests import faction_event_end_handler

        await faction_event_end_handler(session, payload)

    async def ship_patch(session: AsyncSession, payload: stores.Params) -> None:
        from app.expeditions import patch_complete

        await patch_complete(session, payload)

    async def exp_event(session: AsyncSession, payload: stores.Params) -> None:
        from app.expeditions import arrive_event

        await arrive_event(session, payload)

    async def pvp_peace(session: AsyncSession, payload: stores.Params) -> None:
        from app.pvp import peace_timeout

        await peace_timeout(session, payload)

    async def side_job_done(session: AsyncSession, payload: stores.Params) -> None:
        from app.sidejob import complete

        await complete(session, payload)

    async def event_wait(session: AsyncSession, payload: stores.Params) -> None:
        from app.eventgames import complete_wait

        await complete_wait(session, payload)

    async def event_search_react(session: AsyncSession, payload: stores.Params) -> None:
        from app.eventgames import search_signal

        await search_signal(session, payload)

    async def event_search_expire(session: AsyncSession, payload: stores.Params) -> None:
        from app.eventgames import search_expire

        await search_expire(session, payload)

    async def event_dodge_signal(session: AsyncSession, payload: stores.Params) -> None:
        from app.eventgames import dodge_signal

        await dodge_signal(session, payload)

    async def event_dodge_expire(session: AsyncSession, payload: stores.Params) -> None:
        from app.eventgames import dodge_expire

        await dodge_expire(session, payload)

    async def pvp_rt_turn(session: AsyncSession, payload: stores.Params) -> None:
        from app.pvpreal import turn_timeout

        await turn_timeout(session, payload)

    async def pvp_rt_challenge(session: AsyncSession, payload: stores.Params) -> None:
        from app.pvpreal import challenge_timeout

        await challenge_timeout(session, payload)

    async def arena_bot_match(session: AsyncSession, payload: stores.Params) -> None:
        from app import arena_bot

        await arena_bot.match_or_rearm(session, uuid.UUID(str(payload["character_id"])))

    async def war_phase(session: AsyncSession, payload: stores.Params) -> None:
        from app.war import phase_tick

        await phase_tick(session, payload)

    async def mutators_week(session: AsyncSession, payload: stores.Params) -> None:
        from app.mutators import weekly_announce

        await weekly_announce(session, payload)

    async def station_shift(session: AsyncSession, payload: stores.Params) -> None:
        from app.station import complete_shift

        await complete_shift(session, payload)

    async def ship_system(session: AsyncSession, payload: stores.Params) -> None:
        from app.ships import complete_system_upgrade

        await complete_system_upgrade(session, payload)

    async def faction_chat_sweep(session: AsyncSession, payload: stores.Params) -> None:
        from app import faction_chats

        await faction_chats.sweep_once(session)

    async def scheduled_events(session: AsyncSession, payload: stores.Params) -> None:
        from app import scheduled_events as se

        await se.tick(session)

    return {
        "ping": ping,
        "exp_return_arrival": exp_return_arrival,
        "craft_done": craft_done,
        "transfer_expiry": transfer_expiry,
        "auction_expiry": auction_expiry,
        "auction_return": auction_return,
        "subscription_expiry": subscription_expiry,
        "faction_event_start": faction_event_start,
        "faction_event_end": faction_event_end,
        "ship_patch": ship_patch,
        "exp_event": exp_event,
        "pvp_peace": pvp_peace,
        "side_job_done": side_job_done,
        "event_wait": event_wait,
        "event_search_react": event_search_react,
        "event_search_expire": event_search_expire,
        "event_dodge_signal": event_dodge_signal,
        "event_dodge_expire": event_dodge_expire,
        "pvp_rt_turn": pvp_rt_turn,
        "pvp_rt_challenge": pvp_rt_challenge,
        "arena_bot_match": arena_bot_match,
        "war_phase": war_phase,
        "mutators_week": mutators_week,
        "station_shift": station_shift,
        "ship_system": ship_system,
        "faction_chat_sweep": faction_chat_sweep,
        "scheduled_events": scheduled_events,
    }


async def sync_character_timers(session: AsyncSession, character_id: Any) -> list[str]:
    """Обработать просроченные таймеры игрока (идемпотентно). Возвращает типы сработавших."""
    from datetime import UTC, datetime

    import sqlalchemy as sa

    from app.models import Timer

    due = (
        await session.scalars(
            sa.select(Timer)
            .where(
                Timer.character_id == character_id,
                Timer.status == "pending",
                Timer.fires_at <= datetime.now(UTC),
            )
            .order_by(Timer.fires_at)
            .with_for_update()
        )
    ).all()
    if not due:
        return []
    handlers = await build_timer_handlers()
    fired: list[str] = []
    for timer in due:
        timer.status = "fired"
        handler = handlers.get(timer.type)
        if handler is None:
            log.warning("timer_no_handler", type=timer.type, id=str(timer.id))
            continue
        await handler(session, timer.payload or {})
        fired.append(timer.type)
    await session.flush()
    return fired
