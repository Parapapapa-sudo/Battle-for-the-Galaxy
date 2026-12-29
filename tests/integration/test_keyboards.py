"""VK-клавиатуры: структура JSON и смена меню по состоянию игрока."""
import random
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import battles, characters, expeditions
from app.keyboards import keyboard_for_character, vk_keyboard
from app.models_game import Character, ExpeditionEvent
from tests.conftest import requires_db


async def _go(session, character, expedition, rng=None) -> ExpeditionEvent | None:
    """«Исследовать» + мгновенное прибытие события (в обход задержки пути)."""
    rng = rng or random.Random(1)
    await expeditions.proceed(session, character, rng=rng)
    await session.refresh(expedition)
    if expedition.status != "active" or expedition.next_event_at is None:
        return None
    next_seq = expedition.queue_pos  # seq события, которое создаст arrive_event
    expedition.next_event_at = datetime.now(UTC) - timedelta(seconds=1)
    await session.flush()
    await expeditions.arrive_event(session, {"expedition_id": str(expedition.id)}, rng=rng)
    # None, если событие не создано (автовозврат по топливу)
    found: ExpeditionEvent | None = await session.scalar(
        sa.select(ExpeditionEvent).where(
            ExpeditionEvent.expedition_id == expedition.id,
            ExpeditionEvent.seq == next_seq,
        )
    )
    return found


def test_vk_keyboard_structure() -> None:
    kb = vk_keyboard([["attack", "shot"], ["retreat"]])
    assert kb["one_time"] is False and kb["inline"] is False
    assert len(kb["buttons"]) == 2
    first = kb["buttons"][0][0]
    assert first["action"]["type"] == "text"
    assert first["action"]["label"] == "⚔️ Атака"
    assert first["color"] == "positive"  # боевые — зелёным
    retreat = kb["buttons"][1][0]
    assert retreat["action"]["label"] == "🏃 Отступить"
    assert retreat["color"] == "negative"


async def _character(session: AsyncSession, seeded: bool) -> Character:
    account, _ = await characters.get_or_create_account(
        session, platform="console", platform_user_id=f"user-{uuid.uuid4().hex[:12]}"
    )
    character = await characters.create_character(
        session, account_id=account.id, name=f"Кнопки{uuid.uuid4().hex[:6]}", faction_code="helion"
    )
    from app.models_game import Ship

    ship = await session.get(Ship, character.id)
    assert ship is not None
    ship.fuel = 100
    await session.flush()
    return character


def _labels(kb: dict[str, Any]) -> list[str]:
    return [b["action"]["label"] for row in kb["buttons"] for b in row]


@requires_db
async def test_onboarding_keyboards(session, seeded):
    """Клавиатуры шагов онбординга: Начать → Продолжить → фракции → предпросмотр."""
    from app.keyboards import keyboard_for_account
    from app.models_game import Account

    account = Account()
    session.add(account)
    await session.flush()

    kb = await keyboard_for_account(session, account)
    assert _labels(kb) == ["▶️ Начать"]

    account.onboarding = {"step": "intro"}
    kb = await keyboard_for_account(session, account)
    assert _labels(kb) == ["➡️ Продолжить"]

    account.onboarding = {"step": "intro2"}
    kb = await keyboard_for_account(session, account)
    labels = _labels(kb)
    assert "Вольная Лига" in labels and "Синод Эонов" in labels
    payloads = [b["action"]["payload"] for row in kb["buttons"] for b in row]
    assert any("join lumen" in p for p in payloads)

    account.onboarding = {"step": "preview", "preview": "lumen"}
    kb = await keyboard_for_account(session, account)
    assert _labels(kb) == ["✅ Выбрать эту фракцию", "◀ К списку фракций"]

    # фракция выбрана, ждём имя: список фракций не показываем — только возврат
    account.onboarding = {"step": "join", "faction": "lumen"}
    kb = await keyboard_for_account(session, account)
    assert _labels(kb) == ["◀ К списку фракций"]


@requires_db
async def test_port_halls_navigation(session, seeded, monkeypatch):
    """Залы космопорта: основной (вход после экспедиции), мастерская, штаб."""
    character = await _character(session, seeded)

    # основной зал — по умолчанию («Осмотреть корабль» — ссылкой в тексте, не кнопкой)
    kb = await keyboard_for_character(session, character.id)
    assert kb is not None
    rows = [[b["action"]["label"] for b in row] for row in kb["buttons"]]
    assert rows == [
        ["🚀 Экспедиция"],
        ["🔧 Мастерская", "🎖 Штаб"],
        ["🎯 Операции"],  # сюжет временно скрыт до беты,
        ["🚀 Осмотреть корабль"],  # нижняя строка (open_app — максимум 2 в ряду)
    ]
    inspect = kb["buttons"][-1][0]["action"]
    assert inspect.get("type") == "open_app" and inspect.get("hash") == "ship"
    assert not any("О игроке" in label for row in rows for label in row)

    # мастерская: навигация + кнопки действий с пагинацией («Далее ▶»)
    character.hall = "workshop"
    await session.flush()
    kb = await keyboard_for_character(session, character.id)
    assert kb is not None
    rows = [[b["action"]["label"] for b in row] for row in kb["buttons"]]
    # разделы ведут в мини-апп; «О корабле» убрана; «Заправиться» — командой
    assert rows == [
        ["⛽ Заправиться"],
        ["🔩 Модули", "🧪 Крафт"],
        ["📦 Инвентарь"],
        ["🏢 В основной зал"],
    ]
    payloads = [b["action"] for row in kb["buttons"] for b in row]
    app_actions = [a for a in payloads if a.get("type") == "open_app"]
    assert {a["hash"] for a in app_actions} == {"equip", "craft", "inv"}

    # штаб: задания/магазин + кнопки действий (принятие задания, покупки) с пагинацией
    character.hall = "hq"
    await session.flush()
    kb = await keyboard_for_character(session, character.id)
    assert kb is not None
    rows = [[b["action"]["label"] for b in row] for row in kb["buttons"]]
    assert rows[0] == ["📜 Задания", "🎁 Друзья"]
    assert rows[1] == ["💼 Подработать", "⚔ Война"]
    # первое задание уже активно и отслеживается — «Принять» показывать нечего
    assert not any("Принять" in label for row in rows for label in row)
    # но цепочка может сама предложить следующее задание: кнопка видна сразу,
    # даже если игрок ещё не открывал список заданий
    from app.models_game import CharacterQuest, QuestTemplate

    template = await session.scalar(
        sa.select(QuestTemplate).where(QuestTemplate.code == "tutorial_2")
    )
    assert template is not None
    session.add(
        CharacterQuest(character_id=character.id, quest_id=template.id, status="available")
    )
    character.tutorial_state = {
        **(character.tutorial_state or {}),
        "quest_accept_next": "tutorial_2",
    }
    await session.flush()
    kb = await keyboard_for_character(session, character.id)
    assert kb is not None
    rows = [[b["action"]["label"] for b in row] for row in kb["buttons"]]
    assert ["✅ Принять «Среди звёзд»"] in rows  # ряд кнопок заданий (после «Подработать»)

    # операции: босс (меню среда→вторник) и стройка; рейтинг переехал в Штаб
    character.hall = "ops"
    await session.flush()
    kb = await keyboard_for_character(session, character.id)
    assert kb is not None
    rows = [[b["action"]["label"] for b in row] for row in kb["buttons"]]
    assert rows[0] == ["👹 Босс", "🏗 На стройку"]
    assert rows[1] == ["⚔️ Арена", "☄️ Космоугроза"]
    assert rows[-1] == ["🏢 В основной зал"]

    # зал босса (0092): сражение / вклад / в порт — фиксируем активного босса, не от календаря
    from app import neutral_boss

    async def _active_boss(*_args, **_kw):
        return {"active": True}

    monkeypatch.setattr(neutral_boss, "boss_status", _active_boss)
    character.hall = "boss"
    await session.flush()
    kb = await keyboard_for_character(session, character.id)
    assert kb is not None
    rows = [[b["action"]["label"] for b in row] for row in kb["buttons"]]
    assert rows[0] == ["⚔ В сражение"]
    assert rows[1] == ["🏗 Вклад"]
    assert rows[-1] == ["🏢 В основной зал"]

    # зал вклада: 4 объекта; рейтинг в Штабе
    character.hall = "boss_contrib"
    await session.flush()
    kb = await keyboard_for_character(session, character.id)
    assert kb is not None
    rows = [[b["action"]["label"] for b in row] for row in kb["buttons"]]
    assert len(rows) == 5  # 4 объекта + «К боссу»
    assert rows[-1] == ["👹 К боссу"]
    monkeypatch.undo()

    # в покое босса — только обновление и выход в основной зал
    async def _calm_boss(*_args, **_kw):
        return {"calm": {"has_last": False}}

    monkeypatch.setattr(neutral_boss, "boss_status", _calm_boss)
    character.hall = "boss"
    await session.flush()
    kb = await keyboard_for_character(session, character.id)
    assert kb is not None
    rows = [[b["action"]["label"] for b in row] for row in kb["buttons"]]
    assert rows == [["🔄 Обновить статус"], ["🏢 В основной зал"]]
    monkeypatch.undo()

    # после просмотра списка поведение прежнее
    character.hall = "hq"
    character.tutorial_state = {**(character.tutorial_state or {}), "quests_viewed": True}
    await session.flush()
    kb = await keyboard_for_character(session, character.id)
    assert kb is not None
    rows = [[b["action"]["label"] for b in row] for row in kb["buttons"]]
    assert ["✅ Принять «Среди звёзд»"] in rows  # ряд кнопок заданий (после «Подработать»)
    # покупки — в мини-аппе: кнопок «Купить» в чате нет
    assert not any(label.startswith("Купить: ") for row in rows for label in row)
    assert rows[-1] == ["🏢 В основной зал"]


@requires_db
async def test_next_quest_accept_button_in_main_hall(session, seeded):
    """После экспедиции «Принять» доступно сразу в основном зале (без Штаба)."""
    from app.models_game import CharacterQuest, QuestTemplate

    character = await _character(session, seeded)
    template = await session.scalar(
        sa.select(QuestTemplate).where(QuestTemplate.code == "tutorial_2")
    )
    assert template is not None
    session.add(
        CharacterQuest(character_id=character.id, quest_id=template.id, status="available")
    )
    character.tutorial_state = {**(character.tutorial_state or {}), "quest_accept_next": "tutorial_2"}
    await session.flush()

    kb = await keyboard_for_character(session, character.id)
    assert kb is not None
    rows = [[b["action"]["label"] for b in row] for row in kb["buttons"]]
    assert rows == [
        ["🚀 Экспедиция"],
        ["🔧 Мастерская", "🎖 Штаб"],
        ["✅ Принять «Среди звёзд»"],
        ["🎯 Операции"],  # сюжет временно скрыт до беты,
        ["🚀 Осмотреть корабль"],
    ]


@requires_db
async def test_expedition_menu_and_battle_keyboard(session, seeded):
    character = await _character(session, seeded)
    # модуль ставим в порту (в экспедиции установка запрещена)
    from app import modules

    await modules.install_module(session, character, "overclock_core")

    # детерминизм: без PvP-перехватов (у них нет «Проскочить» — ветка ниже)
    await session.execute(sa.text("UPDATE config_params SET value='0' WHERE key='pvp.chance_pct'"))

    expedition = await expeditions.launch_expedition(session, character)
    kb = await keyboard_for_character(session, character.id)
    assert kb is not None
    # свободное плавание (ТЗ): [Исследовать] / [Залатать][Инвентарь] / [В космопорт]
    rows = [[b["action"]["label"] for b in row] for row in kb["buttons"]]
    assert rows == [
        ["🧭 Исследовать"],
        ["🔧 Залатать", "📦 Инвентарь"],
        ["🛬 В космопорт"],
    ]

    # во время ремонта — только «Инвентарь»
    from app.models_game import Ship

    ship = await session.get(Ship, character.id)
    assert ship is not None
    ship.current_hull = 40
    await session.flush()
    await expeditions.start_patch(session, character)
    kb = await keyboard_for_character(session, character.id)
    assert kb is not None
    assert _labels(kb) == ["📦 Инвентарь"]
    # завершаем ремонт напрямую — снова полное меню
    expedition.patch_eta = datetime.now(UTC) - timedelta(seconds=1)
    await session.flush()
    await session.execute(
        sa.text("UPDATE config_params SET value='0' WHERE key='patch.ambush_chance_pct'")
    )
    await session.flush()
    await expeditions.patch_complete(session, {"expedition_id": str(expedition.id)})
    kb = await keyboard_for_character(session, character.id)
    assert kb is not None
    rows = [[b["action"]["label"] for b in row] for row in kb["buttons"]]
    assert rows == [
        ["🧭 Исследовать"],
        ["🔧 Залатать", "📦 Инвентарь"],
        ["🛬 В космопорт"],
    ]

    # в пути между событиями — только «Инвентарь»
    await expeditions.proceed(session, character, rng=random.Random(1))
    kb = await keyboard_for_character(session, character.id)
    assert kb is not None
    assert _labels(kb) == ["📦 Инвентарь"]
    expedition.next_event_at = datetime.now(UTC) - timedelta(seconds=1)
    await session.flush()
    await expeditions.arrive_event(session, {"expedition_id": str(expedition.id)})
    await session.refresh(expedition)
    if expedition.status == "active":
        last = await session.scalar(
            sa.select(ExpeditionEvent)
            .where(ExpeditionEvent.expedition_id == expedition.id)
            .order_by(ExpeditionEvent.seq.desc())
            .limit(1)
        )
        if last is not None and last.status == "offered":
            # отказ запрещён: сначала «Проскочить» (evade, 100%), иначе мирный выбор
            if last.snapshot.get("can_refuse", False):
                await expeditions.decline_event(session, character)
            else:
                await session.execute(
                    sa.text(
                        "UPDATE config_params SET value='100' "
                        "WHERE key='combat.retreat_chance_pct'"
                    )
                )
                choices = last.snapshot["script"]["choices"]
                evade = next(
                    (c for c in choices if "evade" in (c.get("outcome") or {})), None
                )
                if evade is None:
                    long_keys = {"battle", "dodge", "wait", "search", "pvp_battle", "pvp_peace"}
                    evade = next(
                        c for c in choices
                        if not long_keys & set((c.get("outcome") or {}).keys())
                    )
                await expeditions.resolve_choice(
                    session, character, str(evade["key"]), rng=random.Random(1)
                )
    kb = await keyboard_for_character(session, character.id)
    assert kb is not None
    rows = [[b["action"]["label"] for b in row] for row in kb["buttons"]]
    if expedition.status == "active":
        assert rows == [
            ["🧭 Исследовать"],
            ["🔧 Залатать", "📦 Инвентарь"],
            ["🛬 В космопорт"],
        ]

    # кнопка способности появляется, только если модуль установлен
    await battles.start_battle(
        session, character, enemy_code="pirate_scout", expedition=expedition
    )
    kb = await keyboard_for_character(session, character.id)
    assert kb is not None
    labels = set(_labels(kb))
    assert {"⚔️ Атака", "shot", "🏃 Отступить", "🧰 Малые"} <= labels  # малые нано-боты в стартовом наборе
    assert "go" not in labels  # в бою экспедиционного меню нет


@requires_db
async def test_interactive_event_shows_choice_buttons(session, seeded):
    character = await _character(session, seeded)
    expedition = await expeditions.launch_expedition(session, character)
    for _ in range(40):
        event = await _go(session, character, expedition, rng=random.Random(3))
        if event is None:
            pytest.fail("топливо кончилось раньше события с выбором")
        if event.snapshot["kind"] == "interactive":
            break
    kb = await keyboard_for_character(session, character.id)
    assert kb is not None
    labels = _labels(kb)
    # кнопки несут ТЕКСТ вариантов события (payload — команда choice)
    payloads = [b["action"]["payload"] for row in kb["buttons"] for b in row]
    assert any("choice 1" in p for p in payloads)
    assert any("choice 2" in p for p in payloads)
    # отказ — только у событий без собственного «выхода» и с разрешённым отказом (ТЗ)
    assert event is not None
    has_own_escape = any(
        any(k in (c.get("outcome") or {}) for k in ("evade", "battle", "pvp_battle", "pvp_peace"))
        for c in event.snapshot["script"]["choices"]
    )
    refuse_allowed = bool(event.snapshot.get("can_refuse", True))
    if has_own_escape or not refuse_allowed:
        assert "⏭ Пропустить" not in labels
        assert "decline" not in " ".join(payloads)
    else:
        assert "⏭ Пропустить" in labels
        assert "decline" in " ".join(payloads)
    assert "go" not in labels


@requires_db
async def test_battle_event_has_no_duplicate_escape_button(session, seeded):
    """Боевое событие: одна кнопка «Проскочить» (выбор), без дубля-отказа (ТЗ)."""

    character = await _character(session, seeded)
    await session.execute(
        sa.text(
            "UPDATE config_params SET value='0' WHERE key IN "
            "('pvp.chance_pct','neutral.dispute_chance_pct','neutral.help_chance_pct',"
            "'neutral.relic_chance_pct','expedition.faction_quest_chance_pct',"
            "'expedition.trader_chance_pct','extra.container_chance_pct',"
            "'extra.black_market_chance_pct','extra.deep_vein_chance_pct',"
            "'extra.refugee_chance_pct','extra.ghost_ship_chance_pct',"
            "'extra.casino_chance_pct','extra.jettison_chance_pct','extra.prism_chance_pct',"
            "'war.convoy_chance_pct','war.provocation_chance_pct','war2.pve_inject_pct')"
        )
    )
    expedition = await expeditions.launch_expedition(session, character)
    expedition.event_queue = ["pirate_ambush"]
    expedition.queue_pos = 0
    await session.flush()
    event = await _go(session, character, expedition)
    assert event is not None and event.snapshot["code"] == "pirate_ambush"
    assert event.snapshot["can_refuse"] is False  # отказ запрещён (контент)

    kb = await keyboard_for_character(session, character.id)
    assert kb is not None
    labels = [b["action"]["label"] for row in kb["buttons"] for b in row]
    assert labels.count("Проскочить") == 1
    assert "⏭ Пропустить" not in labels and "💨 Проскочить" not in labels


@requires_db
async def test_sidejob_isolation_and_hq_row_budget(session, seeded, sessions):
    """Подработка — отдельное состояние (только «✖ Выйти»); Штаб ≤10 рядов."""
    from app.bus import CommandBus
    from app.keyboards import keyboard_for_character
    from app.router import route_text_command

    bus = CommandBus()
    user = f"user-{uuid.uuid4().hex[:8]}"

    async def send(text: str):
        return await route_text_command(
            bus, sessions, platform="console", platform_user_id=user,
            text=text, idempotency_key=f"k-{uuid.uuid4().hex[:8]}",
        )

    await send("start ТестПодработки azimuth")
    await send("hall hq")
    await send("sidejob")
    character = await _character_by_vk(session, user)
    kb = await keyboard_for_character(session, character.id)
    assert kb is not None
    assert len(kb["buttons"]) == 1
    assert kb["buttons"][0][0]["action"]["label"] == "✖ Выйти"

    blocked = await send("hall main")
    assert "Выйти" in blocked.message and "без награды" in blocked.message
    await send("ui")

    # Штаб в худшем сочетании (accept_next, quests_viewed, переводы нет) — ≤ 10 рядов
    from app import sidejob as sidejob_app

    await sidejob_app.abort(session, character)
    character.hall = "hq"
    character.tutorial_state = {**(character.tutorial_state or {}), "quest_accept_next": True, "quests_viewed": True}
    await session.flush()
    kb = await keyboard_for_character(session, character.id)
    assert kb is not None and len(kb["buttons"]) <= 10


async def _character_by_vk(session, user: str):
    from app import characters as ch

    account, _ = await ch.get_or_create_account(session, platform="console", platform_user_id=user)
    return await ch.get_active_character(session, account.id)
