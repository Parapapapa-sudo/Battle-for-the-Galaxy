"""ЮKassa: маппинг событий webhook в статусы заказа."""
from adapters.payments.yookassa import map_event


def test_map_event_succeeded():
    assert map_event("payment.succeeded") == "paid"


def test_map_event_canceled():
    assert map_event("payment.canceled") == "cancelled"


def test_map_event_waiting_for_capture():
    assert map_event("payment.waiting_for_capture") == "pending"


def test_map_event_unknown_is_none():
    assert map_event("refund.succeeded") is None
    assert map_event("payment.created") is None
