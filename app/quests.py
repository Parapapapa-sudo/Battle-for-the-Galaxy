"""Этап 8: задания (обучение/сюжет) и фракционные события.

ТЗ-критерии:
- первое сюжетное задание обязательно; обучение через цепочку заданий и события первой экспедиции;
- фракционные события: общие цели + индивидуальный вклад; запуск по расписанию или вручную;
- награды начисляются атомарно с завершением.
"""
import uuid
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import characters, economy, stores
from app.models import Timer
from app.models_game import (
    Character,
    CharacterQuest,
    Faction,
    FactionEvent,
    FactionEventParticipant,
    QuestTemplate,
)
from core.errors import DomainError

# --- цепочка заданий ---------------------------------------------------------------


async def activate_first_quests(
    session: AsyncSession, character: Character
) -> QuestTemplate | None:
    """Обучение: первое задание цепочки сразу АКТИВИРУЕТСЯ и отслеживается.

    Игрок не должен догадываться, что задание нужно принять: новый капитан
    выходит в первый вылет с уже принятым обучающим заданием.
    """
    quest = await session.scalar(
        sa.select(QuestTemplate)
        .where(
            QuestTemplate.status == "published",
            QuestTemplate.chain_order == 1,
            sa.or_(
                QuestTemplate.faction_id.is_(None),
                QuestTemplate.faction_id == character.faction_id,
            ),
        )
        .order_by(QuestTemplate.faction_id.is_(None))  # фракционное предпочтительнее
        .limit(1)
    )
    if quest is None:
        return None
    existing = await session.scalar(
        sa.select(CharacterQuest).where(
            CharacterQuest.character_id == character.id,
            CharacterQuest.quest_id == quest.id,
        )
    )
    if existing is None:
        session.add(
            CharacterQuest(character_id=character.id, quest_id=quest.id, status="active")
        )
    if character.tracked_quest is None:
        character.tracked_quest = quest.code
    await session.flush()
    return quest


async def active_quests(session: AsyncSession, character: Character) -> list[tuple[CharacterQuest, QuestTemplate]]:
    rows = (
        await session.execute(
            sa.select(CharacterQuest, QuestTemplate)
            .join(QuestTemplate, QuestTemplate.id == CharacterQuest.quest_id)
            .where(CharacterQuest.character_id == character.id, CharacterQuest.status == "active")
            .order_by(QuestTemplate.chain_order)
        )
    ).all()
    return [(cq, qt) for cq, qt in rows]


async def available_quests(
    session: AsyncSession, character: Character
) -> list[tuple[CharacterQuest, QuestTemplate]]:
    """Предложенные задания, ожидающие принятия игроком."""
    rows = (
        await session.execute(
            sa.select(CharacterQuest, QuestTemplate)
            .join(QuestTemplate, QuestTemplate.id == CharacterQuest.quest_id)
            .where(
                CharacterQuest.character_id == character.id,
                CharacterQuest.status == "available",
            )
            .order_by(QuestTemplate.chain_order)
        )
    ).all()
    return [(cq, qt) for cq, qt in rows]


def quest_progress_line(quest_state: CharacterQuest, quest: QuestTemplate, lang: str) -> str:
    """Строка прогресса с русскими названиями целей (для чата и списка заданий)."""
    from app.locale import t

    parts = []
    for idx, objective in enumerate(quest.objectives):
        need = int(objective.get("count", 1))
        have = min(int(quest_state.progress.get(str(idx), 0)), need)
        otype = str(objective.get("type"))
        if objective.get("faction"):
            label = t(
                "obj_faction_kills", lang,
                faction=t(f"faction_{objective['faction']}", lang),
            )
        else:
            label = t(f"obj_{otype}", lang)
        if label == f"obj_{otype}":  # неизвестный тип — код как есть
            label = otype
        parts.append(f"{label}: {have}/{need}")
    return ", ".join(parts)


async def quest_rewards_text(session: AsyncSession, rewards: dict[str, Any]) -> str:
    """Человекочитаемая строка наград задания (кванты, ядра, предметы, репутация)."""
    parts: list[str] = []
    if rewards.get("quant"):
        parts.append(f"{rewards['quant']} 🪙")
    if rewards.get("xp"):
        parts.append(f"{rewards['xp']} 🔧 ядер")
    for grant in rewards.get("items", []):
        name = await characters.item_name(session, str(grant["code"]))
        parts.append(f"{name} ×{grant['qty']}")
    rep_map = rewards.get("reputation") or {}
    if rep_map:
        names: dict[str, str] = {}
        codes = list(rep_map)
        rows = await session.execute(sa.select(Faction.code, Faction.name).where(Faction.code.in_(codes)))
        for fcode, fname in rows.all():
            names[str(fcode)] = str(fname)
        rep_bits = [f"{names.get(c, c)} {int(v):+d}" for c, v in rep_map.items()]
        parts.append("репутация " + ", ".join(rep_bits))
    return "🎁 Награда: " + ", ".join(parts) if parts else ""


async def accept_quest(session: AsyncSession, character: Character, code: str) -> QuestTemplate:
    """Принятие доступного задания: available → active; оно же становится отслеживаемым."""
    row = (
        await session.execute(
            sa.select(CharacterQuest, QuestTemplate)
            .join(QuestTemplate, QuestTemplate.id == CharacterQuest.quest_id)
            .where(
                CharacterQuest.character_id == character.id,
                CharacterQuest.status == "available",
                QuestTemplate.code == code,
            )
        )
    ).first()
    if row is None:
        raise DomainError("no_quest", f"Задание «{code}» недоступно для принятия.")
    quest_state, quest = row
    quest_state.status = "active"
    character.tracked_quest = quest.code
    # Подсказка «примите следующее задание» больше не нужна — кнопка нажата.
    state = dict(character.tutorial_state or {})
    if state.pop("quest_accept_next", None) is not None:
        character.tutorial_state = state
    await session.flush()
    return quest


async def accept_faction_quest_offer(
    session: AsyncSession, character: Character, code: str
) -> str | None:
    """Принятие фракционного квеста из предложения-посланника (событие экспедиции).

    Возвращает строку для эффектов события или None (уже взят/не найден).
    """
    from app.locale import t

    quest = await session.scalar(
        sa.select(QuestTemplate).where(
            QuestTemplate.code == code, QuestTemplate.kind == "faction"
        )
    )
    if quest is None:
        return None
    existing = await session.scalar(
        sa.select(CharacterQuest).where(
            CharacterQuest.character_id == character.id,
            CharacterQuest.quest_id == quest.id,
        )
    )
    if existing is not None:
        return None  # уже взят или завершён — повторно не предлагаем
    session.add(
        CharacterQuest(character_id=character.id, quest_id=quest.id, status="active")
    )
    character.tracked_quest = quest.code
    await session.flush()
    return t("faction_quest_accepted", character.lang, name=quest.name)


async def track_quest(session: AsyncSession, character: Character, code: str) -> QuestTemplate:
    """Сменить отслеживаемое задание (должно быть активным)."""
    quest = await session.scalar(
        sa.select(QuestTemplate)
        .join(CharacterQuest, CharacterQuest.quest_id == QuestTemplate.id)
        .where(
            CharacterQuest.character_id == character.id,
            CharacterQuest.status == "active",
            QuestTemplate.code == code,
        )
    )
    if quest is None:
        raise DomainError("no_quest", f"Активное задание «{code}» не найдено.")
    character.tracked_quest = quest.code
    await session.flush()
    return quest


async def track(session: AsyncSession, character: Character, event_type: str, data: dict[str, Any] | None = None) -> None:
    """Единая точка прогресса: задания + фракционные события.

    Вызывается из экспедиций/боёв/крафта в той же транзакции (ленивый импорт в местах вызова).
    """
    data = data or {}
    for quest_state, quest in await active_quests(session, character):
        changed = False
        for idx, objective in enumerate(quest.objectives):
            if objective.get("type") != event_type:
                continue
            if objective.get("code") and objective.get("code") != data.get("code"):
                continue
            # цель «победы над фракцией X» — засчитываются только враги этой фракции
            if objective.get("faction") and objective.get("faction") != data.get("faction"):
                continue
            key = str(idx)
            quest_state.progress[key] = int(quest_state.progress.get(key, 0)) + 1
            changed = True
        if changed and _quest_complete(quest_state, quest):
            await _complete_quest(session, character, quest_state, quest)
        elif changed and character.tracked_quest == quest.code:
            # отслеживание: прогресс приходит в чат при каждом изменении
            from app.locale import t

            await stores.add_outbox(
                session,
                character_id=character.id,
                text=t(
                    "quest_progress",
                    character.lang,
                    name=quest.name,
                    progress=quest_progress_line(quest_state, quest, character.lang),
                ),
            )

    await _track_faction_event(session, character, event_type)

    # ежедневные задания и достижения (ТЗ) — на тех же событиях
    from app import achievements, dailies

    await dailies.track_event(session, character, event_type, data)
    from app import weekly_goals

    await weekly_goals.track_event(session, character, event_type, data)
    await achievements.check(session, character, event_type)


def _quest_complete(quest_state: CharacterQuest, quest: QuestTemplate) -> bool:
    for idx, objective in enumerate(quest.objectives):
        need = int(objective.get("count", 1))
        if int(quest_state.progress.get(str(idx), 0)) < need:
            return False
    return True


async def _complete_quest(
    session: AsyncSession,
    character: Character,
    quest_state: CharacterQuest,
    quest: QuestTemplate,
) -> None:
    from app.locale import t

    quest_state.status = "completed"
    quest_state.completed_at = datetime.now(UTC)
    if character.tracked_quest == quest.code:
        character.tracked_quest = None  # отслеживание завершённого снимается

    rewards = quest.rewards or {}
    for grant in rewards.get("items", []):
        await characters.grant_items(
            session, character, code=str(grant["code"]), qty=int(grant["qty"]), allow_loss=True
        )
    if rewards.get("quant"):
        await economy.credit(
            session, character, economy.QUANT, int(rewards["quant"]), reason="quest_reward"
        )
    if rewards.get("xp"):
        # «опыт» заданий — модульные ядра (прокачка модулей, ТЗ заказчика)
        await characters.grant_items(
            session, character, code="module_core", qty=int(rewards["xp"]), allow_loss=True
        )

    # репутация: из наград задания (фракционные квесты) + цепочки улучшают
    # репутацию со СВОЕЙ фракцией (ТЗ)
    from app import reputation as reputation_app

    rep_lines: list[str] = []
    if rewards.get("reputation"):
        rep_lines.extend(
            await reputation_app.apply_deltas(
                session, character, rewards["reputation"], character.lang
            )
        )
    if quest.kind in ("tutorial", "story"):
        own = await session.get(Faction, character.faction_id)
        if own is not None:
            own_rep = int(await stores.get_param(session, "quests.own_faction_rep", 250))
            rep_lines.extend(
                await reputation_app.apply_deltas(
                    session, character, {own.code: own_rep}, character.lang
                )
            )
    text = t("quest_completed", character.lang, name=quest.name)
    reward_line = await quest_rewards_text(session, rewards)
    if reward_line:
        text += "\n" + reward_line
    if rep_lines:
        text += "\n" + "\n".join(rep_lines)
    await stores.add_outbox(session, character_id=character.id, text=text)

    # достижение «Ветеран кампании» и т.п. — по числу завершённых (ТЗ)
    from app import achievements

    await achievements.check(session, character, "quest_completed")

    # следующее в цепочке — становится ДОСТУПНЫМ (ждёт принятия); только у цепочек
    nxt = None
    if quest.kind in ("tutorial", "story"):
        nxt = await session.scalar(
            sa.select(QuestTemplate).where(
                QuestTemplate.status == "published",
                QuestTemplate.kind.in_(("tutorial", "story")),
                QuestTemplate.chain_order == quest.chain_order + 1,
                sa.or_(
                    QuestTemplate.faction_id.is_(None),
                    QuestTemplate.faction_id == character.faction_id,
                ),
            )
        )
    if nxt is not None:
        existing = await session.scalar(
            sa.select(CharacterQuest).where(
                CharacterQuest.character_id == character.id, CharacterQuest.quest_id == nxt.id
            )
        )
        if existing is None:
            session.add(
                CharacterQuest(character_id=character.id, quest_id=nxt.id, status="available")
            )
            # Кнопка «Принять» видна сразу после возвращения в космопорт, даже
            # если игрок ни разу не открывал список заданий.
            state = dict(character.tutorial_state or {})
            state["quest_accept_next"] = nxt.code
            character.tutorial_state = state
            await stores.add_outbox(
                session,
                character_id=character.id,
                text=t(
                    "quest_new_available",
                    character.lang,
                    name=nxt.name,
                    description=nxt.description,
                ),
            )
    await session.flush()


async def describe_quests(session: AsyncSession, character: Character) -> str:
    rows = await active_quests(session, character)
    if not rows:
        return "Активных заданий нет."
    lines = ["Задания:"]
    for state, quest in rows:
        parts = []
        for idx, objective in enumerate(quest.objectives):
            need = int(objective.get("count", 1))
            have = min(int(state.progress.get(str(idx), 0)), need)
            parts.append(f"{objective.get('type')} {have}/{need}")
        lines.append(f"— {quest.name}: {', '.join(parts)}")
    return "\n".join(lines)


# --- фракционные события ------------------------------------------------------------


async def _track_faction_event(session: AsyncSession, character: Character, event_type: str) -> None:
    events = (
        await session.scalars(
            sa.select(FactionEvent).where(
                FactionEvent.status == "active",
                FactionEvent.starts_at <= datetime.now(UTC),
                FactionEvent.ends_at > datetime.now(UTC),
            )
        )
    ).all()
    for event in events:
        goal = (event.config or {}).get("goal", {})
        if goal.get("type") != event_type:
            continue
        participant = await session.get(
            FactionEventParticipant, (event.id, character.id)
        )
        if participant is None:
            participant = FactionEventParticipant(event_id=event.id, character_id=character.id)
            session.add(participant)
            await session.flush()
        participant.contribution += 1
        await _maybe_finish_faction_event(session, event)


async def _maybe_finish_faction_event(session: AsyncSession, event: FactionEvent) -> None:
    goal_count = int((event.config or {}).get("goal", {}).get("count", 0))
    if goal_count <= 0:
        return
    total = int(
        await session.scalar(
            sa.select(sa.func.coalesce(sa.func.sum(FactionEventParticipant.contribution), 0)).where(
                FactionEventParticipant.event_id == event.id
            )
        )
        or 0
    )
    if total >= goal_count:
        await finish_faction_event(session, event)


async def schedule_faction_event(
    session: AsyncSession,
    *,
    name: str,
    config: dict[str, Any],
    starts_at: datetime,
    ends_at: datetime,
    created_by: str = "system",
) -> FactionEvent:
    """Запуск по расписанию (таймеры старта/финиша) — ТЗ."""
    if ends_at <= starts_at:
        raise DomainError("bad_window", "Окно события некорректно.")
    event = FactionEvent(
        name=name, config=config, starts_at=starts_at, ends_at=ends_at, created_by=created_by
    )
    session.add(event)
    await session.flush()
    session.add(
        Timer(type="faction_event_start", payload={"event_id": str(event.id)}, fires_at=starts_at)
    )
    session.add(
        Timer(type="faction_event_end", payload={"event_id": str(event.id)}, fires_at=ends_at)
    )
    await session.flush()
    return event


async def faction_event_start_handler(session: AsyncSession, payload: dict[str, Any]) -> None:
    event = await session.get(FactionEvent, uuid.UUID(str(payload["event_id"])))
    if event is None or event.status != "scheduled":
        return
    event.status = "active"
    await session.flush()


async def faction_event_end_handler(session: AsyncSession, payload: dict[str, Any]) -> None:
    event = await session.get(FactionEvent, uuid.UUID(str(payload["event_id"])))
    if event is None or event.status not in ("scheduled", "active"):
        return
    await finish_faction_event(session, event)


async def finish_faction_event(session: AsyncSession, event: FactionEvent) -> None:
    """Финиш: если общая цель достигнута — награды всем участникам с вкладом (ТЗ)."""
    event.status = "finished"
    goal = (event.config or {}).get("goal", {})
    rewards = (event.config or {}).get("rewards", {})
    goal_count = int(goal.get("count", 0))
    total = int(
        await session.scalar(
            sa.select(sa.func.coalesce(sa.func.sum(FactionEventParticipant.contribution), 0)).where(
                FactionEventParticipant.event_id == event.id
            )
        )
        or 0
    )
    success = goal_count <= 0 or total >= goal_count

    participants = (
        await session.scalars(
            sa.select(FactionEventParticipant).where(
                FactionEventParticipant.event_id == event.id,
                FactionEventParticipant.contribution > 0,
            )
        )
    ).all()
    if success:
        for participant in participants:
            if participant.rewards_granted:
                continue
            character = await session.get(Character, participant.character_id)
            if character is None:
                continue
            for grant in rewards.get("items", []):
                await characters.grant_items(
                    session, character, code=str(grant["code"]), qty=int(grant["qty"]), allow_loss=True
                )
            if rewards.get("quant"):
                await economy.credit(
                    session, character, economy.QUANT, int(rewards["quant"]),
                    reason="faction_event", ref_id=str(event.id),
                )
            if rewards.get("xp"):
                await characters.grant_items(
                    session, character, code="module_core", qty=int(rewards["xp"]), allow_loss=True
                )
            participant.rewards_granted = True
            await stores.add_outbox(
                session,
                character_id=character.id,
                text=f"Фракционное событие «{event.name}» завершено успешно! Награды начислены (вклад: {participant.contribution}).",
            )
    else:
        for participant in participants:
            await stores.add_outbox(
                session,
                character_id=participant.character_id,
                text=f"Событие «{event.name}» завершено: цель не достигнута ({total}/{goal_count}).",
            )
    await session.flush()
