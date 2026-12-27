"""Сюжетная ветка (0090): кнопка «Сюжет» в космопорте, прогресс с сохранением.

Глава = серия шагов (story_steps, редактируются в админке kind «story»).
Каждый шаг: текст + выборы (кнопки клавиатуры); выбор может дать награды
или начать бой — после боя сюжет продолжается автоматически. Между главами —
кулдаун (story.cooldown_sec). Шаги читаются из БД; встроенный набор ниже —
заглушка, если таблица пуста.
"""
import random
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import characters, economy, stores
from app.models_game import Character, StoryStep
from core.errors import DomainError

# Встроенная арка «След Сердца» (3 главы × 3 шага) — используется, если в БД
# нет опубликованных шагов; правится через админку (контент → «Сюжет»).
DEFAULT_STORY: list[dict[str, Any]] = [
    {
        "code": "story_1_1", "chapter": 1, "step": 1, "name": "Глава I. Сигнал",
        "description": "",
        "script": {
            "text": (
                "Первая глава вашей истории. На мёртвой частоте колонии Терек-4 "
                "повторяется сигнал бедствия — его источник молчал двадцать лет."
            ),
            "choices": [
                {"key": "1", "text": "Ответить на сигнал", "quant": 100},
                {"key": "2", "text": "Проигнорировать", "quant": 100},
            ],
        },
    },
    {
        "code": "story_1_2", "chapter": 1, "step": 2, "name": "Глава I. Засада",
        "description": "",
        "script": {
            "text": (
                "Координаты сигнала оказались ловушкой: скиттеры пиратов выходят "
                "из-за астероидов. Спасти колонию можно только через бой."
            ),
            "choices": [
                {"key": "1", "text": "Принять бой", "battle": "pirate_scout"},
                {"key": "2", "text": "Попытаться уйти", "battle": "pirate_raider"},
            ],
        },
    },
    {
        "code": "story_1_3", "chapter": 1, "step": 3, "name": "Глава I. Эхо",
        "description": "",
        "script": {
            "text": (
                "Пираты отбиты. В руинах колонии вы находите фрагмент карты — "
                "созвездие, которого нет ни в одном атласе. Кто-то очень хотел, "
                "чтобы эти координаты умерли вместе с колонией."
            ),
            "choices": [
                {"key": "1", "text": "Забрать фрагмент", "grants": [{"code": "microchips", "qty": 2}]},
            ],
        },
    },
    {
        "code": "story_2_1", "chapter": 2, "step": 1, "name": "Глава II. Купец",
        "description": "",
        "script": {
            "text": (
                "Торговец Тёмного картеля узнаёт метку на фрагменте и предлагает "
                "сделку: информация в обмен на «услугу»."
            ),
            "choices": [
                {"key": "1", "text": "Согласиться на сделку", "quant": 150},
                {"key": "2", "text": "Отказаться", "quant": 150},
            ],
        },
    },
    {
        "code": "story_2_2", "chapter": 2, "step": 2, "name": "Глава II. Долг",
        "description": "",
        "script": {
            "text": (
                "«Услуга» — прикрыть караван через спорный сектор. Конкордат "
                "объявил его закрытым, караван идёт вопреки."
            ),
            "choices": [
                {"key": "1", "text": "Сопровождать караван", "battle": "helion_dreadnought"},
            ],
        },
    },
    {
        "code": "story_2_3", "chapter": 2, "step": 3, "name": "Глава II. Расплата",
        "description": "",
        "script": {
            "text": (
                "Караван прошёл. Купец держит слово: фрагмент — часть звёздной "
                "карты древних, ведущей к «Сердцу Галактики»."
            ),
            "choices": [
                {"key": "1", "text": "Изучить карту", "grants": [{"code": "energy_crystal", "qty": 1}]},
            ],
        },
    },
    {
        "code": "story_3_1", "chapter": 3, "step": 1, "name": "Глава III. Синод",
        "description": "",
        "script": {
            "text": (
                "Синод Эонов находит вас первым. Их посланник предлагает обмен: "
                "карта взамен на молчание о том, что вы видели."
            ),
            "choices": [
                {"key": "1", "text": "Выслушать посланника", "quant": 200},
                {"key": "2", "text": "Отказать Синоду", "quant": 200},
            ],
        },
    },
    {
        "code": "story_3_2", "chapter": 3, "step": 2, "name": "Глава III. Испытание",
        "description": "",
        "script": {
            "text": (
                "Посланник ставит условие: древняя стража на пороге сектора "
                "проверит, достойны ли вы знать дальше."
            ),
            "choices": [
                {"key": "1", "text": "Пройти испытание", "battle": "veil_warden"},
            ],
        },
    },
    {
        "code": "story_3_3", "chapter": 3, "step": 3, "name": "Глава III. Завеса",
        "description": "",
        "script": {
            "text": (
                "Стража пала. Впереди — туманность, сквозь которую Синод двадцать "
                "лет не пускает никого. Ваша история только начинается: "
                "«Мы свяжемся с вами, капитан». (Продолжение — в следующем обновлении.)"
            ),
            "choices": [
                {"key": "1", "text": "Принять судьбу", "grants": [{"code": "psi_crystal", "qty": 1}]},
            ],
        },
    },
]


async def _steps(session: AsyncSession, chapter: int) -> list[Any]:
    rows = list(
        (
            await session.scalars(
                sa.select(StoryStep)
                .where(StoryStep.chapter == chapter, StoryStep.status == "published")
                .order_by(StoryStep.step)
            )
        ).all()
    )
    if rows:
        return rows
    return [s for s in DEFAULT_STORY if s["chapter"] == chapter]


def _script_of(step: Any) -> dict[str, Any]:
    return dict(step.script if isinstance(step, StoryStep) else step["script"])


def in_story(character: Character) -> bool:
    """Игрок внутри сюжетного состояния (клавиатура — только сюжет)."""
    return (character.story_state or {}).get("mode") == "story"


def awaiting_choice(character: Character) -> list[dict[str, Any]] | None:
    """Выборы текущего шага — только внутри сюжетного состояния.

    После «выход в космопорт» флаг awaiting сохраняется (прогресс шага), но
    кнопки выборов не показываются — иначе они «прилипают» к меню порта.
    """
    state = dict(character.story_state or {})
    if state.get("mode") == "story" and state.get("awaiting"):
        return list(state.get("choices") or [])
    return None


async def exit_story(session: AsyncSession, character: Character) -> str:
    """Выход в космопорт: прогресс шага сохранён, возврат — кнопкой «Сюжет»."""
    state = dict(character.story_state or {})
    state.pop("mode", None)
    character.story_state = state
    await session.flush()
    return "🏢 Вы вышли из сюжета. Прогресс сохранён — продолжите кнопкой «📖 Сюжет»."


async def progress(session: AsyncSession, character: Character) -> dict[str, Any]:
    chapter = int(character.story_chapter) or 1
    steps = await _steps(session, chapter)
    step_no = int((character.story_state or {}).get("step", 1))
    return {"chapter": chapter, "step": step_no, "total": len(steps)}


async def show(session: AsyncSession, character: Character) -> dict[str, Any]:
    """Текущий шаг: текст + выборы (или блокировка по кулдауну/бою)."""
    from app.battles import get_active_battle

    if await get_active_battle(session, character.id) is not None:
        raise DomainError("story_battle", "Сначала завершите начатый бой — сюжет подождёт.")
    state = dict(character.story_state or {})
    unlock_at = state.get("unlock_at")
    if unlock_at:
        left = (datetime.fromisoformat(str(unlock_at)) - datetime.now(UTC)).total_seconds()
        if left > 0:
            hours = int(left // 3600)
            raise DomainError(
                "story_cooldown",
                f"Следующая глава откроется через {hours} ч.",
            )
        character.story_state = {k: v for k, v in state.items() if k != "unlock_at"}
        await session.flush()
    progress_info = await progress(session, character)
    steps = await _steps(session, progress_info["chapter"])
    if not steps:
        return {"text": "Сюжетная арка завершена. Продолжение — в следующем обновлении.", "choices": []}
    step_row = steps[min(progress_info["step"], len(steps)) - 1]
    script = _script_of(step_row)
    choices = list(script.get("choices") or [])
    character.story_state = {
        **state, "awaiting": True, "choices": choices,
        "step": progress_info["step"], "mode": "story",
    }
    await session.flush()
    name = step_row.name if isinstance(step_row, StoryStep) else str(step_row.get("name", ""))
    code = step_row.code if isinstance(step_row, StoryStep) else str(step_row.get("code", ""))
    return {
        "text": str(script.get("text", "")), "choices": choices,
        "header": f"📖 {name} ({progress_info['step']}/{len(steps)})",
        "image": str(script.get("image") or code),
    }


async def choose(
    session: AsyncSession, character: Character, key: str, rng: random.Random
) -> str:
    """Выбор в сюжете: награды/бой; бой продолжит сюжет после завершения."""
    state = dict(character.story_state or {})
    if not state.get("awaiting"):
        raise DomainError("no_story_choice", "Нет активного выбора. Нажмите «📖 Сюжет».")
    choices = list(state.get("choices") or [])
    choice = next((c for c in choices if str(c.get("key")) == key), None)
    if choice is None:
        raise DomainError("bad_choice", f"Нет варианта «{key}».")
    lines: list[str] = []
    quant = int(choice.get("quant", 0) or 0)
    if quant:
        await economy.credit(session, character, economy.QUANT, quant, reason="story")
        lines.append(f"🪙 +{quant} квантов")
    for grant in choice.get("grants") or []:
        given = await characters.grant_items(
            session, character, code=str(grant["code"]), qty=int(grant.get("qty", 1)),
            allow_loss=True,
        )
        if given:
            name = await characters.item_name(session, str(grant["code"]))
            lines.append(f"📦 {given}× {name}")

    progress_info = await progress(session, character)
    steps = await _steps(session, progress_info["chapter"])
    is_last = progress_info["step"] >= len(steps)
    state = {k: v for k, v in state.items() if k not in ("awaiting", "choices")}

    battle_code = choice.get("battle")
    if battle_code:
        from app import battles

        character.story_state = {**state, "pending_battle": True}
        await session.flush()
        await battles.start_battle(session, character, enemy_code=str(battle_code))
        return "⚔ Сюжетный бой: " + str(battle_code) + "! После боя история продолжится."

    if is_last:
        await _finish_chapter(session, character, progress_info["chapter"], state)
        return "📖 Глава завершена! " + " ".join(lines)
    character.story_state = {**state, "step": progress_info["step"] + 1, "mode": "story"}
    await session.flush()
    return "➡ Шаг пройден. " + " ".join(lines)


async def on_battle_end(session: AsyncSession, character: Character) -> None:
    """Хук из боёв: сюжетный бой завершён — шаг засчитан, глава продолжается."""
    state = dict(character.story_state or {})
    if not state.get("pending_battle"):
        return
    state = {k: v for k, v in state.items() if k != "pending_battle"}
    progress_info = await progress(session, character)
    steps = await _steps(session, progress_info["chapter"])
    if progress_info["step"] >= len(steps):
        await _finish_chapter(session, character, progress_info["chapter"], state)
        return
    character.story_state = {**state, "step": progress_info["step"] + 1, "mode": "story"}
    await session.flush()
    await stores.add_outbox(
        session, character_id=character.id,
        text="📖 Сюжетный бой завершён — история продолжается.",
    )


async def _finish_chapter(
    session: AsyncSession, character: Character, chapter: int, state: dict[str, Any]
) -> None:
    cooldown = int(await stores.get_param(session, "story.cooldown_sec", 72000))
    from datetime import timedelta

    character.story_chapter = chapter + 1
    character.story_state = {
        **state, "step": 1,
        "unlock_at": (datetime.now(UTC) + timedelta(seconds=cooldown)).isoformat(),
    }
    quants = 200 + chapter * 100
    await economy.credit(session, character, economy.QUANT, quants, reason="story_chapter")
    await stores.add_outbox(
        session, character_id=character.id,
        text=f"📖 Глава {chapter} завершена! Награда: +{quants} квантов. Следующая глава — скоро.",
    )
    await session.flush()
