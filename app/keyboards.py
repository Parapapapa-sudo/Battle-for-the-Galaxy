"""VK-клавиатуры: локализованные кнопки; payload несёт команду, label — текст на языке игрока.

- Элемент ряда: строка-команда (label из локали) или кортеж (команда, label).
- Событие с выбором: кнопки несут ТЕКСТ варианта, payload — «choice <key>»;
  отказ — «Пропустить», для боевых событий — «Проскочить».
"""
import json
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.locale import t

COLOR_BY_COMMAND = {
    "attack": "positive",
    "go": "positive",
    "launch": "positive",
    "patch": "positive",
    "accept": "positive",
    "craft": "positive",
    "track": "primary",
    "retreat": "negative",
    "decline": "negative",
}

LABEL_KEY = {
    "me": "kb_me",
    "inv": "kb_inv",
    "ship": "kb_ship",
    "quests": "kb_quests",
    "mods": "kb_mods",
    "wallet": "kb_wallet",
    "launch": "kb_launch",
    "shop": "kb_shop",
    "recipes": "kb_recipes",
    "go": "kb_go",
    "exp": "kb_exp",
    "refuel": "kb_refuel",
    "pvppeace": "kb_pvppeace",
    "pvpfight": "kb_pvpfight",
    "arena": "kb_arena",
    "boss": "kb_boss",
    "war": "kb_war",
    "chaccept": "kb_chaccept",
    "chdecline": "kb_chdecline",
    "return": "kb_return",
    "sync": "kb_sync",
    "patch": "kb_patch",
    "attack": "kb_attack",
    "retreat": "kb_retreat",
    "decline": "kb_decline",
    "use nano_patch": "kb_use_nano_patch",
    "use nano_bots_medium": "kb_use_nano_bots_medium",
    "use nano_bots_large": "kb_use_nano_bots_large",
    "use corrosion_grenade": "kb_use_corrosion_grenade",
    "use crit_stim": "kb_use_crit_stim",
    "use finisher_harpoon": "kb_use_finisher_harpoon",
    "factions": "kb_factions",
    "intro": "kb_start",
    "intro2": "kb_continue",
}


def vk_keyboard(rows: list[list[Any]], lang: str = "ru") -> dict[str, Any]:
    buttons = []
    for row in rows:
        brow: list[dict[str, Any]] = []
        for entry in row:
            if isinstance(entry, tuple):
                cmd, label = entry
            else:
                cmd, label = entry, t(LABEL_KEY.get(entry, entry), lang)
            if cmd.startswith("app:"):
                # кнопка открытия мини-приложения на разделе <hash>
                from app.config import get_settings

                brow.append(
                    {
                        "action": {
                            "type": "open_app",
                            "app_id": get_settings().vk_app_id,
                            "label": label[:40],
                            "hash": cmd[4:],
                        }
                    }
                )
                continue
            brow.append(
                {
                    "action": {
                        "type": "text",
                        "label": label[:40],
                        "payload": json.dumps({"cmd": cmd}, ensure_ascii=False),
                    },
                    "color": COLOR_BY_COMMAND.get(cmd.split()[0], "secondary"),
                }
            )
        buttons.append(brow)
    return {"one_time": False, "inline": False, "buttons": buttons}


def empty_keyboard() -> dict[str, Any]:
    return {"one_time": False, "buttons": []}


def _event_choice_rows(snapshot: dict[str, Any], lang: str) -> list[list[Any]]:
    """Кнопки вариантов события; отказ — только у событий без своего «выхода».

    Боевые события имеют явные «Проскочить»/«Разойтись мирно» с шансом —
    отдельная кнопка отказа дублировала их и давала бесплатный уход (ТЗ).
    """
    choices = snapshot.get("script", {}).get("choices", [])
    rows: list[list[Any]] = [
        [
            (
                f"choice {c.get('key')}",
                ("⚠️ " if str((c.get("outcome") or {}).get("polarity")) == "negative" else "")
                + str(c.get("text", c.get("key"))),
            )
            for c in choices[i : i + 2]
        ]
        for i in range(0, len(choices), 2)
    ]
    has_own_escape = any(
        any(k in (c.get("outcome") or {}) for k in ("evade", "pvp_peace", "battle", "pvp_battle"))
        for c in choices
    )
    if snapshot.get("can_refuse") and not has_own_escape:
        rows.append([("decline", t("kb_skip", lang))])
    return rows


async def keyboard_for_character(
    session: AsyncSession, character_id: Any
) -> dict[str, Any] | None:
    """Меню по состоянию персонажа и его языку. None — персонажа нет."""
    from app.battles import get_active_battle
    from app.expeditions import _current_offered_event, get_ongoing_expedition
    from app.models_game import Character
    from app.modules import installed_abilities

    character = await session.get(Character, character_id)
    if character is None:
        return None
    lang = character.lang

    # реальный PvP-бой поверх всего: свой ход — атака/расходники/сдача; чужой — ожидание
    from app import characters as characters_app
    from app import pvpreal
    from app import stores as _stores

    pvp_battle = await pvpreal.active_battle_for(session, character_id)
    if pvp_battle is not None:
        my_side = "attacker" if pvp_battle.attacker_id == character_id else "defender"
        if pvp_battle.turn == my_side:
            allowed = list(
                await _stores.get_param(session, "combat.allowed_consumables", ["nano_patch"])
                or []
            )
            _, inv_rows = await characters_app.list_inventory(session, character_id)
            owned = {r.code for r in inv_rows}
            use_row = [f"use {code}" for code in allowed if code in owned][:3]
            return vk_keyboard([["attack"], use_row + ["retreat"]], lang)
        return vk_keyboard([[("app:inv", t("kb_inv", lang))]], lang)

    # входящий личный вызов — кнопки ответа поверх любого меню
    if character.challenge_pending:
        return vk_keyboard([["chaccept", "chdecline"]], lang)

    battle = await get_active_battle(session, character_id)
    if battle is not None:
        from app import characters as characters_app
        from app import stores

        abilities = await installed_abilities(session, character)
        # кнопки лечения — только на нано-ботов, которые реально есть в инвентаре
        allowed = list(
            await stores.get_param(
                session, "combat.allowed_consumables", ["nano_patch"]
            )
            or []
        )
        _, inv_rows = await characters_app.list_inventory(session, character_id)
        owned = {r.code for r in inv_rows}
        heal_row: list[Any] = [
            f"use {code}" for code in allowed if code in owned
        ][:4]
        rows: list[list[Any]] = [
            ["attack"] + [str(a["combat_cmd"]) for a in abilities],
            heal_row + ["retreat"],
        ]
        return vk_keyboard(rows, lang)

    # сюжет до беты скрыт: кнопки порта показываются всегда (выход из старого режима)

    # подработка — отдельное состояние: только выход (прерывание без награды)
    from app import sidejob as sidejob_app

    if sidejob_app.is_active(character):
        return vk_keyboard([[("sidejob abort", t("kb_sidejob_exit", lang))]], lang)

    # смена на стройке (0083): доступна только отмена — никаких меню космопорта
    from app import station as station_app

    if station_app.is_working(character):
        return vk_keyboard([[("build cancel", t("kb_build_abort", lang))]], lang)

    # PvP: защитнику пришло предложение мира — кнопки ответа поверх всего (ТЗ)
    from app import pvp as pvp_app
    from app.characters import load_character as _load_char

    _char = await _load_char(session, character_id)
    if await pvp_app.has_pending_peace(session, _char):
        return vk_keyboard([["pvppeace", "pvpfight"]], lang)

    expedition = await get_ongoing_expedition(session, character_id)
    if expedition is not None:
        if expedition.status == "returning":
            return vk_keyboard([[("app:inv", t("kb_inv", lang)), "sync"]], lang)
        offered = await _current_offered_event(session, expedition)
        if offered is not None and offered.snapshot.get("kind") == "interactive":
            resolution = offered.resolution or {}
            if resolution.get("peace_pending"):
                # ждём ответа соперника — выборы заблокированы (ТЗ)
                return vk_keyboard([[("app:inv", t("kb_inv", lang))]], lang)
            if resolution.get("wait_pending"):
                # «Ожидание»: только прерывание и инвентарь (ТЗ)
                return vk_keyboard(
                    [[("waitabort", t("kb_wait_abort", lang))], [("app:inv", t("kb_inv", lang))]],
                    lang,
                )
            if isinstance(resolution.get("dodge"), dict):
                # «Уклонение»: кнопка только на сигнале; в паузе — кнопок нет (ТЗ)
                if (resolution["dodge"] or {}).get("phase") == "alert":
                    return vk_keyboard(
                        [[("dodge", t("kb_dodge_wave", lang))], [("app:inv", t("kb_inv", lang))]],
                        lang,
                    )
                return empty_keyboard()
            search = resolution.get("search")
            if isinstance(search, dict):
                # «Поиск на планете»: кнопки по фазе (ТЗ)
                phase = str(search.get("phase", "idle"))
                left = int(search.get("attempts_left", 0))
                if phase == "react":
                    search_rows: list[list[Any]] = [
                        [("searchtake", t("kb_search_take", lang))],
                        [("app:inv", t("kb_inv", lang))],
                    ]
                elif phase == "searching":
                    search_rows = [[("app:inv", t("kb_inv", lang))]]
                else:
                    search_rows = [
                        [("searchgo", t("kb_search_go", lang, n=left))],
                        [("searchleave", t("kb_search_leave", lang))],
                        [("app:inv", t("kb_inv", lang))],
                    ]
                return vk_keyboard(search_rows, lang)
            return vk_keyboard(_event_choice_rows(offered.snapshot, lang), lang)
        from datetime import UTC, datetime

        now = datetime.now(UTC)
        # идёт ремонт («Залатать») — только инвентарь (мини-апп)
        if expedition.patch_eta is not None:
            return vk_keyboard([[("app:inv", t("kb_inv", lang))]], lang)
        # в пути между событиями — только инвентарь (мини-апп)
        if expedition.next_event_at is not None and expedition.next_event_at > now:
            return vk_keyboard([[("app:inv", t("kb_inv", lang))]], lang)
        # свободное плавание (ТЗ): [Исследовать] / [Залатать][Инвентарь] / [В космопорт]
        return vk_keyboard(
            [
                ["go"],
                ["patch", ("app:inv", t("kb_inv", lang))],
                ["return"],
            ],
            lang,
        )

    # космопорт: залы (ТЗ заказчика). Основной — точка входа после экспедиции.
    hall = character.hall or "main"
    # входящие переводы ждут подтверждения — кнопки в любом зале (редко, ≤2)
    transfer_rows = await _pending_transfer_rows(session, character, lang)

    if hall == "workshop":
        from app.config import get_settings

        if get_settings().vk_app_id:
            # разделы — в мини-апп (open_app с hash); действия с модулями — там же
            ws_rows: list[list[Any]] = [
                [("refuel", t("kb_refuel", lang))],
                [("app:equip", t("kb_mods", lang)), ("app:craft", t("kb_craft_app", lang))],
                [("app:inv", t("kb_inv", lang))],
            ]
        else:  # без мини-аппа — прежние текстовые экраны
            ws_rows = [["refuel"], ["mods", "recipes"], ["inv"]]
        repair_rows = await _repair_rows(session, character, lang)
        if repair_rows:
            ws_rows[0] = ws_rows[0] + repair_rows[0]  # «Заправиться» и «Ремонт» — одна строка
        # «Ожидает получения» — явная кнопка, когда там что-то лежит
        from app.characters import list_inventory

        _, waiting_rows = await list_inventory(session, character.id, kind="waiting")
        if waiting_rows:
            ws_rows.insert(1, [("inv waiting", t("kb_waiting", lang))])
        # «Пропуск очереди» — показываем, когда заправка недавно была (кулдаун)
        from datetime import UTC as _UTC
        from datetime import datetime as _dt

        if character.last_refuel_at is not None and (
            _dt.now(_UTC) - character.last_refuel_at
        ).total_seconds() < 3 * 3600:
            ws_rows.insert(1, [("refuel now", t("kb_refuel_now", lang))])
        # чат-кнопки крафта для готовых рецептов — код в payload, игроку видно название
        from app import crafting as crafting_app

        ready = [r for r in await crafting_app.list_recipes(session, character) if r["can_craft"]][:4]
        for i in range(0, len(ready), 2):
            ws_rows.append(
                [
                    ("craft " + str(r["code"]), "🧪 " + str(r["name"])[:32])
                    for r in ready[i : i + 2]
                ]
            )
        ws_rows += transfer_rows
        ws_rows.append([("hall main", t("kb_hall_main", lang))])
        return vk_keyboard(ws_rows, lang)
    if hall == "ops":
        # 🎯 Операции: босс (меню среда→вторник)/стройка, арена, основной зал.
        from app import station as station_app

        build_btn: Any = (
            ("build cancel", t("kb_build_abort", lang))
            if station_app.is_working(character)
            else ("build go", t("kb_build", lang))
        )
        ops_rows = [
            [("hall boss", t("kb_boss", lang)), build_btn],
            ["arena", ("hall threat", t("kb_threat", lang))],
        ]
        # патруль границы — дело на стадии напряжения войны (раз в ~20 часов)
        from app import war as war_app

        if await war_app.patrol_available(session, character):
            ops_rows.insert(1, [("patrol", t("kb_patrol", lang))])
        ops_rows += transfer_rows
        ops_rows.append([("hall main", t("kb_hall_main", lang))])
        return vk_keyboard(ops_rows, lang)
    if hall == "boss":
        # 👹 Меню босса: в покое — только обновить и в порт (никаких мёртвых кнопок)
        from app import neutral_boss as nb_app

        nb_st = await nb_app.boss_status(session, character)
        if "calm" in nb_st:
            return vk_keyboard(
                [
                    [("hall boss", t("kb_boss_refresh", lang))],
                    [("hall main", t("kb_hall_main", lang))],
                ],
                lang,
            )
        return vk_keyboard(
            [
                [("boss attack", t("kb_boss_fight", lang))],
                [("hall boss_contrib", t("kb_boss_contrib", lang))],
                [("hall main", t("kb_hall_main", lang))],
            ],
            lang,
        )
    if hall in ("threat", "threat_act"):
        from app import cosmic_threat as ct_app

        ct_st = await ct_app.threat_status(session, character)
        if "calm" in ct_st:
            return vk_keyboard(
                [
                    [("hall threat", t("kb_boss_refresh", lang))],
                    [("hall main", t("kb_hall_main", lang))],
                ],
                lang,
            )
    if hall == "threat":
        # ☄️ Космоугроза (0093): выбор действия / в порт.
        return vk_keyboard(
            [
                [("hall threat_act", t("kb_threat_act", lang))],
                [("hall main", t("kb_hall_main", lang))],
            ],
            lang,
        )
    if hall == "threat_act":
        # Действие на сессию: атака / способность / нано-боты / стим.
        return vk_keyboard(
            [
                [("threat атака", t("kb_threat_attack", lang))],
                [("threat способность", t("kb_threat_power", lang))],
                [("threat лечение", t("kb_threat_heal", lang))],
                [("threat предмет", t("kb_threat_item", lang))],
                [("hall threat", t("kb_threat_back", lang))],
            ],
            lang,
        )
    if hall == "war":
        # ⚔️ Война — неделя фронта (0100): припасы / в основной зал.
        return vk_keyboard(
            [
                [("hall war_supply", t("kb_war_supply", lang))],
                [("hall main", t("kb_hall_main", lang))],
            ],
            lang,
        )
    if hall == "war_supply":
        # 📦 Сдача припасов: кнопка по каждому виду, который есть у игрока.
        from app import front_war

        _, inv_rows = await characters_app.list_inventory(session, character.id)
        supply_owned = {
            r.code: int(r.qty) for r in inv_rows
            if r.code in front_war.SUPPLY_ITEMS
        }
        supply_rows: list[list[Any]] = []
        for code in front_war.SUPPLY_ITEMS:
            qty = supply_owned.get(code, 0)
            if qty <= 0:
                continue
            name = await characters_app.item_name(session, code)
            supply_rows.append([(f"war supply {code}", f"{name} ×{qty}")])
        if supply_rows:
            supply_rows.append([("war supply all", t("kb_all", lang))])
        supply_rows.append([("hall war", t("kb_war_back", lang))])
        return vk_keyboard(supply_rows, lang)
    if hall == "boss_contrib":
        # 🏗 Вклад: объекты по строкам; при выбранном объекте — шаги количества.
        from app.neutral_boss import SYSTEM_ORDER, SYSTEMS

        contrib_rows: list[list[Any]] = [
            [(f"boss contrib {code}", f"🏗 {SYSTEMS[code]['name']}")]
            for code in SYSTEM_ORDER
        ]
        if (character.contrib_state or {}).get("system"):
            contrib_rows.append(
                [("boss кол 1", "1"), ("boss кол 10", "10"),
                 ("boss кол 100", "100"), ("boss кол всё", t("kb_all", lang))]
            )
        contrib_rows.append([("hall boss", t("kb_boss_back", lang))])
        return vk_keyboard(contrib_rows, lang)
    if hall == "hq":
        # Штаб (подработка — ранний выход выше): строго ≤10 рядов в любом состоянии
        fixed_rows: list[list[Any]] = [
            ["quests"],
            [("sidejob", t("kb_sidejob", lang)), ("war", t("kb_war", lang))],
            [("top", t("kb_rating", lang)), ("chat", t("kb_chat", lang))],
        ]
        from app import quests as quests_mod

        if (character.tutorial_state or {}).get("quest_accept_next"):
            for _state, quest in (await quests_mod.available_quests(session, character))[:2]:
                fixed_rows.append([(f"accept {quest.code}", t("kb_accept_quest", lang, name=quest.name))])
        pool = []
        for _state, quest in await quests_mod.available_quests(session, character):
            pool.append([(f"accept {quest.code}", t("kb_accept_quest", lang, name=quest.name))])
        for _state, quest in await quests_mod.active_quests(session, character):
            if quest.code != character.tracked_quest:
                pool.append([(f"track {quest.code}", t("kb_track_quest", lang, name=quest.name))])
        if not _quest_buttons_visible(character):
            pool = [row for row in pool if not row[0][0].startswith(("accept ", "track "))]
        transfers = transfer_rows[:2]
        # бюджет: фиксированные + переводы + страница заданий + пагинация + «В основной зал» ≤ 10
        budget = max(1, 8 - len(fixed_rows) - len(transfers))
        page_rows, page, total = _paginate(pool, character.hall_page, size=budget)
        hq_rows = fixed_rows + transfers + page_rows
        if total > 1:
            hq_rows.append([("page next", t("kb_page_next", lang, n=page + 1, total=total))])
        hq_rows.append([("hall main", t("kb_hall_main", lang))])
        return vk_keyboard(hq_rows[:10], lang)
    from app.config import get_settings

    main_rows: list[list[Any]] = [
        ["launch"],
        [("hall workshop", t("kb_workshop", lang)), ("hall hq", t("kb_hq", lang))],
    ]
    # Следующее обучающее задание уже доступно — кнопка «Принять» прямо в
    # основном зале, чтобы после возвращения из экспедиции не искать Штаб.
    if (character.tutorial_state or {}).get("quest_accept_next"):
        from app import quests as quests_mod

        for _state, quest in (await quests_mod.available_quests(session, character))[:2]:
            main_rows.append([(f"accept {quest.code}", t("kb_accept_quest", lang, name=quest.name))])
    # «Осмотреть корабль» — нижняя строка (open_app: максимум 2 кнопки в ряду);
    # сюжет и операции — строкой выше
    inspect_btn: Any = (
        ("app:ship", t("kb_inspect_ship", lang))
        if get_settings().vk_app_id
        else ("ship", t("kb_inspect_ship", lang))
    )
    main_rows.append([("hall ops", t("kb_ops", lang))])
    # чёрный ящик — кнопка вскрытия, если лежит в инвентаре
    from app import characters as characters_mod

    _, inv_rows = await characters_mod.list_inventory(session, character.id)
    if any(r.code == "black_box" and int(r.qty) > 0 for r in inv_rows):
        main_rows.append([("box", t("kb_box", lang))])
    main_rows.append([inspect_btn])
    main_rows += transfer_rows
    return vk_keyboard(main_rows, lang)


# Сколько «действующих» кнопок показываем на одной странице зала
# (с навигацией, пейджером и «В основной зал» укладываемся в лимит VK — 10 рядов)
PAGE_SIZE = 4


def _quest_buttons_visible(character: Any) -> bool:
    """Кнопки заданий скрыты до первого просмотра — кроме автоподсказки цепочки."""
    state = character.tutorial_state or {}
    return bool(state.get("quests_viewed") or state.get("quest_accept_next"))


async def _repair_rows(
    session: AsyncSession, character: Any, lang: str
) -> list[list[Any]]:
    """Кнопки ремонта в Мастерской — только если корабль действительно повреждён."""
    from app import repair

    if not await repair.needs_repair(session, character):
        return []
    return [[("repair kit", t("kb_repair_kit", lang))]]  # за кванты ремонта нет (ТЗ)


def _paginate(
    pool: list[list[Any]], page: int, size: int = PAGE_SIZE
) -> tuple[list[list[Any]], int, int]:
    """Страницы кнопок: страница зациклена (кнопка «Далее ▶» листает по кругу)."""
    size = max(1, size)
    if not pool:
        return [], 0, 0
    total = (len(pool) + size - 1) // size
    page = page % total
    return pool[page * size : (page + 1) * size], page, total


async def _pending_transfer_rows(
    session: AsyncSession, character: Any, lang: str
) -> list[list[Any]]:
    """Кнопки подтверждения входящих переводов (вместо confirm/decline <id>)."""
    from app import economy

    rows: list[list[Any]] = []
    for transfer in (await economy.pending_transfers(session, character))[:2]:
        short_id = transfer.id.hex[:8]
        rows.append(
            [
                (f"confirm {short_id}", t("kb_accept_transfer", lang)),
                (f"decline {short_id}", t("kb_decline_transfer", lang)),
            ]
        )
    return rows


async def keyboard_for_account(session: AsyncSession, account: Any) -> dict[str, Any]:
    """Клавиатура онбординга (персонажа ещё нет): шаги из account.onboarding."""
    from app import characters

    onboarding = account.onboarding or {}
    step = onboarding.get("step")
    if step == "preview":
        # просмотр фракции: подтверждение выбора или возврат к списку
        faction = await characters.get_faction_by_code(session, str(onboarding.get("preview", "")))
        if faction is not None:
            return vk_keyboard(
                [
                    [(f"pick {faction.code}", t("kb_choose_faction"))],
                    [("intro2", t("kb_back_factions"))],
                ]
            )
        return vk_keyboard([["intro2"]])
    if step == "intro2":
        # вступать можно только в MAIN-фракции (нейтральные — репутация/торговля)
        factions = [f for f in await characters.list_factions(session) if f.kind == "main"]
        rows = [
            [(f"join {f.code}", f.name) for f in factions[i : i + 2]]
            for i in range(0, len(factions), 2)
        ]
        return vk_keyboard(rows)
    if step == "join":
        # фракция выбрана, ждём имя: список фракций НЕ показываем (выглядит
        # как сброс выбора) — только возврат, если игрок передумал
        return vk_keyboard([[("intro2", t("kb_back_factions"))]])
    if step == "intro":
        return vk_keyboard([["intro2"]])
    return vk_keyboard([["intro"]])


async def keyboard_for_new_user(lang: str = "ru") -> dict[str, Any]:
    return vk_keyboard([["intro"]], lang)
