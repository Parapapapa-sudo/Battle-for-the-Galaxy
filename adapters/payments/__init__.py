"""Платёжные провайдеры: выбор реализации по настройкам.

mock — локальная разработка (страница-заглушка); yookassa — реальные платежи.
"""
from typing import Any

from adapters.payments.base import PaymentProvider


def provider_from_settings(settings: Any) -> PaymentProvider:
    """Реальный провайдер, если заданы ключи; иначе мок (локальный dev)."""
    if (
        getattr(settings, "payments_provider", "mock") == "yookassa"
        and getattr(settings, "yookassa_secret_key", "")
    ):
        from adapters.payments.yookassa import YooKassaProvider

        return YooKassaProvider(
            settings.yookassa_shop_id,
            settings.yookassa_secret_key,
            return_url=(
                settings.yookassa_return_url
                or f"{settings.payments_base_url.rstrip('/')}/payments/done"
            ),
        )
    from adapters.payments.mock import MockProvider

    return MockProvider(base_url=settings.payments_base_url)
