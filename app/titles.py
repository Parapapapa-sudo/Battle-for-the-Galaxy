"""Титулы-патроны (0085): WoW-стиль — выбранный титул отображается рядом с ником.

Титул покупается за Эоны (shop offer kind="title"), хранится в character_titles,
экипируется командой «титул код» (или снимается: «титул нет»). Отображается в
PvP-уведомлениях и событиях; в рейтингах — голый ник (не помещается).
"""

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.models_game import Character, CharacterTitle
from core.errors import DomainError

# патронские титулы (покупные, навсегда, по одному; косметика — без бонусов)
PATRON_TITLES: dict[str, str] = {
    "patron_orbits": "Повелитель Орбит",
    "patron_shadow": "Тень Галактики",
    "patron_heir": "Наследник Эонов",
    "patron_devourer": "Пожиратель Звёзд",
    "patron_voidlord": "Владыка Пустоты",
    "patron_waravatar": "Аватар Войны",
}

# игровые титулы (за войну и т.п.) — тоже можно экипировать
EXTRA_TITLES: dict[str, str] = {
    "war_veteran": "Ветеран войны",
    "war_hero": "Герой войны",
    "war_legend": "Легенда войны",
    "war_cycle_legend": "Легенда цикла",
    "first_blood": "Первая кровь",
}

TITLES: dict[str, str] = {**PATRON_TITLES, **EXTRA_TITLES}


async def owned_titles(session: AsyncSession, character: Character) -> dict[str, str]:
    rows = (
        await session.scalars(
            sa.select(CharacterTitle.title_code).where(
                CharacterTitle.character_id == character.id
            )
        )
    ).all()
    return {code: TITLES[code] for code in rows if code in TITLES}


async def grant(session: AsyncSession, character: Character, title_code: str) -> None:
    if title_code not in TITLES:
        raise DomainError("unknown_title", f"Неизвестный титул: {title_code}")
    exists = await session.scalar(
        sa.select(CharacterTitle.character_id).where(
            CharacterTitle.character_id == character.id,
            CharacterTitle.title_code == title_code,
        )
    )
    if exists is None:
        session.add(CharacterTitle(character_id=character.id, title_code=title_code))
        await session.flush()


async def equip(session: AsyncSession, character: Character, code: str | None) -> str:
    """Экипировать титул (None — снять). Возвращает человекочитаемый результат."""
    if code is None:
        character.active_title = None
        await session.flush()
        return "Титул снят — теперь просто " + character.name + "."
    owned = await owned_titles(session, character)
    if code not in owned:
        raise DomainError("title_not_owned", "Этот титул у вас не куплен.")
    character.active_title = code
    await session.flush()
    return f"Титул активирован: {display_name(character)}."


def display_name(character: Character) -> str:
    """Имя с титулом для PvP/событий (рейтинги — без титула, там узко)."""
    title = character.active_title
    if title and title in TITLES:
        return f"{TITLES[title]} {character.name}"
    return character.name


async def describe(session: AsyncSession, character: Character) -> str:
    owned = await owned_titles(session, character)
    lines = ["🎖 Титулы (отображаются в PvP и событиях, не в рейтингах):"]
    if not owned:
        lines.append("Пока нет. Патронские титулы — в магазине (раздел «Титулы»).")
    for code, name in owned.items():
        mark = " ✓" if character.active_title == code else ""
        lines.append(f"— «{code}» {name}{mark}")
    lines.append("Экипировать: «титул код». Снять: «титул нет».")
    return "\n".join(lines)
