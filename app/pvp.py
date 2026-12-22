"""PvP-перехваты в экспедиции (ТЗ, MVP).

Асинхронный PvP: нападающий встречает «тень» другого капитана — снапшот его
корабля и боевых характеристик на момент встречи; второй игрок онлайн не
нужен. Подбор: боевой потенциал ±pvp.bp_spread_pct, вес кандидата — враждебность
отношений фракций (как в PvE-подборе по репутации). Ставки: победитель
забирает долю квантов проигравшего (pvp.quant_steal_*); проигравший
нападающий получает обычное поражение (потеря добычи экспедиции).
"""
import random
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import characters, stores
from app.models import Timer
from app.models_game import Battle, Character, Expedition, ExpeditionEvent, Faction, Ship
from core.errors import DomainError


async def loadout_snapshot(session: AsyncSession, character: Character) -> dict[str, Any]:
    """Снапшот корабля игрока как «противника» для PvP-боя (все статы на момент встречи)."""
    from app.modules import (
        character_combat_potential,
        effective_combat_stats,
        effective_max_hull,
    )

    stats = await effective_combat_stats(session, character)
    faction = await session.get(Faction, character.faction_id) if character.faction_id else None
    return {
        "pvp": True,
        "character_id": str(character.id),
        "faction": faction.code if faction else None,
        "code": f"pvp:{character.id}",
        "name": character.name,
        "category": "pvp",
        "max_hull": await effective_max_hull(session, character),
        "damage": stats["might"],
        "accuracy": stats["accuracy"],
        "evasion": stats["evasion"],
        "crit_chance_pct": stats["crit_chance_pct"],
        "crit_damage_pct": stats["crit_damage_pct"],
        "passives": {},
        "weaknesses": {},
        "reputation": {},
        "abilities": [],
        "adaptive_scale": 1.0,
        "potential_scale": 1.0,
        "bp": await character_combat_potential(session, character),
    }


async def find_opponent(
    session: AsyncSession, attacker: Character, rng: random.Random
) -> Character | None:
    """Подбор соперника: боевой потенциал ±spread, враждебные фракции — чаще (ТЗ)."""
    from app import reputation as reputation_app
    from app.modules import character_combat_potential

    spread = int(await stores.get_param(session, "pvp.bp_spread_pct", 20))
    limit = int(await stores.get_param(session, "pvp.candidates", 15))
    scale = int(await stores.get_param(session, "reputation.weight_scale", 10000))
    my_bp = await character_combat_potential(session, attacker)

    candidates = list(
        (
            await session.scalars(
                sa.select(Character)
                .join(Ship, Ship.character_id == Character.id)
                .where(Character.id != attacker.id)
                .order_by(sa.func.random())
                .limit(limit)
            )
        ).all()
    )
    online_sec = int(await stores.get_param(session, "pvp_rt.online_sec", 300))
    matching: list[Character] = []
    for cand in candidates:
        bp = await character_combat_potential(session, cand)
        if not my_bp * (100 - spread) / 100 <= bp <= my_bp * (100 + spread) / 100:
            continue
        if (
            cand.faction_id is not None
            and attacker.faction_id is not None
            and cand.faction_id == attacker.faction_id
        ):
            continue  # своих не перехватываем (как в PvE, ТЗ)
        matching.append(cand)
    if not matching:
        return None
    # реальный PvP предпочтительнее: сначала онлайн-кандидаты, офлайн — фантомы
    online = [c for c in matching if is_online_character(c, online_sec)]
    pool = online if online else matching
    weights: list[float] = []
    for cand in pool:
        weight = 1.0
        if cand.faction_id is not None and attacker.faction_id is not None:
            relation = await reputation_app.relation_value(
                session, attacker.faction_id, cand.faction_id
            )
            weight = reputation_app.hostility_weight(relation, scale)
        weights.append(weight)
    return rng.choices(pool, weights=weights, k=1)[0]


def is_online_character(character: Character, online_sec: int) -> bool:
    from app import pvpreal

    return pvpreal.is_online(character, online_sec=online_sec)


async def offer_intercept(
    session: AsyncSession,
    character: Character,
    expedition: Expedition,
    rng: random.Random,
    lang: str,
) -> ExpeditionEvent | None:
    """Инъекция PvP-события в arrive_event (механика как у торговца/посланника)."""
    from app.expeditions import describe_event
    from app.models_game import EventTemplate

    opponent = await find_opponent(session, character, rng)
    if opponent is None:
        return None
    enemy = await loadout_snapshot(session, opponent)
    base = await session.scalar(
        sa.select(EventTemplate).where(EventTemplate.code == "faction_quest_offer")
    )
    if base is None:
        return None
    faction = await session.get(Faction, opponent.faction_id)
    faction_name = faction.name if faction else "неизвестной фракции"
    # уход от перехвата: тепловые ловушки дают кнопку побега (сложный крафт)
    _, inv_rows = await characters.list_inventory(session, character.id)
    has_decoys = any(r.code == "heat_decoys" and int(r.qty) > 0 for r in inv_rows)
    choices: list[dict[str, Any]] = [
        {"key": "1", "text": "Принять бой", "outcome": {"pvp_battle": {"enemy": enemy}}},
        {"key": "2", "text": "Разойтись мирно", "outcome": {"pvp_peace": {"enemy": enemy}}},
    ]
    if has_decoys:
        choices.insert(1, {
            "key": "3",
            "text": "Сбросить тепловые ловушки и уйти",
            "outcome": {"intercept_escape": True},
        })
    snapshot = {
        "code": "pvp_intercept",
        "name": f"Перехват: {opponent.name}",
        "description": (
            f"Корабль капитана {opponent.name} ({faction_name}) блокирует курс. "
            "Боевой потенциал противника сопоставим с вашим — боя не избежать, "
            "если не удастся проскочить."
        ),
        "kind": "interactive",
        "danger_min": 5,
        "danger_max": 5,
        "can_refuse": False,
        "script": {"choices": choices},
    }
    event = ExpeditionEvent(
        expedition_id=expedition.id,
        event_template_id=base.id,
        seq=expedition.queue_pos,
        snapshot=snapshot,
    )
    expedition.queue_pos += 1
    expedition.next_event_at = None
    expedition.fuel_remaining = max(0, int(expedition.fuel_remaining) - 1)  # перелёт к событию
    session.add(event)
    await session.flush()
    await stores.add_outbox(
        session, character_id=character.id, text=describe_event(event, lang=lang)
    )
    await session.flush()
    return event


async def start_pvp_battle(
    session: AsyncSession,
    character: Character,
    enemy: dict[str, Any],
    expedition: Expedition | None = None,
) -> Battle:
    """Бой против снапшота игрока: без PvE-масштабирования (матчмейкинг уже ±spread)."""
    from app.battles import get_active_battle
    from app.expeditions import get_ship
    from app.modules import effective_combat_stats

    if await get_active_battle(session, character.id) is not None:
        raise DomainError("battle_active", "Бой уже идёт.")
    if not enemy.get("pvp"):
        raise DomainError("bad_pvp", "Снапшот противника повреждён.")
    combat_stats = await effective_combat_stats(session, character)
    battle = Battle(
        character_id=character.id,
        expedition_id=expedition.id if expedition is not None else None,
        enemy_template_id=None,  # PvP: противник — снапшот, шаблона нет
        enemy_snapshot=dict(enemy),
        player_snapshot={
            "attack": combat_stats["might"],
            "crit_chance_pct": combat_stats["crit_chance_pct"],
            "crit_damage_pct": combat_stats["crit_damage_pct"],
            "accuracy": combat_stats["accuracy"],
            "evasion": combat_stats["evasion"],
        },
        state={
            "enemy_hull": int(enemy.get("max_hull", 1)),
            "turn_no": 1,
            "cooldowns": {},
            "consumables_used_turn": 0,
        },
        status="active",
    )
    session.add(battle)
    ship = await get_ship(session, character.id)
    ship.status = "battle"
    await session.flush()
    return battle


async def trophy_quant(
    session: AsyncSession, winner: Character, battle: Battle
) -> tuple[int, str]:
    """Трофей победителя (ТЗ): генерируется от БП соперника — офлайн-игрок
    ничего НЕ теряет (ночные рейды по спящим не окупаются грабежом)."""
    from app import economy

    info = battle.enemy_snapshot
    name = str(info.get("name", "соперник"))
    per_bp = int(await stores.get_param(session, "pvp.trophy_per_bp", 2))
    cap = int(await stores.get_param(session, "pvp.quant_steal_max", 500))
    amount = min(cap, per_bp * int(info.get("bp", 50)))
    if amount > 0:
        await economy.credit(
            session, winner, economy.QUANT, amount,
            reason="pvp_trophy", ref_id=str(battle.id),
        )
    return amount, name


async def apply_rating(
    session: AsyncSession, winner: Character, loser: Character | None
) -> None:
    """Elo-lite (ТЗ): победителю +win, проигравшему −loss (не ниже 0)."""
    win_k = int(await stores.get_param(session, "pvp.rating_win", 25))
    loss_k = int(await stores.get_param(session, "pvp.rating_loss", 15))
    winner.pvp_wins += 1
    winner.pvp_rating += win_k
    if loser is not None:
        loser.pvp_losses += 1
        loser.pvp_rating = max(0, loser.pvp_rating - loss_k)
    await session.flush()


async def defender_of(session: AsyncSession, battle: Battle) -> Character | None:
    raw = battle.enemy_snapshot.get("character_id")
    if not raw:
        return None
    return await session.get(Character, uuid.UUID(str(raw)))


# --- «Разойтись мирно» (ТЗ): бой только если хотя бы один не согласен -------------


async def offer_peace(
    session: AsyncSession,
    attacker: Character,
    expedition: Expedition,
    event: ExpeditionEvent,
    enemy: dict[str, Any],
) -> int:
    """Предложение мира защитнику; возвращает таймаут (сек).

    Событие остаётся открытым с маркером peace_pending: выборы нападающего
    блокируются, клавиатура защитника получает кнопки «Мир»/«Бой»; по таймеру
    без ответа — бой (молчание = согласие на бой, ТЗ).
    """
    timeout = int(await stores.get_param(session, "pvp.peace_timeout_sec", 60))
    expires = datetime.now(UTC) + timedelta(seconds=timeout)
    event.resolution = {
        "peace_pending": {
            "defender_id": str(enemy.get("character_id", "")),
            "enemy": enemy,
            "expires_at": expires.isoformat(),
        }
    }
    session.add(
        Timer(
            type="pvp_peace",
            character_id=attacker.id,
            payload={"event_id": str(event.id)},
            fires_at=expires,
        )
    )
    defender_id = str(enemy.get("character_id", ""))
    if defender_id:
        await stores.add_outbox(
            session,
            character_id=uuid.UUID(defender_id),
            text=(
                f"🤝 Капитан {attacker.name} предлагает разойтись мирно.\n"
                f"У вас {timeout} сек: «🤝 Мир» — разойтись, «⚔ Бой» — сражаться. "
                "Молчание будет считаться вызовом."
            ),
        )
    await session.flush()
    return timeout


async def _pending_peace_event(
    session: AsyncSession, defender: Character
) -> ExpeditionEvent | None:
    return await session.scalar(
        sa.select(ExpeditionEvent).where(
            ExpeditionEvent.status == "offered",
            ExpeditionEvent.resolution["peace_pending"]["defender_id"].astext
            == str(defender.id),
        )
    )


async def has_pending_peace(session: AsyncSession, defender: Character) -> bool:
    return await _pending_peace_event(session, defender) is not None


async def _finish_peace_event(
    session: AsyncSession, event: ExpeditionEvent, *, outcome_key: str, effects: list[str]
) -> None:
    event.status = "resolved"
    event.resolved_at = datetime.now(UTC)
    event.resolution = {**(event.resolution or {}), "peace_result": outcome_key, "effects": effects}


async def respond_peace(session: AsyncSession, defender: Character, *, accept: bool) -> str:
    """Ответ защитника: «Мир» — оба разошлись; «Бой» — бой начинается немедленно."""
    from app.expeditions import get_ship  # noqa: F401  (корабль нужен старту боя)

    event = await _pending_peace_event(session, defender)
    if event is None:
        raise DomainError("no_peace", "Нет активного предложения мира.")
    pending = dict((event.resolution or {}).get("peace_pending") or {})
    enemy = dict(pending.get("enemy") or {})
    attacker = await session.get(Character, await _event_owner(session, event))
    assert attacker is not None
    expedition = await session.get(Expedition, event.expedition_id)
    await stores.cancel_timer(
        session, timer_type="pvp_peace", payload_id_key="event_id", payload_id=str(event.id)
    )
    if accept:
        await _finish_peace_event(
            session, event, outcome_key="peace",
            effects=[f"🤝 Вы разошлись мирно с капитаном {enemy.get('name', '?')}."],
        )
        await stores.add_outbox(
            session,
            character_id=attacker.id,
            text=f"🤝 Капитан {defender.name} согласился — вы разошлись мирно.",
        )
        await session.flush()
        return "🤝 Вы разошлись мирно. Путь свободен."
    # отказ = бой; защитник онлайн (только что нажал кнопку) — реальный PvP
    from app import pvpreal

    real = await pvpreal.try_real_intercept(session, attacker, enemy)
    if real is not None:
        await _finish_peace_event(
            session, event, outcome_key="battle",
            effects=[f"⚔ Капитан {defender.name} отверг мир — реальный бой!"],
        )
        await stores.add_outbox(
            session,
            character_id=attacker.id,
            text=f"⚔ Капитан {defender.name} отверг мир — бой с реальным капитаном!",
        )
        await session.flush()
        return "⚔ Вы отвергли мир — бой с реальным капитаном начался!"
    battle = await start_pvp_battle(session, attacker, enemy, expedition=expedition)
    from app.battles import describe_battle_intro

    await _finish_peace_event(
        session, event, outcome_key="battle",
        effects=[f"⚔ Капитан {defender.name} отверг мир — бой!"],
    )
    await stores.add_outbox(
        session,
        character_id=attacker.id,
        text=(
            f"⚔ Капитан {defender.name} отверг мир!\n\n"
            + await describe_battle_intro(session, battle, attacker.lang)
        ),
    )
    await session.flush()
    return "⚔ Вы отвергли мир — ваш корабль вступил в бой (с тенью нападающего)!"


async def _event_owner(session: AsyncSession, event: ExpeditionEvent) -> uuid.UUID:
    expedition = await session.get(Expedition, event.expedition_id)
    assert expedition is not None
    return expedition.character_id


async def peace_timeout(session: AsyncSession, payload: dict[str, Any]) -> None:
    """Таймер мира истёк: молчание = вызов (ТЗ) — бой начинается автоматически."""
    event = await session.get(ExpeditionEvent, uuid.UUID(str(payload["event_id"])))
    if event is None or event.status != "offered":
        return
    pending = dict((event.resolution or {}).get("peace_pending") or {})
    if not pending:
        return
    enemy = dict(pending.get("enemy") or {})
    attacker = await session.get(Character, await _event_owner(session, event))
    assert attacker is not None
    expedition = await session.get(Expedition, event.expedition_id)
    battle = await start_pvp_battle(session, attacker, enemy, expedition=expedition)
    from app.battles import describe_battle_intro

    await _finish_peace_event(
        session, event, outcome_key="timeout",
        effects=["⚔ Соперник не ответил на предложение мира — бой!"],
    )
    await stores.add_outbox(
        session,
        character_id=attacker.id,
        text=(
            "⚔ Соперник не ответил — бой!\n\n"
            + await describe_battle_intro(session, battle, attacker.lang)
        ),
    )
    defender_id = str(pending.get("defender_id", ""))
    if defender_id:
        await stores.add_outbox(
            session,
            character_id=uuid.UUID(defender_id),
            text="⚔ Время на ответ истекло — ваш корабль вступил в бой с перехватчиком.",
        )
    await session.flush()
