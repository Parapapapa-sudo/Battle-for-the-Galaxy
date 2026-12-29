"""PvE-двойники в очереди арены (ТЗ заказчика).

Если живой соперник в очереди арены не нашёлся за arena.bot_wait_sec секунд,
таймер arena_bot_match вместо бесконечного ожидания стартует бой с капитаном-
«двойником»: PvE-ботом со статами от боевого потенциала игрока. Бой идёт как
обычный пошаговый PvE в чате; рейтинг PvP двигается как на арене, награда —
только кванты (без Эонов, трофеев и рейтинговых титулов).
"""
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import battles, economy, pvpreal, stores
from app.models import Timer
from app.models_game import Battle, Character, EnemyTemplate, Faction

REARM_SEC = 30  # перенос очереди, если у игрока уже идёт бой


def _schedule_match(session: AsyncSession, character: Character, *, wait_sec: int) -> Timer:
    timer = Timer(
        type="arena_bot_match",
        character_id=character.id,
        payload={"character_id": str(character.id)},
        fires_at=datetime.now(UTC) + timedelta(seconds=wait_sec),
    )
    session.add(timer)
    return timer


async def cancel_match_timers(session: AsyncSession, character_id: uuid.UUID) -> None:
    """Отмена pending-таймеров подбора двойника (выход из очереди)."""
    await session.execute(
        sa.update(Timer)
        .where(
            Timer.type == "arena_bot_match",
            Timer.character_id == character_id,
            Timer.status == "pending",
        )
        .values(status="cancelled")
    )


async def match_or_rearm(session: AsyncSession, character_id: uuid.UUID) -> None:
    """Таймер ожидания истёк: старт боя с двойником или перенос очереди."""
    character = await session.get(Character, character_id)
    if character is None or character.arena_queued_at is None:
        return  # игрок вышел из очереди или бой уже начался
    if (
        await battles.get_active_battle(session, character_id) is not None
        or await pvpreal.active_battle_for(session, character_id) is not None
    ):
        _schedule_match(session, character, wait_sec=REARM_SEC)
        await session.flush()
        return
    character.arena_queued_at = None
    template = await _ensure_template(session, character)
    battle = await battles.start_battle(
        session, character, enemy_code=template.code, scale_to_player=False, boss=False
    )
    battle.state = {**battle.state, "arena_bot": True}
    await session.flush()
    await stores.add_outbox(
        session,
        character_id=character.id,
        text=(
            f"⚔ Живого соперника не нашлось — вас встречает «{template.name}». "
            "Бой начался — ход ваш!"
        ),
    )
    await session.flush()


async def _ensure_template(session: AsyncSession, character: Character) -> EnemyTemplate:
    """Шаблон-двойник под игрока: статы от его боевого потенциала; обновляется."""
    from app.modules import effective_combat_stats, effective_max_hull

    code = f"arena_bot_{character.id.hex}"
    template = await session.scalar(
        sa.select(EnemyTemplate).where(EnemyTemplate.code == code)
    )
    factor = float(await stores.get_param(session, "arena.bot_stat_factor", 0.95))
    stats = await effective_combat_stats(session, character)
    max_hull = await effective_max_hull(session, character)
    new_stats: dict[str, Any] = {
        # HP ≈ макс. прочность игрока × factor, мощь ≈ мощь игрока × factor,
        # чтобы бой был реальным и решаемым (ТЗ); подгонка по потенциалу в
        # start_battle отключена (scale_to_player=False), допустим только
        # адаптивный множитель
        "hull": max(1, round(max_hull * factor)),
        "damage": max(1, round(stats["might"] * factor)),
        "xp": 0,
        "accuracy": int(stats["accuracy"]),
        "evasion": int(stats["evasion"]),
        "crit_chance": int(stats["crit_chance_pct"]),
        "crit_damage": int(stats["crit_damage_pct"]),
    }
    name = await _double_name(session, character)
    if template is None:
        template = EnemyTemplate(
            code=code,
            category="elite",
            name=name,
            stats=new_stats,
            faction_id=await _other_faction_id(session, character),
            status="published",
        )
        session.add(template)
    else:
        template.name = name
        template.stats = new_stats
    await session.flush()
    return template


async def _double_name(session: AsyncSession, character: Character) -> str:
    """Имя двойника: капитан с ближайшим PvP-рейтингом, иначе «Эхо арены»."""
    others = (
        await session.scalars(
            sa.select(Character).where(
                Character.id != character.id, Character.status == "active"
            )
        )
    ).all()
    if not others:
        return "Эхо арены"
    nearest = min(
        others, key=lambda c: (abs(c.pvp_rating - character.pvp_rating), c.pvp_wins)
    )
    return f"Двойник капитана «{nearest.name}»"


async def _other_faction_id(
    session: AsyncSession, character: Character
) -> uuid.UUID | None:
    """Фракция двойника — чужая (если есть): свою основную не встречаем."""
    if character.faction_id is None:
        return None
    return await session.scalar(
        sa.select(Faction.id).where(Faction.id != character.faction_id).limit(1)
    )


async def on_battle_finish(
    session: AsyncSession, character: Character, battle: Battle, *, won: bool
) -> None:
    """Итог боя с двойником: движение PvP-рейтинга и кванты (ТЗ)."""
    if not battle.state.get("arena_bot"):
        return
    if won:
        win_k = int(await stores.get_param(session, "arena.bot_rating_win", 15))
        character.pvp_wins += 1
        character.pvp_rating += win_k
        quant = int(await stores.get_param(session, "arena.bot_win_quant", 60))
        await economy.credit(
            session, character, economy.QUANT, quant,
            reason="arena_bot_win", ref_id=str(battle.id),
        )
        rating_line = (
            f"🏟 Арена (двойник): рейтинг +{win_k} → {character.pvp_rating}. "
            f"+{quant} квантов."
        )
        notice = (
            f"🏆 Двойник арены повержен! Рейтинг +{win_k} "
            f"(сейчас {character.pvp_rating}). +{quant} квантов."
        )
    else:
        loss_k = int(await stores.get_param(session, "arena.bot_rating_loss", 8))
        character.pvp_losses += 1
        character.pvp_rating = max(0, character.pvp_rating - loss_k)
        rating_line = f"🏟 Арена (двойник): рейтинг −{loss_k} → {character.pvp_rating}."
        notice = (
            f"💀 Двойник арены оказался сильнее. Рейтинг −{loss_k} "
            f"(сейчас {character.pvp_rating})."
        )
    outcome = str(battle.state.get("outcome_message") or "")
    outcome = f"{outcome}\n\n{rating_line}" if outcome else rating_line
    battle.state = {**battle.state, "outcome_message": outcome}
    await stores.add_outbox(session, character_id=character.id, text=notice)
    await session.flush()
