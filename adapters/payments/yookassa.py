"""Провайдер ЮKassa (реальные платежи).

API: https://yookassa.ru/developers/api
- авторизация — HTTP Basic: shopId + секретный ключ;
- создание платежа POST /v3/payments с Idempotence-Key (наш id заказа);
- оплата — редирект на confirmation_url ЮKassa, возврат на return_url;
- уведомления — webhook на /payments/webhook (payment.succeeded/canceled).

Контракт PaymentProvider сохранён: остальная логика (зачисление, журнал,
защита от повторного начисления) от провайдера не зависит.
"""
import base64
import uuid
from typing import Any

import httpx

from adapters.payments.base import PaymentProvider, ProviderOrder

API_ROOT = "https://api.yookassa.ru/v3"

_STATUS_MAP = {
    "pending": "pending",
    "waiting_for_capture": "pending",
    "succeeded": "paid",
    "canceled": "cancelled",
}


def map_event(event: str) -> str | None:
    """notification event ЮKassa → наш статус; None — событие не о статусе оплаты."""
    return {
        "payment.succeeded": "paid",
        "payment.canceled": "cancelled",
        "payment.waiting_for_capture": "pending",
    }.get(event)


class YooKassaProvider(PaymentProvider):
    name = "yookassa"

    def __init__(
        self,
        shop_id: str,
        secret_key: str,
        *,
        return_url: str,
        http: httpx.AsyncClient | None = None,
    ):
        token = base64.b64encode(f"{shop_id}:{secret_key}".encode()).decode()
        self._headers = {"Authorization": f"Basic {token}"}
        self._return_url = return_url
        self._http = http or httpx.AsyncClient(timeout=20)

    async def create_order(
        self, *, order_id: str, amount_rub: int, description: str
    ) -> ProviderOrder:
        payload: dict[str, Any] = {
            "amount": {"value": f"{amount_rub:.2f}", "currency": "RUB"},
            "capture": True,  # одностадийная оплата — деньги сразу у нас
            "confirmation": {"type": "redirect", "return_url": self._return_url},
            "description": description[:128],
            "metadata": {"order_id": order_id},
        }
        resp = await self._http.post(
            f"{API_ROOT}/payments",
            json=payload,
            headers={**self._headers, "Idempotence-Key": order_id},
        )
        resp.raise_for_status()
        data = resp.json()
        return ProviderOrder(
            provider_order_id=str(data["id"]),
            pay_url=str(data["confirmation"]["confirmation_url"]),
            status=_STATUS_MAP.get(str(data.get("status", "")), "pending"),
        )

    async def get_status(self, provider_order_id: str) -> str:
        resp = await self._http.get(
            f"{API_ROOT}/payments/{provider_order_id}", headers=self._headers
        )
        resp.raise_for_status()
        return _STATUS_MAP.get(str(resp.json().get("status", "")), "pending")

    async def cancel(self, provider_order_id: str) -> None:
        resp = await self._http.post(
            f"{API_ROOT}/payments/{provider_order_id}/cancel",
            headers={**self._headers, "Idempotence-Key": str(uuid.uuid4())},
        )
        if resp.status_code == 400:
            # pending-платёж отменить нельзя — истечёт сам через 24 ч; локально
            # заказ всё равно закрывается, а webhook оплаты будет отклонён (ТЗ)
            return
        resp.raise_for_status()

    async def refund(
        self, provider_order_id: str, *, amount_rub: int | None = None
    ) -> None:
        if amount_rub is None:
            amount_rub = await self._payment_amount(provider_order_id)
        resp = await self._http.post(
            f"{API_ROOT}/refunds",
            json={
                "payment_id": provider_order_id,
                "amount": {"value": f"{amount_rub:.2f}", "currency": "RUB"},
            },
            headers={**self._headers, "Idempotence-Key": str(uuid.uuid4())},
        )
        resp.raise_for_status()

    async def _payment_amount(self, provider_order_id: str) -> int:
        resp = await self._http.get(
            f"{API_ROOT}/payments/{provider_order_id}", headers=self._headers
        )
        resp.raise_for_status()
        return int(float(resp.json()["amount"]["value"]))
