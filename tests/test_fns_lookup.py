"""Поиск реквизитов по ИНН в сервисе ФНС (правки 16.12.2026)."""

from __future__ import annotations

import io
from pathlib import Path

import httpx
import pytest
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from app.integrations.fns.client import (
    FnsUnavailableError,
    lookup_by_inn,
    parse_address_from_extract,
    parse_row,
)

pytestmark = pytest.mark.asyncio

UL_ROW = {
    "i": "7707083893",
    "n": 'ПУБЛИЧНОЕ АКЦИОНЕРНОЕ ОБЩЕСТВО "СБЕРБАНК РОССИИ"',
    "c": "ПАО СБЕРБАНК",
    "p": "773601001",
    "o": "1027700132195",
    "a": "117312, Г.МОСКВА, УЛ. ВАВИЛОВА, Д.19",
    "g": "ПРЕЗИДЕНТ: Греф Герман Оскарович",
}
IP_ROW = {
    "i": "500100732259",
    "n": "Петров Пётр Петрович",
    "o": "304500116000157",
    "a": "г. Москва",
}


def test_legal_entity_gets_address_and_requisites() -> None:
    """У юрлица - наименования, КПП, ОГРН и адрес из ЕГРЮЛ."""
    res = parse_row(UL_ROW)
    assert res.short_name == "ПАО СБЕРБАНК" and res.kpp == "773601001"
    assert res.ogrn == "1027700132195" and res.legal_address.startswith("117312")
    assert res.is_individual is False


def test_entrepreneur_without_address_and_with_prefix() -> None:
    """У ИП адрес вводится вручную, к ФИО добавляется форма."""
    res = parse_row(IP_ROW)
    assert res.is_individual and res.legal_address is None
    assert res.name == "Индивидуальный предприниматель Петров Пётр Петрович"
    assert res.short_name == "ИП Петров Пётр Петрович" and res.ogrn == "304500116000157"


# Фрагменты текста настоящих выписок ЕГРЮЛ (pypdf), 17.12.2026.
EXTRACT_SBER = """Место нахождения и адрес юридического лица
5 Адрес юридического лица 117312,
Г.МОСКВА,
УЛ. ВАВИЛОВА,
Д.19
6 ГРН и дата внесения в ЕГРЮЛ записи,
содержащей указанные сведения"""
EXTRACT_FLAT = """1217700045617
7 Адрес юридического лица 117525,
Г.МОСКВА,
ВН.ТЕР.Г. МУНИЦИПАЛЬНЫЙ ОКРУГ
ЧЕРТАНОВО СЕВЕРНОЕ,
ПР-Д СУМСКОЙ,
Д. 23, К. 1,
КВ. 19
8 ГРН и дата внесения в ЕГРЮЛ записи,"""


def test_address_from_extract_text() -> None:
    """Адрес собирается из строк пункта «Адрес юридического лица» до следующего пункта."""
    assert parse_address_from_extract(EXTRACT_SBER) == "117312, Г.МОСКВА, УЛ. ВАВИЛОВА, Д.19"
    assert parse_address_from_extract(EXTRACT_FLAT) == (
        "117525, Г.МОСКВА, ВН.ТЕР.Г. МУНИЦИПАЛЬНЫЙ ОКРУГ ЧЕРТАНОВО СЕВЕРНОЕ, "
        "ПР-Д СУМСКОЙ, Д. 23, К. 1, КВ. 19"
    )
    assert parse_address_from_extract("нет адреса") is None


def _extract_pdf(text: str) -> bytes:
    """PDF с текстом выписки - построчно, шрифтом с кириллицей."""
    font = Path(__file__).resolve().parents[1] / "app/assets/fonts/DejaVuSans.ttf"
    pdfmetrics.registerFont(TTFont("DejaVuTest", str(font)))
    buf = io.BytesIO()
    pdf = canvas.Canvas(buf)
    pdf.setFont("DejaVuTest", 10)
    for n, line in enumerate(text.splitlines()):
        pdf.drawString(40, 800 - 14 * n, line)
    pdf.save()
    return buf.getvalue()


async def test_lookup_two_step_request_with_extract_address() -> None:
    """Поиск с токеном, выдача (берётся строка с этим ИНН), адрес - из выписки ЕГРЮЛ."""
    row = {k: v for k, v in UL_ROW.items() if k != "a"} | {"t": "rowtok"}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "POST":
            return httpx.Response(200, json={"t": "tok"})
        if path == "/search-result/tok":
            return httpx.Response(200, json={"rows": [IP_ROW | {"i": "1"}, row]})
        if path == "/vyp-request/rowtok":
            return httpx.Response(200, json={"t": "rowtok"})
        if path == "/vyp-status/rowtok":
            return httpx.Response(200, json={"status": "ready"})
        assert path == "/vyp-download/rowtok"
        return httpx.Response(200, content=_extract_pdf(EXTRACT_SBER))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        res = await lookup_by_inn("7707083893", client)
    assert res is not None and res.inn == "7707083893"
    assert res.legal_address == "117312, Г.МОСКВА, УЛ. ВАВИЛОВА, Д.19"


async def test_lookup_reports_fns_outage_separately() -> None:
    """Недоступный сервис ФНС - не «не найдено»: пользователь должен видеть разницу."""
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(503))
    ) as client:
        with pytest.raises(FnsUnavailableError):
            await lookup_by_inn("7707083893", client)


async def test_lookup_reports_broken_connection_separately() -> None:
    """Сбой соединения (как при смене сертификата ФНС 18.12.2026) - тоже недоступность."""

    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("certificate verify failed: Hostname mismatch")

    async with httpx.AsyncClient(transport=httpx.MockTransport(broken)) as client:
        with pytest.raises(FnsUnavailableError):
            await lookup_by_inn("7707083893", client)


async def test_lookup_captcha_is_outage() -> None:
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda r: httpx.Response(200, json={"t": "x", "captchaRequired": True})
        )
    ) as client:
        with pytest.raises(FnsUnavailableError):
            await lookup_by_inn("7707083893", client)


async def test_lookup_unknown_inn_is_not_an_outage() -> None:
    """ФНС ответил, но строк нет - это «не найдено», а не сбой."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, json={"t": "tok", "captchaRequired": False})
        return httpx.Response(200, json={"rows": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        assert await lookup_by_inn("7707083893", client) is None
