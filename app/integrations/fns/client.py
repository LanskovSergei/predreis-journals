"""Реквизиты организации по ИНН из открытого сервиса ФНС egrul.nalog.gov.ru.

Тот же источник и те же правила, что у поиска по ИНН на платформе ПРЕДРЕЙС: менеджеры
заводят клиентов в журналы так же, как на платформе (правки 16.12.2026).

В выдаче поиска ФНС адреса нет, поэтому у юрлица он берётся из выписки ЕГРЮЛ (PDF с того
же сайта) - пункт «Адрес юридического лица». У ИП адрес в ЕГРИП не публикуется - вводится
вручную.
"""

from __future__ import annotations

import asyncio
import io
import logging
import re
from typing import Any

import httpx
from pydantic import BaseModel
from pypdf import PdfReader
from pypdf.errors import PdfReadError

logger = logging.getLogger(__name__)

FNS_URL = "https://egrul.nalog.gov.ru"
TIMEOUT_SEC = 15.0
#: Сколько ждать готовности выписки (секунды; обычно готова сразу).
EXTRACT_WAIT_SEC = 8

_ADDRESS_START = re.compile(r"^\d+\s+Адрес юридического лица\s*(.*)$")
_ADDRESS_START_OLD = re.compile(r"^\d+\s+Адрес \(место нахождения\)\s*(.*)$")
_NEXT_ITEM = re.compile(r"^\d+\s+\S")

#: ФНС отдаёт по ИП только ФИО, а в журналах и документах нужна форма.
IP_PREFIX_FULL = "Индивидуальный предприниматель"
IP_PREFIX_SHORT = "ИП"


class FnsUnavailableError(Exception):
    """Сервис ФНС не ответил или ответил не так, как ожидалось.

    Отличается от «по ИНН ничего не найдено»: пользователь должен понять,
    что дело не в ИНН, и ввести реквизиты вручную либо повторить позже.
    """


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


def parse_address_from_extract(text: str) -> str | None:
    """Достаёт юридический адрес из текста выписки ЕГРЮЛ.

    Адрес начинается в строке пункта «N Адрес юридического лица» и продолжается на
    следующих строках до следующего пронумерованного пункта или «ГРН и дата...».

    Args:
        text: Текст выписки (pypdf).

    Returns:
        Адрес одной строкой или ``None``.
    """
    lines = [line.strip() for line in text.splitlines()]
    for i, line in enumerate(lines):
        match = _ADDRESS_START.match(line) or _ADDRESS_START_OLD.match(line)
        if not match:
            continue
        parts = [match.group(1)]
        for nxt in lines[i + 1 :]:
            if not nxt or _NEXT_ITEM.match(nxt) or nxt.startswith("ГРН"):
                break
            parts.append(nxt)
        address = re.sub(r"\s+", " ", " ".join(p for p in parts if p)).strip(" ,")
        address = re.sub(r",(?=\S)", ", ", address)
        return address or None
    return None


async def _address_from_extract(http: httpx.AsyncClient, row_token: str) -> str | None:
    """Скачивает выписку ЕГРЮЛ по токену строки поиска и достаёт из неё адрес."""
    try:
        await http.get(f"{FNS_URL}/vyp-request/{row_token}")
        for _ in range(EXTRACT_WAIT_SEC):
            status = (await http.get(f"{FNS_URL}/vyp-status/{row_token}")).json()
            if status.get("status") == "ready":
                break
            await asyncio.sleep(1)
        pdf = await http.get(f"{FNS_URL}/vyp-download/{row_token}")
        pdf.raise_for_status()
        reader = PdfReader(io.BytesIO(pdf.content))
        text = "\n".join(page.extract_text() or "" for page in reader.pages[:3])
        return parse_address_from_extract(text)
    except (httpx.HTTPError, ValueError, PdfReadError) as exc:
        logger.warning("Выписка ЕГРЮЛ недоступна: %s", exc)
        return None


async def lookup_by_inn(
    inn: str, client: httpx.AsyncClient | None = None
) -> InnLookupResult | None:
    """Ищет организацию или ИП по ИНН.

    Args:
        inn: 10 или 12 цифр.
        client: HTTP-клиент (для тестов); по умолчанию создаётся свой.

    Returns:
        Реквизиты или ``None``, если по ИНН ничего не найдено.

    Raises:
        FnsUnavailableError: сервис ФНС недоступен, требует капчу или ответил не в том виде.
    """
    own = client is None
    http = client or httpx.AsyncClient(timeout=TIMEOUT_SEC)
    try:
        first = await http.post(f"{FNS_URL}/", data={"query": inn, "region": "", "page": ""})
        first.raise_for_status()
        started = first.json()
        if started.get("captchaRequired"):
            raise FnsUnavailableError("ФНС требует капчу")
        token = started.get("t")
        if not token:
            raise FnsUnavailableError("ФНС не выдал токен поиска")
        second = await http.get(f"{FNS_URL}/search-result/{token}")
        second.raise_for_status()
        rows = second.json().get("rows") or []
        match = next((r for r in rows if str(r.get("i") or "") == inn), rows[0] if rows else None)
        if not match:
            return None
        result = parse_row(match)
        if not result.is_individual and not result.legal_address and match.get("t"):
            result.legal_address = await _address_from_extract(http, str(match["t"]))
        return result
    except (httpx.HTTPError, ValueError, AttributeError) as exc:
        logger.warning("Поиск по ИНН %s в ФНС не удался: %s", inn, exc)
        raise FnsUnavailableError(str(exc)) from exc
    finally:
        if own:
            await http.aclose()
