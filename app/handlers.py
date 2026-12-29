"""Реестр игровых команд (общий для VK- и консольного адаптера). Все тексты — i18n.

Разделение скоупов (ТЗ: последовательность команд):
- account-команды (start/factions) — до создания персонажа, lock на аккаунт;
- character-команды — после создания, lock на персонажа, язык из characters.lang.
"""
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

import app.quests as quests_mod
from app import battles, characters, crafting, economy, expeditions, market, modules, stores
from app.bus import CommandContext, CommandResult
from app.locale import t
from app.models_game import (
    Account,
    Battle,
    Character,
    ExpeditionEvent,
    Faction,
    FactionEvent,
    FactionEventParticipant,
    RecipeTemplate,
)
from core.errors import DomainError

# --- account scope ------------------------------------------------------------

async def _account(session: AsyncSession, ctx: CommandContext) -> Account:
    assert ctx.account_id is not None
    account = await session.get(Account, ctx.account_id)
    assert account is not None
    return account


async def cmd_intro(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    """Кнопка «Начать»: обзор игры. Шаг онбординга хранится на аккаунте."""
    account = await _account(session, ctx)
    account.onboarding = {**account.onboarding, "step": "intro"}
    await session.flush()
    return CommandResult(message=t("intro_overview"))


async def cmd_intro2(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    """Кнопка «Продолжить»: предыстория галактики + выбор фракции (кнопки)."""
    account = await _account(session, ctx)
    account.onboarding = {**account.onboarding, "step": "intro2"}
    await session.flush()
    return CommandResult(message=t("intro_lore"))


async def cmd_join(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    """Просмотр фракции (ещё НЕ выбор): полная история + кнопка подтверждения.

    Игрок не должен выбирать вслепую: join показывает описание, выбор
    фиксируется только явным «pick».
    """
    account = await _account(session, ctx)
    code = str(args.get("rest", "")).strip()
    faction = await characters.get_faction_by_code(session, code)
    if faction is None:
        raise DomainError("unknown_faction", t("start_no_factions"))
    account.onboarding = {"step": "preview", "preview": faction.code}
    await session.flush()
    return CommandResult(
        message=f"{faction.name}\n\n{faction.description}\n\n" + t("join_preview_hint")
    )


async def cmd_pick(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    """Подтверждение фракции: запрос имени капитана (следующее сообщение — имя)."""
    account = await _account(session, ctx)
    code = str(args.get("rest", "")).strip()
    faction = await characters.get_faction_by_code(session, code)
    if faction is None:
        raise DomainError("unknown_faction", t("start_no_factions"))
    account.onboarding = {"step": "join", "faction": faction.code}
    await session.flush()
    low = int(await stores.get_param(session, "names.min_length", 3))
    high = int(await stores.get_param(session, "names.max_length", 24))
    return CommandResult(
        message=t("pick_confirmed", faction=faction.name)
        + "\n"
        + t("join_prompt_name", low=low, high=high)
    )


async def cmd_ui(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    """Перезагрузка интерфейса: любой ответ бота несёт актуальную клавиатуру,
    поэтому короткое «ui» — способ вернуть кнопки, если они не подгрузились."""
    character = (
        await characters.get_active_character(session, ctx.account_id)
        if ctx.account_id is not None
        else None
    )
    lang = character.lang if character is not None else "ru"
    return CommandResult(message=t("ui_reloaded", lang))


async def cmd_factions(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    factions = await characters.list_factions(session)
    if not factions:
        return CommandResult(message=t("factions_empty"))
    lines = [f"{f.code} — {f.name}" for f in factions]
    return CommandResult(
        message=t("factions_title") + "\n" + "\n".join(lines),
        data={"factions": [{"code": f.code, "name": f.name} for f in factions]},
    )


async def cmd_start(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    assert ctx.account_id is not None
    text = str(args.get("text", "")).strip()

    if not text:  # «Начать» без аргументов — шаг онбординга (как кнопка)
        return await cmd_intro(session, ctx, args)

    name, faction_code = text, None
    parts = text.rsplit(maxsplit=1)
    if len(parts) == 2 and await characters.get_faction_by_code(session, parts[1]):
        name, faction_code = parts[0], parts[1]

    if not name:
        return await cmd_intro(session, ctx, args)
    if faction_code is None:
        factions = await characters.list_factions(session)
        lines = [f"{f.code} — {f.name}" for f in factions]
        return CommandResult(
            message=t("start_choose", name=name, factions="\n".join(lines)),
            data={"need_faction": True, "name": name},
        )

    character = await characters.create_character(
        session, account_id=ctx.account_id, name=name, faction_code=faction_code
    )
    faction = await characters.get_faction_by_code(session, faction_code)
    return CommandResult(
        message=t(
            "start_created",
            name=character.name,
            faction=faction.name if faction else faction_code,
        ),
        data={"character_id": str(character.id)},
    )


# --- character scope ----------------------------------------------------------

async def _load(session: AsyncSession, ctx: CommandContext) -> Character:
    assert ctx.character_id is not None
    return await characters.load_character(session, ctx.character_id)


async def cmd_me(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    lang = character.lang
    faction_row = await session.get(Faction, character.faction_id)
    from app import luck as luck_app
    from app import reputation as reputation_app

    rep_block = await reputation_app.describe_reputations(session, character)
    from app.characters import list_inventory

    _, inv = await list_inventory(session, character.id)
    cores = sum(int(r.qty) for r in inv if r.code == "module_core")
    message = t(
        "profile",
        lang,
        name=character.name,
        faction=faction_row.name if faction_row else "?",
        xp=cores,
        luck=await luck_app.effective_luck(session, character),
    )
    if rep_block:
        message += "\n\n" + t("rep_block_title", lang) + "\n" + rep_block
    from app import modules as modules_app

    stats = await modules_app.effective_combat_stats(session, character)
    message += "\n\n" + t(
        "profile_combat",
        lang,
        might=stats["might"],
        cc=stats["crit_chance_pct"],
        cd=stats["crit_damage_pct"],
        acc=stats["accuracy"],
        eva=stats["evasion"],
        bp=await modules_app.character_combat_potential(session, character),
    )
    message += "\n" + t(
        "profile_pvp", lang,
        rating=character.pvp_rating, wins=character.pvp_wins, losses=character.pvp_losses,
    )
    return CommandResult(
        message=message,
        data={
            "name": character.name,
            "faction": faction_row.code if faction_row else None,
            "module_cores": cores,
        },
    )


async def cmd_inv(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    lang = character.lang
    kind = str(args.get("kind", "ship"))
    if kind not in ("ship", "warehouse", "waiting"):
        raise DomainError("bad_kind", t("inv_bad_kind", lang))
    inventory, rows = await characters.list_inventory(session, character.id, kind)
    if not rows:
        return CommandResult(message=t("inv_empty", lang))
    limit = inventory.size_limit if inventory.size_limit is not None else "∞"
    totals: dict[str, int] = {}
    names: dict[str, str] = {}
    for r in rows:
        totals[r.code] = totals.get(r.code, 0) + int(r.qty)
        names[r.code] = r.name
    lines = [t("inv_item", lang, qty=q, name=names[c], code=c) for c, q in totals.items()]
    return CommandResult(
        message=t("inv_header", lang, kind=kind, used=len(rows), limit=limit) + "\n" + "\n".join(lines),
        data={"kind": kind, "items": [r.__dict__ for r in rows]},
    )


async def cmd_ship(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    lang = character.lang
    ship, template = await characters.get_ship(session, character.id)
    from app import modules as modules_app

    return CommandResult(
        message=t(
            "ship_card",
            lang,
            name=template.name,
            hull=ship.current_hull,
            max=await modules_app.effective_max_hull(session, character),
            mal=ship.malfunctions,
            fuel=ship.fuel,
            status=ship.status,
        ),
        data={
            "hull": ship.current_hull,
            "max_hull": await modules_app.effective_max_hull(session, character),
            "malfunctions": ship.malfunctions,
            "fuel": ship.fuel,
            "status": ship.status,
        },
    )


# --- этап 3: экспедиции ---------------------------------------------------------


async def cmd_exp(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    lang = character.lang
    expedition = await expeditions.get_ongoing_expedition(session, character.id)
    if expedition is None:
        return CommandResult(message=t("exp_not_started", lang))
    if expedition.status == "returning":
        return CommandResult(
            message=t(
                "exp_returning",
                lang,
                reason=expedition.return_reason,
                depth=expedition.depth,
                fuel=expedition.fuel_remaining,
            )
        )
    from datetime import UTC, datetime

    if expedition.patch_eta is not None:  # идёт ремонт — состояние + остаток времени
        wait = max(1, int((expedition.patch_eta - datetime.now(UTC)).total_seconds()) + 1)
        return CommandResult(
            message=await expeditions.describe_ship_status(session, character)
            + "\n\n"
            + t("patch_eta_line", lang, wait=wait)
        )
    offered = await expeditions._current_offered_event(session, expedition)
    if offered is not None:
        return CommandResult(message=expeditions.describe_event(offered, lang=lang))
    if expedition.next_event_at is not None and expedition.next_event_at > datetime.now(UTC):
        wait = int((expedition.next_event_at - datetime.now(UTC)).total_seconds()) + 1
        return CommandResult(
            message=await expeditions.describe_travel(session, character, expedition)
            + "\n\n"
            + t("travel_eta", lang, wait=wait)
        )
    low = int(await stores.get_param(session, "danger.low_max", 3))
    high = int(await stores.get_param(session, "danger.high_min", 7))
    last = await session.scalar(
        sa.select(ExpeditionEvent)
        .where(ExpeditionEvent.expedition_id == expedition.id)
        .order_by(ExpeditionEvent.seq.desc())
        .limit(1)
    )
    text = t(
        "exp_active",
        lang,
        depth=expedition.depth,
        fuel=expedition.fuel_remaining,
        start=expedition.fuel_at_start,
    )
    if last is not None and last.status == "resolved":
        text += "\n\n" + expeditions.describe_event(last, lang=lang, low_max=low, high_min=high)
    text += "\n\n" + t("exp_hint", lang)
    return CommandResult(message=text)


async def cmd_launch(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    expedition = await expeditions.launch_expedition(session, character)
    # вместо текста запуска — состояние корабля (тот же блок, что и после событий)
    return CommandResult(
        message=await expeditions.describe_ship_status(session, character),
        data={"expedition_id": str(expedition.id)},
        image_pack="between_events",
    )


async def cmd_go(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    lang = character.lang
    event, note = await expeditions.proceed(session, character)
    if event is None:
        return CommandResult(message=note, image_pack="travel")
    low = int(await stores.get_param(session, "danger.low_max", 3))
    high = int(await stores.get_param(session, "danger.high_min", 7))
    text = expeditions.describe_event(event, lang=lang, low_max=low, high_min=high)
    if note:
        text = note + "\n" + text
    return CommandResult(message=text)


async def cmd_choice(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    key = str(args.get("key", "")).strip()
    if not key:
        raise DomainError("bad_choice", t("choice_missing_arg", character.lang))
    event = await expeditions.resolve_choice(session, character, key)
    from app.battles import battle_image_pack, get_active_battle

    active_battle = await get_active_battle(session, character.id)
    if active_battle is not None:
        # бой начался: без повтора названия/описания события и «Исхода» (ТЗ) —
        # только строки исхода («Вы вступили в бой…»); HP — отдельным сообщением
        effects = (event.resolution or {}).get("effects") or []
        message = "\n".join(str(e) for e in effects) or t("battle_join", character.lang, name="?")
        return CommandResult(
            message=message, image_pack=await battle_image_pack(session, active_battle)
        )
    return CommandResult(
        message=expeditions.describe_event(event, lang=character.lang, header=False),
        image_pack=None,
    )


async def cmd_waitabort(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    from app import eventgames

    return CommandResult(message=await eventgames.abort_wait(session, character))


async def cmd_searchgo(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    from app import eventgames

    return CommandResult(message=await eventgames.search_go(session, character))


async def cmd_searchtake(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    from app import eventgames

    return CommandResult(message=await eventgames.search_take(session, character))


async def cmd_searchleave(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    from app import eventgames

    return CommandResult(message=await eventgames.search_leave(session, character))


async def cmd_dodge(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    from app import eventgames

    return CommandResult(message=await eventgames.dodge_evade(session, character))


async def cmd_sidejob(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    """Подработка в Штабе (ТЗ): смена 6ч; «sidejob abort» — прервать без награды."""
    from app import sidejob

    character = await _load(session, ctx)
    lang = character.lang
    rest = str(args.get("rest", "")).strip().lower()
    if rest in ("abort", "отмена", "прервать"):
        await sidejob.abort(session, character)
        return CommandResult(message=t("sidejob_aborted", lang))
    ends_at = await sidejob.start(session, character)
    hours = round((ends_at - datetime.now(UTC)).total_seconds() / 3600)
    return CommandResult(message=t("sidejob_started", lang, hours=hours))


async def cmd_pvppeace(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    from app import pvp as pvp_app

    return CommandResult(message=await pvp_app.respond_peace(session, character, accept=True))


async def cmd_pvpfight(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    from app import pvp as pvp_app

    return CommandResult(message=await pvp_app.respond_peace(session, character, accept=False))


async def cmd_arena(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    """Арена: встать в очередь / выйти (переключатель); при нахождении пары — бой."""
    character = await _load(session, ctx)
    from app import pvpreal

    if character.arena_queued_at is None:
        text = await pvpreal.arena_join(session, character)
    else:
        text = await pvpreal.arena_leave(session, character)
    return CommandResult(message=text)


async def cmd_challenge(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    """Личный вызов: «вызов <имя капитана>»."""
    character = await _load(session, ctx)
    from app import pvpreal

    name = str(args.get("name", "")).strip()
    text = await pvpreal.challenge_send(session, character, name)
    return CommandResult(message=text)


async def cmd_chaccept(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    from app import pvpreal

    return CommandResult(message=await pvpreal.challenge_accept(session, character))


async def cmd_chdecline(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    from app import pvpreal

    return CommandResult(message=await pvpreal.challenge_decline(session, character))


async def cmd_decline(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    lang = character.lang
    short_id = str(args.get("id", "")).strip()
    if short_id:
        await economy.reject_transfer(session, character, short_id)
        return CommandResult(message=t("decline_transfer", lang))
    event = await expeditions.decline_event(session, character)
    return CommandResult(
        message=t("decline_event", lang, name=event.snapshot.get("name", "?"))
    )


async def cmd_return(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    await expeditions.request_return(session, character)
    from app import tips

    await tips.send_tip(session, character)  # отдельное сообщение с задержкой (ТЗ)
    return CommandResult(
        message=t("return_started", character.lang), image_pack="port_arrival"
    )


# --- этап 4: бой -----------------------------------------------------------------


async def _battle_message(
    session: AsyncSession, battle: Battle, *, header: bool = False, lang: str = "ru"
) -> str:
    """Экран боя. header=True — вступительный (характеристики сторон, ещё не ход 1);
    иначе — итог раунда: действия сверху, HP-блоки ниже. Финал — отдельное сообщение."""
    if battle.status in ("won", "lost", "retreated"):
        return await battles.describe_battle_outcome(session, battle, lang)
    if header:
        return await battles.describe_battle(session, battle, lang=lang)
    return await battles.describe_round_result(session, battle, lang=lang)


async def _battle_pack(session: AsyncSession, battle: Battle) -> str | None:
    """Пак картинки боя: только финал — победа/поражение (ТЗ).

    Раунды идут без картинок; картинка врага — один раз при вступлении в бой
    (сообщение «Вы вступили в бой», см. cmd_choice / arrive_event)."""
    if battle.status == "won":
        return "victory"
    if battle.status == "lost":
        return "defeat"
    return None


async def cmd_attack(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    from app import pvpreal

    pvp_battle = await pvpreal.active_battle_for(session, character.id)
    if pvp_battle is not None:
        import random

        summary = await pvpreal.attack(session, character, rng=random.Random())
        return CommandResult(message=summary, image_pack="battle")
    battle = await battles.player_attack(session, character)
    return CommandResult(
        message=await _battle_message(session, battle, lang=character.lang),
        image_pack=await _battle_pack(session, battle),
    )


async def cmd_use(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    code = str(args.get("code", "")).strip()
    if not code:
        raise DomainError("no_item", t("craft_bad", character.lang))
    from app import pvpreal

    pvp_battle = await pvpreal.active_battle_for(session, character.id)
    if pvp_battle is not None:
        import random

        summary = await pvpreal.use_item(session, character, code, rng=random.Random())
        return CommandResult(message=summary, image_pack="battle")
    battle = await battles.player_use_item(session, character, code)
    return CommandResult(
        message=await _battle_message(session, battle, lang=character.lang),
        image_pack=await _battle_pack(session, battle),
    )


async def cmd_retreat(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    from app import pvpreal

    pvp_battle = await pvpreal.active_battle_for(session, character.id)
    if pvp_battle is not None:
        summary = await pvpreal.surrender(session, character)
        return CommandResult(message=summary, image_pack="defeat")
    battle = await battles.player_retreat(session, character)
    return CommandResult(
        message=await _battle_message(session, battle, lang=character.lang),
        image_pack=await _battle_pack(session, battle),
    )


async def cmd_battle(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    battle = await battles.get_active_battle(session, character.id)
    if battle is None:
        return CommandResult(message=t("battle_none", character.lang))
    return CommandResult(
        message=await _battle_message(session, battle, header=True, lang=character.lang)
    )


async def cmd_battle_log(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    lang = character.lang
    battle = await battles.get_active_battle(session, character.id)
    if battle is None:
        return CommandResult(message=t("battle_none", lang))
    turns = await battles.battle_journal(session, battle, limit=10)
    lines = [t("blog_turn", lang, no=tr.turn_no, actor=tr.actor, summary=tr.summary) for tr in turns]
    for tr in turns:
        for entry in tr.log:
            lines.append(t("blog_detail", lang, entry=entry))
    return CommandResult(message=t("blog_header", lang) + "\n" + "\n".join(lines))


# --- этап 5: модули и развитие ----------------------------------------------------


async def cmd_mods(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    lang = character.lang
    mods = await modules.list_modules(session, character)
    if not mods:
        return CommandResult(message=t("mods_empty", lang))
    cores = next((m["owned_cores"] for m in mods), 0)
    lines = [t("mods_header", lang, xp=cores, resets=character.build_resets)]
    for m in mods:
        status = (
            t("mods_status_slot", lang, slot=m["slot"])
            if m["installed"]
            else t("mods_status_inv", lang)
        )
        extra = ""
        if m["attack_bonus"]:
            extra = t("mods_extra_attack", lang, bonus=m["attack_bonus"])
        if m["ability"]:
            extra += t("mods_extra_ability", lang, cmd=m["ability"].get("combat_cmd"))
        res = ", ".join(f"{r.get('name', r['code'])}×{r['qty']}" for r in m["next_level_resources"])
        lines.append(
            t(
                "mods_item",
                lang,
                code=m["code"],
                kind=m["kind"],
                name=m["name"],
                level=m["level"],
                xp=m["cores_invested"],
                status=status,
                extra=extra,
            )
            + f"\n— далее: {m['next_level_cores']} ядер" + (f" + {res}" if res else "")
        )
    lines.append(t("mods_hint", lang))
    return CommandResult(message="\n".join(lines))


async def cmd_install(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    code = str(args.get("code", "")).strip()
    if not code:
        raise DomainError("no_module", t("module_missing", character.lang, cmd="install"))
    await modules.install_module(session, character, code)
    return CommandResult(message=t("install_ok", character.lang, code=code))


async def cmd_uninstall(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    code = str(args.get("code", "")).strip()
    if not code:
        raise DomainError("no_module", t("module_missing", character.lang, cmd="uninstall"))
    await modules.uninstall_module(session, character, code)
    return CommandResult(message=t("uninstall_ok", character.lang, code=code))


async def cmd_upgrade(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    """Апгрейд: модуль на +1 уровень (ядра) ИЛИ система корабля (крафт по таймеру)."""
    character = await _load(session, ctx)
    code = str(args.get("code", "")).strip()
    if not code:
        raise DomainError("bad_args", t("train_bad", character.lang))
    aliases = {
        "might": "weapons", "hull": "armor", "мощь": "weapons", "прочность": "armor",
        "орудия": "weapons", "броня": "armor", "двигатель": "engine", "навигация": "nav",
    }
    track = aliases.get(code.lower(), code.lower())
    if track in ("weapons", "armor", "engine", "nav"):
        from app import ships as ships_app

        result = await ships_app.start_system_upgrade(session, character, track)
        spec = ships_app.SHIP_SYSTEMS[track]
        return CommandResult(
            message=(
                f"🔩 «{spec['name']}»: улучшение до ур. {result['level']} запущено "
                f"({result['cost']['minutes']} мин). Материалы и ядра списаны. "
                f"Команда «улучшить ускорить» — завершить сразу за Эоны."
            )
        )
    if code.lower() in ("ускорить", "rush"):
        from app import ships as ships_app

        result = await ships_app.rush_system_upgrade(session, character)
        spec = ships_app.SHIP_SYSTEMS[result["track"]]
        return CommandResult(
            message=(
                f"⚡ Ускорение за {result['rush_eon']} Эонов: "
                f"«{spec['name']}» — ур. {result['level']}!"
            )
        )
    result = await modules.upgrade_module(session, character, code)
    res_line = ""
    if result["resources"]:
        names = ", ".join(f"{m['code']} ×{m['qty']}" for m in result["resources"])
        res_line = f" + рег-ресурсы: {names}."
    return CommandResult(
        message=t(
            "upgrade_ok", character.lang,
            code=code, level=result["level"], cores=result["cores_cost"],
        ) + res_line
    )


async def cmd_help(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    lang = (await _load(session, ctx)).lang
    text = (
        "🧭 Памятка капитана\n"
        "— Все действия доступны кнопками меню; в мини-приложении — крафт, оснащение, склад и улучшение систем.\n"
        "— Инвентарь: inv (склад в космопорте — inv warehouse).\n"
        "— Модули: mods — список с кодами в скобках; install <код> / uninstall <код>; upgrade <код>.\n"
        "— Рецепты: recipes (рядом с каждым рецептом указана команда крафта).\n"
        "— Магазин: shop, покупка buy <код>. Подработка: sidejob. Рейтинг: топ.\n"
        "— Если застряли: return — досрочный возврат из экспедиции (вне события).\n"
        "Краткая версия команд на английском: help"
    )
    if lang == "en":
        text = (
            "🧭 Captain cheat sheet\n"
            "— Use menu buttons or the mini app for crafting, modules and upgrades.\n"
            "— Inventory: inv; modules: mods; recipes: recipes; shop: shop; buy <code>.\n"
            "— Module install/remove: install <code> / uninstall <code>; upgrade <code>."
        )
    return CommandResult(message=text)


async def cmd_resetbuild(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    returned = await modules.reset_build(session, character)
    return CommandResult(
        message=t("reset_ok", character.lang, returned=returned)
    )


async def cmd_ability(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    cmd = str(args.get("cmd", "")).strip()
    battle = await battles.player_ability(session, character, cmd)
    return CommandResult(message=await _battle_message(session, battle, lang=character.lang))


# --- этап 6: крафт и склад ---------------------------------------------------------


async def cmd_recipes(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    lang = character.lang
    recipes = await crafting.list_recipes(session, character)
    if not recipes:
        return CommandResult(message=t("recipes_empty", lang))
    blocks = [t("recipes_title", lang)]

    def _block(r: dict[str, Any]) -> str:
        mats = ", ".join(
            t("recipe_mat_item", lang, name=m["name"], have=min(m["have"], m["need"]), need=m["need"])
            for m in r["materials"]
        )
        status = t("recipe_ready", lang) if r["can_craft"] else t("recipe_no_materials", lang)
        block = t(
            "recipe_line",
            lang,
            name=r["name"],
            qty=r["result"]["qty"],
            result=r["result"]["name"],
            duration=r["duration_sec"],
        )
        if mats:
            block += "\n" + t("recipe_materials", lang, list=mats)
        if r["result"].get("effect"):
            block += "\n⚡ " + str(r["result"]["effect"])
        block += f"\n— команда: craft {r['code']}"
        return block + "\n" + status

    # разделы (ТЗ): расходуемое/ремонт/усиления; модули; компоненты
    sections = [
        ("recipes_sec_consumables", {"consumable", "repair_kit", "buff"}),
        ("recipes_sec_supplies", {"supply"}),
        ("recipes_sec_modules", {"module_active", "module_passive"}),
        ("recipes_sec_components", {"component", "resource", "special", "trade"}),
    ]
    for sec_key, cats in sections:
        group = [r for r in recipes if (r["result"].get("category") or "special") in cats]
        if not group:
            continue
        blocks.append(t(sec_key, lang) + "\n\n" + "\n\n".join(_block(r) for r in group))
    jobs = await crafting.running_jobs(session, character)
    if jobs:
        blocks.append(t("recipes_slots", lang, used=len(jobs), total=character.craft_slots))
    blocks.append(t("recipes_craft_hint", lang))
    return CommandResult(message="\n\n".join(blocks))


async def cmd_craft(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    lang = character.lang
    code = str(args.get("code", "")).strip()
    if not code:
        raise DomainError("bad_args", t("craft_bad", character.lang))
    raw_qty = str(args.get("qty", "1")).strip().lower()
    if raw_qty in ("all", "всё", "все"):
        # «всё»: максимум, на что хватит материалов
        _, rows = await characters.list_inventory(session, character.id)
        owned: dict[str, int] = {}
        for r in rows:
            owned[r.code] = owned.get(r.code, 0) + int(r.qty)
        recipe_row = next(
            (r for r in await crafting.list_recipes(session, character) if r["code"] == code),
            None,
        )
        if recipe_row is None:
            raise DomainError("unknown_recipe", f"Неизвестный рецепт: {code}")
        qty = crafting.max_craftable(recipe_row["materials"], owned)
        if qty < 1:
            raise DomainError("missing_materials", t("recipe_no_materials", lang))
    else:
        try:
            qty = max(1, int(raw_qty))
        except ValueError:
            raise DomainError("bad_args", t("craft_bad", lang)) from None
    recipe = await session.scalar(
        sa.select(RecipeTemplate).where(RecipeTemplate.code == code)
    )
    name = recipe.name if recipe else code
    job = await crafting.start_craft(session, character, code, qty=qty)
    if job is None:  # расходники и баффы крафтятся мгновенно
        if recipe is not None and recipe.result_buff:
            return CommandResult(
                message=(
                    f"✨ Бонус применён к кораблю: «{name}» (×{qty}). "
                    "Эффект уже действует — отдельного предмета в инвентаре нет."
                )
            )
        return CommandResult(message=t("craft_instant_ok", lang, name=name, qty=qty))
    return CommandResult(
        message=t(
            "craft_started",
            lang,
            name=name,
            qty=qty,
            seconds=int((job.finishes_at - job.started_at).total_seconds()),
        )
    )


async def cmd_crafting(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    lang = character.lang
    jobs = await crafting.running_jobs(session, character)
    if not jobs:
        return CommandResult(message=t("crafting_empty", lang))
    lines = [t("crafting_slots", lang, used=len(jobs), total=character.craft_slots)]
    for idx, job in enumerate(jobs, start=1):
        recipe = await session.get(RecipeTemplate, job.recipe_id)
        lines.append(
            t("crafting_item", lang, idx=idx, name=recipe.name if recipe else "?", time=f"{job.finishes_at:%H:%M:%S}")
        )
    lines.append(t("crafting_hint", lang))
    return CommandResult(message="\n".join(lines))


async def cmd_craft_cancel(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    index = int(args.get("index", 0))
    text = await crafting.cancel_craft(session, character, index)
    return CommandResult(message=text)


async def cmd_store(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    lang = character.lang
    code = str(args.get("code", "")).strip()
    qty = int(args.get("qty", 0))
    if not code or qty <= 0:
        raise DomainError("bad_args", t("store_bad", lang))
    await crafting.store_item(session, character, code, qty)
    return CommandResult(message=t("store_ok", lang, qty=qty, code=code))


async def cmd_take(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    lang = character.lang
    code = str(args.get("code", "")).strip()
    qty = int(args.get("qty", 0))
    if not code or qty <= 0:
        raise DomainError("bad_args", t("take_bad", lang))
    await crafting.take_item(session, character, code, qty)
    return CommandResult(message=t("take_ok", lang, qty=qty, code=code))


# --- этап 7: экономика -------------------------------------------------------------


async def cmd_wallet(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    eon = await economy.get_wallet(session, character.id, economy.EON)
    quant = await economy.get_wallet(session, character.id, economy.QUANT)
    return CommandResult(
        message=t(
            "wallet",
            character.lang,
            eon=eon.balance,
            eon_r=eon.reserved,
            quant=quant.balance,
            quant_r=quant.reserved,
        )
    )


async def cmd_send(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    lang = character.lang
    name = str(args.get("name", "")).strip()
    amount = int(args.get("amount", 0))
    if not name or amount <= 0:
        raise DomainError("bad_args", t("send_bad", lang))
    recipient = await economy.find_recipient(session, name)
    transfer = await economy.create_transfer(session, character, recipient, quant=amount)
    if transfer.status == "pending_confirmation":
        return CommandResult(message=t("send_pending", lang, name=recipient.name))
    return CommandResult(message=t("send_ok", lang, amount=amount, name=recipient.name))


async def cmd_senditem(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    lang = character.lang
    name = str(args.get("name", "")).strip()
    code = str(args.get("code", "")).strip()
    qty = int(args.get("qty", 0))
    if not name or not code or qty <= 0:
        raise DomainError("bad_args", t("senditem_bad", lang))
    recipient = await economy.find_recipient(session, name)
    transfer = await economy.create_transfer(
        session, character, recipient, items=[{"code": code, "qty": qty}]
    )
    if transfer.status == "pending_confirmation":
        return CommandResult(message=t("senditem_pending", lang, name=recipient.name))
    return CommandResult(message=t("senditem_ok", lang, qty=qty, code=code, name=recipient.name))


async def cmd_inbox(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    lang = character.lang
    pending = await economy.pending_transfers(session, character)
    if not pending:
        return CommandResult(message=t("inbox_empty", lang))
    lines = []
    for transfer in pending:
        lines.append(
            t(
                "inbox_item",
                lang,
                id8=transfer.id.hex[:8],
                sender=transfer.from_id,
                quant=transfer.payload.get("quant", 0),
                items=sum(int(i["qty"]) for i in transfer.payload.get("items", [])),
            )
        )
    lines.append(t("inbox_hint", lang))
    return CommandResult(message=t("inbox_title", lang) + "\n" + "\n".join(lines))


async def cmd_confirm(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    short_id = str(args.get("id", "")).strip()
    await economy.confirm_transfer(session, character, short_id)
    return CommandResult(message=t("confirm_ok", character.lang))


async def cmd_sell(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    code = str(args.get("code", "")).strip()
    qty = int(args.get("qty", 0))
    price = int(args.get("price", 0))  # цена за 1 шт. — тот же маркет, что в Mini App
    lot = await market.create_market_lot(
        session, character, item_code=code, qty=qty, unit_price=price
    )
    return CommandResult(
        message=t(
            "sell_ok",
            character.lang,
            qty=lot.qty,
            code=code,
            price=price,
            id8=lot.id.hex[:8],
        )
    )


async def cmd_lots(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    lang = character.lang
    lots = await market.list_lots(session)
    if not lots:
        return CommandResult(message=t("lots_empty", lang))
    lines = []
    for lot in lots:
        mine = t("lots_mine", lang) if lot.seller_id == character.id else ""
        if lot.unit_price_quant is not None:
            unit = int(lot.unit_price_quant)
            lines.append(
                t(
                    "lots_item_fixed",
                    lang,
                    id8=lot.id.hex[:8],
                    qty=lot.qty,
                    code=lot.item_code,
                    unit=unit,
                    total=unit * lot.qty,
                    mine=mine,
                )
            )
        else:  # легаси-лоты со ставками (до истечения)
            top = t("lots_top", lang, top=lot.top_bid) if lot.top_bid else ""
            lines.append(
                t(
                    "lots_item",
                    lang,
                    id8=lot.id.hex[:8],
                    qty=lot.qty,
                    code=lot.item_code,
                    min=lot.min_price_quant,
                    top=top,
                    mine=mine,
                )
            )
    return CommandResult(message=t("lots_title", lang) + "\n" + "\n".join(lines))


async def cmd_lotbuy(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    lot_id = str(args.get("lot_id", "")).strip()
    result = await market.buy_lot_fixed(session, character, lot_id)
    return CommandResult(
        message=t("lotbuy_ok", character.lang, qty=result["bought"], total=result["spent"])
    )


async def cmd_bid(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    lot_id = str(args.get("lot_id", "")).strip()
    amount = int(args.get("amount", 0))
    lot = await market.place_bid(session, character, lot_id, amount)
    key = "bid_buyout" if lot.status == "sold" else "bid_ok"
    return CommandResult(
        message=t(key, character.lang, code=lot.item_code, amount=amount)
    )


async def cmd_lot_cancel(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    lot_id = str(args.get("lot_id", "")).strip()
    text = await market.cancel_lot(session, character, lot_id)
    return CommandResult(message=text)


async def cmd_market(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    lang = character.lang
    side = str(args.get("side", "")).strip()
    if side:
        amount = int(args.get("amount", 0))
        price = int(args.get("price", 0))
        order = await market.place_eon_order(
            session, character, side=side, amount=amount, price=price
        )
        return CommandResult(
            message=t(
                "market_order",
                lang,
                side=side,
                amount=amount,
                price=price,
                id8=order.id.hex[:8],
            )
        )
    reference = int(await stores.get_param(session, "market.reference_price_quant", 1000))
    return CommandResult(message=t("market_help", lang, reference=reference))


async def cmd_shop(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    lang = character.lang
    offers = await market.list_offers(session)
    if not offers:
        return CommandResult(message=t("shop_empty", lang))
    packs = [o for o in offers if o.kind == "pack"]
    subs = [o for o in offers if o.kind == "subscription"]
    blocks = [t("shop_title", lang)]
    if packs:
        lines = [t("shop_section_rub", lang)]
        for offer in packs:
            lines.append("— " + await market.offer_title(session, offer, lang))
        blocks.append("\n".join(lines))
    if subs:
        lines = [t("shop_section_eon", lang)]
        for offer in subs:
            lines.append(
                "— " + await market.offer_title(session, offer, lang) + t("shop_price_eon", lang, price=offer.price_eon)
            )
        blocks.append("\n".join(lines))
    blocks.append(t("shop_hint", lang))
    return CommandResult(message="\n\n".join(blocks))


async def cmd_buy(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    lang = character.lang
    code = str(args.get("code", "")).strip()
    from app.models_game import ShopOffer

    offer = await session.scalar(
        sa.select(ShopOffer).where(ShopOffer.code == code, ShopOffer.status == "published")
    )
    if offer is None:
        raise DomainError("unknown_offer", t("shop_unknown", lang, code=code))

    if offer.kind == "pack":
        # паки Эонов — за рубли через платёжного провайдера (заказ + pay_url)
        from adapters.payments.mock import provider_from_settings
        from app import payments
        from app.config import get_settings

        order = await payments.create_order(
            session,
            character,
            offer_code=code,
            provider=provider_from_settings(get_settings()),
        )
        return CommandResult(
            message=t("buy_pack_order", lang, eons=order.eons, rub=order.amount_rub, url=order.pay_url),
            data={"order_id": str(order.id)},
        )

    purchase = await market.buy_offer(session, character, code)
    if offer.kind == "title":
        from app import titles as titles_app

        name = titles_app.TITLES.get(str(offer.payload.get("title_code", "")), "титул")
        return CommandResult(
            message=(
                f"🎖 Титул «{name}» куплен за {offer.price_eon} Эонов! "
                "Экипировать: «титул код» (список — команда «титул»)."
            ),
            data={"purchase_id": str(purchase.id)},
        )
    if offer.kind == "items":
        return CommandResult(
            message=f"📦 Набор «{code}» куплен за {offer.price_eon} Эонов. Содержимое — в инвентаре.",
            data={"purchase_id": str(purchase.id)},
        )
    days = market.SUB_DURATION.get(str(offer.payload.get("kind", code)), "?")
    return CommandResult(
        message=t("buy_sub_ok", lang, days=days, price=offer.price_eon),
        data={"purchase_id": str(purchase.id)},
    )


HALL_TITLES = {
    "main": "hall_main",
    "workshop": "hall_workshop",
    "hq": "hall_hq",
    "ops": "hall_ops",
    "boss": "hall_boss",
    "boss_contrib": "hall_boss_contrib",
    "threat": "hall_threat",
    "threat_act": "hall_threat_act",
    "war": "hall_war",
    "war_supply": "hall_war_supply",
}


async def cmd_hall(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    """Навигация по залам космопорта (только в порту)."""
    character = await _load(session, ctx)
    lang = character.lang
    hall = str(args.get("rest", "")).strip() or "main"
    if hall not in HALL_TITLES:
        raise DomainError("bad_hall", t("bad_hall", lang))
    if await expeditions.get_ongoing_expedition(session, character.id) is not None:
        raise DomainError("expedition_ongoing", t("hall_in_expedition", lang))
    character.hall = hall
    character.hall_page = 0  # смена зала — с первой страницы кнопок
    await session.flush()
    message = t(HALL_TITLES[hall], lang)
    image_pack = f"port_{hall}"
    if hall == "boss":
        from app import neutral_boss

        data = await neutral_boss.boss_status(session, character)
        message = neutral_boss.format_status(data)
        image_pack = "port_ops"
    elif hall == "boss_contrib":
        from app import neutral_boss

        data = await neutral_boss.boss_status(session, character)
        message = (
            neutral_boss.format_status(data)
            if "calm" in data
            else neutral_boss.format_contrib_menu(data["systems"], data, lang)
        )
        image_pack = "port_ops"
    elif hall == "threat":
        from app import cosmic_threat

        data = await cosmic_threat.threat_status(session, character)
        message = cosmic_threat.format_status(data)
        image_pack = "port_ops"
    elif hall == "threat_act":
        from app import cosmic_threat

        data = await cosmic_threat.threat_status(session, character)
        message = cosmic_threat.format_status(data) + (
            "" if "calm" in data else "\n\nВыберите действие на сессию:"
        )
        image_pack = "port_ops"
    elif hall == "war":
        from app import front_war

        message = await front_war.status_text(session, character)
        image_pack = "port_ops"
    elif hall == "war_supply":
        from app import front_war

        message = await front_war.supply_menu_text(session, character)
        image_pack = "port_ops"
    return CommandResult(message=message, image_pack=image_pack)


async def cmd_page(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    """«Далее ▶» — перелистнуть страницу кнопок текущего зала (по кругу)."""
    character = await _load(session, ctx)
    lang = character.lang
    if await expeditions.get_ongoing_expedition(session, character.id) is not None:
        raise DomainError("expedition_ongoing", t("hall_in_expedition", lang))
    direction = str(args.get("rest", "next")).strip()
    character.hall_page = max(0, character.hall_page + (-1 if direction == "prev" else 1))
    await session.flush()
    hall = character.hall or "main"
    return CommandResult(message=t(HALL_TITLES.get(hall, "hall_main"), lang))


async def cmd_refuel(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    """Заправка в Мастерской: полный бак за кванты, кулдаун 2ч (подписка — 1ч).
    «заправить сейчас» — пропуск очереди за Эоны (refuel_now.price_eon)."""
    character = await _load(session, ctx)
    lang = character.lang
    if str(args.get("rest", "")).strip().lower() == "now":
        fuel, capacity = await crafting.instant_refuel(session, character)
        return CommandResult(
            message=t("refuel_now_ok", lang, fuel=fuel, cap=capacity),
        )
    price = int(await stores.get_param(session, "workshop.refuel_price_quant", 500))
    ship, _template = await characters.get_ship(session, character.id)
    wallet = await economy.get_wallet(session, character.id, economy.QUANT)
    emergency = ship.fuel <= 0 and wallet.balance < price
    fuel, capacity = await crafting.refuel(session, character)
    key = "refuel_emergency_ok" if emergency else "refuel_ok"
    return CommandResult(message=t(key, lang, fuel=fuel, cap=capacity, price=price))


async def cmd_repair(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    """Ремонт корабля в порту: только ремкомплект (ТЗ)."""
    from app import repair as repair_app

    character = await _load(session, ctx)
    lang = character.lang
    result = await repair_app.repair_ship(session, character, "kit")
    message = t(
        "repair_ok_kit",
        lang,
        hull=result["hull"],
        cap=result["max_hull"],
        mal=result["malfunctions"],
        price=result["price"],
    )
    if int(result.get("fixed", 0)) > 0:
        message += f"\nУстранено поломок: {result['fixed']}."
    return CommandResult(message=message)


async def cmd_patch(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    delay = await expeditions.start_patch(session, character)
    from app import tips

    await tips.send_tip(session, character)  # отдельное сообщение с задержкой (ТЗ)
    return CommandResult(
        message=t("patch_started", character.lang, delay=delay), image_pack="patch"
    )


async def cmd_war(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    """Война фракций — неделя фронта: «война» — статус, «война припасы [код]» —
    меню/сдача припасов."""
    from app import front_war

    character = await _load(session, ctx)
    rest = str(args.get("rest", "")).strip().lower()
    if rest:
        tokens = rest.split()
        if tokens[0] in ("припасы", "supply", "сдать"):
            if len(tokens) > 1:
                character.hall = "war_supply"
                await session.flush()
                return await _war_deliver(session, character, tokens[1])
            character.hall = "war_supply"
            character.hall_page = 0
            await session.flush()
            return CommandResult(
                message=await front_war.supply_menu_text(session, character),
                image_pack="port_ops",
            )
    character.hall = "war"
    character.hall_page = 0
    await session.flush()
    return CommandResult(
        message=await front_war.status_text(session, character),
        image_pack="port_ops",
    )


async def _war_deliver(
    session: AsyncSession, character: Any, code: str
) -> CommandResult:
    from app import front_war

    result = await front_war.deliver_supplies(session, character, code)
    lines = [
        f"⚔️ Припасы сданы (стадия «{front_war.STAGE_NAMES[result['stage']]}»).",
        f"Итого: +{result['points']} очков фронта, +{result['quants']} квантов.",
    ]
    lines.extend(result["lines"])
    lines.append("\nОставшиеся припасы можно сдать кнопками ниже. Статус фронта — «война».")
    return CommandResult(message="\n".join(lines), image_pack="port_ops")


async def cmd_top(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    """Публичный топ капитанов по PvP-рейтингу + позиция игрока."""
    from app import rating as rating_app

    character = await _load(session, ctx)
    data = await rating_app.top_captains(session, character)
    return CommandResult(message=rating_app.format_top(data))


async def cmd_boss(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    """Нейтральный босс (0092): «босс» — статус, «босс атака» — бой,
    «босс вклад» — меню вклада, «босс вклад <объект>» — выбор, «босс кол <N|всё>» — вложить."""
    from app import neutral_boss

    character = await _load(session, ctx)
    sub = str(args.get("rest", "")).strip().lower()

    if sub in ("атака", "attack", "удар", "go"):
        result = await neutral_boss.attack(session, character)
        return CommandResult(
            message=(
                f"👹 Флотилия встречает вас залпом всех батарей!\n"
                f"Лимит: {result['rounds']} раундов — вливайте урон, спасайтесь стимами "
                "и модулями. Потрачено: 1⚡ энергии."
            )
        )
    for prefix in ("вклад", "contrib"):
        if sub == prefix or sub.startswith(prefix + " "):
            rest = sub[len(prefix):].strip()
            parts = rest.split()
            if not parts:
                character.contrib_state = {}
                await session.flush()
                data = await neutral_boss.boss_status(session, character)
                if "calm" in data:
                    return CommandResult(message=neutral_boss.format_status(data))
                return CommandResult(
                    message=neutral_boss.format_contrib_menu(data["systems"], data, character.lang)
                )
            system = parts[0]
            if system not in neutral_boss.SYSTEMS:
                raise DomainError("bad_system", "Неизвестный объект вклада.")
            if len(parts) > 1:
                return await _boss_invest(session, character, system, parts[1])
            character.contrib_state = {"system": system}
            await session.flush()
            name = neutral_boss.SYSTEMS[system]["name"]
            return CommandResult(
                message=(
                    f"🏗 {name}: {neutral_boss.SYSTEMS[system]['desc']}.\n"
                    "Введите количество для вложения (числом или кнопкой: 1 / 10 / 100 / Всё)."
                )
            )
    if sub.startswith(("кол", "qty")):
        parts = sub.split(maxsplit=1)
        raw = parts[1].strip() if len(parts) > 1 else ""
        system_state = (character.contrib_state or {}).get("system")
        if not system_state:
            raise DomainError("no_system", "Сначала выберите объект вклада.")
        return await _boss_invest(session, character, str(system_state), raw)

    data = await neutral_boss.boss_status(session, character)
    return CommandResult(message=neutral_boss.format_status(data))


async def _boss_invest(
    session: AsyncSession, character: Any, system: str, raw_qty: str
) -> CommandResult:
    from app import neutral_boss

    qty = 10**9 if raw_qty in ("all", "всё", "все", "") else max(1, int(raw_qty))
    result = await neutral_boss.invest(session, character, system, qty)
    character.contrib_state = {}
    await session.flush()
    lines = [
        f"🏗 Вложено {result['invested']} ед. в «{neutral_boss.SYSTEMS[system]['name']}»."
    ]
    lines.extend(result["spent_lines"])
    if result["leveled_up"]:
        lines.append(f"⬆ Уровень объекта: {result['level']}!")
    if system == "siege":
        boss = result["boss"]
        lines.append(f"Прочность флотилии: {int(boss.hp_left):,} / {int(boss.hp_total):,}")
    return CommandResult(message="\n".join(lines))


async def cmd_threat(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    """Космоугроза (0093): «угроза» — статус, «угроза атака|способность|лечение|предмет» — действие."""
    from app import cosmic_threat

    character = await _load(session, ctx)
    sub = str(args.get("rest", "")).strip().lower()
    kinds = {
        "атака": "attack", "attack": "attack",
        "способность": "power", "power": "power",
        "лечение": "heal", "heal": "heal", "нано": "heal",
        "предмет": "item", "item": "item", "стим": "item",
    }
    if sub in kinds:
        result = await cosmic_threat.choose_action(session, character, kinds[sub])
        replaced = " (заменено предыдущее)" if result["replaced"] else ""
        return CommandResult(
            message=(
                f"🎯 Действие выбрано: {result['name']}{replaced}.\n"
                f"Итоги — в конце сессии (осталось {result['session_left'] // 60} мин). "
                "Повторный выбор заменяет действие."
            )
        )
    data = await cosmic_threat.threat_status(session, character)
    return CommandResult(message=cosmic_threat.format_status(data))


async def cmd_chat(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    """Чат фракции (0097): invite-ссылка в мультичат только для своей фракции."""
    from adapters.vk.api import VkApi
    from app import faction_chats
    from app.config import get_settings

    character = await _load(session, ctx)
    settings = get_settings()
    token = settings.vk_bot_token or settings.vk_upload_token
    api = VkApi(token=token) if token else None
    if api is None:
        raise DomainError("vk_not_configured", "VK-бот не настроен.")
    link, faction_name = await faction_chats.invite_for(session, character, api)
    if link is None:
        return CommandResult(
            message=(
                f"💬 Чат фракции «{faction_name}» скоро откроется — "
                "администрация настраивает его."
            )
        )
    return CommandResult(
        message=(
            f"💬 Чат фракции «{faction_name}» (только для своих):\n{link}\n\n"
            "Бот следит за составом: чужаков исключает автоматически."
        )
    )


async def cmd_ref(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    """Рефералка: «реф» — мой код и ссылка, «реф КОД» — принять приглашение."""
    from app import referral as referral_app

    character = await _load(session, ctx)
    code = str(args.get("rest", "")).strip()
    if code:
        result = await referral_app.claim(session, character, code)
        return CommandResult(
            message=(
                f"🎁 Вы приняли приглашение капитана «{result['inviter']}»! "
                "Обоим начислено по 7 дней подписки (продлена, если уже активна)."
            )
        )
    data = await referral_app.status(session, character)
    lines = [
        "🎁 Реферальная программа: пригласите друга — вы оба получите по 7 дней подписки.",
        f"Ваш короткий код: {data['short_code']}",
    ]
    if data.get("link"):
        lines.append(f"Ссылка для друга: {data['link']}")
        lines.append("Друг открывает ссылку и заходит в мини-апп (или вводит код командой «реф КОД») до получения бонуса.")
    else:
        lines.append("Передайте другу ваш код: «реф " + data["short_code"] + "» в боте.")
    lines.append(
        f"Приглашено: {data['invites']}/{data['max_invites']} (лимит на одного пригласившего). "
        "Принять чужой код: «реф КОД»."
    )
    return CommandResult(message="\n".join(lines))


async def cmd_build(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    """Стройка станции фракции: «стройка» — статус, «стройка в путь» — смена,
    «стройка отмена» — прервать (часы пропорционально)."""
    from app import station as station_app

    character = await _load(session, ctx)
    sub = str(args.get("rest", "")).strip().lower()
    if sub in ("в путь", "go", "start", "начать"):
        result = await station_app.start_shift(session, character)
        return CommandResult(
            message=(
                f"🏗 Вы улетаете на стройку станции: смена {result['hours']:.0f} ч.\n"
                "Пока идёт смена, доступна только кнопка «Прервать смену» — остальные "
                "разделы откроются по возвращении в космопорт.\n"
                "Отработанные часы зачислятся автоматически."
            )
        )
    if sub in ("отмена", "cancel", "прервать"):
        result = await station_app.cancel_shift(session, character)
        return CommandResult(
            message=(
                f"🏗 Стройка прервана: зачтено {result['hours']:.2f} ч "
                f"(всего ваш вклад: {result['my_hours']:.1f} ч). Вы в космопорту."
            )
        )
    return CommandResult(message=station_app.format_status(await station_app.station_status(session, character)))


async def cmd_perks(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    """Перки: «перки» — список с ценами, «перк код» — купить уровень за Эоны."""
    from app import perks as perks_app

    character = await _load(session, ctx)
    code = str(args.get("rest", "")).strip().lower()
    if code:
        result = await perks_app.buy(session, character, code)
        return CommandResult(
            message=(
                f"⚙️ «{result['perk']}» — уровень {result['level']} "
                f"за {result['cost']} Эонов. Эффект действует навсегда."
            )
        )
    return CommandResult(message=await perks_app.describe_all(session, character))


async def cmd_weekly(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    """Разведка недели: цели и вехи наград."""
    from app import weekly_goals

    character = await _load(session, ctx)
    return CommandResult(message=await weekly_goals.describe(session, character))


async def cmd_box(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    """Чёрный ящик: вскрытие (бесплатно с пятницы, досрочно за Эоны)."""
    import random as _random

    from app import mystery_box

    character = await _load(session, ctx)
    return CommandResult(message=await mystery_box.open_box(session, character, _random.Random()))


async def cmd_story(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    """Сюжет временно скрыт до бета-запуска (прогресс в БД сохранён)."""
    await _load(session, ctx)
    return CommandResult(
        message="📖 Раздел «Сюжет» временно закрыт — история выходит после бета-запуска. Загляните позже!"
    )


async def cmd_patrol(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    """Пограничный патруль — дело старого цикла войны (выведен из игры)."""
    import random as _random

    from app import war as war_app

    character = await _load(session, ctx)
    if not await war_app.legacy_enabled(session):
        return CommandResult(
            message="🛡 Пограничный патруль недоступен: старый цикл войны выведен из игры. Вклад приносит фронт недели — команда «война»."
        )
    return CommandResult(
        message=await war_app.patrol(session, character, _random.Random())
    )


async def cmd_title(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    """Титулы: «титул» — список, «титул код» — экипировать, «титул нет» — снять."""
    from app import titles as titles_app

    character = await _load(session, ctx)
    code = str(args.get("rest", "")).strip().lower()
    if code:
        target = None if code in ("нет", "none", "снять") else code
        return CommandResult(message=await titles_app.equip(session, character, target))
    return CommandResult(message=await titles_app.describe(session, character))


async def cmd_donate(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    """Сдача военных припасов на фронт недели: сдать <код|all>.

    Старый цикл войны выведен из игры — «сдать» переведена на сдачу припасов
    фронта (app/front_war)."""
    code = str(args.get("code", "")).strip()
    if not code:
        return CommandResult(
            message="Укажите, что сдать: «сдать all» (всё) или откройте «война припасы» для выбора кнопками."
        )
    character = await _load(session, ctx)
    return await _war_deliver(session, character, code)


async def cmd_sync(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    from app.timer_handlers import sync_character_timers

    assert ctx.character_id is not None
    character = await _load(session, ctx)
    fired = await sync_character_timers(session, character.id)
    if not fired:
        return CommandResult(message=t("sync_empty", character.lang))
    return CommandResult(
        message=t("sync_fired", character.lang, names=", ".join(fired))
    )


async def cmd_accept(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    """Принять доступное задание (кнопка «Принять» или accept <код>)."""
    character = await _load(session, ctx)
    code = str(args.get("rest", "")).strip()
    quest = await quests_mod.accept_quest(session, character, code)
    return CommandResult(
        message=t("accept_ok", character.lang, name=quest.name)
        + "\n"
        + quest.description
        + (
            "\n" + (await quests_mod.quest_rewards_text(session, quest.rewards or {}))
            if quest.rewards else ""
        )
    )


async def cmd_track(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    """Сменить отслеживаемое задание (track <код>)."""
    character = await _load(session, ctx)
    code = str(args.get("rest", "")).strip()
    quest = await quests_mod.track_quest(session, character, code)
    return CommandResult(message=t("track_ok", character.lang, name=quest.name))


async def cmd_quests(session: AsyncSession, ctx: CommandContext, args: dict[str, Any]) -> CommandResult:
    character = await _load(session, ctx)
    lang = character.lang
    # игрок увидел список заданий → в Штабе появляются кнопки «Принять/Отслеживать»
    if not (character.tutorial_state or {}).get("quests_viewed"):
        character.tutorial_state = {**(character.tutorial_state or {}), "quests_viewed": True}
        await session.flush()
    active = await quests_mod.active_quests(session, character)
    available = await quests_mod.available_quests(session, character)
    blocks: list[str] = [t("quests_title", lang)] if active or available else []
    for state, quest in active:
        tracked = t("quest_tracked_mark", lang) if character.tracked_quest == quest.code else ""
        reward_line = await quests_mod.quest_rewards_text(session, quest.rewards or {})
        blocks.append(
            f"«{quest.name}»{tracked}\n{quest.description}\n"
            + t(
                "quest_progress_line",
                lang,
                progress=quests_mod.quest_progress_line(state, quest, lang),
            )
            + ("\n" + reward_line if reward_line else "")
        )
    if available:
        lines = [t("quests_available_title", lang)]
        for _state, quest in available:
            item_text = t("quest_available_item", lang, name=quest.name, description=quest.description)
            reward_line = await quests_mod.quest_rewards_text(session, quest.rewards or {})
            if reward_line:
                item_text += "\n" + reward_line
            lines.append(item_text)
        blocks.append("\n\n".join(lines))
    # ежедневные задания (ТЗ): 3 в день, авто-награда
    from app import dailies as dailies_mod

    daily_lines = ["📅 Ежедневные задания:"]
    for d in await dailies_mod.describe_dailies(session, character):
        mark = "✅" if d["done"] else "▫️"
        daily_lines.append(
            f"{mark} {d['name']} — {d['progress']}/{d['count']} (+{d['reward_quant']} 🪙)"
        )
    blocks.append("\n".join(daily_lines))
    from app import weekly_goals as weekly_goals_app

    if str(await stores.get_param(session, "weekly_goals.enabled", "true")).lower() == "true":
        blocks.append(await weekly_goals_app.describe(session, character))
    now = datetime.now(UTC)
    events = (
        await session.scalars(
            sa.select(FactionEvent).where(
                FactionEvent.status == "active", FactionEvent.ends_at > now
            )
        )
    ).all()
    if events:
        lines = [t("fevents_title", lang)]
        for event in events:
            goal = (event.config or {}).get("goal", {})
            contribution = await session.scalar(
                sa.select(
                    sa.func.coalesce(sa.func.sum(FactionEventParticipant.contribution), 0)
                ).where(FactionEventParticipant.event_id == event.id)
            )
            total = int(contribution or 0)
            lines.append(
                t(
                    "fevent_item",
                    lang,
                    name=event.name,
                    total=total,
                    goal=int(goal.get("count", 0)),
                    until=f"{event.ends_at:%d.%m %H:%M}",
                )
            )
        blocks.append("\n".join(lines))
    if not blocks:
        return CommandResult(message=t("quests_none", lang))
    return CommandResult(message="\n\n".join(blocks))


# --- разбор текста (общий для адаптеров) --------------------------------------

def split_text_command(text: str) -> tuple[str, str]:
    parts = text.strip().split(maxsplit=1)
    if not parts:
        return "", ""
    return parts[0].lower(), (parts[1] if len(parts) > 1 else "")


def parse_command(text: str) -> tuple[str, dict[str, Any]]:
    """Текст игрока -> (команда, аргументы)."""
    cmd, rest = split_text_command(text)
    if cmd in ("start", "начать"):
        return cmd, {"text": rest} if rest else {}
    if cmd == "choice":
        tokens = rest.split()
        return cmd, {"key": tokens[0]} if tokens else {}
    if cmd in ("challenge", "вызов"):
        return cmd, {"name": rest} if rest else {}
    if cmd == "use":
        tokens = rest.split()
        return cmd, {"code": tokens[0]} if tokens else {}
    if cmd in ("install", "uninstall", "установить", "снять"):
        tokens = rest.split()
        mapped = {"установить": "install", "снять": "uninstall"}.get(cmd, cmd)
        return mapped, {"code": tokens[0]} if tokens else {}
    if cmd in ("upgrade", "улучшить"):
        tokens = rest.split()
        return cmd, {"code": tokens[0]} if tokens else {}
    if cmd in ("store", "take"):
        tokens = rest.split()
        if len(tokens) >= 2:
            return cmd, {"code": tokens[0], "qty": int(tokens[1])}
        return cmd, {"code": tokens[0]} if tokens else {}
    if cmd in ("craft", "craftcancel"):
        tokens = rest.split()
        if cmd == "craftcancel" and tokens:
            return cmd, {"index": int(tokens[0])}
        if not tokens:
            return cmd, {}
        args: dict[str, Any] = {"code": tokens[0]}
        if len(tokens) > 1:
            args["qty"] = tokens[1]  # число или all («всё, на что хватит»)
        return cmd, args
    if cmd == "send":
        tokens = rest.split()
        if len(tokens) >= 2:
            return cmd, {"name": " ".join(tokens[:-1]), "amount": int(tokens[-1])}
        return cmd, {"name": tokens[0]} if tokens else {}
    if cmd == "senditem":
        tokens = rest.split()
        if len(tokens) >= 3:
            return cmd, {
                "name": " ".join(tokens[:-2]),
                "code": tokens[-2],
                "qty": int(tokens[-1]),
            }
        return cmd, {}
    if cmd in ("confirm", "decline", "lotcancel", "marketcancel"):
        tokens = rest.split()
        return cmd, {"id": tokens[0]} if tokens else {}
    if cmd == "sell":
        tokens = rest.split()
        if len(tokens) >= 3:
            return cmd, {"code": tokens[0], "qty": int(tokens[1]), "price": int(tokens[2])}
        return cmd, {}
    if cmd == "lotbuy":
        tokens = rest.split()
        return cmd, {"lot_id": tokens[0]} if tokens else {}
    if cmd == "sidejob":
        return cmd, {"rest": rest.strip()}
    if cmd in ("босс", "boss"):
        tokens = rest.split()
        return cmd, {"rest": tokens[0]} if tokens else {}
    if cmd in ("реф", "ref"):
        return cmd, {"rest": rest.strip()}
    if cmd in ("стройка", "build"):
        return cmd, {"rest": rest.strip()}
    if cmd in ("перки", "perks"):
        return cmd, {}
    if cmd in ("перк", "perk"):
        return cmd, {"rest": rest.strip()}
    if cmd in ("титул", "title"):
        return cmd, {"rest": rest.strip()}
    if cmd in ("сюжет", "story"):
        return cmd, {"rest": rest.strip()}
    if cmd in ("разведка", "weekly", "ящик", "box"):
        return cmd, {}
    if cmd in ("заправить", "refuel"):
        tokens = rest.split()
        return cmd, {"rest": tokens[0]} if tokens else {}
    if cmd == "bid":
        tokens = rest.split()
        if len(tokens) >= 2:
            return cmd, {"lot_id": tokens[0], "amount": int(tokens[1])}
        return cmd, {}
    if cmd == "market":
        tokens = rest.split()
        if len(tokens) >= 3:
            return cmd, {"side": tokens[0], "amount": int(tokens[1]), "price": int(tokens[2])}
        return cmd, {}
    if cmd == "buy":
        tokens = rest.split()
        return cmd, {"code": tokens[0]} if tokens else {}
    if cmd == "inv":
        tokens = rest.split()
        if tokens and tokens[0] in ("ship", "warehouse", "waiting"):
            return cmd, {"kind": tokens[0]}
        return cmd, {}
    if cmd in ("сдать", "donate"):
        tokens = rest.split()
        if len(tokens) >= 2:
            return cmd, {"code": tokens[0], "qty": tokens[1]}
        return cmd, {"code": tokens[0]} if tokens else {}
    return cmd, {"rest": rest} if rest else {}


ACCOUNT_COMMANDS: dict[str, Any] = {
    "start": cmd_start,
    "factions": cmd_factions,
    "начать": cmd_start,
    "ui": cmd_ui,
    "меню": cmd_ui,
    "intro": cmd_intro,
    "intro2": cmd_intro2,
    "join": cmd_join,
    "pick": cmd_pick,
}

CHARACTER_COMMANDS: dict[str, Any] = {
    "me": cmd_me,
    "inv": cmd_inv,
    "inventory": cmd_inv,
    "ship": cmd_ship,
    "exp": cmd_exp,
    "expedition": cmd_exp,
    "launch": cmd_launch,
    "вылет": cmd_launch,
    "hall": cmd_hall,
    "page": cmd_page,
    "refuel": cmd_refuel,
    "заправиться": cmd_refuel,
    "заправить": cmd_refuel,
    "repair": cmd_repair,
    "ремонт": cmd_repair,
    "go": cmd_go,
    "дальше": cmd_go,
    "choice": cmd_choice,
    "decline": cmd_decline,
    "return": cmd_return,
    "вернуться": cmd_return,
    "attack": cmd_attack,
    "атака": cmd_attack,
    "use": cmd_use,
    "retreat": cmd_retreat,
    "battle": cmd_battle,
    "бой": cmd_battle,
    "blog": cmd_battle_log,
    "mods": cmd_mods,
    "install": cmd_install,
    "uninstall": cmd_uninstall,
    "установить": cmd_install,
    "снять": cmd_uninstall,
    "инвентарь": cmd_inv,
    "магазин": cmd_shop,
    "рецепты": cmd_recipes,
    "крафт": cmd_recipes,
    "помощь": cmd_help,
    "help": cmd_help,
    "upgrade": cmd_upgrade,
    "улучшить": cmd_upgrade,
    "resetbuild": cmd_resetbuild,
    "ability": cmd_ability,
    "recipes": cmd_recipes,
    "craft": cmd_craft,
    "crafting": cmd_crafting,
    "craftcancel": cmd_craft_cancel,
    "store": cmd_store,
    "take": cmd_take,
    "wallet": cmd_wallet,
    "send": cmd_send,
    "senditem": cmd_senditem,
    "inbox": cmd_inbox,
    "confirm": cmd_confirm,
    "sell": cmd_sell,
    "lots": cmd_lots,
    "lotbuy": cmd_lotbuy,
    "bid": cmd_bid,
    "pvppeace": cmd_pvppeace,
    "pvpfight": cmd_pvpfight,
    # реальный PvP (ТЗ): арена в Штабе, личный вызов, принять/отклонить
    "arena": cmd_arena,
    "арена": cmd_arena,
    "вызов": cmd_challenge,
    "challenge": cmd_challenge,
    "chaccept": cmd_chaccept,
    "chdecline": cmd_chdecline,
    "sidejob": cmd_sidejob,
    "waitabort": cmd_waitabort,
    "searchgo": cmd_searchgo,
    "searchtake": cmd_searchtake,
    "searchleave": cmd_searchleave,
    "dodge": cmd_dodge,
    "lotcancel": cmd_lot_cancel,
    "market": cmd_market,
    "shop": cmd_shop,
    "buy": cmd_buy,
    "quests": cmd_quests,
    "accept": cmd_accept,
    "track": cmd_track,
    "sync": cmd_sync,
    # ремонт в экспедиции
    "patch": cmd_patch,
    "залатать": cmd_patch,
    # цикл войны фракций
    "war": cmd_war,
    "война": cmd_war,
    "сдать": cmd_donate,
    "donate": cmd_donate,
    # публичный рейтинг
    "top": cmd_top,
    "топ": cmd_top,
    "рейтинг": cmd_top,
    # еженедельный босс фракции
    "boss": cmd_boss,
    "босс": cmd_boss,
    "threat": cmd_threat,
    "chat": cmd_chat,
    "чат": cmd_chat,
    "угроза": cmd_threat,
    "космоугроза": cmd_threat,
    # реферальная программа
    "ref": cmd_ref,
    "реф": cmd_ref,
    # строительство станции фракции
    "build": cmd_build,
    "стройка": cmd_build,
    # титулы: «титул» — список, «титул код» — экипировать, «титул нет» — снять
    "title": cmd_title,
    "титул": cmd_title,
    # пограничный патруль (стадия напряжения войны)
    "patrol": cmd_patrol,
    "патруль": cmd_patrol,
    # разведка недели, чёрный ящик, сюжет
    "weekly": cmd_weekly,
    "разведка": cmd_weekly,
    "box": cmd_box,
    "ящик": cmd_box,
    "story": cmd_story,
    "сюжет": cmd_story,
    # постоянные перки за Эоны
    "perks": cmd_perks,
    "перки": cmd_perks,
    "perk": cmd_perks,
    "перк": cmd_perks,
}
