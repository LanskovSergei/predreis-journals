"""Реквизиты организации по ИНН из открытого сервиса ФНС egrul.nalog.ru.

Тот же источник и те же правила, что у поиска по ИНН на платформе ПРЕДРЕЙС: менеджеры
заводят клиентов в журналы так же, как на платформе (правки 16.12.2026). Сервис ФНС отдаёт
юридический адрес только у юрлиц; у ИП адрес вводится вручную.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx
from pydantic import BaseModel

logger = logging.getLogger(__name__)

FNS_URL = "https://egrul.nalog.ru"
TIMEOUT_SEC = 15.0

#: ФНС отдаёт по ИП только ФИО, а в журналах и документах нужна форма.
IP_PREFIX_FULL = "Индивидуальный предприниматель"
IP_PREFIX_SHORT = "ИП"


class InnLookupResult(BaseModel):
    """Реквизиты, найденные по ИНН."""

    inn: str
    is_individual: bool
    name: str
    short_name: str
    kpp: str | None = None
    ogrn: str | None = None
    legal_address: str | None = None
    head_name: str | None = None


def is_individual_entrepreneur(inn: str) -> bool:
    """ИП определяется по длине ИНН: у предпринимателя 12 цифр, у юрлица 10."""
    return len(inn.strip()) == 12


def _with_prefix(name: str, prefix: str) -> str:
    """Добавляет «ИП»/«Индивидуальный предприниматель», если формы ещё нет."""
    clean = name.strip()
    lowered = clean.lower()
    if (
        not clean
        or lowered.startswith("индивидуальный предприниматель")
        or lowered.startswith("ип ")
    ):
        return clean
    return f"{prefix} {clean}"


def parse_row(row: dict[str, Any]) -> InnLookupResult:
    """Преобразует строку выдачи ФНС в реквизиты карточки.

    Args:
        row: Строка ``rows`` из ответа ``/search-result``.

    Returns:
        Реквизиты; адрес - только у юрлица.
    """
    inn = str(row.get("i") or "").strip()
    individual = is_individual_entrepreneur(inn)
    name = str(row.get("n") or "").strip()
    short = str(row.get("c") or name).strip()
    if individual:
        name = _with_prefix(name, IP_PREFIX_FULL)
        short = _with_prefix(short, IP_PREFIX_SHORT)
    address = str(row.get("a") or "").strip() or None
    return InnLookupResult(
        inn=inn,
        is_individual=individual,
        name=name,
        short_name=short,
        kpp=str(row.get("p") or "").strip() or None,
        ogrn=str(row.get("o") or "").strip() or None,
        legal_address=None if individual else address,
        head_name=str(row.get("g") or "").strip() or None,
    )


async def lookup_by_inn(
    inn: str, client: httpx.AsyncClient | None = None
) -> InnLookupResult | None:
    """Ищет организацию или ИП по ИНН.

    Args:
        inn: 10 или 12 цифр.
        client: HTTP-клиент (для тестов); по умолчанию создаётся свой.

    Returns:
        Реквизиты или ``None``, если ничего не найдено или сервис ФНС недоступен.
    """
    own = client is None
    http = client or httpx.AsyncClient(timeout=TIMEOUT_SEC)
    try:
        first = await http.post(f"{FNS_URL}/", data={"query": inn, "region": "", "page": ""})
        first.raise_for_status()
        token = first.json().get("t")
        if not token:
            return None
        second = await http.get(f"{FNS_URL}/search-result/{token}")
        second.raise_for_status()
        rows = second.json().get("rows") or []
        match = next((r for r in rows if str(r.get("i") or "") == inn), rows[0] if rows else None)
        return parse_row(match) if match else None
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("Поиск по ИНН %s в ФНС не удался: %s", inn, exc)
        return None
    finally:
        if own:
            await http.aclose()
