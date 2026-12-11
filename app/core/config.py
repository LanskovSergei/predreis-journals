"""Конфигурация сервиса «Электронные журналы»."""

from __future__ import annotations

from datetime import date
from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Настройки приложения. Читаются из переменных окружения с префиксом JOURNALS_."""

    # env_ignore_empty: пустое значение в .env означает «не задано» (берётся умолчание);
    # иначе, например, пустая JOURNALS_EPL_IMPORT_FROM= роняла запуск ошибкой разбора даты.
    model_config = SettingsConfigDict(
        env_file=".env", env_prefix="JOURNALS_", extra="ignore", env_ignore_empty=True
    )

    app_name: str = "Электронные журналы"
    env: str = "dev"
    log_level: str = "INFO"
    # Токен для /metrics (Prometheus); не задан — метод отключён.
    metrics_token: SecretStr | None = None
    business_timezone: str = "Europe/Moscow"
    cors_origins: list[str] = Field(default_factory=list)

    database_url: str = "postgresql+asyncpg://journals:journals@localhost:5432/journals"
    redis_url: str = "redis://localhost:6379/0"

    # --- Интеграция с Предрейс ONLINE ---
    predreis_base_url: str = "https://predreis-online.ru"
    predreis_timeout_s: float = 20.0
    # Сервисный клиент (client credentials). Секрет хранить только в .env на сервере.
    predreis_client_id: str = "journals"
    predreis_client_secret: SecretStr = SecretStr("")
    # Вход пользователей: токен выдаёт Предрейс, журналы только спрашивают, действителен ли он.
    predreis_user_login_path: str = "/api/v1/auth/login"  # уточнить у Предрейса
    auth_cache_ttl_s: int = 30
    auth_negative_cache_ttl_s: int = 5
    auth_cache_max: int = 10_000
    login_max_attempts: int = 10  # неудач по одной почте за окно
    login_max_attempts_per_ip: int = 50  # неудач с одного адреса (офис за NAT)
    login_window_s: int = 300

    # --- Очередь событий осмотров (RabbitMQ Предрейса) ---
    rabbitmq_url: str = "amqp://guest:guest@localhost:5672/"
    rabbitmq_queue: str = "journal.events.outgoing"
    rabbitmq_requeue_delay_s: float = 30.0
    # Осмотры раньше этой даты не импортируются (журнал ведётся «с даты»); None — всё.
    epl_import_from: date | None = None

    # --- Асинхронная подпись через Предрейс ---
    sign_poll_batch: int = 20
    sign_submit_max_attempts: int = 10
    sign_pending_timeout_s: int = 3600
    journal_sign_document_type: str = "journal.ejournal"

    # Список сертификатов Предрейса кэшируется (запрос тяжёлый, данные меняются редко)
    certificates_cache_ttl_s: int = 60

    # --- Синхронизация справочников ---
    catalog_page_size: int = 500
    catalog_sync_overlap_s: int = 5
    # Предрейс не имеет API уведомлений; включать, когда он появится.
    predreis_notify_enabled: bool = False

    # --- Хранилище файлов ---
    storage_dir: Path = Path("./var/storage")

    # --- Yandex Vision OCR ---
    yandex_vision_api_key: str = ""
    yandex_vision_folder_id: str = ""
    yandex_vision_url: str = "https://ocr.api.cloud.yandex.net/ocr/v1/recognizeText"

    # --- Пагинация и лимиты ---
    page_size_default: int = 10
    page_size_max: int = 100
    # Сколько записей можно подписать одним действием (было 50; 250 - решение 11.12.2026).
    mass_sign_max_batch: int = 250
    # Предварительный показ: почты или идентификаторы пользователей через запятую. Пока задан,
    # интерфейс видят только они и суперадмины, остальным — «скоро появятся». Пусто — видят все,
    # у кого есть доступ. Это скрытие на уровне интерфейса, а не прав API.
    ui_allowed_users: str = ""
    # Предрейс, Админ и СА могут запускать подпись ручной записи (подписант — специалист из записи,
    # ключ выбирает Предрейс). По ТЗ подписывает сам специалист, поэтому по умолчанию выключено.
    managers_can_sign_records: bool = False
    mass_delete_max_batch: int = 50
    export_max_rows: int = 5000

    # --- Реквизиты исполнителя для отчётных PDF (ТЗ, стр. 19-20) ---
    executor_name: str = "ООО «ПРЕДРЕЙС»"
    executor_inn: str = "5027236147"
    executor_ogrn: str = "1165027050077"
    executor_address: str = (
        "140032, Московская область, г. Люберцы, пгт. Малаховка, "
        "ул. Шоссейная, д. 40, этаж 1, пом.19,20"
    )
    executor_license: str = (
        "№ Л041-01162-50/00331687 от 23.05.2019 выдана Министерством "
        "здравоохранения Московской области"
    )
    executor_phone: str = "+7 (925) 028-87-55"
    executor_email: str = "predreis@predreis.online"


@lru_cache
def get_settings() -> Settings:
    """Возвращает закэшированный экземпляр настроек."""
    return Settings()
