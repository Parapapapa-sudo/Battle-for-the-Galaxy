"""События нейтральных фракций (ТЗ): источники ПОЛОЖИТЕЛЬНОЙ репутации.

- «Разрешение спора»: две нейтральные фракции в бою; поддержка одной даёт
  репутацию с ней и бой с противником другой; пролететь мимо — без последствий.
- «Нужна помощь»: капитан просит детали (≤ эпических); передача даёт кванты и
  репутацию (чем реже деталь, тем больше репутации).
- «Скупщик реликвий»: выкупает ВСЕ части древней реликвии по случайной цене
  100–500 квантов за осколок (+репутация); отказ — без последствий.

Все три — динамические инъекции в arrive_event (как торговец): состав зависит
от случайных фракций/предметов, базовый шаблон — faction_quest_offer.
"""
import random
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import characters, stores
from app.models_game import (
    Character,
    EnemyTemplate,
    EventTemplate,
    Expedition,
    ExpeditionEvent,
    Faction,
    ItemTemplate,
)

_TIER_WEIGHTS = {"normal": 60, "dangerous": 25, "elite": 12, "boss": 3}
_HELP_QTY = {"common": 5, "rare": 2, "epic": 1}


async def _base_template(session: AsyncSession) -> EventTemplate | None:
    return await session.scalar(
        sa.select(EventTemplate).where(EventTemplate.code == "faction_quest_offer")
    )


async def _neutral_factions(session: AsyncSession) -> list[Faction]:
    return list(
        (
            await session.scalars(
                sa.select(Faction).where(Faction.kind == "neutral").order_by(Faction.code)
            )
        ).all()
    )


async def _emit(
    session: AsyncSession,
    character: Character,
    expedition: Expedition,
    snapshot: dict[str, Any],
) -> ExpeditionEvent | None:
    from app.expeditions import describe_event, event_image_pack

    base = await _base_template(session)
    if base is None:
        return None
    event = ExpeditionEvent(
        expedition_id=expedition.id,
        event_template_id=base.id,
        seq=expedition.queue_pos,
        snapshot=snapshot,
    )
    expedition.queue_pos += 1
    expedition.next_event_at = None
    expedition.fuel_remaining = max(0, int(expedition.fuel_remaining) - 1)  # перелёт к событию
    session.add(event)
    await session.flush()
    # картинка: свой пак события (events/<код>) или боевой/общий по типу
    payload = {"image_pack": event_image_pack(snapshot)}
    await stores.add_outbox(
        session, character_id=character.id, text=describe_event(event, lang=character.lang),
        payload=payload,
    )
    await session.flush()
    return event


async def _faction_enemy_pool(
    session: AsyncSession, faction: Faction
) -> tuple[list[str], list[float]]:
    """Пул противников фракции с весами тиров (для боя за чужую сторону)."""
    rows = (
        await session.execute(
            sa.select(EnemyTemplate.code, EnemyTemplate.category).where(
                EnemyTemplate.faction_id == faction.id,
                EnemyTemplate.status == "published",
            )
        )
    ).all()
    codes = [str(code) for code, _ in rows]
    weights = [float(_TIER_WEIGHTS.get(str(cat), 10)) for _, cat in rows]
    return codes, weights


# --- 1. Разрешение спора ---------------------------------------------------------


async def offer_dispute(
    session: AsyncSession,
    character: Character,
    expedition: Expedition,
    rng: random.Random,
) -> ExpeditionEvent | None:
    factions = await _neutral_factions(session)
    ready = []
    for faction in factions:
        codes, weights = await _faction_enemy_pool(session, faction)
        if codes:
            ready.append((faction, codes, weights))
    if len(ready) < 2:
        return None
    (fa, codes_a, weights_a), (fb, codes_b, weights_b) = rng.sample(ready, 2)
    snapshot = {
        "code": "neutral_dispute",
        "name": "Разрешение спора",
        "description": (
            f"Корабли «{fa.name}» и «{fb.name}» сошлись в бою и требуют выбрать сторону. "
            "Поддержка фракции укрепит с ней отношения — и втянет вас в бой."
        ),
        "kind": "interactive",
        "danger_min": 4,
        "danger_max": 7,
        "can_refuse": False,  # есть вариант «Пролететь мимо» — decline не нужен
        "script": {
            "choices": [
                {
                    "key": "1",
                    "text": f"Поддержать «{fa.name}»",
                    "outcome": {
                        "message": f"Вы встали на сторону «{fa.name}»!",
                        "dispute": {"support": fa.code, "against": fb.code},
                        "battle": {"enemies": codes_b, "weights": weights_b},
                    },
                },
                {
                    "key": "2",
                    "text": f"Поддержать «{fb.name}»",
                    "outcome": {
                        "message": f"Вы встали на сторону «{fb.name}»!",
                        "dispute": {"support": fb.code, "against": fa.code},
                        "battle": {"enemies": codes_a, "weights": weights_a},
                    },
                },
                {"key": "3", "text": "Пролететь мимо",
                 "outcome": {"message": "Вы обошли перестрелку стороной."}},
            ]
        },
    }
    return await _emit(session, character, expedition, snapshot)


# --- 2. Нужна помощь --------------------------------------------------------------


async def offer_help(
    session: AsyncSession,
    character: Character,
    expedition: Expedition,
    rng: random.Random,
) -> ExpeditionEvent | None:
    factions = await _neutral_factions(session)
    if not factions:
        return None
    faction = rng.choice(factions)
    # деталь не выше эпической: common 60 / rare 30 / epic 10 (ТЗ)
    rarity = rng.choices(["common", "rare", "epic"], weights=[60, 30, 10], k=1)[0]
    items = (
        await session.scalars(
            sa.select(ItemTemplate)
            .where(
                ItemTemplate.category.in_(["resource", "component"]),
                ItemTemplate.rarity == rarity,
                ItemTemplate.code != "relic_shard",
            )
            .order_by(ItemTemplate.code)
        )
    ).all()
    if not items:
        return None
    item = rng.choice(list(items))
    qty = _HELP_QTY[rarity]
    rep = int(
        await stores.get_param(session, f"neutral.help_rep_{rarity}",
                               {"common": 100, "rare": 250, "epic": 500}[rarity])
    )
    snapshot = {
        "code": "neutral_help",
        "name": "Нужна помощь",
        "description": (
            f"Корабль «{faction.name}» дрейфует: капитан просит {qty}× «{item.name}» "
            "для ремонта. Взамен обещает кванты и благодарность фракции."
        ),
        "kind": "interactive",
        "danger_min": 1,
        "danger_max": 2,
        "can_refuse": False,  # есть вариант «Отказать» — decline не нужен
        "script": {
            "choices": [
                {
                    "key": "1",
                    "text": f"Передать {qty}× «{item.name}»",
                    "outcome": {
                        "message": f"Капитан «{faction.name}» благодарит вас!",
                        "help": {
                            "faction": faction.code,
                            "item": item.code,
                            "qty": qty,
                            "rep": rep,
                            "quant": [50, 150],
                        },
                    },
                },
                {"key": "2", "text": "Отказать",
                 "outcome": {"message": "Капитан ворчит, но отпускает вас."}},
            ]
        },
    }
    return await _emit(session, character, expedition, snapshot)


# --- 3. Скупщик реликвий -----------------------------------------------------------


async def trader_goods_price(session: AsyncSession, item_code: str) -> int:
    """Цена выкупа торгового товара: max(базовая, средняя аукциона 7д при
    достаточной выборке) + наценка, в рамках ±clamp% от базовой (0096)."""
    from app import market as market_app

    base = int(await stores.get_param(session, f"trader.base.{item_code}", 50))
    min_deals = int(await stores.get_param(session, "trader.min_deals", 5))
    markup = float(await stores.get_param(session, "trader.markup_pct", 7))
    clamp_pct = float(await stores.get_param(session, "trader.clamp_pct", 30))
    stats = await market_app.item_market_stats(session, item_code, hours=168)
    anchor: float = float(base)
    if int(stats.get("deals") or 0) >= min_deals and stats.get("avg_unit"):
        anchor = max(base, float(stats["avg_unit"]))
    price = anchor * (1 + markup / 100)
    lo, hi = base * (1 - clamp_pct / 100), base * (1 + clamp_pct / 100)
    return max(1, int(round(min(max(price, lo), hi))))


async def offer_relic_trader(
    session: AsyncSession,
    character: Character,
    expedition: Expedition,
    rng: random.Random,
) -> ExpeditionEvent | None:
    """Скупщик (0096): в 2 раза чаще; 50/50 — осколки реликвий или торговые
    товары (крафтовые, 1–3 шт) по цене рынка + наценка."""
    factions = await _neutral_factions(session)
    if not factions:
        return None
    wants_goods = rng.random() < 0.5  # монетка до выбора фракции
    faction = rng.choice(factions)

    # --- ветка торговых товаров (крафтовых): предлагает то, что есть у игрока ---
    if wants_goods:
        goods = (
            await session.scalars(
                sa.select(ItemTemplate).where(ItemTemplate.category == "trade")
            )
        ).all()
        _, rows = await characters.list_inventory(session, character.id)
        owned_map = {r.code: int(r.qty) for r in rows}
        candidates = [g for g in goods if owned_map.get(g.code, 0) > 0]
        if candidates:
            item = rng.choice(candidates)
            owned = owned_map[item.code]
            limit = int(await stores.get_param(session, "trader.max_qty", 3))
            qty = min(owned, limit)
            price = await trader_goods_price(session, item.code)
            total = price * qty
            snapshot = {
                "code": "relic_trader",
                "name": f"Торговец «{faction.name}»",
                "description": (
                    f"Торговец ищет «{item.name}» для своего контракта: "
                    f"выкупит до {limit} шт. по {price} квантов. У вас есть {owned} шт.\n\n"
                    "Цена — по рынку с небольшой наценкой: крафтить выгоднее, "
                    "чем продавать сырьё."
                ),
                "kind": "interactive",
                "danger_min": 1,
                "danger_max": 1,
                "can_refuse": False,
                "script": {
                    "choices": [
                        {
                            "key": "1",
                            "text": f"Продать {qty} шт. за {total} 🪙",
                            "outcome": {
                                "message": "Торговец проверяет качество и рассчитывается.",
                                "trader_sale": {
                                    "faction": faction.code,
                                    "item": item.code,
                                    "qty": qty,
                                    "price": price,
                                },
                            },
                        },
                        {"key": "2", "text": "Отказаться",
                         "outcome": {"message": "Торговец пожимает плечами и отчаливает."}},
                    ]
                },
            }
            return await _emit(session, character, expedition, snapshot)

    # --- ветка осколков реликвий (как раньше) ---
    _, rows = await characters.list_inventory(session, character.id)
    shards = sum(r.qty for r in rows if r.code == "relic_shard")
    if shards <= 0:
        return None
    price = rng.randint(100, 500)
    total = price * shards
    snapshot = {
        "code": "relic_trader",
        "name": "Скупщик реликвий",
        "description": (
            f"Торговец «{faction.name}» разглядел ваши осколки древней реликвии "
            f"и предлагает {price} квантов за штуку — выкупит все {shards} шт. "
            f"за {total} квантов.\n\nВозможно, кто-то предложит больше?"
        ),
        "kind": "interactive",
        "danger_min": 1,
        "danger_max": 1,
        "can_refuse": False,  # есть вариант «Отказаться» — decline не нужен
        "script": {
            "choices": [
                {
                    "key": "1",
                    "text": f"Продать все {shards} шт. за {total} 🪙",
                    "outcome": {
                        "message": "Торговец довольно улыбается.",
                        "relic_sale": {"faction": faction.code, "price": price},
                    },
                },
                {"key": "2", "text": "Отказаться",
                 "outcome": {"message": "Вы бережёте осколки. Возможно, кто-то предложит больше?"}},
            ]
        },
    }
    return await _emit(session, character, expedition, snapshot)
