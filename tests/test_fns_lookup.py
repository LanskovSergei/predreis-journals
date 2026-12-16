"""Поиск реквизитов по ИНН в сервисе ФНС (правки 16.12.2026)."""

from __future__ import annotations

import httpx
import pytest

from app.integrations.fns.client import lookup_by_inn, parse_row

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


async def test_lookup_two_step_request() -> None:
    """Сначала поиск с токеном, затем выдача; берётся строка именно с этим ИНН."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, json={"t": "tok"})
        assert request.url.path == "/search-result/tok"
        return httpx.Response(200, json={"rows": [IP_ROW | {"i": "1"}, UL_ROW]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        res = await lookup_by_inn("7707083893", client)
    assert res is not None and res.inn == "7707083893"


async def test_lookup_returns_none_when_fns_is_down() -> None:
    """Недоступный сервис ФНС - не ошибка формы: реквизиты вводятся вручную."""
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(503))
    ) as client:
        assert await lookup_by_inn("7707083893", client) is None
