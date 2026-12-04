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
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import stores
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
    return {
        "pvp": True,
        "character_id": str(character.id),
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
    pool: list[Character] = []
    weights: list[float] = []
    for cand in candidates:
        bp = await character_combat_potential(session, cand)
        if not my_bp * (100 - spread) / 100 <= bp <= my_bp * (100 + spread) / 100:
            continue
        weight = 1.0
        if cand.faction_id is not None and attacker.faction_id is not None:
            if cand.faction_id == attacker.faction_id:
                continue  # своих не перехватываем (как в PvE, ТЗ)
            relation = await reputation_app.relation_value(
                session, attacker.faction_id, cand.faction_id
            )
            weight = reputation_app.hostility_weight(relation, scale)
        pool.append(cand)
        weights.append(weight)
    if not pool:
        return None
    return rng.choices(pool, weights=weights, k=1)[0]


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
        "script": {
            "choices": [
                {"key": "1", "text": "Принять бой", "outcome": {"pvp_battle": {"enemy": enemy}}},
                {"key": "2", "text": "Проскочить", "outcome": {"evade": {"pvp_enemy": enemy}}},
            ]
        },
    }
    event = ExpeditionEvent(
        expedition_id=expedition.id,
        event_template_id=base.id,
        seq=expedition.queue_pos,
        snapshot=snapshot,
    )
    expedition.queue_pos += 1
    expedition.next_event_at = None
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


async def steal_quant(
    session: AsyncSession, winner: Character, battle: Battle
) -> tuple[int, str]:
    """Трофей победителя: доля квантов защитника (ТЗ). Возвращает (сумма, имя)."""
    from app import economy

    info = battle.enemy_snapshot
    name = str(info.get("name", "соперник"))
    defender = None
    if info.get("character_id"):
        defender = await session.get(Character, uuid.UUID(str(info["character_id"])))
    if defender is None:
        return 0, name
    pct = int(await stores.get_param(session, "pvp.quant_steal_pct", 10))
    cap = int(await stores.get_param(session, "pvp.quant_steal_max", 500))
    wallet = await economy.get_wallet(session, defender.id, economy.QUANT)
    steal = min(wallet.balance * pct // 100, cap)
    if steal > 0:
        await economy.debit(
            session, defender, economy.QUANT, steal,
            reason="pvp_loss", ref_id=str(battle.id),
        )
        await economy.credit(
            session, winner, economy.QUANT, steal,
            reason="pvp_trophy", ref_id=str(battle.id),
        )
    return steal, name
