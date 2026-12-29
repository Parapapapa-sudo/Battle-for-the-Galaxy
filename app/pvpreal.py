"""Реальное PvP между онлайн-игроками (ТЗ).

Три точки входа: арена в Штабе (очередь + подбор пары), онлайн-перехват
в экспедиции, личный вызов. Бой — общая запись pvp_battles: ходы по очереди,
таймер хода (по умолчанию 90 с; просрочка = техническое поражение), ставка —
проигравший теряет долю квантов (pvp.quant_steal_*), победитель забирает.
Онлайн = активность (команда) за pvp_rt.online_sec секунд.
"""
import random
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import characters, economy, stores
from app.models import Timer
from app.models_game import Character, PvpBattle
from core.battle import crit_multiplier, roll_crit, roll_damage, roll_hit
from core.errors import DomainError

# --- онлайн-статус ------------------------------------------------------------


async def touch_online(session: AsyncSession, character: Character) -> None:
    """Отметить активность: вызывается из роутера при каждой команде."""
    character.last_seen_at = datetime.now(UTC)
    await session.flush()


def is_online(character: Character, *, online_sec: int) -> bool:
    seen = character.last_seen_at
    if seen is None:
        return False
    if seen.tzinfo is None:
        seen = seen.replace(tzinfo=UTC)
    return (datetime.now(UTC) - seen).total_seconds() <= online_sec


# --- бой ----------------------------------------------------------------------


def _side(battle: PvpBattle, character_id: uuid.UUID) -> str:
    if battle.attacker_id == character_id:
        return "attacker"
    if battle.defender_id == character_id:
        return "defender"
    raise DomainError("not_in_battle", "Вы не участник этого боя.")


def _opponent_side(side: str) -> str:
    return "defender" if side == "attacker" else "attacker"


def _hull(battle: PvpBattle, side: str) -> int:
    return int(battle.attacker_hull if side == "attacker" else battle.defender_hull)


def _set_hull(battle: PvpBattle, side: str, value: int) -> None:
    if side == "attacker":
        battle.attacker_hull = value
    else:
        battle.defender_hull = value


def _max_hull(battle: PvpBattle, side: str) -> int:
    return int(battle.attacker_max_hull if side == "attacker" else battle.defender_max_hull)


async def active_battle_for(
    session: AsyncSession, character_id: uuid.UUID
) -> PvpBattle | None:
    return await session.scalar(
        sa.select(PvpBattle).where(
            PvpBattle.status == "active",
            sa.or_(
                PvpBattle.attacker_id == character_id,
                PvpBattle.defender_id == character_id,
            ),
        )
    )


async def _snapshot_stats(session: AsyncSession, character: Character) -> dict[str, Any]:
    from app.modules import effective_combat_stats, effective_max_hull

    stats = await effective_combat_stats(session, character)
    return {
        "attack": stats["might"],
        "crit_chance_pct": stats["crit_chance_pct"],
        "crit_damage_pct": stats["crit_damage_pct"],
        "accuracy": stats["accuracy"],
        "evasion": stats["evasion"],
        "max_hull": await effective_max_hull(session, character),
    }


async def create_battle(
    session: AsyncSession,
    attacker: Character,
    defender: Character,
    *,
    attacker_first: bool = True,
    source: str = "arena",
) -> PvpBattle:
    """Создать бой между двумя игроками: прочность = текущая, первый ход — атакующему."""
    from app import seasons as seasons_app
    from app.expeditions import get_ongoing_expedition, get_ship

    await seasons_app.ensure_season(session, attacker)
    await seasons_app.ensure_season(session, defender)

    if attacker.id == defender.id:
        raise DomainError("bad_pvp", "Нельзя сразиться с самим собой.")
    for player in (attacker, defender):
        if await active_battle_for(session, player.id) is not None:
            raise DomainError("pvp_busy", f"«{player.name}» уже в PvP-бою.")
        if (await get_active_pve_battle(session, player.id)) is not None:
            raise DomainError("pvp_busy", f"«{player.name}» в бою с противником.")
        expedition = await get_ongoing_expedition(session, player.id)
        if expedition is not None and expedition.status == "returning":
            raise DomainError("pvp_busy", f"«{player.name}» возвращается в порт.")
    a_stats = await _snapshot_stats(session, attacker)
    d_stats = await _snapshot_stats(session, defender)
    a_ship = await get_ship(session, attacker.id)
    d_ship = await get_ship(session, defender.id)
    a_hull = min(int(a_ship.current_hull), int(a_stats["max_hull"]))
    d_hull = min(int(d_ship.current_hull), int(d_stats["max_hull"]))
    a_ship.status = "battle"
    d_ship.status = "battle"
    turn_sec = int(await stores.get_param(session, "pvp_rt.turn_sec", 90))
    battle = PvpBattle(
        attacker_id=attacker.id,
        defender_id=defender.id,
        attacker_hull=a_hull,
        defender_hull=d_hull,
        attacker_max_hull=int(a_stats["max_hull"]),
        defender_max_hull=int(d_stats["max_hull"]),
        turn="attacker" if attacker_first else "defender",
        source=source,
        turn_deadline=datetime.now(UTC) + timedelta(seconds=turn_sec),
        effects={
            "a": a_stats,  # боевые статы на момент начала (снапшоты)
            "d": d_stats,
            "used_turn": 0,  # расходники за текущий ход
        },
        log=[{"text": f"⚔ Бой начался: {attacker.name} против {defender.name}."}],
    )
    session.add(battle)
    await session.flush()  # id боя — до создания таймера (default применяется на INSERT)
    session.add(
        Timer(
            type="pvp_rt_turn",
            character_id=attacker.id,
            payload={"battle_id": str(battle.id)},
            fires_at=battle.turn_deadline,
        )
    )
    await session.flush()
    await _notify_both(session, battle, intro=True)
    return battle


async def get_active_pve_battle(session: AsyncSession, character_id: uuid.UUID) -> Any:
    from app.battles import get_active_battle

    return await get_active_battle(session, character_id)


def _stats(battle: PvpBattle, side: str) -> dict[str, Any]:
    return dict((battle.effects or {}).get(side[0]) or {})


async def _notify_both(session: AsyncSession, battle: PvpBattle, *, intro: bool = False) -> None:
    """Уведомить обоих о состоянии боя; ходящий получает приглашение к ходу."""

    for side, cid in (("attacker", battle.attacker_id), ("defender", battle.defender_id)):
        character = await session.get(Character, cid)
        if character is None:
            continue
        opp_side = _opponent_side(side)
        opp = await session.get(Character, getattr(battle, f"{opp_side}_id"))
        my_hull = _hull(battle, side)
        opp_hull = _hull(battle, opp_side)
        lines = [
            f"⚔ PvP-бой: {character.name} против {opp.name if opp else '?'}",
            f"🛡 Ваша прочность: {my_hull}/{_max_hull(battle, side)}",
            f"🎯 Противник: {opp_hull}/{_max_hull(battle, opp_side)}",
        ]
        if battle.turn == side:
            deadline = battle.turn_deadline
            wait = 0
            if deadline is not None:
                if deadline.tzinfo is None:
                    deadline = deadline.replace(tzinfo=UTC)
                wait = max(0, int((deadline - datetime.now(UTC)).total_seconds()))
            lines.append(f"⏳ Ваш ход! На ход {wait} сек.")
        else:
            lines.append("⌛ Ход соперника…")
        await stores.add_outbox(
            session, character_id=character.id, text="\n".join(lines)
        )


async def _require_turn(session: AsyncSession, character: Character) -> tuple[PvpBattle, str]:
    battle = await active_battle_for(session, character.id)
    if battle is None:
        raise DomainError("no_pvp_battle", "У вас нет активного PvP-боя.")
    side = _side(battle, character.id)
    if battle.turn != side:
        raise DomainError("not_your_turn", "Сейчас ход соперника.")
    return battle, side


def _append_log(battle: PvpBattle, text: str) -> None:
    battle.log = [*(battle.log or []), {"text": text}][-50:]  # журнал последних 50 событий


async def _switch_turn(session: AsyncSession, battle: PvpBattle) -> None:
    turn_sec = int(await stores.get_param(session, "pvp_rt.turn_sec", 90))
    battle.turn = _opponent_side(battle.turn)
    battle.turn_deadline = datetime.now(UTC) + timedelta(seconds=turn_sec)
    battle.effects = {**(battle.effects or {}), "used_turn": 0}
    await stores.cancel_timer(
        session, timer_type="pvp_rt_turn",
        payload_id_key="battle_id", payload_id=str(battle.id),
    )
    owner = battle.attacker_id if battle.turn == "attacker" else battle.defender_id
    session.add(
        Timer(
            type="pvp_rt_turn",
            character_id=owner,
            payload={"battle_id": str(battle.id)},
            fires_at=battle.turn_deadline,
        )
    )


async def _dot_tick(session: AsyncSession, battle: PvpBattle, side: str, lang: str) -> str:
    """Коррозия: тикает в начале хода того, кто её применил."""
    effects = dict(battle.effects or {})
    dot = effects.get("dot")
    note = ""
    if isinstance(dot, dict) and dot.get("owner") == side and int(dot.get("turns_left", 0)) > 0:
        target = _opponent_side(side)
        damage = int(dot.get("damage", 0))
        _set_hull(battle, target, max(0, _hull(battle, target) - damage))
        left = int(dot["turns_left"]) - 1
        if left <= 0:
            effects.pop("dot", None)
        else:
            effects["dot"] = {**dot, "turns_left": left}
        battle.effects = effects
        note = f"☣️ Коррозия наносит сопернику {damage} урона.\n"
        _append_log(battle, f"DoT {damage} → {target}, осталось ходов: {max(0, left)}")
    return note


async def attack(session: AsyncSession, character: Character, *, rng: random.Random) -> str:
    """Ход игрока: атака по снапшоту соперника; затем ход переходит ему."""
    battle, side = await _require_turn(session, character)
    lang = character.lang
    opp = _opponent_side(side)
    my = _stats(battle, side)
    enemy = _stats(battle, opp)
    note = await _dot_tick(session, battle, side, lang)
    if _hull(battle, opp) <= 0:
        return await _finish(session, battle, winner_side=side, note=note)

    spread = int(await stores.get_param(session, "combat.damage_spread_pct", 10))
    min_hit = int(await stores.get_param(session, "combat.min_hit_pct", 25))
    if not roll_hit(int(my.get("accuracy", 0)), int(enemy.get("evasion", 0)), rng, min_hit_pct=min_hit):
        summary = note + "🎯 Промах! Соперник уклонился."
        _append_log(battle, f"{side}: промах")
    else:
        base = roll_damage(int(my.get("attack", 5)), rng, spread_pct=spread)
        crit_bonus = int((battle.effects or {}).get("crit_bonus", 0))
        crit = roll_crit(int(my.get("crit_chance_pct", 20)) + crit_bonus, rng)
        if crit:
            base = max(1, round(base * crit_multiplier(int(my.get("crit_damage_pct", 20)))))
        _set_hull(battle, opp, max(0, _hull(battle, opp) - base))
        summary = note + (f"💥 Крит! -{base} прочности сопернику." if crit else f"⚔ Удар: -{base} прочности сопернику.")
        if crit_bonus:
            battle.effects = {**(battle.effects or {}), "crit_bonus": 0}
        _append_log(battle, f"{side}: {'крит ' if crit else ''}{base} урона")
    if _hull(battle, opp) <= 0:
        return await _finish(session, battle, winner_side=side, note=summary)
    await _switch_turn(session, battle)
    await session.flush()
    await _notify_both(session, battle)
    return summary + "\n\n⌛ Ход переходит сопернику."


async def use_item(session: AsyncSession, character: Character, code: str, *, rng: random.Random) -> str:
    """Расходник в PvP: лечение/коррозия/крит-стим/гарпун (по params предмета)."""
    from app.expeditions import get_ship
    from app.modules import effective_max_hull

    battle, side = await _require_turn(session, character)
    allowed = list(await stores.get_param(session, "combat.allowed_consumables", []) or [])
    if code not in allowed:
        raise DomainError("not_allowed_in_combat", f"«{code}» нельзя использовать в бою.")
    effects = dict(battle.effects or {})
    if int(effects.get("used_turn", 0)) >= int(
        await stores.get_param(session, "combat.consumables_per_turn", 2)
    ):
        raise DomainError("consumable_limit", "Лимит расходников за ход.")

    from app.models_game import ItemTemplate

    template = await session.scalar(sa.select(ItemTemplate).where(ItemTemplate.code == code))
    if template is None:
        raise DomainError("unknown_item", f"Неизвестный предмет: {code}")
    removed = await characters.remove_items(session, character, code=code, qty=1)
    if removed == 0:
        raise DomainError("no_item", f"Нет «{code}» в инвентаре.")

    params = template.params or {}
    notes: list[str] = []
    heal_flat = int(params.get("heal", 0))
    heal_pct = int(params.get("heal_pct", 0))
    if heal_flat > 0 or heal_pct > 0:
        cap = min(_max_hull(battle, side), await effective_max_hull(session, character))
        heal = heal_flat + cap * heal_pct // 100
        _set_hull(battle, side, min(cap, _hull(battle, side) + heal))
        ship = await get_ship(session, character.id)
        ship.current_hull = _hull(battle, side)  # корабль держим синхронно с боем
        notes.append(f"Использован {template.name}: +{_hull(battle, side) - (_hull(battle, side) - heal)} прочности.")
    dot_damage = int(params.get("dot_damage", 0))
    dot_turns = int(params.get("dot_turns", 0))
    if dot_damage > 0 and dot_turns > 0:
        effects["dot"] = {"damage": dot_damage, "turns_left": dot_turns, "owner": side}
        notes.append(f"Использован {template.name}: коррозия на {dot_turns} хода.")
    next_crit_pct = int(params.get("next_crit_pct", 0))
    if next_crit_pct > 0:
        effects["crit_bonus"] = next_crit_pct
        notes.append(f"Использован {template.name}: следующий удар с +{next_crit_pct}% к криту.")
    missing_pct = int(params.get("missing_hull_pct", 0))
    if missing_pct > 0:
        target = _opponent_side(side)
        missing = _max_hull(battle, target) - _hull(battle, target)
        damage = max(1, missing * missing_pct // 100)
        _set_hull(battle, target, max(0, _hull(battle, target) - damage))
        notes.append(f"Использован {template.name}: {damage} урона по уязвимым системам!")

    effects["used_turn"] = int(effects.get("used_turn", 0)) + 1
    battle.effects = effects
    _append_log(battle, f"{side}: расходник {code}")
    summary = " ".join(notes) if notes else f"Использован {template.name}."
    if _hull(battle, _opponent_side(side)) <= 0:
        return await _finish(session, battle, winner_side=side, note=summary)
    await _switch_turn(session, battle)
    await session.flush()
    await _notify_both(session, battle)
    return summary + "\n\n⌛ Ход переходит сопернику."


async def surrender(session: AsyncSession, character: Character) -> str:
    """Сдаться: мгновенное поражение, ставка уходит сопернику (в любой момент боя)."""
    battle = await active_battle_for(session, character.id)
    if battle is None:
        raise DomainError("no_pvp_battle", "У вас нет активного PvP-боя.")
    side = _side(battle, character.id)
    return await _finish(session, battle, winner_side=_opponent_side(side), note="🏳 Вы сдались.")


async def turn_timeout(session: AsyncSession, payload: dict[str, Any]) -> None:
    """Таймер хода истёк: тот, чей ход, проигрывает технически."""
    battle = await session.get(PvpBattle, uuid.UUID(str(payload["battle_id"])))
    if battle is None or battle.status != "active" or battle.turn_deadline is None:
        return
    deadline = battle.turn_deadline
    if deadline.tzinfo is None:
        deadline = deadline.replace(tzinfo=UTC)
    if deadline > datetime.now(UTC):
        return  # гонка: ход уже сделан
    loser_side = battle.turn
    await _finish(session, battle, winner_side=_opponent_side(loser_side), note="")


async def _finish(
    session: AsyncSession,
    battle: PvpBattle,
    *,
    winner_side: str,
    note: str,
) -> str:
    """Завершение: ставки квантами, рейтинг, корабли, уведомления."""
    from app.expeditions import get_ongoing_expedition, get_ship

    battle.status = "finished"
    battle.finished_at = datetime.now(UTC)
    battle.turn_deadline = None
    loser_side = _opponent_side(winner_side)
    winner = await session.get(Character, getattr(battle, f"{winner_side}_id"))
    loser = await session.get(Character, getattr(battle, f"{loser_side}_id"))
    assert winner is not None and loser is not None
    battle.winner_id = winner.id

    # ставка: проигравший теряет долю квантов, победитель забирает (ТЗ)
    steal_pct = int(await stores.get_param(session, "pvp.quant_steal_pct", 10))
    cap = int(await stores.get_param(session, "pvp.quant_steal_max", 500))
    wallet = await economy.get_wallet(session, loser.id, economy.QUANT)
    stake = min(cap, wallet.balance * steal_pct // 100)
    if stake > 0:
        await economy.debit(session, loser, economy.QUANT, stake, reason="pvp_stake")
        await economy.credit(
            session, winner, economy.QUANT, stake,
            reason="pvp_stake", ref_id=str(battle.id),
        )
    battle.stake_amount = stake

    from app.pvp import apply_rating

    await apply_rating(session, winner, loser)
    from app.quests import track

    await track(session, winner, "pvp_won", {"opponent": loser.name})

    # неделя фронта (0100): PvP-победа (арена, вызов, перехват) — вклад фронта
    from app import front_war

    await front_war.on_pvp_victory(session, winner)

    # перехват: победа ухудшает отношения фракций сторон (ТЗ заказчика);
    # арена и личный вызов — тренировочные режимы, отношения не трогаем
    relation_line = ""
    if (
        battle.source == "intercept"
        and winner.faction_id is not None
        and loser.faction_id is not None
    ):
        from app import war as war_app

        if not await war_app.relations_frozen(
            session, winner.faction_id, loser.faction_id
        ):
            hit = int(await stores.get_param(session, "pvp.intercept_relation_hit", 25))
            from app import reputation as reputation_app

            await reputation_app.adjust_relation(
                session, winner.faction_id, loser.faction_id, -hit
            )
            relation_line = f" Отношения ваших фракций ухудшились на {hit}."

    # корабли: остаток прочности из боя, статус — по месту (порт/экспедиция)
    for side, player in ((winner_side, winner), (loser_side, loser)):
        ship = await get_ship(session, player.id)
        ship.current_hull = max(1, _hull(battle, side))
        expedition = await get_ongoing_expedition(session, player.id)
        ship.status = "expedition" if expedition is not None else "dock"

    await stores.cancel_timer(
        session, timer_type="pvp_rt_turn",
        payload_id_key="battle_id", payload_id=str(battle.id),
    )
    from app import titles as titles_app

    winner_display = titles_app.display_name(winner)
    loser_display = titles_app.display_name(loser)
    _append_log(battle, f"🏆 Победитель: {winner_display} (ставка {stake} квантов)")

    stake_line = f" Выигрыш: +{stake} квантов." if stake else ""
    # охота за меткой: победа над капитаном из топ-N рейтинга — награда
    bounty_line = ""
    top_n = int(await stores.get_param(session, "bounty.top_n", 10))
    better = int(await session.scalar(
        sa.select(sa.func.count())
        .select_from(Character)
        .where(
            Character.status == "active",
            sa.or_(
                Character.pvp_rating > loser.pvp_rating,
                sa.and_(
                    Character.pvp_rating == loser.pvp_rating,
                    Character.pvp_wins > loser.pvp_wins,
                ),
            ),
        )
    ) or 0)
    if better + 1 <= top_n:
        bonus = int(await stores.get_param(session, "bounty.bonus_quant", 150))
        await economy.credit(
            session, winner, economy.QUANT, bonus, reason="pvp_bounty"
        )
        bounty_line = f" 🎯 Метка снята: +{bonus} квантов за победу над топ-{better + 1}!"
    await stores.add_outbox(
        session,
        character_id=winner.id,
        text=(note + "\n\n" if note else "")
        + f"🏆 Победа над {loser_display}!{stake_line}{bounty_line} Рейтинг: {winner.pvp_rating}.{relation_line}",
    )
    await stores.add_outbox(
        session,
        character_id=loser.id,
        text=(
            f"💀 Поражение от {winner_display}.{f' Потеряно {stake} квантов.' if stake else ''} "
            f"Рейтинг: {loser.pvp_rating}.{relation_line}"
        ),
    )
    await session.flush()
    return (note + "\n\n" if note else "") + f"🏆 Победа!{stake_line}"


# --- арена в Штабе ------------------------------------------------------------


async def arena_join(session: AsyncSession, character: Character) -> str:
    """Встать в очередь арены; сразу пытаемся подобрать пару из ждущих."""
    if await active_battle_for(session, character.id) is not None:
        raise DomainError("pvp_busy", "Сначала завершите текущий PvP-бой.")
    if (await get_active_pve_battle(session, character.id)) is not None:
        raise DomainError("pve_busy", "Сначала завершите текущий бой.")
    if character.arena_queued_at is not None:
        return await arena_status(session, character)
    character.arena_queued_at = datetime.now(UTC)
    partner = await _arena_find_partner(session, character)
    if partner is not None:
        character.arena_queued_at = None
        partner.arena_queued_at = None
        first, second = (character, partner)
        await create_battle(session, first, second)
        return (
            f"⚔ Соперник найден: {partner.name}! Бой начался — ваш ход первый."
        )
    wait_sec = int(await stores.get_param(session, "arena.bot_wait_sec", 60))
    session.add(
        Timer(
            type="arena_bot_match",
            character_id=character.id,
            payload={"character_id": str(character.id)},
            fires_at=datetime.now(UTC) + timedelta(seconds=wait_sec),
        )
    )
    await session.flush()
    return (
        "⚔ Вы в очереди арены. Как только найдётся соперник — бой начнётся "
        f"автоматически, или через {wait_sec} сек начнётся бой с ботом-капитаном "
        "(двойником арены). Покинуть очередь: «Арена» ещё раз."
    )


async def arena_leave(session: AsyncSession, character: Character) -> str:
    if character.arena_queued_at is None:
        return "Вы не в очереди арены."
    character.arena_queued_at = None
    await session.execute(
        sa.update(Timer)
        .where(
            Timer.type == "arena_bot_match",
            Timer.character_id == character.id,
            Timer.status == "pending",
        )
        .values(status="cancelled")
    )
    await session.flush()
    return "🚪 Вы покинули очередь арены."


async def arena_status(session: AsyncSession, character: Character) -> str:
    if character.arena_queued_at is not None:
        return "⚔ Вы в очереди арены. «Арена» ещё раз — выйти из очереди."
    return "Арена: «Арена» — найти соперника среди онлайн-капитанов."


async def _arena_find_partner(
    session: AsyncSession, character: Character
) -> Character | None:
    """Онлайн-игрок в очереди с близким БП; устаревшие записи чистим."""
    online_sec = int(await stores.get_param(session, "pvp_rt.online_sec", 300))
    spread = int(await stores.get_param(session, "pvp_rt.arena_bp_spread_pct", 25))
    from app.modules import character_combat_potential

    my_bp = await character_combat_potential(session, character)
    queued = (
        await session.scalars(
            sa.select(Character).where(
                Character.arena_queued_at.isnot(None),
                Character.id != character.id,
            )
        )
    ).all()
    for cand in queued:
        # своя фракция — допустима: арена и вызов — тренировочные режимы,
        # репутация с фракцией не изменяется (ТЗ заказчика)
        if not is_online(cand, online_sec=online_sec):
            cand.arena_queued_at = None  # ушёл в офлайн — из очереди
            continue
        bp = await character_combat_potential(session, cand)
        if my_bp * (100 - spread) / 100 <= bp <= my_bp * (100 + spread) / 100:
            if await active_battle_for(session, cand.id) is not None:
                continue
            return cand
    await session.flush()
    return None


# --- личный вызов ---------------------------------------------------------------


async def challenge_send(session: AsyncSession, character: Character, target_name: str) -> str:
    """Вызвать капитана на бой; соперник должен принять (кнопки в чате)."""
    name = target_name.strip().lower()
    if not name:
        raise DomainError("bad_args", "Укажите имя капитана: «вызов <имя>».")
    target = await session.scalar(
        sa.select(Character).where(Character.name_normalized == name)
    )
    if target is None or target.status != "active":
        raise DomainError("no_target", f"Капитан «{target_name}» не найден.")
    if target.id == character.id:
        raise DomainError("bad_pvp", "Нельзя вызвать самого себя.")
    online_sec = int(await stores.get_param(session, "pvp_rt.online_sec", 300))
    if not is_online(target, online_sec=online_sec):
        raise DomainError("offline", f"«{target.name}» сейчас не в сети.")
    if await active_battle_for(session, target.id) is not None:
        raise DomainError("pvp_busy", f"«{target.name}» уже в PvP-бою.")
    if await active_battle_for(session, character.id) is not None:
        raise DomainError("pvp_busy", "Сначала завершите текущий PvP-бой.")
    timeout = int(await stores.get_param(session, "pvp_rt.challenge_timeout_sec", 120))
    expires = datetime.now(UTC) + timedelta(seconds=timeout)
    target.challenge_pending = {
        "from_id": str(character.id),
        "from_name": character.name,
        "expires_at": expires.isoformat(),
    }
    session.add(
        Timer(
            type="pvp_rt_challenge",
            character_id=target.id,
            payload={"target_id": str(target.id)},
            fires_at=expires,
        )
    )
    await stores.add_outbox(
        session,
        character_id=target.id,
        text=(
            f"⚔️ Капитан {character.name} вызывает вас на PvP-бой!\n"
            f"У вас {timeout} сек: «Принять» или «Отклонить»."
        ),
    )
    await session.flush()
    return f"⚔️ Вызов отправлен капитану {target.name}. Ждём ответа…"


async def _pending_challenge(session: AsyncSession, character: Character) -> dict[str, Any]:
    pending = dict(character.challenge_pending or {})
    if not pending:
        raise DomainError("no_challenge", "Нет входящего вызова.")
    expires = str(pending.get("expires_at", ""))
    try:
        exp = datetime.fromisoformat(expires)
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=UTC)
    except ValueError:
        exp = datetime.now(UTC)
    if exp < datetime.now(UTC):
        character.challenge_pending = None
        await session.flush()
        raise DomainError("challenge_expired", "Время вызова истекло.")
    return pending


async def challenge_accept(session: AsyncSession, character: Character) -> str:
    pending = await _pending_challenge(session, character)
    challenger = await session.get(Character, uuid.UUID(str(pending["from_id"])))
    character.challenge_pending = None
    await stores.cancel_timer(
        session, timer_type="pvp_rt_challenge",
        payload_id_key="target_id", payload_id=str(character.id),
    )
    if challenger is None:
        await session.flush()
        return "Вызвавший капитан не найден."
    online_sec = int(await stores.get_param(session, "pvp_rt.online_sec", 300))
    if not is_online(challenger, online_sec=online_sec):
        await session.flush()
        raise DomainError("offline", f"«{challenger.name}» вышел из сети.")
    await create_battle(session, challenger, character)
    await session.flush()
    return f"⚔ Вызов принят! Бой с {challenger.name} — соперник ходит первым."


async def challenge_decline(session: AsyncSession, character: Character) -> str:
    pending = await _pending_challenge(session, character)
    character.challenge_pending = None
    await stores.cancel_timer(
        session, timer_type="pvp_rt_challenge",
        payload_id_key="target_id", payload_id=str(character.id),
    )
    challenger = await session.get(Character, uuid.UUID(str(pending["from_id"])))
    if challenger is not None:
        await stores.add_outbox(
            session,
            character_id=challenger.id,
            text=f"🚫 Капитан {character.name} отклонил ваш вызов.",
        )
    await session.flush()
    return "🚫 Вызов отклонён."


async def challenge_timeout(session: AsyncSession, payload: dict[str, Any]) -> None:
    target = await session.get(Character, uuid.UUID(str(payload["target_id"])))
    if target is None or target.challenge_pending is None:
        return
    pending = dict(target.challenge_pending)
    target.challenge_pending = None
    challenger = await session.get(Character, uuid.UUID(str(pending.get("from_id", ""))))
    if challenger is not None:
        await stores.add_outbox(
            session,
            character_id=challenger.id,
            text=f"⌛ Капитан {target.name} не ответил на вызов.",
        )
    await session.flush()


# --- онлайн-перехват в экспедиции -----------------------------------------------


async def try_real_intercept(
    session: AsyncSession,
    attacker: Character,
    enemy_snapshot: dict[str, Any],
) -> PvpBattle | None:
    """Реальный бой вместо фантома, если защитник онлайн и свободен."""
    defender_id = str(enemy_snapshot.get("character_id", ""))
    if not defender_id:
        return None
    defender = await session.get(Character, uuid.UUID(defender_id))
    if defender is None or defender.id == attacker.id:
        return None
    online_sec = int(await stores.get_param(session, "pvp_rt.online_sec", 300))
    if not is_online(defender, online_sec=online_sec):
        return None
    try:
        return await create_battle(session, attacker, defender, source="intercept")
    except DomainError:
        return None  # соперник в бою/возвращается — остаёмся на фантом
