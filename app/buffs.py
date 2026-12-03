"""Временные боевые бонусы из расходников (ТЗ).

Правило слотов: одновременно действует 1 атакующий (мощь/крит/точность) и
1 защитный (прочность/уклонение) эффект; применение нового эффекта той же
группы ЗАМЕНЯЕТ старый. Хранение — character_effects (шаблон combat_boost),
поэтому бонусы автоматически попадают в effective_combat_stats.
"""
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.models_game import Character, CharacterEffect, EffectTemplate
from core.errors import DomainError

EFFECT_CODE = "combat_boost"

# подписи характеристик для сообщений и мини-аппа
STAT_LABELS = {
    "might": "Мощь",
    "crit_chance_pct": "Шанс крита",
    "crit_damage_pct": "Урон крита",
    "accuracy": "Точность",
    "evasion": "Уклонение",
    "hull_bonus": "Прочность",
}
GROUP_LABELS = {"attack": "атакующий", "defense": "защитный"}


async def _template(session: AsyncSession) -> EffectTemplate:
    template = await session.scalar(
        sa.select(EffectTemplate).where(EffectTemplate.code == EFFECT_CODE)
    )
    if template is None:  # миграция 0048 обязана создать шаблон
        raise DomainError("content_error", "Шаблон эффекта combat_boost не найден.")
    return template


async def _active_effects(session: AsyncSession, character: Character) -> list[CharacterEffect]:
    now = datetime.now(UTC)
    return list(
        (
            await session.scalars(
                sa.select(CharacterEffect)
                .join(EffectTemplate, CharacterEffect.effect_template_id == EffectTemplate.id)
                .where(
                    CharacterEffect.character_id == character.id,
                    EffectTemplate.code == EFFECT_CODE,
                    sa.or_(
                        CharacterEffect.expires_at.is_(None),
                        CharacterEffect.expires_at > now,
                    ),
                )
            )
        ).all()
    )


async def apply_buff(
    session: AsyncSession, character: Character, buff: dict[str, Any]
) -> tuple[str, bool]:
    """Применить бонус из params.buff предмета. Возвращает (группа, был_заменён)."""
    stat = str(buff["stat"])
    if stat not in STAT_LABELS:
        raise DomainError("bad_buff", f"Неизвестная характеристика баффа: {stat}")
    group = str(buff.get("group", "attack"))
    value = int(buff["value"])
    duration = int(buff.get("duration_sec", 3600))
    template = await _template(session)

    replaced = False
    for effect in await _active_effects(session, character):
        if str((effect.params or {}).get("group")) == group:
            await session.delete(effect)  # новый эффект группы заменяет старый (ТЗ)
            replaced = True
    session.add(
        CharacterEffect(
            character_id=character.id,
            effect_template_id=template.id,
            source_type="consumable",
            params={"stat": stat, "value": value, "group": group},
            expires_at=datetime.now(UTC) + timedelta(seconds=duration),
        )
    )
    await session.flush()
    return group, replaced


async def buff_stats(session: AsyncSession, character: Character) -> dict[str, int]:
    """Сумма активных временных бонусов по характеристикам."""
    totals: dict[str, int] = {}
    for effect in await _active_effects(session, character):
        stat = str((effect.params or {}).get("stat", ""))
        if stat in STAT_LABELS:
            totals[stat] = totals.get(stat, 0) + int((effect.params or {}).get("value", 0))
    return totals


async def active_buffs(session: AsyncSession, character: Character) -> list[dict[str, Any]]:
    """Список активных эффектов для UI (мини-апп)."""
    out = []
    for effect in await _active_effects(session, character):
        params = effect.params or {}
        out.append(
            {
                "stat": str(params.get("stat", "")),
                "label": STAT_LABELS.get(str(params.get("stat", "")), str(params.get("stat", ""))),
                "value": int(params.get("value", 0)),
                "group": str(params.get("group", "attack")),
                "group_label": GROUP_LABELS.get(str(params.get("group", "attack")), ""),
                "expires_at": effect.expires_at.isoformat() if effect.expires_at else None,
            }
        )
    return out
