"""Тестовые аккаунты скрыты из каталога и списка специалистов, записи не затронуты."""

from __future__ import annotations

import uuid

import pytest

from app.maintenance.sync_test_accounts import sync
from app.modules.specialists.service import clear_cache
from tests.http_stack import Stack, medical_body
from tests.integration.test_specialists import cert

pytestmark = pytest.mark.asyncio

API = "/api/v1"


async def _hide(stack: Stack, *ids: uuid.UUID) -> list[str]:
    """Заменяет список тестовых."""
    async with stack.sessions() as session:
        return await sync(session, set(ids), apply=True)


async def _ids(stack: Stack, path: str, who: str, key: str = "id") -> set[str]:
    """Идентификаторы из ответа списка."""
    resp = await stack.client.get(f"{API}{path}", headers=stack.auth(who))
    assert resp.status_code == 200, resp.text
    return {i[key] for i in resp.json()["items"]}


async def test_organization_with_people_disappears_and_returns(stack: Stack) -> None:
    """Организация, её водители и ТС скрыты у всех; Админу и СА видны по переключателю."""
    w = stack.world
    org, driver = str(w.org.id), str(w.driver.id)
    drivers, orgs = (
        f"/catalog/drivers?organization_id={org}",
        "/catalog/organizations?page_size=100",
    )
    vehicles = f"/catalog/vehicles?organization_id={org}"
    assert org in await _ids(stack, orgs, "manager") and driver in await _ids(
        stack, drivers, "medic"
    )
    assert await _ids(stack, vehicles, "manager")

    assert any("ОРГАНИЗАЦИЯ" in line for line in await _hide(stack, w.org.id))
    for who in ("manager", "admin", "sa", "medic", "mechanic"):
        assert org not in await _ids(stack, orgs, who), who
        assert not await _ids(stack, drivers, who), who
        assert not await _ids(stack, vehicles, who), who
    for who in ("admin", "sa"):
        assert org in await _ids(stack, orgs + "&include_test=true", who)
        assert driver in await _ids(stack, drivers + "&include_test=true", who)
    assert org not in await _ids(stack, orgs + "&include_test=true", "manager")

    # тестовый медик работает с тестовой организацией как раньше
    await _hide(stack, w.org.id, w.medic.id)
    assert org in await _ids(stack, orgs, "medic")

    # запись по скрытой организации создаётся и видна
    made = await stack.client.post(
        f"{API}/medical/records", json=medical_body(w), headers=stack.auth("medic")
    )
    assert made.status_code == 201, made.text
    assert made.json()["id"] in await _ids(stack, "/medical/records", "manager")

    # пометку сняли - всё вернулось; скрыт только сам водитель
    await _hide(stack, w.driver.id)
    assert org in await _ids(stack, orgs, "manager")
    assert driver not in await _ids(stack, drivers, "manager")


async def test_specialist_hidden_even_if_unknown_to_journals(stack: Stack) -> None:
    """Тестовый медик, которого нет среди пользователей журналов, тоже скрыт."""
    w, ghost = stack.world, uuid.uuid4()
    clear_cache()
    stack.predreis.certificates = [
        cert(w.medic.id, "Сидорова Анна", "medic"),
        cert(ghost, "Medikova Milana", "medic"),
    ]
    await _hide(stack, ghost)
    assert await _ids(stack, "/specialists?role=medic", "manager", "user_id") == {str(w.medic.id)}
    shown = await _ids(stack, "/specialists?role=medic&include_test=true", "sa", "user_id")
    assert str(ghost) in shown
    clear_cache()


async def test_show_mode_changes_nothing(stack: Stack) -> None:
    """Без --apply список не меняется."""
    async with stack.sessions() as session:
        await sync(session, {stack.world.org.id}, apply=False)
    assert str(stack.world.org.id) in await _ids(
        stack, "/catalog/organizations?page_size=100", "manager"
    )
