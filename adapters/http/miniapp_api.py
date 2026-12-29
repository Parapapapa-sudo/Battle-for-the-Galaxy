"""Mini App API (этап 9): профиль, инвентарь, развитие, боевой журнал.

Аутентификация MVP: dev-режим — заголовок X-Character-Id (только app_env != prod).
Прод: верификация подписанных launch params VK (решение C2, этап релиза).
"""
import uuid
from collections.abc import AsyncIterator
from typing import Any

import sqlalchemy as sa
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app import battles, characters, crafting, modules
from app.config import Settings
from app.db import session_factory, transactional
from app.models_game import Battle, Character, Expedition, Faction, Ship

router = APIRouter(prefix="/api", tags=["miniapp"])


async def _session() -> AsyncIterator[AsyncSession]:
    """Сессия с коммитом на выходе; допускает точечный session.commit() внутри хендлера."""
    async with session_factory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
        else:
            await session.commit()


async def current_character(  # noqa: B008 — Depends в аргументах (идиома FastAPI)
    request: Request,
    x_character_id: str = Header(default=""),
    x_vk_launch_params: str = Header(default=""),
    session: AsyncSession = Depends(_session),
) -> Character:
    settings: Settings = request.app.state.settings
    if x_vk_launch_params and settings.vk_app_secret:
        # прод: верификация подписанных launch params VK Mini App (решение C2)
        from adapters.vk.launch_params import verify_launch_params

        try:
            params = verify_launch_params(x_vk_launch_params, settings.vk_app_secret)
        except ValueError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        vk_user_id = params.get("vk_user_id") or params.get("user_id")
        if not vk_user_id:
            raise HTTPException(status_code=401, detail="нет vk_user_id в launch params")
        # подпись валидна → пользователь настоящий: аккаунт создаём автоматически
        # (как бот при первом сообщении), иначе мини-апп требовал «привязки» вручную
        from app import characters as characters_app

        account, _ = await characters_app.get_or_create_account(
            session, platform="vk", platform_user_id=str(vk_user_id)
        )
        # коммитим привязку ДО возможного HTTPException: зависимость _session
        # откатывает транзакцию на любом исключении из эндпоинта (иначе 404 стирал аккаунт)
        await session.commit()
        character = await session.scalar(
            sa.select(Character).where(
                Character.account_id == account.id, Character.status == "active"
            )
        )
        if character is None:
            raise HTTPException(
                status_code=404,
                detail=(
                    "Персонаж ещё не создан. Напишите любое сообщение нашему "
                    "сообществу ВКонтакте и пройдите создание персонажа — "
                    "после этого мини-приложение откроется."
                ),
            )
        return character
    if settings.is_prod:
        raise HTTPException(status_code=501, detail="VK launch params auth — задайте VK_APP_SECRET")
    if not x_character_id:
        raise HTTPException(status_code=401, detail="X-Character-Id required (dev)")
    try:
        char_id = uuid.UUID(x_character_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="bad character id") from exc
    character = await session.get(Character, char_id)
    if character is None or character.status != "active":
        raise HTTPException(status_code=404, detail="character not found")
    return character


async def _faction_name(session: AsyncSession, character: Character) -> str | None:
    if character.faction_id is None:
        return None
    faction = await session.get(Faction, character.faction_id)
    return faction.name if faction else None


@router.get("/me")
async def me(
    character: Character = Depends(current_character),
) -> dict[str, Any]:
    async with session_factory() as session, transactional(session):
        ship = await session.get(Ship, character.id)
        expedition = await session.scalar(
            sa.select(Expedition).where(
                Expedition.character_id == character.id,
                Expedition.status.in_(["active", "returning"]),
            )
        )
        from app import economy
        from app import luck as luck_app
        from app import modules as modules_app
        from app.images import icon_url

        eon_wallet = await economy.get_wallet(session, character.id, economy.EON)
        quant_wallet = await economy.get_wallet(session, character.id, economy.QUANT)
        combat_stats: dict[str, int] | None = None
        buffs_list: list[dict[str, Any]] = []
        visual_tier = None
        if ship is not None:
            from app.ships import visual_tier as _vt

            visual_tier = _vt(ship)
            combat_stats = await modules_app.effective_combat_stats(session, character)
            combat_stats["potential"] = await modules_app.character_combat_potential(
                session, character
            )
            from app import buffs as buffs_app

            buffs_list = await buffs_app.active_buffs(session, character)
        return {
            "name": character.name,
            "faction": await _faction_name(session, character),
            "created_at": character.created_at.date().isoformat(),
            "app_bg": icon_url("ui", "app_bg"),
            "eon": eon_wallet.balance,
            "quant": quant_wallet.balance,
            "luck": await luck_app.effective_luck(session, character),
            "combat": combat_stats,
            "buffs": buffs_list,
            "inventory_size": character.inventory_size,
            "ship": (
                {
                    "hull": ship.current_hull,
                    "malfunctions": ship.malfunctions,
                    "fuel": ship.fuel,
                    "status": ship.status,
                    "class_code": ship.class_code,
                    "visual_tier": visual_tier,
                }
                if ship
                else None
            ),
            "expedition": (
                {"status": expedition.status, "depth": expedition.depth}
                if expedition
                else None
            ),
        }


@router.get("/inventory")
async def inventory(
    character: Character = Depends(current_character),
    kind: str = "ship",
) -> dict[str, Any]:
    if kind not in ("ship", "warehouse", "waiting"):
        raise HTTPException(status_code=400, detail="kind: ship|warehouse|waiting")
    async with session_factory() as session, transactional(session):
        inv, rows = await characters.list_inventory(session, character.id, kind=kind)
        from app.images import icon_url

        return {
            "kind": kind,
            "size_limit": inv.size_limit,
            "items": [
                {**r.__dict__, "icon": icon_url("items", r.code)} for r in rows
            ],
            # фон инвентаря: assets/icons/ui/inventory_bg.(png|jpg|webp) или null
            "bg": icon_url("ui", "inventory_bg"),
        }


@router.get("/mods")
async def mods(character: Character = Depends(current_character)) -> dict[str, Any]:
    async with session_factory() as session, transactional(session):
        return {"modules": await modules.list_modules(session, character)}


@router.get("/items/{code}")
async def item_detail(code: str, character: Character = Depends(current_character)) -> dict[str, Any]:
    """Карточка предмета: свойства, сколько у игрока, доступные действия."""
    from app.models_game import ItemTemplate, ModuleTemplate

    async with session_factory() as session, transactional(session):
        template = await session.scalar(
            sa.select(ItemTemplate).where(ItemTemplate.code == code)
        )
        if template is None:
            mod_tpl = await session.scalar(
                sa.select(ModuleTemplate).where(ModuleTemplate.code == code)
            )
            if mod_tpl is None:
                raise HTTPException(status_code=404, detail="предмет не найден")
            my_mods = [
                m for m in await modules.list_modules(session, character) if m["code"] == code
            ]
            m0 = my_mods[0] if my_mods else None
            mod_actions: list[dict[str, str]] = []
            if m0 is not None:
                mod_actions.append(
                    {"cmd": f"uninstall {code}", "label": "Снять с корабля"}
                    if m0["installed"]
                    else {"cmd": f"install {code}", "label": "Установить на корабль"}
                )
                mod_actions.append({"cmd": f"upgrade {code}", "label": "Улучшить (ядра)"})
            from app.modules import ability_effect_label, module_effect_text

            eff = (
                ability_effect_label(m0["ability"])
                if m0 and m0.get("ability")
                else module_effect_text({"kind": mod_tpl.kind, "params": mod_tpl.params or {}})
            )
            from app.images import icon_url

            return {
                "code": code,
                "icon": icon_url("items", code),
                "name": mod_tpl.name,
                "description": mod_tpl.description or "",
                "category": "module",
                "rarity": "rare",
                "is_unique": False,
                "sellable": False,
                "tradable": False,
                "stack_limit": 1,
                "owned": 1 if m0 else 0,
                "module": (
                    {
                        "installed": m0["installed"],
                        "level": m0["level"],
                        "cores_invested": m0["cores_invested"],
                        "next_level_cores": m0["next_level_cores"],
                        "next_level_resources": m0["next_level_resources"],
                        "owned_cores": m0["owned_cores"],
                        "can_upgrade": m0["can_upgrade"],
                        "effect": eff,
                    }
                    if m0
                    else None
                ),
                "actions": mod_actions,
                "market": None,
            }
        owned = 0
        for kind in ("ship", "warehouse"):
            _, rows = await characters.list_inventory(session, character.id, kind=kind)
            owned += sum(r.qty for r in rows if r.code == code)
        mod = next(
            (m for m in await modules.list_modules(session, character) if m["code"] == code),
            None,
        )
        actions: list[dict[str, str]] = []
        if template.category == "consumable" and owned > 0:
            actions.append({"cmd": f"use {code}", "label": "Использовать"})
        if mod is not None:
            if mod["installed"]:
                actions.append({"cmd": f"uninstall {code}", "label": "Снять с корабля"})
            elif owned > 0:
                actions.append({"cmd": f"install {code}", "label": "Установить на корабль"})
        from app import market
        from app.images import icon_url

        cheapest = await market.cheapest_unit_price(session, code)
        market_block = {
            "stats": await market.item_market_stats(session, code),
            "lots": await market.market_book(session, code, exclude_seller=character.id),
            # цена по умолчанию для продажи: на 1 Квант ниже самого дешёвого лота (ТЗ)
            "default_sell_price": max(1, cheapest - 1) if cheapest else None,
            "can_sell": template.sellable and not template.is_unique and owned > 0,
        }
        return {
            "code": template.code,
            "icon": icon_url("items", template.code),
            "name": template.name,
            "description": template.description,
            "category": template.category,
            "rarity": template.rarity,
            "is_unique": template.is_unique,
            "sellable": template.sellable,
            "tradable": template.tradable,
            "stack_limit": template.stack_limit,
            "owned": owned,
            "market": market_block,
            "module": (
                {
                    "installed": mod["installed"],
                    "level": mod["level"],
                    "cores_invested": mod["cores_invested"],
                    "next_level_cores": mod["next_level_cores"],
                    "next_level_resources": mod["next_level_resources"],
                    "owned_cores": mod["owned_cores"],
                    "can_upgrade": mod["can_upgrade"],
                    "effect": (
                        modules.ability_effect_label(mod["ability"])
                        if mod.get("ability")
                        else ""
                    ),
                }
                if mod
                else None
            ),
            "actions": actions,
        }


@router.get("/equipment")
async def equipment(character: Character = Depends(current_character)) -> dict[str, Any]:
    """Оснащение: пассивные модули (навыки) и активные (боевые способности)."""
    async with session_factory() as session, transactional(session):
        from app.images import icon_url

        mods = await modules.list_modules(session, character)
        for m in mods:
            m["icon"] = icon_url("items", m["code"])
        installed = [m for m in mods if m["installed"]]
        ship = await session.get(Ship, character.id)
        passive_slots_total = 0
        if ship is not None:
            from app.ships import ship_base_stats

            passive_slots_total = (await ship_base_stats(session, ship))["module_slots"]
        from app import economy, stores
        from app.ships import ship_upgrade_info
        active_slots_total = int(await stores.get_param(session, "modules.active_slots", 2))
        quants = await economy.get_wallet(session, character.id, economy.QUANT)
        return {
            "cores": next(
                (m["owned_cores"] for m in mods), 0
            ),
            "ship_upgrades": await ship_upgrade_info(session, character),
            "quants": quants.balance,
            "passive_modules": [m for m in installed if m["kind"] != "ability"],
            "passive_slots_total": passive_slots_total,
            "active_modules": [m for m in installed if m["kind"] == "ability"],
            "active_slots_total": active_slots_total,
            "storage": [m for m in mods if not m["installed"]],
        }


@router.get("/shop")
async def shop(character: Character = Depends(current_character)) -> dict[str, Any]:
    """Витрина магазина по разделам (ТЗ): Эоны/подписки, наборы, улучшения."""
    from app import economy, market, stores

    async with session_factory() as session, transactional(session):
        from app.images import icon_url

        rate = int(await stores.get_param(session, "eon.rub_rate", 1))
        wallet = await economy.get_wallet(session, character.id, economy.EON)
        offers = await market.list_offers(session)
        sub7 = next((o for o in offers if o.code == "sub_7"), None)
        out = []
        for o in offers:
            if o.kind == "pack":
                continue  # фикс-паки заменены страницей произвольной суммы (ТЗ)
            section = {"subscription": "subs", "items": "packs", "upgrade": "upgrades",
                       "title": "titles"}.get(o.kind, "packs")
            # скидка месячной подписки против покупки 7-дневной (ТЗ)
            discount = None
            if o.code == "sub_30" and sub7 is not None and sub7.price_eon:
                weekly_cost = round(30 / 7 * sub7.price_eon)
                if weekly_cost > o.price_eon:
                    discount = round((1 - o.price_eon / weekly_cost) * 100)
            icon = icon_url("shop", o.code)
            contents = None
            if o.kind == "items":
                first = (o.payload.get("items") or [{}])[0]
                icon = icon_url("items", str(first.get("code", ""))) or icon
                # состав набора с именами предметов — для описания (ТЗ)
                from app.models_game import ItemTemplate

                contents = []
                for item in o.payload.get("items") or []:
                    name = await session.scalar(
                        sa.select(ItemTemplate.name).where(
                            ItemTemplate.code == str(item.get("code", ""))
                        )
                    )
                    contents.append(
                        {"name": name or str(item.get("code", "?")), "qty": int(item.get("qty", 1))}
                    )
            out.append(
                {
                    "code": o.code,
                    "icon": icon,
                    "kind": o.kind,
                    "section": section,
                    "title": await market.offer_title(session, o, character.lang),
                    "price_eon": await market.offer_price(session, character, o),
                    "discount_pct": discount,
                    "contents": contents,
                    "payload": o.payload if o.kind == "upgrade" else None,
                }
            )
        # корпуса классов (0095): цена в квантах, репутация открывает рецепты систем
        from app import ships as ships_app

        ships_out = []
        for cls in await ships_app.purchasable_classes(session, character):
            ships_out.append({
                "code": cls["code"],
                "name": cls["name"],
                "description": cls["desc"],
                "price_quant": cls["price_quant"],
                "price_eon": 0,
                "min_reputation": 0,
                "min_reputation_stage": None,
                "my_reputation": 0,
                "locked": False,
                "owned": False,
                "stats": {
                    "max_hull": cls["hull"], "fuel_capacity": cls["fuel"],
                    "attack": cls["attack"], "accuracy": cls["accuracy"],
                    "evasion": cls["evasion"], "crit_chance": cls["crit_chance"],
                    "module_slots": cls["slots"],
                },
                "icon": icon_url("ships", cls["code"]),
            })
        return {
            "eon_rate": rate,
            "eon_balance": wallet.balance,
            "offers": out,
            "ships": ships_out,
        }


@router.get("/exchange")
async def exchange_info(character: Character = Depends(current_character)) -> dict[str, Any]:
    """Котировка мгновенного обмена Эонов/Квантов + дасборд курса за 24ч."""
    from app import economy, market

    async with session_factory() as session, transactional(session):
        quote = await market.exchange_quote(session)
        history = await market.exchange_rate_history(session, hours=24)
        eon_wallet = await economy.get_wallet(session, character.id, economy.EON)
        quant_wallet = await economy.get_wallet(session, character.id, economy.QUANT)
        return {
            "eon": eon_wallet.balance,
            "quant": quant_wallet.balance,
            "reference_price_quant": quote["reference_price_quant"],
            "buy_price_quant": quote["buy_price_quant"],
            "sell_price_quant": quote["sell_price_quant"],
            "history_24h": history,
        }


@router.post("/exchange/swap")
async def exchange_swap(
    body: dict[str, Any], character: Character = Depends(current_character)
) -> dict[str, Any]:
    """Исполнение мгновенного обмена: {"side": "buy"|"sell", "amount": int} (в Эонах)."""
    from app import market
    from core.errors import DomainError

    side = str(body.get("side", "")).strip()
    try:
        amount = int(body.get("amount", 0))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="amount должен быть числом") from exc
    async with session_factory() as session, transactional(session):
        character = await session.get(Character, character.id)  # type: ignore[assignment]
        assert character is not None
        try:
            result = await market.exchange_eon(session, character, side=side, amount=amount)
        except DomainError as exc:
            raise HTTPException(status_code=400, detail=exc.message) from exc
        return result


@router.post("/shop/buy-ship")
async def shop_buy_ship(
    body: dict[str, Any], character: Character = Depends(current_character)
) -> dict[str, Any]:
    """Покупка корабля: {"code": str} — гейт репутации, замена корпуса (ТЗ)."""
    from app import ships as ships_app
    from core.errors import DomainError

    code = str(body.get("code", "")).strip()
    async with session_factory() as session, transactional(session):
        character = await session.get(Character, character.id)  # type: ignore[assignment]
        assert character is not None
        try:
            message = await ships_app.buy_class(session, character, code)
        except DomainError as exc:
            raise HTTPException(status_code=400, detail=exc.message) from exc
        return {"message": message}


@router.post("/ship/systems/upgrade")
async def ship_systems_upgrade(
    body: dict[str, Any], character: Character = Depends(current_character)
) -> dict[str, Any]:
    """Запуск улучшения системы корабля: {"track": weapons|armor|engine|nav}."""
    from app import ships as ships_app
    from core.errors import DomainError

    track = str(body.get("track", "")).strip()
    async with session_factory() as session, transactional(session):
        character = await session.get(Character, character.id)  # type: ignore[assignment]
        assert character is not None
        try:
            result = await ships_app.start_system_upgrade(session, character, track)
        except DomainError as exc:
            raise HTTPException(status_code=400, detail=exc.message) from exc
        return {"message": (
            f"🔩 «{ships_app.SHIP_SYSTEMS[track]['name']}»: улучшение до ур. "
            f"{result['level']} займёт {result['cost']['minutes']} мин."
        )}


@router.post("/ship/systems/rush")
async def ship_systems_rush(
    character: Character = Depends(current_character),
) -> dict[str, Any]:
    """Ускорить текущее улучшение за Эоны."""
    from app import ships as ships_app
    from core.errors import DomainError

    async with session_factory() as session, transactional(session):
        character = await session.get(Character, character.id)  # type: ignore[assignment]
        assert character is not None
        try:
            result = await ships_app.rush_system_upgrade(session, character)
        except DomainError as exc:
            raise HTTPException(status_code=400, detail=exc.message) from exc
        return {"message": (
            f"⚡ Ускорение за {result['rush_eon']} Эонов: "
            f"«{ships_app.SHIP_SYSTEMS[result['track']]['name']}» — ур. {result['level']}!"
        )}


@router.post("/market/buy-lot")
async def market_buy_lot(
    body: dict[str, Any], character: Character = Depends(current_character)
) -> dict[str, Any]:
    """Выкуп лота целиком: {"lot_id": str}."""
    from app import market
    from core.errors import DomainError

    lot_id = str(body.get("lot_id", "")).strip()
    async with session_factory() as session, transactional(session):
        character = await session.get(Character, character.id)  # type: ignore[assignment]
        assert character is not None
        try:
            return await market.buy_lot_fixed(session, character, lot_id)
        except DomainError as exc:
            raise HTTPException(status_code=400, detail=exc.message) from exc


@router.post("/market/buy")
async def market_buy(
    body: dict[str, Any], character: Character = Depends(current_character)
) -> dict[str, Any]:
    """Покупка по рынку: {"item_code": str, "qty": int} — от дешёвых лотов, частично."""
    from app import market
    from core.errors import DomainError

    item_code = str(body.get("item_code", "")).strip()
    try:
        qty = int(body.get("qty", 1))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="qty должно быть числом") from exc
    async with session_factory() as session, transactional(session):
        character = await session.get(Character, character.id)  # type: ignore[assignment]
        assert character is not None
        try:
            return await market.market_buy(session, character, item_code, qty)
        except DomainError as exc:
            raise HTTPException(status_code=400, detail=exc.message) from exc


@router.post("/market/sell")
async def market_sell(
    body: dict[str, Any], character: Character = Depends(current_character)
) -> dict[str, Any]:
    """Выставить лот: {"item_code": str, "qty": int, "unit_price": int}."""
    from app import market
    from core.errors import DomainError

    item_code = str(body.get("item_code", "")).strip()
    try:
        qty = int(body.get("qty", 1))
        unit_price = int(body.get("unit_price", 0))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="qty и цена должны быть числами") from exc
    async with session_factory() as session, transactional(session):
        character = await session.get(Character, character.id)  # type: ignore[assignment]
        assert character is not None
        try:
            lot = await market.create_market_lot(
                session, character, item_code=item_code, qty=qty, unit_price=unit_price
            )
        except DomainError as exc:
            raise HTTPException(status_code=400, detail=exc.message) from exc
        return {"lot_id": str(lot.id), "qty": lot.qty, "unit_price": unit_price}


@router.get("/recipes")
async def recipes(character: Character = Depends(current_character)) -> dict[str, Any]:
    """Рецепты для графического крафта: материалы есть/нужно, доступность, заказы."""
    from app.images import icon_url

    async with session_factory() as session, transactional(session):
        rows = await crafting.list_recipes(session, character)
        for r in rows:
            r["result"]["icon"] = icon_url("items", r["result"]["code"])
            for m in r["materials"]:
                m["icon"] = icon_url("items", m["code"])
        jobs = await crafting.running_jobs(session, character)
        from app.models_game import RecipeTemplate

        jobs_out = []
        for idx, job in enumerate(jobs, start=1):
            recipe = await session.get(RecipeTemplate, job.recipe_id)
            jobs_out.append(
                {
                    "idx": idx,
                    "name": recipe.name if recipe else "?",
                    "finishes_at": f"{job.finishes_at:%H:%M}",
                }
            )
        return {
            "recipes": rows,
            "jobs": jobs_out,
            "slots_total": character.craft_slots,
        }


@router.get("/journal")
async def journal(character: Character = Depends(current_character)) -> dict[str, Any]:
    """Журнал: задания (активные и доступные), достижения (звания), репутация."""
    from app import quests as quests_mod
    from app.models_game import CharacterTitle

    async with session_factory() as session, transactional(session):
        quests_out = []
        for state, quest in await quests_mod.active_quests(session, character):
            quests_out.append(
                {
                    "code": quest.code,
                    "name": quest.name,
                    "description": quest.description,
                    "status": "active",
                    "progress": quests_mod.quest_progress_line(state, quest, character.lang),
                    "reward": await quests_mod.quest_rewards_text(session, quest.rewards or {}),
                }
            )
        for _state, quest in await quests_mod.available_quests(session, character):
            quests_out.append(
                {"code": quest.code, "name": quest.name, "description": quest.description,
                 "status": "available", "progress": "",
                 "reward": await quests_mod.quest_rewards_text(session, quest.rewards or {})}
            )
        titles = (
            await session.scalars(
                sa.select(CharacterTitle).where(CharacterTitle.character_id == character.id)
            )
        ).all()
        from app import achievements as achievements_mod
        from app import dailies as dailies_mod
        from app import reputation as reputation_app
        from app import weekly_goals as weekly_goals_mod
        from app.models_game import Faction

        achievements_out = [achievements_mod.describe(t.title_code) for t in titles]
        dailies_out = await dailies_mod.describe_dailies(session, character)

        # взаимоотношения фракции игрока с остальными ОСНОВНЫМИ фракциями
        own = await session.get(Faction, character.faction_id)
        faction_relations: list[dict[str, Any]] = []
        if own is not None:
            others = (
                await session.scalars(
                    sa.select(Faction).where(
                        Faction.kind == "main", Faction.id != own.id
                    ).order_by(Faction.code)
                )
            ).all()
            for other in others:
                value = await reputation_app.relation_value(session, own.id, other.id)
                faction_relations.append(
                    {
                        "faction": other.name,
                        "value": value,
                        "stage": await reputation_app.relation_stage_label(
                            session, value, character.lang
                        ),
                    }
                )
        return {
            "quests": quests_out,
            "achievements": achievements_out,
            "dailies": dailies_out,
            "weekly": await weekly_goals_mod.describe_data(session, character),
            "reputation": await reputation_app.list_reputations(session, character),
            "own_faction": own.name if own else "?",
            "faction_relations": faction_relations,
            # задания принимаются в Штабе (ТЗ) — в Mini App тоже, если игрок там
            "in_hq": character.hall == "hq",
        }


@router.post("/quests/accept")
async def quest_accept(
    body: dict[str, Any], character: Character = Depends(current_character)
) -> dict[str, Any]:
    """Принять доступное задание из Mini App — только находясь в Штабе (ТЗ)."""
    from app import quests as quests_mod
    from core.errors import DomainError

    code = str(body.get("code", "")).strip()
    async with session_factory() as session, transactional(session):
        character = await session.get(Character, character.id)  # type: ignore[assignment]
        assert character is not None
        if character.hall != "hq":
            raise HTTPException(
                status_code=400, detail="Задания принимаются в Штабе космопорта."
            )
        try:
            quest = await quests_mod.accept_quest(session, character, code)
        except DomainError as exc:
            raise HTTPException(status_code=400, detail=exc.message) from exc
        return {"accepted": quest.code, "name": quest.name}


@router.get("/stats")
async def stats(character: Character = Depends(current_character)) -> dict[str, Any]:
    """Статистика игрока: профиль, счётчики боёв/экспедиций, кошельки."""
    from app import economy
    from app.models_game import CharacterQuest, Faction

    async with session_factory() as session, transactional(session):
        faction = await session.get(Faction, character.faction_id)
        battles_total = int(
            await session.scalar(
                sa.select(sa.func.count()).select_from(Battle).where(
                    Battle.character_id == character.id
                )
            )
            or 0
        )
        battles_won = int(
            await session.scalar(
                sa.select(sa.func.count()).select_from(Battle).where(
                    Battle.character_id == character.id, Battle.status == "won"
                )
            )
            or 0
        )
        expeditions_total = int(
            await session.scalar(
                sa.select(sa.func.count()).select_from(Expedition).where(
                    Expedition.character_id == character.id
                )
            )
            or 0
        )
        quests_done = int(
            await session.scalar(
                sa.select(sa.func.count()).select_from(CharacterQuest).where(
                    CharacterQuest.character_id == character.id,
                    CharacterQuest.status == "completed",
                )
            )
            or 0
        )
        eon_wallet = await economy.get_wallet(session, character.id, economy.EON)
        quant_wallet = await economy.get_wallet(session, character.id, economy.QUANT)
        return {
            "name": character.name,
            "faction": faction.name if faction else "?",
            "created_at": f"{character.created_at:%d.%m.%Y}" if character.created_at else "?",
            "battles_total": battles_total,
            "battles_won": battles_won,
            "expeditions_total": expeditions_total,
            "quests_completed": quests_done,
            "eon": eon_wallet.balance,
            "quant": quant_wallet.balance,
        }


@router.post("/action")
async def action(
    request: Request,
    body: dict[str, Any],
    character: Character = Depends(current_character),
) -> dict[str, Any]:
    """Выполнение игровой команды из мини-аппа (кнопки действий).

    Команда проходит тот же конвейер, что и чат: parse → bus → идемпотентность.
    """
    from app.config import get_settings
    from app.router import route_text_command

    cmd = str(body.get("cmd", "")).strip()
    if not cmd:
        raise HTTPException(status_code=400, detail="пустая команда")
    settings = get_settings()
    platform_user_id: str | None = None
    x_vk_launch_params = request.headers.get("x-vk-launch-params", "")
    if x_vk_launch_params and settings.vk_app_secret:
        from adapters.vk.launch_params import verify_launch_params

        try:
            params = verify_launch_params(x_vk_launch_params, settings.vk_app_secret)
        except ValueError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        platform_user_id = params.get("vk_user_id") or params.get("user_id")
    if platform_user_id is None:
        # dev-режим: любая привязка аккаунта персонажа
        from app.models_game import AccountIdentity

        async with session_factory() as session:
            platform_user_id = await session.scalar(
                sa.select(AccountIdentity.platform_user_id).where(
                    AccountIdentity.account_id == character.account_id
                )
            )
    if platform_user_id is None:
        raise HTTPException(status_code=400, detail="нет привязки платформы")
    result = await route_text_command(
        _bus(),
        session_factory,
        platform="vk",
        platform_user_id=str(platform_user_id),
        text=cmd,
        idempotency_key=f"miniapp:{uuid.uuid4()}",
    )
    return {"message": result.message}


def _bus() -> Any:
    from app.bus import CommandBus

    return CommandBus(session_factory)


@router.get("/battles/{battle_id}/log")
async def battle_log(
    battle_id: uuid.UUID, character: Character = Depends(current_character)
) -> dict[str, Any]:
    async with session_factory() as session, transactional(session):
        battle = await session.get(Battle, battle_id)
        if battle is None or battle.character_id != character.id:
            raise HTTPException(status_code=404, detail="battle not found")
        turns = await battles.battle_journal(session, battle, limit=50)
        return {
            "status": battle.status,
            "turns": [
                {
                    "turn_no": t.turn_no,
                    "actor": t.actor,
                    "summary": t.summary,
                    "log": t.log,
                }
                for t in turns
            ],
        }


@router.get("/quests")
async def api_quests(
    session: AsyncSession = Depends(_session),
    character: Character = Depends(current_character),
) -> dict[str, Any]:
    """Прогресс заданий и фракционных событий (экран обучения Mini App)."""
    from datetime import UTC, datetime

    from sqlalchemy import func, select

    from app import quests as quests_mod
    from app.models_game import FactionEvent, FactionEventParticipant

    rows = await quests_mod.active_quests(session, character)
    quests = [
        {
            "name": q.name,
            "description": q.description,
            "progress": [
                {
                    "type": o.get("type"),
                    "have": min(int(state.progress.get(str(i), 0)), int(o.get("count", 1))),
                    "need": int(o.get("count", 1)),
                }
                for i, o in enumerate(q.objectives)
            ],
        }
        for state, q in rows
    ]
    now = datetime.now(UTC)
    events = (
        await session.scalars(
            select(FactionEvent).where(
                FactionEvent.status == "active", FactionEvent.ends_at > now
            )
        )
    ).all()
    faction_events = []
    for event in events:
        goal = (event.config or {}).get("goal", {})
        total = int(
            await session.scalar(
                select(func.coalesce(func.sum(FactionEventParticipant.contribution), 0)).where(
                    FactionEventParticipant.event_id == event.id
                )
            )
            or 0
        )
        faction_events.append(
            {"name": event.name, "progress": total, "goal": int(goal.get("count", 0))}
        )
    return {"quests": quests, "faction_events": faction_events}


@router.get("/front_war")
async def api_front_war(
    session: AsyncSession = Depends(_session),
    character: Character = Depends(current_character),
) -> dict[str, Any]:
    """Неделя фронта войны фракций: стадия, счёт пары, личный вклад, припасы."""
    from app import front_war

    data = await front_war.status(session, character)
    if data is None:
        return {"active": False, "summary": await front_war.status_text(session, character)}
    return {"active": True, **data}


@router.post("/front_war/deliver")
async def api_front_war_deliver(
    body: dict[str, Any],
    session: AsyncSession = Depends(_session),
    character: Character = Depends(current_character),
) -> dict[str, Any]:
    """Сдача военных припасов на фронт: {"code": "war_ration"|"war_ammo"|"war_fuel"|"all"}."""
    from app import front_war
    from core.errors import DomainError

    code = str(body.get("code", "")).strip().lower()
    try:
        result = await front_war.deliver_supplies(session, character, code)
    except DomainError as exc:
        raise HTTPException(status_code=400, detail=exc.message) from exc
    return result


@router.get("/boss")
async def api_boss(
    session: AsyncSession = Depends(_session),
    character: Character = Depends(current_character),
) -> dict[str, Any]:
    """Нейтральный босс (состояние для мини-аппа)."""
    from app import neutral_boss

    data = await neutral_boss.boss_status(session, character)
    if "calm" in data:
        return {"calm": data["calm"]}
    from app.config import get_settings

    boss = data["boss"]
    gid = get_settings().vk_group_id
    return {
        "chat_url": f"https://vk.me/club{gid}" if gid else "https://vk.com/",
        "cycle": boss.cycle,
        "status": boss.status,
        "neutral": data["neutral_name"],
        "faction": data["faction_name"],
        "hp_left": int(boss.hp_left),
        "hp_total": int(boss.hp_total),
        "ends_at": boss.ends_at.isoformat(),
        "energy": data["energy"],
        "energy_max": data["energy_max"],
        "next_energy_in": data["next_energy_in"],
        "my_damage": data["my_damage"],
        "my_contrib": data["my_contrib"],
        "my_hits": data["my_hits"],
        "systems": data["systems"],
        "systems_avail": data.get("systems_avail", {}),
        "rounds": data["rounds"],
    }


@router.post("/events/boss/attack")
async def api_boss_attack(
    session: AsyncSession = Depends(_session),
    character: Character = Depends(current_character),
) -> dict[str, Any]:
    """Вариант A: запускает бой с боссом — продолжать ходами в чате бота."""
    from app import neutral_boss
    from app.config import get_settings
    from core.errors import DomainError

    try:
        result = await neutral_boss.attack(session, character)
    except DomainError as exc:
        raise HTTPException(status_code=400, detail=exc.message) from exc
    gid = get_settings().vk_group_id
    return {
        "rounds": result["rounds"],
        "message": f"👹 Бой с флотилией начат (лимит {result['rounds']} раундов). "
        "Делайте ходы кнопками в чате с ботом — после боя вернитесь сюда за следующим.",
        "chat_url": f"https://vk.me/club{gid}" if gid else "https://vk.com/",
    }


@router.post("/events/boss/contribute")
async def api_boss_contribute(
    body: dict[str, Any],
    session: AsyncSession = Depends(_session),
    character: Character = Depends(current_character),
) -> dict[str, Any]:
    """Вложить ресурсы в объект вклада: {"system": code, "qty": int}."""
    from app import neutral_boss
    from core.errors import DomainError

    system = str(body.get("system", ""))
    qty = max(1, int(body.get("qty", 1) or 1))
    try:
        result = await neutral_boss.invest(session, character, system, qty)
    except DomainError as exc:
        raise HTTPException(status_code=400, detail=exc.message) from exc
    name = neutral_boss.SYSTEMS[system]["name"]
    msg = f"🏗 В «{name}» вложено {result['invested']} ед. (уровень: {result['level']})."
    if result["leveled_up"]:
        msg += " Уровень повышен!"
    return {"message": msg}


@router.get("/threat")
async def api_threat(
    session: AsyncSession = Depends(_session),
    character: Character = Depends(current_character),
) -> dict[str, Any]:
    """Космоугроза (состояние для мини-аппа)."""
    from app import cosmic_threat

    data = await cosmic_threat.threat_status(session, character)
    if "calm" in data:
        return {"active": False, "calm": data["calm"]}
    threat = data["threat"]
    idx = data["session_idx"]
    act = await cosmic_threat.my_action(session, threat, character.id, idx)
    return {
        "active": True,
        "status": threat.status,
        "type": data["type"],
        "faction": data["faction_name"],
        "hp_left": int(threat.hp_left),
        "hp_total": int(threat.hp_total),
        "hull_left": int(threat.hull_left),
        "hull_total": int(threat.hull_total),
        "ends_at": threat.ends_at.isoformat(),
        "session_left": data["session_left"],
        "my_points": data["my_points"],
        "acted": data["acted"],
        "current_kind": act.kind if act else None,
        "phases_passed": data["phases_passed"],
        "action_names": {k: v["name"] for k, v in cosmic_threat.ACTIONS.items()},
    }


@router.post("/events/threat/action")
async def api_threat_action(
    body: dict[str, Any],
    session: AsyncSession = Depends(_session),
    character: Character = Depends(current_character),
) -> dict[str, Any]:
    """Выбор действия на сессию: {"kind": attack|power|heal|item}."""
    from app import cosmic_threat
    from core.errors import DomainError

    kind = str(body.get("kind", ""))
    try:
        result = await cosmic_threat.choose_action(session, character, kind)
    except DomainError as exc:
        raise HTTPException(status_code=400, detail=exc.message) from exc
    return {
        "kind": kind,
        "name": result["name"],
        "message": f"🎯 Выбрано: {result['name']}. До конца сессии {result['session_left'] // 60} мин.",
    }


@router.get("/ref")
async def api_ref_status(
    session: AsyncSession = Depends(_session),
    character: Character = Depends(current_character),
) -> dict[str, Any]:
    """Рефералка: мой код, ссылка-приглашение, счётчик."""
    from app import referral as referral_mod

    return await referral_mod.status(session, character)


@router.post("/ref/claim")
async def api_ref_claim(
    body: dict[str, Any],
    session: AsyncSession = Depends(_session),
    character: Character = Depends(current_character),
) -> dict[str, Any]:
    """Принять код приглашения (открытие мини-аппа по ссылке с #ref=КОД)."""
    from app import referral as referral_mod
    from core.errors import DomainError

    try:
        result = await referral_mod.claim(session, character, str(body.get("code", "")))
    except DomainError as exc:
        raise HTTPException(status_code=400, detail=exc.message) from exc
    return {"inviter": result["inviter"]}


@router.get("/perks")
async def api_perks(
    session: AsyncSession = Depends(_session),
    character: Character = Depends(current_character),
) -> dict[str, Any]:
    """Постоянные перки: уровни и цены следующих (экран «Перки»)."""
    from app import perks as perks_mod

    out = []
    for code, spec in perks_mod.PERKS.items():
        lvl = perks_mod.level(character, code)
        out.append({
            "code": code,
            "name": spec["name"],
            "description": spec["description"],
            "level": lvl,
            "max_level": int(spec["max_level"]),
            "price_eon": None if lvl >= int(spec["max_level"])
            else await perks_mod.price(session, character, code),
        })
    return {"perks": out}


@router.post("/perks/buy")
async def api_perks_buy(
    body: dict[str, Any],
    session: AsyncSession = Depends(_session),
    character: Character = Depends(current_character),
) -> dict[str, Any]:
    """Купить уровень перка за Эоны."""
    from app import perks as perks_mod

    result = await perks_mod.buy(session, character, str(body.get("code", "")))
    return result


@router.get("/titles")
async def api_titles(
    session: AsyncSession = Depends(_session),
    character: Character = Depends(current_character),
) -> dict[str, Any]:
    """Титулы: список доступных + экипированный (экран «Титулы»)."""
    from app import titles as titles_mod

    owned = await titles_mod.owned_titles(session, character)
    return {
        "active": character.active_title,
        "display": titles_mod.display_name(character),
        "owned": [{"code": c, "name": n} for c, n in owned.items()],
    }


@router.post("/titles/equip")
async def api_titles_equip(
    body: dict[str, Any],
    session: AsyncSession = Depends(_session),
    character: Character = Depends(current_character),
) -> dict[str, Any]:
    """Экипировать титул (code=null — снять)."""
    from app import titles as titles_mod
    from core.errors import DomainError

    raw = body.get("code")
    code = None if raw in (None, "", "none") else str(raw)
    try:
        message = await titles_mod.equip(session, character, code)
    except DomainError as exc:
        raise HTTPException(status_code=400, detail=exc.message) from exc
    return {"display": titles_mod.display_name(character), "message": message}
