"""Конфигурация приложения. Все значения — через переменные окружения."""
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "dev"  # dev | staging | prod
    log_level: str = "INFO"

    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/postgres"

    # VK (заполняется при подключении реального бота; локально — в .env)
    vk_bot_token: str | None = None
    vk_group_id: int | None = None
    vk_api_version: str = "5.199"
    vk_app_id: int | None = None  # id мини-приложения (кнопки open_app в чате)
    # пользовательский токен ТОЛЬКО для загрузки картинок (photos.saveMessagesPhoto
    # VK отдаёт ошибку 200 с ключами сообщества — загружаем от лица пользователя)
    vk_upload_token: str | None = None

    # Telegram (адаптер в планах; токен используется проверкой работоспособности)
    tg_bot_token: str | None = None

    # платежи: базовый URL для webhook/pay_url мок-провайдера (в проде — публичный адрес)
    payments_base_url: str = "http://localhost:8000"
    # провайдер: mock (локально) | yookassa (реальные платежи)
    payments_provider: str = "mock"
    # ЮKassa: id магазина (shopId) + секретный ключ — Basic-авторизация API
    yookassa_shop_id: str = ""
    yookassa_secret_key: str = ""
    yookassa_return_url: str = ""  # куда вернёт игрок после оплаты (по умолчанию — base_url)

    # VK Mini App: защищённый ключ приложения (верификация launch params, решение C2)
    vk_app_secret: str | None = None
    # сервисный ключ (серверные вызовы VK API — не используется для подписи)
    vk_service_token: str | None = None

    # worker
    worker_poll_interval_sec: float = 1.0
    outbox_batch_size: int = 50
    outbox_send_per_sec: float = 20.0  # лимит исходящих сообщений
    outbox_max_attempts: int = 10

    @property
    def is_prod(self) -> bool:
        return self.app_env == "prod"


@lru_cache
def get_settings() -> Settings:
    return Settings()
