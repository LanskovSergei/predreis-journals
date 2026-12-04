"""Ключи сверки с Предрейсом: что журналы считают полученным."""

from app.modules.integration.reconcile import _key


def test_key_from_event_payload() -> None:
    """Пара собирается из waybill_id и номера титула."""
    assert _key({"waybill_id": "abc"}, 2) == "abc:2"
    assert _key({"waybill_id": "abc"}, "6") == "abc:6"


def test_key_requires_waybill_and_title() -> None:
    """Без рейса или титула ключа нет - такое событие сверку не путает."""
    assert _key({}, 2) is None
    assert _key({"waybill_id": "abc"}, None) is None
    assert _key({"waybill_id": "abc"}, "x") is None
    assert _key(None, 2) is None
