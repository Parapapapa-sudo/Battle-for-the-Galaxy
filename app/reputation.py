"""Репутация игрока у фракций: стадии, начисление, списки.

Стадии (пороги — config_params):
- ниже reputation.hatred_below (-10000) — Ненависть
- до 0 — Враждебность
- до reputation.friendly_from (10000) — Нейтралитет
- до reputation.exalted_from (50000) — Дружелюбие
- выше — Превознесение
Источники изменений: убийства врагов (enemy_templates.reputation),
исходы событий (outcome.reputation), вступление во фракцию (штраф остальным main).
"""
import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import stores
from app.locale import t
from app.models_game import Character, Faction, Reputation


async def stage_label(session: AsyncSession, value: int, lang: str = "ru") -> str:
    """Стадия отношений по значению репутации (пороги настраиваются конфигом)."""
    hatred_below = int(await stores.get_param(session, "reputation.hatred_below", -10000))
    friendly_from = int(await stores.get_param(session, "reputation.friendly_from", 10000))
    exalted_from = int(await stores.get_param(session, "reputation.exalted_from", 50000))
    if value < hatred_below:
        return t("rep_hatred", lang)
    if value < 0:
        return t("rep_hostile", lang)
    if value < friendly_from:
        return t("rep_neutral", lang)
    if value < exalted_from:
        return t("rep_friendly", lang)
    return t("rep_exalted", lang)


async def grant(
    session: AsyncSession,
    character: Character,
    faction_code: str,
    delta: int,
) -> tuple[str, int] | None:
    """Изменить репутацию с фракцией (строка создаётся при первом изменении).

    Возвращает (название фракции, новое значение) или None — фракции нет.
    """
    if delta == 0:
        return None
    faction = await session.scalar(sa.select(Faction).where(Faction.code == faction_code))
    if faction is None:
        return None
    row = await session.get(Reputation, (character.id, faction.id))
    if row is None:
        row = Reputation(character_id=character.id, faction_id=faction.id, value=0, is_active=True)
        session.add(row)
    row.value += delta
    # трансляция в отношения основных фракций (основа войны фракций, ТЗ):
    # дельта личной репутации двигает отношения «своя фракция ↔ фракция цели»
    own = await session.get(Faction, character.faction_id)
    if (
        own is not None
        and own.kind == "main"
        and faction.kind == "main"
        and own.id != faction.id
    ):
        await adjust_relation(session, own.id, faction.id, delta)
    # копилка «основная фракция ↔ нейтральная» (0092): босс по наихудшей паре
    if own is not None and own.kind == "main" and faction.kind == "neutral":
        from app.models_game import FactionNeutralRelation

        pool = await session.get(FactionNeutralRelation, (own.id, faction.id))
        if pool is None:
            pool = FactionNeutralRelation(
                faction_id=own.id, neutral_id=faction.id, value=0
            )
            session.add(pool)
        pool.value = int(pool.value) + int(delta)
    await session.flush()
    return faction.name, row.value


async def apply_deltas(
    session: AsyncSession,
    character: Character,
    deltas: dict[str, Any],
    lang: str = "ru",
) -> list[str]:
    """Применить пачку изменений {код_фракции: дельта}; вернуть строки для сообщения."""
    lines: list[str] = []
    for code, delta in deltas.items():
        result = await grant(session, character, str(code), int(delta))
        if result is None:
            continue
        name, value = result
        lines.append(
            t("effect_rep", lang, delta=int(delta), faction=name)
            + " "
            + t("rep_stage_suffix", lang, stage=await stage_label(session, value, lang))
        )
    return lines


async def list_reputations(
    session: AsyncSession, character: Character
) -> list[dict[str, Any]]:
    """Все репутации игрока: фракция, вид, значение, стадия (по убыванию значения)."""
    rows = (
        await session.execute(
            sa.select(Faction.name, Faction.kind, Reputation.value)
            .join(Reputation, Reputation.faction_id == Faction.id)
            .where(Reputation.character_id == character.id)
            .order_by(Reputation.value.desc())
        )
    ).all()
    return [
        {
            "faction": name,
            "kind": kind,
            "value": value,
            "stage": await stage_label(session, value, character.lang),
        }
        for name, kind, value in rows
    ]


async def describe_reputations(session: AsyncSession, character: Character) -> str:
    """Блок репутации для профиля: «Фракция: +N (стадия)» по строкам."""
    rows = await list_reputations(session, character)
    if not rows:
        return ""
    return "\n".join(
        t("rep_line", character.lang, faction=r["faction"], value=r["value"], stage=r["stage"])
        for r in rows
    )


async def setup_faction_reputations(
    session: AsyncSession, character: Character, faction: Faction
) -> None:
    """Стартовая репутация при вступлении: своя — start_value, остальные MAIN — штраф.

    Нейтральные фракции стартуют с нуля (строки не создаём). Повторное вступление
    (смена фракции) не затирает заработанное: штраф применяется только к новым строкам.
    """
    start = int(await stores.get_param(session, "reputation.start_value", 0))
    penalty = int(await stores.get_param(session, "faction.join_penalty", -1000))
    session.add(
        Reputation(
            character_id=character.id, faction_id=faction.id, value=start, is_active=True
        )
    )
    other_mains = (
        await session.scalars(
            sa.select(Faction).where(Faction.kind == "main", Faction.id != faction.id)
        )
    ).all()
    for other in other_mains:
        session.add(
            Reputation(
                character_id=character.id, faction_id=other.id, value=penalty, is_active=True
            )
        )
    await session.flush()


# --- веса встреч (враги/PvP) ----------------------------------------------------


def hostility_weight(value: int, scale: int = 10000) -> float:
    """Вес встречи по репутации: враги с отрицательной репутацией — чаще,
    с положительной — реже. 0 → 1.0; −10000 → 2.0; +10000 → 0.5."""
    if value >= 0:
        return scale / (scale + value)
    return 1 + (-value) / scale


async def pick_enemy_by_reputation(
    session: AsyncSession,
    character: Character,
    enemy_codes: list[str],
    rng: Any,
    base_weights: list[float] | None = None,
) -> str | None:
    """Взвешенный выбор противника из пула по репутации игрока с фракциями врагов
    (та же формула — основа будущего PvP-подбора по фракциям).

    Противника своей фракции встретить нельзя (ТЗ) — такие коды исключаются.
    base_weights — веса тиров (normal/dangerous/elite/boss), домножаются на
    вес враждебности; порядок соответствует enemy_codes."""
    from app.models_game import EnemyTemplate

    if not enemy_codes:
        return None
    base = (
        {code: float(w) for code, w in zip(enemy_codes, base_weights, strict=True)}
        if base_weights
        else {}
    )
    scale = int(await stores.get_param(session, "reputation.weight_scale", 10000))
    rows = (
        await session.execute(
            sa.select(EnemyTemplate.code, Faction.code, EnemyTemplate.faction_id)
            .outerjoin(Faction, Faction.id == EnemyTemplate.faction_id)
            .where(EnemyTemplate.code.in_(enemy_codes))
        )
    ).all()
    rows = [r for r in rows if r[2] is None or r[2] != character.faction_id]
    if not rows:
        return None
    weights: list[float] = []
    for enemy_code, faction_code, _faction_id in rows:
        rep = 0
        if faction_code:
            faction = await session.scalar(
                sa.select(Faction).where(Faction.code == faction_code)
            )
            if faction is not None:
                row = await session.get(Reputation, (character.id, faction.id))
                rep = row.value if row else 0
        weights.append(hostility_weight(rep, scale) * base.get(str(enemy_code), 1.0))
    codes = [r[0] for r in rows]
    return str(rng.choices(codes, weights=weights, k=1)[0])


# --- отношения между основными фракциями -----------------------------------------


async def _relation_row(
    session: AsyncSession, a_id: uuid.UUID, b_id: uuid.UUID
) -> Any:
    from app.models_game import FactionRelation

    lo, hi = (a_id, b_id) if str(a_id) < str(b_id) else (b_id, a_id)
    row = await session.scalar(
        sa.select(FactionRelation).where(
            FactionRelation.faction_a_id == lo, FactionRelation.faction_b_id == hi
        )
    )
    if row is None:
        row = FactionRelation(faction_a_id=lo, faction_b_id=hi, value=0)
        session.add(row)
        await session.flush()
    return row


async def adjust_relation(
    session: AsyncSession, a_id: uuid.UUID, b_id: uuid.UUID, delta: int
) -> int:
    """Изменить отношения пары основных фракций; возвращает новое значение."""
    row = await _relation_row(session, a_id, b_id)
    row.value += delta
    await session.flush()
    return int(row.value)


async def relation_value(session: AsyncSession, a_id: uuid.UUID, b_id: uuid.UUID) -> int:
    row = await _relation_row(session, a_id, b_id)
    return int(row.value)


async def relation_stage_label(session: AsyncSession, value: int, lang: str = "ru") -> str:
    """Стадия межфракционных отношений (пороги — config relation.*)."""
    trade = int(await stores.get_param(session, "relation.trade_from", 1_000_000))
    partnership = int(await stores.get_param(session, "relation.partnership_from", 100_000_000))
    trust = int(await stores.get_param(session, "relation.trust_from", 1_000_000_000))
    alliance = int(await stores.get_param(session, "relation.alliance_from", 5_000_000_000))
    feud = int(await stores.get_param(session, "relation.feud_below", -100_000_000))
    war = int(await stores.get_param(session, "relation.war_below", -5_000_000_000))
    if value < war:
        return t("rel_war", lang)
    if value < feud:
        return t("rel_feud", lang)
    if value < 0:
        return t("rel_dislike", lang)
    if value < trade:
        return t("rel_neutral", lang)
    if value < partnership:
        return t("rel_trade", lang)
    if value < trust:
        return t("rel_partnership", lang)
    if value < alliance:
        return t("rel_trust", lang)
    return t("rel_alliance", lang)
