"""Этап 7: экономика — целостность денег, резервы, передачи, аукцион, рынок, подписки."""
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from app import characters, economy, market, payments
from app.models import Timer
from app.models_game import (
    Character,
    ItemTemplate,
    Subscription,
    WalletLedger,
)
from core.errors import DomainError
from tests.conftest import requires_db


async def _character(session, seeded, name: str | None = None) -> Character:
    account, _ = await characters.get_or_create_account(
        session, platform="console", platform_user_id=f"user-{uuid.uuid4().hex[:12]}"
    )
    character = await characters.create_character(
        session,
        account_id=account.id,
        name=name or f"Тестер{uuid.uuid4().hex[:6]}",
        faction_code="azimuth",
    )
    await session.flush()
    return character


async def _balance(session, character, currency) -> tuple[int, int]:
    wallet = await economy.get_wallet(session, character.id, currency)
    return wallet.balance, wallet.reserved


@requires_db
async def test_wallet_ledger_integrity(session, seeded):
    character = await _character(session, seeded)
    await economy.credit(session, character, economy.QUANT, 1000, reason="test_mint")

    balance, reserved = await _balance(session, character, economy.QUANT)
    assert (balance, reserved) == (1000, 0)

    await economy.debit(session, character, economy.QUANT, 300, reason="test_pay")
    balance, _ = await _balance(session, character, economy.QUANT)
    assert balance == 700

    rows = (
        await session.scalars(
            sa.select(WalletLedger).where(WalletLedger.character_id == character.id)
        )
    ).all()
    assert [r.delta for r in rows] == [1000, -300]
    assert rows[-1].balance_after == 700  # контрольная сумма после каждой операции

    with pytest.raises(DomainError) as exc_info:
        await economy.debit(session, character, economy.QUANT, 99999, reason="overdraft")
    assert exc_info.value.code == "insufficient_funds"
    balance, _ = await _balance(session, character, economy.QUANT)
    assert balance == 700  # баланс не ушёл в минус


@requires_db
async def test_reserve_unreserve_cycle(session, seeded):
    character = await _character(session, seeded)
    await economy.credit(session, character, economy.QUANT, 500, reason="mint")
    await economy.reserve(session, character, economy.QUANT, 200, reason="deal", ref_id="d1")
    balance, reserved = await _balance(session, character, economy.QUANT)
    assert (balance, reserved) == (300, 200)

    await economy.unreserve(session, character, economy.QUANT, 200, reason="refund", ref_id="d1")
    balance, reserved = await _balance(session, character, economy.QUANT)
    assert (balance, reserved) == (500, 0)

    # spend_reserved: баланс не трогает, резерв уменьшает
    await economy.reserve(session, character, economy.QUANT, 100, reason="deal", ref_id="d2")
    await economy.spend_reserved(session, character, economy.QUANT, 100, reason="deal", ref_id="d2")
    balance, reserved = await _balance(session, character, economy.QUANT)
    assert (balance, reserved) == (400, 0)


@requires_db
async def test_transfer_auto_executes_below_threshold(session, seeded):
    sender = await _character(session, seeded)
    receiver = await _character(session, seeded, name=f"Получатель{uuid.uuid4().hex[:4]}")
    await economy.credit(session, sender, economy.QUANT, 1000, reason="mint")

    transfer = await economy.create_transfer(session, sender, receiver, quant=100)
    assert transfer.status == "completed"  # обычные исполняются автоматически (ТЗ)

    s_balance, _ = await _balance(session, sender, economy.QUANT)
    r_balance, _ = await _balance(session, receiver, economy.QUANT)
    assert s_balance == 900 and r_balance == 100


@requires_db
async def test_transfer_with_confirmation_flow(session, seeded):
    """Ценные передачи: резерв → подтверждение получателя → исполнение (ТЗ)."""
    sender = await _character(session, seeded)
    receiver = await _character(session, seeded, name=f"Босс{uuid.uuid4().hex[:4]}")
    await economy.credit(session, sender, economy.QUANT, 10_000, reason="mint")

    transfer = await economy.create_transfer(session, sender, receiver, quant=9_000)
    assert transfer.status == "pending_confirmation"
    s_balance, s_reserved = await _balance(session, sender, economy.QUANT)
    assert (s_balance, s_reserved) == (1_000, 9_000)  # активы зарезервированы (ТЗ)

    short = transfer.id.hex[:8]
    await economy.confirm_transfer(session, receiver, short)
    s_balance, s_reserved = await _balance(session, sender, economy.QUANT)
    r_balance, _ = await _balance(session, receiver, economy.QUANT)
    assert (s_balance, s_reserved) == (1_000, 0)
    assert r_balance == 9_000

    timer = await session.scalar(
        sa.select(Timer).where(Timer.type == "transfer_expiry", Timer.payload["transfer_id"].astext == str(transfer.id))
    )
    assert timer is not None and timer.status == "cancelled"


@requires_db
async def test_transfer_decline_and_expiry_refund(session, seeded, bus):

    sender = await _character(session, seeded)
    receiver = await _character(session, seeded, name=f"Отказник{uuid.uuid4().hex[:4]}")
    await economy.credit(session, sender, economy.QUANT, 10_000, reason="mint")

    transfer = await economy.create_transfer(session, sender, receiver, quant=6_000)
    await economy.reject_transfer(session, receiver, transfer.id.hex[:8])
    s_balance, s_reserved = await _balance(session, sender, economy.QUANT)
    assert (s_balance, s_reserved) == (10_000, 0)  # возврат резерва

    # истечение срока
    transfer2 = await economy.create_transfer(session, sender, receiver, quant=5_000)
    await economy.transfer_expiry_handler(session, {"transfer_id": str(transfer2.id)})
    s_balance, s_reserved = await _balance(session, sender, economy.QUANT)
    assert (s_balance, s_reserved) == (10_000, 0)

    # идемпотентность: повторная обработка того же таймера
    await economy.transfer_expiry_handler(session, {"transfer_id": str(transfer2.id)})


@requires_db
async def test_auction_full_cycle(session, seeded, bus):
    """Лот → ставки (резерв) → перебив (возврат) → истечение → расчёт с комиссией."""
    seller = await _character(session, seeded)
    buyer = await _character(session, seeded, name=f"Покупатель{uuid.uuid4().hex[:4]}")
    outbidder = await _character(session, seeded, name=f"Перебивщик{uuid.uuid4().hex[:4]}")
    await economy.credit(session, buyer, economy.QUANT, 1_000, reason="mint")
    await economy.credit(session, outbidder, economy.QUANT, 2_000, reason="mint")

    lot = await market.create_lot(
        session, seller, item_code="scrap_metal", qty=10, min_price=100, buyout=None
    )
    _, items = await characters.list_inventory(session, seller.id)
    assert sum(r.qty for r in items if r.code == "scrap_metal") == 0  # предмет снят с продажи

    await market.place_bid(session, buyer, lot.id.hex[:8], 150)
    _, reserved = await _balance(session, buyer, economy.QUANT)
    assert reserved == 150

    await market.place_bid(session, outbidder, lot.id.hex[:8], 200)
    _, reserved_b = await _balance(session, buyer, economy.QUANT)
    _, reserved_o = await _balance(session, outbidder, economy.QUANT)
    assert reserved_b == 0  # перебитая ставка возвращена
    assert reserved_o == 200

    # фиксируем нейтральную ежедневку, чтобы тест мерил только комиссию рынка, а не бонус дня
    from app import dailies as dailies_app

    seller.daily_state = {
        "date": dailies_app._today(),
        "quests": [{"code": "d_expeditions2", "progress": 0, "done": False}],
    }
    await session.flush()
    # истечение лота: продажа перебивщику
    lot.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    await session.flush()
    await market.auction_expiry_handler(session, {"lot_id": str(lot.id)})
    await session.refresh(lot)
    assert lot.status == "sold"

    s_balance, _ = await _balance(session, seller, economy.QUANT)
    assert s_balance == 200 - 2  # комиссия 1% (ТЗ)
    _, items = await characters.list_inventory(session, outbidder.id)
    assert sum(r.qty for r in items if r.code == "scrap_metal") == 20  # 10 стартовых + 10 купленных


@requires_db
async def test_auction_rules(session, seeded):
    seller = await _character(session, seeded)
    unique = ItemTemplate(
        code=f"uniq_{uuid.uuid4().hex[:6]}",
        name="Уникум",
        category="special",
        rarity="unique",
        stack_limit=1,
        is_unique=True,
        sellable=False,
    )
    session.add(unique)
    await session.flush()
    await characters.grant_items(session, seller, code=unique.code, qty=1, allow_loss=True)

    with pytest.raises(DomainError) as exc_info:
        await market.create_lot(session, seller, item_code=unique.code, qty=1, min_price=10)
    assert exc_info.value.code == "unique_not_sellable"

    # отмена без ставок → возврат через таймер (ТЗ, 20 минут)
    lot = await market.create_lot(session, seller, item_code="scrap_metal", qty=5, min_price=10)
    text = await market.cancel_lot(session, seller, lot.id.hex[:8])
    assert "20 мин" in text or "вернётся" in text
    await session.refresh(lot)
    assert lot.status == "cancelled_pending_return"

    timer = await session.scalar(
        sa.select(Timer).where(Timer.type == "auction_return", Timer.status == "pending")
    )
    assert timer is not None
    await market.auction_return_handler(session, {"lot_id": str(lot.id)})
    await session.refresh(lot)
    _, items = await characters.list_inventory(session, seller.id)
    assert sum(r.qty for r in items if r.code == "scrap_metal") == 10  # 5 осталось от стартовых + 5 возвращено


@requires_db
async def test_eon_market_settlement(session, seeded):
    seller = await _character(session, seeded)
    buyer = await _character(session, seeded, name=f"Трейдер{uuid.uuid4().hex[:4]}")
    await economy.credit(session, seller, economy.EON, 100, reason="mint")
    await economy.credit(session, buyer, economy.QUANT, 50_000, reason="mint")

    sell = await market.place_eon_order(session, seller, side="sell", amount=30, price=1_000)
    buy = await market.place_eon_order(session, buyer, side="buy", amount=20, price=1_100)

    # цена сделки — по sell (мейкер), частичное исполнение sell
    deals = await market.settle_eon_market(session)
    assert deals == 1
    await session.refresh(sell)
    await session.refresh(buy)
    assert buy.status == "matched" and sell.status == "partial"
    assert sell.filled_eon == 20

    b_eon, _ = await _balance(session, buyer, economy.EON)
    s_quant, _ = await _balance(session, seller, economy.QUANT)
    assert b_eon == 20
    assert s_quant == 20 * 1_000

    # отклонение курса от ориентира — защита от манипуляций
    with pytest.raises(DomainError) as exc_info:
        await market.place_eon_order(session, buyer, side="buy", amount=1, price=10_000)
    assert exc_info.value.code == "price_deviation"

    # отмена остатка ордера возвращает резерв
    await market.cancel_eon_order(session, seller, sell.id.hex[:8])
    s_eon, s_eon_r = await _balance(session, seller, economy.EON)
    assert (s_eon, s_eon_r) == (80, 0)


@requires_db
async def test_exchange_quote_spread(session, seeded):
    """Котировка мгновенного обмена: покупка +5%, продажа −5% от ориентира."""
    quote = await market.exchange_quote(session)
    reference = quote["reference_price_quant"]
    assert quote["buy_price_quant"] == reference * 105 // 100
    assert quote["sell_price_quant"] == reference * 95 // 100


@requires_db
async def test_exchange_buy_sell_moves_rate_and_history(session, seeded):
    """Покупка Эона списывает Кванты по цене со спредом, двигает курс вверх и пишет историю."""
    character = await _character(session, seeded)
    await economy.credit(session, character, economy.QUANT, 1_000_000, reason="mint")

    quote_before = await market.exchange_quote(session)
    reference_before = quote_before["reference_price_quant"]
    buy_price = quote_before["buy_price_quant"]

    result = await market.exchange_eon(session, character, side="buy", amount=10)
    assert result["side"] == "buy"
    assert result["price_quant"] == buy_price
    assert result["total_quant"] == buy_price * 10

    eon_balance, _ = await _balance(session, character, economy.EON)
    quant_balance, _ = await _balance(session, character, economy.QUANT)
    assert eon_balance == 10
    assert quant_balance == 1_000_000 - buy_price * 10

    # курс двинулся вверх на 1% от базовой цены (анкор = референс до сделки)
    expected_step = max(1, reference_before * 1 // 100)
    quote_after = await market.exchange_quote(session)
    assert quote_after["reference_price_quant"] == reference_before + expected_step

    history = await market.exchange_rate_history(session, hours=24)
    assert len(history) == 1
    assert history[0]["side"] == "buy"
    assert history[0]["rate_quant"] == quote_after["reference_price_quant"]

    # вторая сделка (продажа) двигает курс вниз, от того же зафиксированного анкора
    sell_result = await market.exchange_eon(session, character, side="sell", amount=5)
    assert sell_result["side"] == "sell"
    quote_after_sell = await market.exchange_quote(session)
    assert quote_after_sell["reference_price_quant"] == (
        reference_before + expected_step - expected_step
    )

    eon_balance_2, _ = await _balance(session, character, economy.EON)
    assert eon_balance_2 == 5

    history2 = await market.exchange_rate_history(session, hours=24)
    assert len(history2) == 2
    assert history2[1]["side"] == "sell"


@requires_db
async def test_exchange_bad_input(session, seeded):
    character = await _character(session, seeded)
    await economy.credit(session, character, economy.QUANT, 1000, reason="mint")

    with pytest.raises(DomainError) as exc_info:
        await market.exchange_eon(session, character, side="swap", amount=1)
    assert exc_info.value.code == "bad_side"

    with pytest.raises(DomainError) as exc_info:
        await market.exchange_eon(session, character, side="buy", amount=0)
    assert exc_info.value.code == "bad_amount"

    with pytest.raises(DomainError) as exc_info:
        await market.exchange_eon(session, character, side="sell", amount=5)
    assert exc_info.value.code == "insufficient_funds"  # нет Эонов


@requires_db
async def test_subscription_buy_and_expiry(session, seeded):
    character = await _character(session, seeded)
    await economy.credit(session, character, economy.EON, 500, reason="mint")

    await market.buy_offer(session, character, "sub_7")
    sub = await session.scalar(
        sa.select(Subscription).where(Subscription.character_id == character.id, Subscription.status == "active")
    )
    assert sub is not None and sub.kind == "sub_7"
    eon_balance, _ = await _balance(session, character, economy.EON)
    assert eon_balance == 500 - 50  # sub_7 = 50 Эонов (ТЗ)

    # бонусы: +50% инвентаря, +слот крафта (ТЗ)
    assert character.inventory_size == 45
    assert character.craft_slots == 2

    # истечение — бонусы снимаются
    await market.subscription_expiry_handler(session, {"subscription_id": str(sub.id)})
    assert character.inventory_size == 30
    assert character.craft_slots == 1
    # идемпотентно
    await market.subscription_expiry_handler(session, {"subscription_id": str(sub.id)})




@requires_db
async def test_market_lot_book_buyout_partial_and_stats(session, seeded):
    """Маркет (ТЗ): книга из дешёвых лотов, выкуп целиком, частичный выкуп, статистика 24ч."""
    seller = await _character(session, seeded)
    buyer = await _character(session, seeded)
    lot1 = await market.create_market_lot(session, seller, item_code="scrap_metal", qty=4, unit_price=100)
    lot2 = await market.create_market_lot(session, seller, item_code="scrap_metal", qty=6, unit_price=200)

    book = await market.market_book(session, "scrap_metal")
    assert [b["unit_price"] for b in book] == [100, 200]  # от дешёвого
    assert book[0]["qty"] == 4 and book[0]["total"] == 400

    # фиксируем нейтральную ежедневку, чтобы тест мерил только комиссию рынка, а не бонус дня
    from app import dailies as dailies_app

    seller.daily_state = {
        "date": dailies_app._today(),
        "quests": [{"code": "d_expeditions2", "progress": 0, "done": False}],
    }
    await session.flush()
    await economy.credit(session, buyer, economy.QUANT, 2000, reason="test")
    res = await market.buy_lot_fixed(session, buyer, str(lot1.id))
    assert res == {"bought": 4, "spent": 400}
    await session.refresh(lot1)
    assert lot1.status == "sold" and lot1.sold_qty == 4 and lot1.sold_price_total == 400

    # маркет-покупка: дешёвых лотов нет → частичный выкуп следующего
    res = await market.market_buy(session, buyer, "scrap_metal", 4)
    assert res["bought"] == 4 and res["spent"] == 800
    await session.refresh(lot2)
    assert lot2.status == "active" and lot2.qty == 2  # неполный лот остался в продаже

    stats = await market.item_market_stats(session, "scrap_metal")
    assert stats["deals"] == 2 and stats["volume"] == 8
    assert stats["min_unit"] == 100 and stats["max_unit"] == 200 and stats["avg_unit"] == 150

    # продавец получил сумму за вычетом комиссии 1%: 400-4 и 800-8
    wallet = await economy.get_wallet(session, seller.id, economy.QUANT)
    assert wallet.balance == 396 + 792
    # покупателю пришли предметы (10 стартовых + 4 целым лотом + 4 маркетом)
    _, rows = await characters.list_inventory(session, buyer.id)
    assert sum(r.qty for r in rows if r.code == "scrap_metal") == 18


@requires_db
async def test_market_buy_skips_own_lots(session, seeded):
    seller = await _character(session, seeded)
    lot = await market.create_market_lot(session, seller, item_code="scrap_metal", qty=2, unit_price=50)
    book = await market.market_book(session, "scrap_metal", exclude_seller=seller.id)
    assert book[0]["own"] is True
    with pytest.raises(DomainError) as exc_info:
        await market.market_buy(session, seller, "scrap_metal", 1)
    assert exc_info.value.code == "no_offers"
    with pytest.raises(DomainError) as exc_info:
        await market.buy_lot_fixed(session, seller, str(lot.id))
    assert exc_info.value.code == "own_lot"


@requires_db
async def test_market_default_sell_price_is_cheapest_minus_one(session, seeded):
    seller = await _character(session, seeded)
    assert await market.cheapest_unit_price(session, "scrap_metal") is None
    await market.create_market_lot(session, seller, item_code="scrap_metal", qty=1, unit_price=77)
    cheapest = await market.cheapest_unit_price(session, "scrap_metal")
    assert cheapest == 77  # дефолт продажи в UI: 76


@requires_db
async def test_bot_and_miniapp_share_one_auction(session, seeded):
    """Единый аукцион (ТЗ): лот из бота виден в маркете Mini App и наоборот."""
    seller = await _character(session, seeded)
    buyer = await _character(session, seeded)
    # «бот» создаёт фикс-лот (cmd_sell → create_market_lot)
    lot = await market.create_market_lot(session, seller, item_code="scrap_metal", qty=3, unit_price=60)
    # виден и в списке бота, и в книге Mini App
    assert any(row.id == lot.id for row in await market.list_lots(session))
    book = await market.market_book(session, "scrap_metal")
    assert book and book[0]["lot_id"] == str(lot.id)
    # ставки на фикс-лот запрещены — только выкуп
    await economy.credit(session, buyer, economy.QUANT, 500, reason="test")
    with pytest.raises(DomainError) as exc_info:
        await market.place_bid(session, buyer, str(lot.id), 100)
    assert exc_info.value.code == "fixed_price_lot"
    res = await market.buy_lot_fixed(session, buyer, str(lot.id))
    assert res == {"bought": 3, "spent": 180}


@requires_db
async def test_shop_item_pack_and_inventory_upgrade(session, seeded):
    """Магазин (ТЗ): набор снабжения (ремкомплекты + нано-боты); улучшение
    +5 слотов с эскалацией цены 35 → +15 за каждую покупку."""
    character = await _character(session, seeded)
    await economy.credit(session, character, economy.EON, 200, reason="test")
    size_before = character.inventory_size

    await market.buy_offer(session, character, "pack_supplies")
    _, rows = await characters.list_inventory(session, character.id)
    assert sum(r.qty for r in rows if r.code == "repair_kit") == 5 + 10  # старт 5 (ТЗ)
    assert sum(r.qty for r in rows if r.code == "nano_bots_large") == 10

    await market.buy_offer(session, character, "upgrade_inv_5")  # 35
    assert character.inventory_size == size_before + 5
    await market.buy_offer(session, character, "upgrade_inv_5")  # 35 + 15 = 50
    assert character.inventory_size == size_before + 10

    wallet = await economy.get_wallet(session, character.id, economy.EON)
    assert wallet.balance == 200 - 50 - 35 - 50

    # цена в витрине персональная: следующая покупка — 65
    from app.models_game import ShopOffer

    offer = await session.scalar(sa.select(ShopOffer).where(ShopOffer.code == "upgrade_inv_5"))
    assert offer is not None
    assert await market.offer_price(session, character, offer) == 65


@requires_db
async def test_custom_eon_order_one_rub_per_eon(session, seeded):
    """Произвольное количество Эонов (ТЗ): 1 Эон = 1 ₽, сумма фиксируется."""
    from adapters.payments.mock import MockProvider

    character = await _character(session, seeded)
    provider = MockProvider(base_url="http://test")
    order = await payments.create_eon_order(
        session, character, eons=137, provider=provider
    )
    assert order.eons == 137 and order.amount_rub == 137
    assert order.offer_id is None
    assert order.pay_url

    with pytest.raises(DomainError):
        await payments.create_eon_order(session, character, eons=0, provider=provider)


@requires_db
async def test_subscription_prices_and_discount(session, seeded):
    """Подписки (ТЗ): 7 дн — 50 Эонов, 30 дн — 200; скидка видна в расчёте."""
    from app.models_game import ShopOffer

    sub7 = await session.scalar(sa.select(ShopOffer).where(ShopOffer.code == "sub_7"))
    sub30 = await session.scalar(sa.select(ShopOffer).where(ShopOffer.code == "sub_30"))
    assert sub7 is not None and sub7.price_eon == 50
    assert sub30 is not None and sub30.price_eon == 200
    weekly_cost = round(30 / 7 * sub7.price_eon)
    assert weekly_cost > sub30.price_eon  # скидка существует
