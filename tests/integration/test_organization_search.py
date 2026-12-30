"""Поиск организации: по краткому названию, кавычкам и порядку слов."""

from __future__ import annotations

import uuid
from urllib.parse import quote

import pytest

from app.models.catalog import Organization
from tests.http_stack import Stack

pytestmark = pytest.mark.asyncio

FULL = (
    'ФЕДЕРАЛЬНОЕ ГОСУДАРСТВЕННОЕ БЮДЖЕТНОЕ УЧРЕЖДЕНИЕ "ВСЕРОССИЙСКИЙ '
    'НАУЧНО-ИССЛЕДОВАТЕЛЬСКИЙ ИНСТИТУТ ОХРАНЫ ОКРУЖАЮЩЕЙ СРЕДЫ"'
)


@pytest.mark.parametrize(
    ("query", "found"),
    [
        ("ВНИИ", True),
        ("внии экология", True),
        ("ФГБУ «ВНИИ ЭКОЛОГИЯ»", True),
        ("экология фгбу", True),
        ("охраны окружающей", True),
        ("5003028557", True),
        ("50030", True),
        ("внии ромашка", False),
        ("100%", False),
        ("ВНИИ_", False),
    ],
)
async def test_search(stack: Stack, query: str, found: bool) -> None:
    """Находится по любому названию и ИНН; лишнее слово отсекает."""
    org = Organization(
        id=uuid.uuid4(), inn="5003028557", name=FULL, short_name='ФГБУ "ВНИИ ЭКОЛОГИЯ"'
    )
    async with stack.sessions() as session:
        session.add(org)
        await session.commit()
        org_id = str(org.id)
    for who in ("manager", "admin"):
        resp = await stack.client.get(
            f"/api/v1/catalog/organizations?page_size=100&q={quote(query)}",
            headers=stack.auth(who),
        )
        assert resp.status_code == 200, resp.text
        assert (org_id in {i["id"] for i in resp.json()["items"]}) is found, (who, query)
