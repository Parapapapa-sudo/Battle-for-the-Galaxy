"""Аукцион, внутренний рынок Эонов, магазин и подписки.

ТЗ-критерии:
- аукцион: комиссия 1%, лимит лотов 5/10 (подписчик), уникальные не продаются,
  отмена без ставок → возврат предмета через 20 минут; установленный модуль требует снятия;
- ставки резервируют Кванты; перебитая ставка возвращается;
- рынок Эонов: ордерная книга, сведение worker'ом, защита отклонением курса от ориентира;
- мгновенный обмен (Mini App, кнопка «Обменять»): курс = market.reference_price_quant
  (общий ориентир с ордерной книгой) ± спред market.exchange_spread_pct (по умолчанию 5%:
  покупка Эонов дороже рынка, продажа дешевле); каждая сделка двигает reference_price_quant
  на market.exchange_drift_pct (по умолчанию 1%) от ЗАФИКСИРОВАННОГО анкора
  market.exchange_base_price_quant (не от текущего курса — иначе шаг дрейфа сам бы
  экспоненциально рос/падал при серии сделок в одну сторону, что не было целью ТЗ);
  анкор фиксируется равным текущему ориентиру при первой сделке, если не задан.
  Денежные операции — только через app.economy (ledger); история курса — eon_rate_history
  (дашборд 24ч в Mini App);
- подписка 7/30 дней за Эоны: +50% инвентаря, +слот крафта; бонусы снимаются по истечении;
- платежи: webhook идемпотентен по (provider, provider_payment_id) — ТЗ.
"""
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import characters, economy, stores
from app.models import ConfigParam, Timer
from app.models_game import (
    AuctionBid,
    AuctionLot,
    Character,
    EonMarketOrder,
    EonRateHistory,
    ItemTemplate,
    Purchase,
    ShopOffer,
    Subscription,
)
from core.errors import DomainError


async def _require_port(session: AsyncSession, character: Character) -> None:
    from app.expeditions import get_ship

    ship = await get_ship(session, character.id)
    if ship.status != "dock":
        raise DomainError("not_in_port", "Это доступно только в космопорту.")


async def has_active_subscription(session: AsyncSession, character: Character) -> bool:
    """Есть ли активная подписка (бонусы: заправка ×2 быстрее и т.п.)."""
    return await _active_subscription(session, character) is not None


async def _active_subscription(session: AsyncSession, character: Character) -> Subscription | None:
    return await session.scalar(
        sa.select(Subscription).where(
            Subscription.character_id == character.id,
            Subscription.status == "active",
            Subscription.expires_at > datetime.now(UTC),
        )
    )


# --- аукцион ----------------------------------------------------------------------


async def create_lot(
    session: AsyncSession,
    seller: Character,
    *,
    item_code: str,
    qty: int,
    min_price: int,
    buyout: int | None = None,
) -> AuctionLot:
    await _require_port(session, seller)
    template = await session.scalar(sa.select(ItemTemplate).where(ItemTemplate.code == item_code))
    if template is None:
        raise DomainError("unknown_item", f"Неизвестный предмет: {item_code}")
    if template.is_unique:
        raise DomainError("unique_not_sellable", "Уникальные предметы нельзя продавать (ТЗ).")
    if not template.sellable:
        raise DomainError("not_sellable", f"«{template.name}» нельзя продать.")
    if qty <= 0 or min_price <= 0 or (buyout is not None and buyout < min_price):
        raise DomainError("bad_args", "Проверьте количество и цену.")

    sub = await _active_subscription(session, seller)
    limit = int(
        await stores.get_param(
            session,
            "auction.max_lots_subscriber" if sub else "auction.max_lots",
            10 if sub else 5,
        )
    )
    from app import perks as perks_app

    limit += perks_app.auction_extra_lots(seller)  # перк «Партнёр»
    active = int(
        await session.scalar(
            sa.select(sa.func.count()).select_from(AuctionLot).where(
                AuctionLot.seller_id == seller.id, AuctionLot.status == "active"
            )
        )
        or 0
    )
    if active >= limit:
        raise DomainError("lot_limit", f"Лимит активных лотов: {limit}.")

    removed = await characters.remove_items(session, seller, code=item_code, qty=qty)
    if removed < qty:
        raise DomainError("no_item", f"Недостаточно «{item_code}» (нужно {qty}).")

    duration = int(await stores.get_param(session, "auction.duration_sec", 86_400))
    lot = AuctionLot(
        seller_id=seller.id,
        item_code=item_code,
        qty=qty,
        min_price_quant=min_price,
        buyout_quant=buyout,
        expires_at=datetime.now(UTC) + timedelta(seconds=duration),
    )
    session.add(lot)
    await session.flush()
    session.add(
        Timer(
            type="auction_expiry",
            character_id=seller.id,
            payload={"lot_id": str(lot.id)},
            fires_at=lot.expires_at,
        )
    )
    await session.flush()
    return lot


# --- маркет с фикс-ценой (Mini App): книга лотов, выкуп, продажа --------------------


async def create_market_lot(
    session: AsyncSession, seller: Character, *, item_code: str, qty: int, unit_price: int
) -> AuctionLot:
    """Лот с фиксированной ценой за единицу (ТЗ: кнопка «Продать» в карточке)."""
    if unit_price <= 0:
        raise DomainError("bad_args", "Цена за единицу должна быть положительной.")
    lot = await create_lot(
        session, seller, item_code=item_code, qty=qty, min_price=unit_price * qty
    )
    lot.unit_price_quant = unit_price
    await session.flush()
    return lot


async def market_book(
    session: AsyncSession,
    item_code: str,
    *,
    limit: int = 5,
    exclude_seller: uuid.UUID | None = None,
) -> list[dict[str, Any]]:
    """Книга предложений: самые дешёвые фикс-лоты по предмету (ТЗ: 5 штук)."""
    query = (
        sa.select(AuctionLot)
        .where(
            AuctionLot.item_code == item_code,
            AuctionLot.status == "active",
            AuctionLot.unit_price_quant.is_not(None),
        )
        .order_by(AuctionLot.unit_price_quant.asc(), AuctionLot.created_at.asc())
        .limit(limit)
    )
    lots = (await session.scalars(query)).all()
    return [
        {
            "lot_id": str(lot.id),
            "qty": lot.qty,
            "unit_price": int(lot.unit_price_quant or 0),
            "total": int(lot.unit_price_quant or 0) * lot.qty,
            "own": exclude_seller is not None and lot.seller_id == exclude_seller,
        }
        for lot in lots
    ]


async def cheapest_unit_price(session: AsyncSession, item_code: str) -> int | None:
    return await session.scalar(
        sa.select(AuctionLot.unit_price_quant)
        .where(
            AuctionLot.item_code == item_code,
            AuctionLot.status == "active",
            AuctionLot.unit_price_quant.is_not(None),
        )
        .order_by(AuctionLot.unit_price_quant.asc())
        .limit(1)
    )


async def _record_sale(lot: AuctionLot, qty: int, total: int) -> None:
    lot.sold_qty += qty
    lot.sold_price_total += total
    lot.sold_at = datetime.now(UTC)


async def _pay_seller(
    session: AsyncSession, seller_id: uuid.UUID, gross: int, lot_id: str
) -> None:
    commission_pct = float(await stores.get_param(session, "auction.commission_pct", 1))
    from app import perks as perks_app

    seller_char = await session.get(Character, seller_id)
    if seller_char is not None:
        commission_pct *= perks_app.auction_commission_mult(seller_char)  # перк «Брокер»
    commission = int(gross * commission_pct) // 100
    seller = await session.get(Character, seller_id)
    if seller is not None:
        await economy.credit(
            session, seller, economy.QUANT, gross - commission,
            reason="auction_sale", ref_id=lot_id,
        )
        from app.quests import track

        await track(session, seller, "market_sale")  # ежедневки/достижения (ТЗ)


async def _grant_market_items(
    session: AsyncSession, buyer: Character, item_code: str, qty: int
) -> None:
    try:
        await characters.grant_items(session, buyer, code=item_code, qty=qty, allow_loss=False)
    except DomainError:
        await characters.grant_items(
            session, buyer, code=item_code, qty=qty, kind="waiting", allow_loss=True
        )


async def buy_lot_fixed(
    session: AsyncSession, buyer: Character, lot_id: str
) -> dict[str, Any]:
    """Выкуп лота целиком по фикс-цене (ТЗ: «Купить лот» в книге предложений)."""
    await _require_port(session, buyer)
    lot = await _find_lot(session, lot_id)
    if lot.unit_price_quant is None:
        raise DomainError("not_market_lot", "Это лот со ставками — используйте ставки.")
    if lot.seller_id == buyer.id:
        raise DomainError("own_lot", "Нельзя купить свой лот.")
    unit = int(lot.unit_price_quant)
    total = unit * lot.qty
    await economy.debit(session, buyer, economy.QUANT, total, reason="auction_buy", ref_id=str(lot.id))
    await _pay_seller(session, lot.seller_id, total, str(lot.id))
    await _grant_market_items(session, buyer, lot.item_code, lot.qty)
    await _record_sale(lot, lot.qty, total)
    lot.status = "sold"
    await stores.cancel_timer(
        session, timer_type="auction_expiry", payload_id_key="lot_id", payload_id=str(lot.id)
    )
    await stores.add_outbox(
        session,
        character_id=lot.seller_id,
        text=f"Лот «{await characters.item_name(session, lot.item_code)}» "
             f"выкуплен целиком за {total} Квантов.",
    )
    await session.flush()
    return {"bought": lot.qty, "spent": total}


async def market_buy(
    session: AsyncSession, buyer: Character, item_code: str, qty: int
) -> dict[str, Any]:
    """Покупка «по рынку» (ТЗ): выкуп от самого дешёвого лота, неполные лоты можно."""
    await _require_port(session, buyer)
    if qty <= 0:
        raise DomainError("bad_args", "Количество должно быть положительным.")
    lots = (
        await session.scalars(
            sa.select(AuctionLot)
            .where(
                AuctionLot.item_code == item_code,
                AuctionLot.status == "active",
                AuctionLot.unit_price_quant.is_not(None),
                AuctionLot.seller_id != buyer.id,
            )
            .order_by(AuctionLot.unit_price_quant.asc(), AuctionLot.created_at.asc())
            .with_for_update()
        )
    ).all()
    bought = 0
    spent = 0
    for lot in lots:
        if bought >= qty:
            break
        take = min(qty - bought, lot.qty)
        cost = take * int(lot.unit_price_quant or 0)
        await economy.debit(
            session, buyer, economy.QUANT, cost, reason="auction_buy", ref_id=str(lot.id)
        )
        await _pay_seller(session, lot.seller_id, cost, str(lot.id))
        await _record_sale(lot, take, cost)
        lot.qty -= take
        bought += take
        spent += cost
        if lot.qty == 0:
            lot.status = "sold"
            await stores.cancel_timer(
                session, timer_type="auction_expiry",
                payload_id_key="lot_id", payload_id=str(lot.id),
            )
        await stores.add_outbox(
            session,
            character_id=lot.seller_id,
            text=f"Маркет: продано {take}× "
                 f"«{await characters.item_name(session, item_code)}» за {cost} Квантов.",
        )
    if bought == 0:
        raise DomainError("no_offers", "Нет доступных лотов по этому предмету.")
    await _grant_market_items(session, buyer, item_code, bought)
    await session.flush()
    return {"bought": bought, "spent": spent, "requested": qty}


async def item_market_stats(
    session: AsyncSession, item_code: str, *, hours: int = 24
) -> dict[str, Any]:
    """Статистика аукциона по предмету за период (ТЗ: блок в карточке предмета)."""
    cutoff = datetime.now(UTC) - timedelta(hours=hours)
    rows = (
        await session.scalars(
            sa.select(AuctionLot).where(
                AuctionLot.item_code == item_code,
                AuctionLot.sold_at.is_not(None),
                AuctionLot.sold_at >= cutoff,
                AuctionLot.sold_qty > 0,
            )
        )
    ).all()
    if not rows:
        return {"deals": 0, "volume": 0, "min_unit": None, "avg_unit": None, "max_unit": None}
    volume = sum(lot.sold_qty for lot in rows)
    total = sum(int(lot.sold_price_total) for lot in rows)
    units = [int(lot.sold_price_total) / lot.sold_qty for lot in rows if lot.sold_qty > 0]
    return {
        "deals": len(rows),
        "volume": volume,
        "min_unit": round(min(units), 2),
        "avg_unit": round(total / volume, 2) if volume else None,
        "max_unit": round(max(units), 2),
    }


async def list_lots(session: AsyncSession) -> list[AuctionLot]:
    return list(
        (
            await session.scalars(
                sa.select(AuctionLot)
                .where(AuctionLot.status == "active")
                .order_by(AuctionLot.created_at.desc())
                .limit(20)
            )
        ).all()
    )


async def place_bid(
    session: AsyncSession, bidder: Character, lot_id: str, amount: int
) -> AuctionLot:
    await _require_port(session, bidder)
    lot = await _find_lot(session, lot_id)
    if lot.unit_price_quant is not None:
        raise DomainError(
            "fixed_price_lot",
            f"Лот с фикс-ценой — покупайте командой: lotbuy {lot.id.hex[:8]}",
        )
    if lot.seller_id == bidder.id:
        raise DomainError("own_lot", "Нельзя ставить на свой лот.")
    current = lot.top_bid or lot.min_price_quant
    if amount <= current:
        raise DomainError("bid_too_low", f"Ставка должна быть выше {current}.")

    await economy.reserve(
        session, bidder, economy.QUANT, amount, reason="auction_bid", ref_id=str(lot.id)
    )
    if lot.top_bidder_id is not None and lot.top_bid:
        previous = await session.get(Character, lot.top_bidder_id)
        if previous is not None:
            await economy.unreserve(
                session, previous, economy.QUANT, lot.top_bid, reason="outbid", ref_id=str(lot.id)
            )
    lot.top_bid = amount
    lot.top_bidder_id = bidder.id
    session.add(AuctionBid(lot_id=lot.id, bidder_id=bidder.id, amount=amount))

    if lot.buyout_quant is not None and amount >= lot.buyout_quant:
        await _settle_lot(session, lot)
    await session.flush()
    return lot


async def cancel_lot(session: AsyncSession, seller: Character, lot_id: str) -> str:
    await _require_port(session, seller)
    lot = await _find_lot(session, lot_id)
    if lot.seller_id != seller.id:
        raise DomainError("not_your_lot", "Это не ваш лот.")
    if lot.top_bid is not None:
        raise DomainError("has_bids", "Нельзя отменить лот со ставками.")
    lot.status = "cancelled_pending_return"
    delay = int(await stores.get_param(session, "auction.cancel_return_sec", 1200))
    return_at = datetime.now(UTC) + timedelta(seconds=delay)
    await stores.cancel_timer(
        session, timer_type="auction_expiry", payload_id_key="lot_id", payload_id=str(lot.id)
    )
    session.add(
        Timer(
            type="auction_return",
            character_id=seller.id,
            payload={"lot_id": str(lot.id)},
            fires_at=return_at,
        )
    )
    await session.flush()
    return f"Лот отменён. Предмет вернётся через {delay // 60} минут (ТЗ)."


async def _settle_lot(session: AsyncSession, lot: AuctionLot) -> None:
    """Продажа: покупателю предмет (при переполнении — waiting), продавцу цена − комиссия."""
    commission_pct = float(await stores.get_param(session, "auction.commission_pct", 1))
    seller = await session.get(Character, lot.seller_id)
    from app import perks as perks_app

    if seller is not None:
        commission_pct *= perks_app.auction_commission_mult(seller)  # перк «Брокер»
    price = int(lot.top_bid or lot.min_price_quant)
    commission = int(price * commission_pct) // 100

    bidder = await session.get(Character, lot.top_bidder_id) if lot.top_bidder_id else None
    assert seller is not None
    if bidder is None:
        raise DomainError("no_bidder", "Нет ставок.")

    await economy.spend_reserved(
        session, bidder, economy.QUANT, price, reason="auction_buy", ref_id=str(lot.id)
    )
    await economy.credit(
        session, seller, economy.QUANT, price - commission, reason="auction_sale", ref_id=str(lot.id)
    )
    template = await session.scalar(sa.select(ItemTemplate).where(ItemTemplate.code == lot.item_code))
    assert template is not None
    try:
        await characters.grant_items(
            session, bidder, code=lot.item_code, qty=lot.qty, allow_loss=False
        )
    except DomainError:
        await characters.grant_items(
            session, bidder, code=lot.item_code, qty=lot.qty, kind="waiting", allow_loss=True
        )
    lot.status = "sold"
    await _record_sale(lot, lot.qty, price)
    from app.quests import track

    await track(session, seller, "market_sale")
    await stores.add_outbox(
        session, character_id=seller.id, text=f"Лот «{template.name}» продан за {price} Квантов."
    )


async def auction_expiry_handler(session: AsyncSession, payload: dict[str, Any]) -> None:
    lot = await session.get(AuctionLot, uuid.UUID(str(payload["lot_id"])))
    if lot is None or lot.status != "active":
        return
    if lot.top_bid is not None and lot.top_bidder_id is not None:
        await _settle_lot(session, lot)
    else:
        lot.status = "expired"
        await _return_lot_items(session, lot)
    await session.flush()


async def auction_return_handler(session: AsyncSession, payload: dict[str, Any]) -> None:
    """Возврат предмета после отмены лота (20 минут — ТЗ)."""
    lot = await session.get(AuctionLot, uuid.UUID(str(payload["lot_id"])))
    if lot is None or lot.status != "cancelled_pending_return":
        return
    await _return_lot_items(session, lot)
    await session.flush()


async def _return_lot_items(session: AsyncSession, lot: AuctionLot) -> None:
    seller = await session.get(Character, lot.seller_id)
    assert seller is not None
    await characters.grant_items(
        session, seller, code=lot.item_code, qty=lot.qty, allow_loss=True
    )
    lot.status = "expired" if lot.status == "cancelled_pending_return" else lot.status
    await stores.add_outbox(
        session,
        character_id=seller.id,
        text=f"Предмет «{await characters.item_name(session, lot.item_code)}» "
             f"×{lot.qty} возвращён.",
    )


async def _find_lot(session: AsyncSession, lot_id: str) -> AuctionLot:
    needle = lot_id.lower().replace("-", "")  # полный UUID или короткий hex-префикс (бот)
    lots = (
        await session.scalars(
            sa.select(AuctionLot).where(AuctionLot.status == "active").order_by(AuctionLot.created_at.desc()).limit(50)
        )
    ).all()
    for lot in lots:
        if lot.id.hex.startswith(needle):
            return lot
    raise DomainError("no_lot", f"Нет активного лота «{lot_id}».")


# --- рынок Эонов -------------------------------------------------------------------


async def place_eon_order(
    session: AsyncSession, character: Character, *, side: str, amount: int, price: int
) -> EonMarketOrder:
    """Ордер buy/sell Эонов. Средства резервируются; сведение — worker."""
    if side not in ("buy", "sell"):
        raise DomainError("bad_side", "Сторона: buy | sell.")
    min_e = int(await stores.get_param(session, "market.order_min_eon", 1))
    max_e = int(await stores.get_param(session, "market.order_max_eon", 1000))
    if not min_e <= amount <= max_e:
        raise DomainError("bad_amount", f"Размер ордера вне лимита ({min_e}..{max_e} Эонов).")
    reference = int(await stores.get_param(session, "market.reference_price_quant", 1000))
    max_dev = int(await stores.get_param(session, "market.max_deviation_pct", 50))
    if abs(price - reference) * 100 > max_dev * reference:
        raise DomainError("price_deviation", "Цена слишком далеко от ориентира курса.")

    order = EonMarketOrder(
        character_id=character.id, side=side, amount_eon=amount, price_quant=price
    )
    session.add(order)
    await session.flush()
    if side == "sell":
        await economy.reserve(
            session, character, economy.EON, amount, reason="eon_sell", ref_id=str(order.id)
        )
    else:
        await economy.reserve(
            session, character, economy.QUANT, amount * price, reason="eon_buy", ref_id=str(order.id)
        )
    await session.flush()
    return order


async def settle_eon_market(session: AsyncSession) -> int:
    """Сведение ордеров: buy.price >= sell.price, сделка по цене sell (мейкер)."""
    buys = list(
        (
            await session.scalars(
                sa.select(EonMarketOrder)
                .where(EonMarketOrder.side == "buy", EonMarketOrder.status.in_(["open", "partial"]))
                .order_by(EonMarketOrder.price_quant.desc())
            )
        ).all()
    )
    sells = list(
        (
            await session.scalars(
                sa.select(EonMarketOrder)
                .where(EonMarketOrder.side == "sell", EonMarketOrder.status.in_(["open", "partial"]))
                .order_by(EonMarketOrder.price_quant.asc())
            )
        ).all()
    )
    deals = 0
    for buy in buys:
        for sell in sells:
            if buy.status == "matched" or sell.status == "matched":
                continue
            if buy.character_id == sell.character_id:
                continue
            if buy.price_quant < sell.price_quant:
                continue
            deal = min(buy.amount_eon - buy.filled_eon, sell.amount_eon - sell.filled_eon)
            if deal <= 0:
                continue
            price = sell.price_quant
            buyer = await session.get(Character, buy.character_id)
            seller = await session.get(Character, sell.character_id)
            assert buyer is not None and seller is not None

            await economy.spend_reserved(
                session, buyer, economy.QUANT, deal * price, reason="eon_buy", ref_id=str(buy.id)
            )
            await economy.spend_reserved(
                session, seller, economy.EON, deal, reason="eon_sell", ref_id=str(sell.id)
            )
            await economy.credit(
                session, seller, economy.QUANT, deal * price, reason="eon_sell", ref_id=str(sell.id)
            )
            await economy.credit(
                session, buyer, economy.EON, deal, reason="eon_buy", ref_id=str(buy.id)
            )
            buy.filled_eon += deal
            sell.filled_eon += deal
            buy.status = "matched" if buy.filled_eon >= buy.amount_eon else "partial"
            sell.status = "matched" if sell.filled_eon >= sell.amount_eon else "partial"
            deals += 1
    await session.flush()
    return deals


async def cancel_eon_order(session: AsyncSession, character: Character, order_id: str) -> None:
    orders = (
        await session.scalars(
            sa.select(EonMarketOrder)
            .where(EonMarketOrder.character_id == character.id, EonMarketOrder.status.in_(["open", "partial"]))
        )
    ).all()
    for order in orders:
        if order.id.hex.startswith(order_id.lower()):
            remaining = order.amount_eon - order.filled_eon
            if order.side == "sell":
                await economy.unreserve(
                    session, character, economy.EON, remaining, reason="eon_cancel", ref_id=str(order.id)
                )
            else:
                await economy.unreserve(
                    session, character, economy.QUANT, remaining * order.price_quant,
                    reason="eon_cancel", ref_id=str(order.id),
                )
            order.status = "cancelled"
            await session.flush()
            return
    raise DomainError("no_order", f"Нет открытого ордера «{order_id}».")


# --- мгновенный обмен (Mini App, кнопка «Обменять») -------------------------------


async def _set_param(session: AsyncSession, key: str, value: Any) -> None:
    """Внутренняя запись config_params (не через admin.set_config — нет AdminUser)."""
    param = await session.get(ConfigParam, key)
    if param is None:
        session.add(ConfigParam(key=key, value=value, updated_by="market.exchange"))
    else:
        param.value = value
        param.updated_by = "market.exchange"
        param.version += 1


async def _exchange_base_price(session: AsyncSession, reference: int) -> int:
    """Анкор для шага дрейфа курса; фиксируется равным текущему ориентиру при первом обращении."""
    base = await stores.get_param(session, "market.exchange_base_price_quant", None)
    if base is None:
        await _set_param(session, "market.exchange_base_price_quant", reference)
        return reference
    return int(base)


async def exchange_quote(session: AsyncSession) -> dict[str, int]:
    """Текущие цены мгновенного обмена: курс ориентира, цена покупки/продажи Эонов."""
    reference = int(await stores.get_param(session, "market.reference_price_quant", 1000))
    spread_pct = int(await stores.get_param(session, "market.exchange_spread_pct", 5))
    buy_price = reference * (100 + spread_pct) // 100  # покупка Эонов дороже рынка
    sell_price = reference * (100 - spread_pct) // 100  # продажа Эонов дешевле рынка
    return {
        "reference_price_quant": reference,
        "buy_price_quant": max(1, buy_price),
        "sell_price_quant": max(1, sell_price),
    }


async def exchange_eon(
    session: AsyncSession, character: Character, *, side: str, amount: int
) -> dict[str, Any]:
    """Мгновенный обмен Эонов↔Кванты по курсу со спредом (минуя ордерную книгу).

    side="buy" — персонаж покупает Эоны за Кванты (платит buy_price_quant за Эон);
    side="sell" — персонаж продаёт Эоны за Кванты (получает sell_price_quant за Эон).
    После сделки ориентир курса (market.reference_price_quant) двигается на
    exchange_drift_pct от зафиксированного анкора: buy — вверх, sell — вниз.
    """
    if side not in ("buy", "sell"):
        raise DomainError("bad_side", "Сторона: buy | sell.")
    if amount <= 0:
        raise DomainError("bad_amount", "Количество Эонов должно быть положительным.")
    min_e = int(await stores.get_param(session, "market.order_min_eon", 1))
    max_e = int(await stores.get_param(session, "market.order_max_eon", 1000))
    if not min_e <= amount <= max_e:
        raise DomainError("bad_amount", f"Размер обмена вне лимита ({min_e}..{max_e} Эонов).")

    quote = await exchange_quote(session)
    reference = quote["reference_price_quant"]
    price = quote["buy_price_quant"] if side == "buy" else quote["sell_price_quant"]
    quant_total = amount * price

    if side == "buy":
        await economy.debit(session, character, economy.QUANT, quant_total, reason="exchange_buy_eon")
        await economy.credit(session, character, economy.EON, amount, reason="exchange_buy_eon")
    else:
        await economy.debit(session, character, economy.EON, amount, reason="exchange_sell_eon")
        await economy.credit(session, character, economy.QUANT, quant_total, reason="exchange_sell_eon")

    base_price = await _exchange_base_price(session, reference)
    drift_pct = int(await stores.get_param(session, "market.exchange_drift_pct", 1))
    step = max(1, base_price * drift_pct // 100)
    new_reference = reference + step if side == "buy" else max(1, reference - step)
    await _set_param(session, "market.reference_price_quant", new_reference)

    session.add(EonRateHistory(rate_quant=new_reference, side=side))
    await session.flush()
    return {
        "side": side,
        "amount_eon": amount,
        "price_quant": price,
        "total_quant": quant_total,
        "new_reference_price_quant": new_reference,
    }


async def exchange_rate_history(session: AsyncSession, hours: int = 24) -> list[dict[str, Any]]:
    """История точек курса за последние `hours` часов — для дашборда Mini App."""
    since = datetime.now(UTC) - timedelta(hours=hours)
    rows = (
        await session.scalars(
            sa.select(EonRateHistory)
            .where(EonRateHistory.created_at >= since)
            .order_by(EonRateHistory.created_at.asc())
        )
    ).all()
    return [
        {"at": row.created_at.isoformat(), "rate_quant": row.rate_quant, "side": row.side}
        for row in rows
    ]


# --- магазин и подписки ------------------------------------------------------------


SUB_DURATION = {"sub_7": 7, "sub_30": 30}


async def list_offers(session: AsyncSession) -> list[ShopOffer]:
    return list(
        (
            await session.scalars(
                sa.select(ShopOffer).where(ShopOffer.status == "published")
            )
        ).all()
    )


async def offer_title(session: AsyncSession, offer: ShopOffer, lang: str = "ru") -> str:
    """Человекочитаемое название предложения (для витрины и кнопок, без кодов)."""
    from app.locale import t

    if offer.kind == "pack":
        return t(
            "shop_pack_name", lang,
            eons=int(offer.payload.get("eons", 0)), rub=offer.price_rub,
        )
    if offer.kind == "items":
        if (offer.payload or {}).get("title"):
            return str(offer.payload["title"])  # составной набор — своё название (ТЗ)
        items = offer.payload.get("items") or []
        if items:
            first = items[0]
            name = await session.scalar(
                sa.select(ItemTemplate.name).where(
                    ItemTemplate.code == str(first.get("code", ""))
                )
            )
            return t(
                "shop_items_name", lang,
                qty=int(first.get("qty", 1)), name=name or str(first.get("code", "?")),
            )
        return offer.code
    if offer.kind == "upgrade":
        return t(
            "shop_upgrade_inv", lang, slots=int(offer.payload.get("inventory_slots", 0))
        )
    if offer.kind == "title":
        from app import titles as titles_app

        return titles_app.TITLES.get(
            str(offer.payload.get("title_code", "")), offer.code
        )
    days = SUB_DURATION.get(str(offer.payload.get("kind", offer.code)), "?")
    return t("shop_sub_name", lang, days=days)


async def offer_price(session: AsyncSession, character: Character, offer: ShopOffer) -> int:
    """Цена в Эонах; улучшения дорожают с каждой покупкой (ТЗ: base + step × куплено)."""
    price = offer.price_eon
    if offer.kind == "upgrade":
        step = int((offer.payload or {}).get("price_step", 0))
        if step:
            bought = int(
                await session.scalar(
                    sa.select(sa.func.count())
                    .select_from(Purchase)
                    .join(ShopOffer, ShopOffer.id == Purchase.offer_id)
                    .where(
                        Purchase.character_id == character.id,
                        ShopOffer.kind == "upgrade",
                    )
                )
                or 0
            )
            price += step * bought
    return price


async def buy_offer(session: AsyncSession, character: Character, offer_code: str) -> Purchase:
    """Покупка за Эоны: списываем Эоны (burn — в рубли не выводятся, ТЗ), выдаём payload."""
    offer = await session.scalar(
        sa.select(ShopOffer).where(ShopOffer.code == offer_code, ShopOffer.status == "published")
    )
    if offer is None:
        raise DomainError("unknown_offer", f"Нет предложения «{offer_code}».")

    price = await offer_price(session, character, offer)
    await economy.debit(session, character, economy.EON, price, reason="shop_purchase")
    purchase = Purchase(
        character_id=character.id,
        offer_id=offer.id,
        provider="internal",
        provider_payment_id=f"internal-{uuid.uuid4()}",
        status="paid",
        paid_at=datetime.now(UTC),
    )
    session.add(purchase)
    await session.flush()

    if offer.kind == "subscription":
        kind = str(offer.payload.get("kind", "sub_7"))
        await grant_subscription(session, character, kind, purchase)
    elif offer.kind == "items":
        # набор предметов (ТЗ): выдача с фолбэком в «Ожидает получения»
        for item in offer.payload.get("items") or []:
            code, qty = str(item["code"]), int(item["qty"])
            try:
                await characters.grant_items(
                    session, character, code=code, qty=qty, allow_loss=False
                )
            except DomainError:
                await characters.grant_items(
                    session, character, code=code, qty=qty, kind="waiting", allow_loss=True
                )
    elif offer.kind == "upgrade":
        # улучшение (ТЗ): +N слотов инвентаря навсегда
        slots = int(offer.payload.get("inventory_slots", 0))
        if slots > 0:
            character.inventory_size += slots
    elif offer.kind == "title":
        # титул-патрон (0085): косметика, экипируется командой «титул»
        from app import titles as titles_app

        await titles_app.grant(session, character, str(offer.payload.get("title_code", "")))
    await session.flush()
    return purchase


async def grant_subscription(
    session: AsyncSession,
    character: Character,
    kind: str,
    purchase: Purchase | None = None,
    *,
    extend: bool = False,
) -> Subscription:
    if kind not in SUB_DURATION:
        raise DomainError("bad_subscription", "Подписка: sub_7 | sub_30.")
    now = datetime.now(UTC)
    days = SUB_DURATION[kind]

    active = await _active_subscription(session, character)
    if active is not None and extend:
        # продление: не сбрасываем бонусы, отодвигаем конец (рефералка)
        active.expires_at = max(active.expires_at, now) + timedelta(days=days)
        return active
    if active is not None:
        active.status = "expired"  # новая заменяет старую
        base_inv = int(await stores.get_param(session, "inventory.base_size", 30))
        base_slots = 1
        character.inventory_size = base_inv
        character.craft_slots = base_slots

    sub = Subscription(
        character_id=character.id,
        kind=kind,
        started_at=now,
        expires_at=now + timedelta(days=days),
        source_purchase_id=purchase.id if purchase else None,
    )
    session.add(sub)

    bonus_pct = int(await stores.get_param(session, "subscription.inventory_bonus_pct", 50))
    bonus_slots = int(await stores.get_param(session, "subscription.craft_slots_bonus", 1))
    base_inv = int(await stores.get_param(session, "inventory.base_size", 30))
    character.inventory_size = base_inv * (100 + bonus_pct) // 100
    character.craft_slots = 1 + bonus_slots
    # обновляем лимит инвентаря корабля
    ship_inventory = await characters.get_inventory(session, character.id, "ship")
    ship_inventory.size_limit = character.inventory_size

    session.add(
        Timer(
            type="subscription_expiry",
            character_id=character.id,
            payload={"subscription_id": str(sub.id)},
            fires_at=sub.expires_at,
        )
    )
    await session.flush()
    return sub


async def subscription_expiry_handler(session: AsyncSession, payload: dict[str, Any]) -> None:
    sub = await session.get(Subscription, uuid.UUID(str(payload["subscription_id"])))
    if sub is None or sub.status != "active":
        return
    sub.status = "expired"
    character = await session.get(Character, sub.character_id)
    assert character is not None
    base_inv = int(await stores.get_param(session, "inventory.base_size", 30))
    character.inventory_size = base_inv
    character.craft_slots = 1
    ship_inventory = await characters.get_inventory(session, character.id, "ship")
    ship_inventory.size_limit = base_inv
    await stores.add_outbox(
        session, character_id=character.id, text="Подписка истекла. Бонусы отключены."
    )
    await session.flush()
