from pathlib import Path


def rep(path, old, new, count=1):
    p = Path(path)
    data = p.read_bytes()
    for eol in ("\r\n", "\n", "\r"):
        o = old.replace("\n", eol).encode("utf-8")
        if data.count(o) == count:
            n = new.replace("\n", eol).encode("utf-8")
            p.write_bytes(data.replace(o, n))
            print("OK:", path, old[:45].replace("\n", " "))
            return
    raise RuntimeError(f"NOT FOUND in {path}: {old[:90]!r}")


rep("app/admin.py", '''        ("boss.max_rounds", "Босс: лимит раундов в бою", "int", 3, 50),
        ("boss.energy_max", "Босс: запас энергии атак", "int", 1, 20),
        ("boss.energy_recharge_sec", "Босс: восстановление 1 энергии, сек", "int", 300, 86400),
        ("boss.attacks_per_week", "Босс: расчётное число атак игрока за неделю (HP)", "int", 7, 200),
        ("boss.kill_reward_quant", "Босс: общая награда участникам за убийство, квантов", "int", 0, 100000),
        ("boss.attempt_reward_quant", "Босс: гарантированные кванты за попытку", "int", 0, 10000),
        ("boss.hp_min", "Босс: минимальный HP", "int", 10000, 100000000),
        ("boss.hp_factor", "Босс: HP = сумма потенциалов × раунды × /10 × этот множитель", "float", 1, 100),
        ("boss.damage_divisor", "Босс: урон = средний потенциал фракции / N", "int", 1, 20),
        ("boss.milestones", "Босс: пороги личного урона (JSON-список)", "json", None, None),
        ("boss.milestone_rewards", "Босс: награды порогов, квантов (JSON)", "json", None, None),
        ("boss.milestone_items", "Босс: реагенты порогов (JSON, параллельно порогам)", "json", None, None),
        ("boss.top_eons", "Босс: Эоны топ-3 недели (JSON)", "json", None, None),''',
'''        ("nboss.max_rounds", "Босс флотилии: лимит раундов боя", "int", 3, 50),
        ("nboss.energy_max", "Босс флотилии: базовая энергия атак", "int", 1, 20),
        ("nboss.energy_recharge_sec", "Босс флотилии: восстановление 1⚡, сек", "int", 300, 86400),
        ("nboss.attacks_per_week", "Босс флотилии: расчёт атак игрока за неделю (HP)", "int", 7, 200),
        ("nboss.hp_min", "Босс флотилии: минимальный HP", "int", 10000, 100000000),
        ("nboss.hp_factor", "Босс флотилии: множитель HP", "float", 1, 100),
        ("nboss.sys_base_cost", "Вклад босса: базовая стоимость уровня объекта", "int", 5, 100000),
        ("nboss.sys_growth", "Вклад босса: рост цены уровня (геом. прогрессия)", "float", 1.05, 5),
        ("nboss.reward_per_100dmg", "Босс флотилии: квантов за 100 урона в бою", "int", 0, 1000),
        ("nboss.reward_per_round", "Босс флотилии: квантов за раунд выживания", "int", 0, 1000),
        ("nboss.cores_per_point", "Босс: ядер за очко вклада (база до порога)", "float", 0, 10),
        ("nboss.cores_threshold", "Босс: порог снижения коэффициента ядер", "int", 10, 100000),
        ("nboss.cores_per_point_reduced", "Босс: ядер за очко после порога", "float", 0, 10),
        ("nboss.rank_bonus_cores", "Босс: ядра топ-3/10/25 (JSON)", "json", None, None),
        ("nboss.rank_limits", "Босс: лимиты топов [3, 10, 25] (JSON)", "json", None, None),
        ("threat.session_sec", "Космоугроза: длительность сессии, сек", "int", 300, 86400),
        ("threat.hp_min", "Космоугроза: минимальная прочность организма", "int", 1000, 100000000),
        ("threat.hp_factor", "Космоугроза: HP = потенциал фракции × N", "float", 1, 100),
        ("threat.hull_factor", "Космоугроза: корпус флотилии = потенциал × N", "float", 1, 20),
        ("threat.daily_reward_per_session", "Космоугроза: квантов за сессию участия в день", "int", 0, 5000),
        ("threat.debuff_quant_mult", "Космоугроза: множитель добычи квантов после поражения", "float", 0.1, 1),
        ("threat.debuff_repair_mult", "Космоугроза: множитель стоимости ремонта после поражения", "float", 1, 5),
        ("shipsys.rep_per_level", "Системы корабля: репутация за уровень улучшения", "int", 0, 100000),
        ("shipsys.minutes_per_level", "Системы корабля: минуты крафта на уровень", "int", 1, 600),
        ("shipsys.rush_eon_per_level", "Системы корабля: Эонов за ускорение (за уровень)", "int", 0, 500),
        ("trader.markup_pct", "Скупщик: наценка к рыночной цене, %", "float", 0, 50),
        ("trader.max_qty", "Скупщик: максимум выкупа товаров за встречу", "int", 1, 100),
        ("trader.min_deals", "Скупщик: минимум сделок за 7 дней для цены рынка", "int", 0, 100),
        ("trader.clamp_pct", "Скупщик: рамки цены ±% от базовой", "float", 1, 100),
        ("trader.goods_rep", "Скупщик: репутация за выкуп торгового товара", "int", 0, 5000),
        ("chat.moderators", "Чаты фракций: vk id модераторов через запятую", "str", None, None),''')

rep("app/keyboards.py", '''    # сюжетное состояние: кнопок космопорта нет — только выборы шага и выход
    from app import story as story_app

    if story_app.in_story(character):
        story_rows: list[list[Any]] = [
            [(f"story {choice['key']}", f"📖 {choice['text']}")]
            for choice in (story_app.awaiting_choice(character) or [])[:4]
        ]
        story_rows.append([("story exit", t("kb_story_exit", lang))])
        return vk_keyboard(story_rows, lang)

''', '''    # сюжет до беты скрыт: кнопки порта показываются всегда (выход из старого режима)

''')

rep("app/keyboards.py", '''    # смена на стройке (0083): доступна только отмена — никаких меню космопорта
    from app import station as station_app

    if station_app.is_working(character):
        return vk_keyboard([[("build cancel", t("kb_build_abort", lang))]], lang)''',
'''    # подработка — отдельное состояние: только выход (прерывание без награды)
    from app import sidejob as sidejob_app

    if sidejob_app.is_active(character):
        return vk_keyboard([[("sidejob abort", t("kb_sidejob_exit", lang))]], lang)

    # смена на стройке (0083): доступна только отмена — никаких меню космопорта
    from app import station as station_app

    if station_app.is_working(character):
        return vk_keyboard([[("build cancel", t("kb_build_abort", lang))]], lang)''')

rep("app/keyboards.py", '''    if hall == "hq":
        from app import sidejob as sidejob_app

        # Штаб: задания и подработка. Арена и босс переехали в «Операции»,
        # магазин — в мини-апп (кнопки open_app нельзя ставить в ряд из 3 — VK 911).
        if sidejob_app.is_active(_char):
            hq_rows: list[list[Any]] = [
                ["quests"],
                [("sidejob abort", t("kb_sidejob_abort", lang))],
            ]
        else:
            hq_rows = [
                ["quests"],
                [("sidejob", t("kb_sidejob", lang)), ("war", t("kb_war", lang))],
                [("top", t("kb_rating", lang))],  # рейтинг капитанов — в Штаб (ТЗ)
                [("chat", t("kb_chat", lang))],
            ]
        # доступное задание цепочки — кнопка «Принять» прямо в Штабе
        if (character.tutorial_state or {}).get("quest_accept_next"):
            from app import quests as quests_mod

            for _state, quest in (await quests_mod.available_quests(session, character))[:2]:
                hq_rows.append([(f"accept {quest.code}", t("kb_accept_quest", lang, name=quest.name))])
        pool = []
        # принятие доступных заданий и переключение отслеживания — прямо кнопками;
        # покупки переехали в мини-апп (раздел «Магазин»)
        from app import quests as quests_mod

        for _state, quest in await quests_mod.available_quests(session, character):
            pool.append([(f"accept {quest.code}", t("kb_accept_quest", lang, name=quest.name))])
        for _state, quest in await quests_mod.active_quests(session, character):
            if quest.code != character.tracked_quest:
                pool.append([(f"track {quest.code}", t("kb_track_quest", lang, name=quest.name))])
        # кнопки заданий — после того, как игрок открыл список («Задания»),
        # либо сразу, если цепочка сама предложила следующее задание
        if not _quest_buttons_visible(character):
            pool = [row for row in pool if not row[0][0].startswith(("accept ", "track "))]
        page_rows, page, total = _paginate(pool, character.hall_page)
        hq_rows += transfer_rows + page_rows
        if total > 1:
            hq_rows.append([("page next", t("kb_page_next", lang, n=page + 1, total=total))])
        hq_rows.append([("hall main", t("kb_hall_main", lang))])
        return vk_keyboard(hq_rows, lang)''',
'''    if hall == "hq":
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
        return vk_keyboard(hq_rows[:10], lang)''')
