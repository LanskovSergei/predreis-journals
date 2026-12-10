"""Описания отчётных документов (колонки, шапки, реквизиты сторон) для движка PDF."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from app.core.config import Settings
from app.domain.masking import MEDICAL_PRIVACY_NOTICE
from app.modules.reports.pdf import HeaderCell, RegistrySpec

# Дата/время чуть шире (чтобы «медицинского» не резалось), подпись — под длинный серийник.
# Сумма = 100.
MEDICAL_WIDTHS: list[float] = [3, 6.5, 6.2, 10.8, 6.5, 4, 4.5, 4.5, 4, 5, 6.5, 10.3, 9.7, 18.5]
MEDICAL_ALIGNS = ["c", "c", "c", "l", "c", "c", "c", "c", "c", "c", "c", "c", "c", "l"]
TECHNICAL_WIDTHS: list[float] = [4, 8, 7, 15, 11, 8, 10, 15, 22]
TECHNICAL_ALIGNS = ["c", "c", "c", "l", "c", "c", "c", "l", "l"]

# Шапка медосмотров по протокольной форме: все подписи граф горизонтальные
# (перенос в ячейке), без поворота — так требует Роспотребнадзор, и длинные графы
# 12–13 занимают меньше ширины, чем при смеси вертикальных и горизонтальных.
RESULTS_GROUP_TITLE = (
    "Результаты исследований, указанные в п. 12 Порядка проведения предсменных, "
    "послесменных медицинских осмотров"
)
CONCLUSION_GROUP_TITLE = (
    "Заключение о результатах медицинских осмотров в соответствии с п. 18 Порядка "
    "проведения предсменных, послесменных медицинских осмотров"
)
HARMFUL_FACTORS_TITLE = (
    "Наличие/отсутствие признаков воздействия вредных и (или) опасных производственных "
    "факторов, состояний и заболеваний, препятствующих выполнению трудовых обязанностей, "
    "в том числе алкогольного, наркотического или иного токсического опьянения "
    "и остаточных явлений такого опьянения (с указанием этих признаков)"
)
ADMISSION_TITLE = (
    "Прошёл предрейсовый (предсменный), послерейсовый (послесменный) медицинский осмотр. "
    "К исполнению трудовых обязанностей"
)
ALCOHOL_TITLE = "Проба на наличие алкоголя в выдыхаемом воздухе (mg/L)"
SIGNATURE_TITLE = (
    "Электронная подпись медицинского работника (№ сертификата, Владелец ЭЦП, Срок действия)"
)

MEDICAL_HEADER = [
    HeaderCell("№", 0, 0, rowspan=2),
    HeaderCell("Дата проведения медицинского осмотра", 1, 0, rowspan=2),
    HeaderCell("Время проведения медицинского осмотра", 2, 0, rowspan=2),
    HeaderCell("Ф.И.О. водителя", 3, 0, rowspan=2),
    HeaderCell("Дата рождения", 4, 0, rowspan=2),
    HeaderCell("Пол водителя", 5, 0, rowspan=2),
    HeaderCell(RESULTS_GROUP_TITLE, 6, 0, colspan=5),
    HeaderCell(CONCLUSION_GROUP_TITLE, 11, 0, colspan=2),
    HeaderCell(SIGNATURE_TITLE, 13, 0, rowspan=2),
    HeaderCell("жалобы, анамнез", 6, 1),
    HeaderCell("АД (мм рт.ст.)", 7, 1),
    HeaderCell("PS (уд/мин)", 8, 1),
    HeaderCell("Температура тела", 9, 1),
    HeaderCell(ALCOHOL_TITLE, 10, 1),
    HeaderCell(HARMFUL_FACTORS_TITLE, 11, 1),
    HeaderCell(ADMISSION_TITLE, 12, 1),
]

TECHNICAL_HEADER = [
    HeaderCell(t, i, 0)
    for i, t in enumerate(
        [
            "№",
            "Дата проведения техконтроля",
            "Время проведения техконтроля",
            "Марка и модель транспортного средства",
            "Госномер транспортного средства",
            "Показания одометра",
            "Отметка о прохождении контроля",
            "ФИО контролёра",
            "Подпись контролёра (номер сертификата, ФИО, срок действия)",
        ]
    )
]


def _signature(sig: Mapping[str, str] | None) -> str:
    """Текст ячейки подписи: сертификат, владелец и срок действия."""
    if not sig:
        return ""
    lines = [part for part in (sig.get("serial"), sig.get("owner")) if part and part != "—"]
    start, end = sig.get("valid_from") or "", sig.get("valid_to") or ""
    if start or end:
        lines.append(f"Действителен с {start or '—'} по {end or '—'}")
    return "\n".join(lines)


def medical_cells(row: Mapping[str, Any]) -> list[str]:
    """Ячейки строки журнала медосмотров (медицинские показатели уже скрыты)."""
    return [
        str(row["n"]),
        row["date"],
        row["time"],
        row["driver_name"],
        row["birth_date"],
        row["gender"],
        str(row["complaints"]),
        str(row["blood_pressure"]),
        str(row["pulse"]),
        str(row["temperature"]),
        str(row["alcohol_permille"]),
        str(row["harmful_factors"]),
        row["conclusion"],
        _signature(row["signature"]),
    ]


def technical_cells(row: Mapping[str, Any]) -> list[str]:
    """Ячейки строки журнала техконтроля."""
    return [
        str(row["n"]),
        row["date"],
        row["time"],
        row["vehicle_name"],
        row["plate"],
        str(row["odometer"]),
        row["conclusion"],
        row["specialist_name"],
        _signature(row["signature"]),
    ]


def _dash(value: object) -> str:
    """Пустое поле в шапке PDF — типографское тире, как у адреса ИП без адреса."""
    if value is None:
        return "—"
    text = str(value).strip()
    return text or "—"


def _parties(
    customer: Mapping[str, Any], settings: Settings, *, with_license: bool
) -> tuple[list[list[tuple[str, str]]], list[list[tuple[str, str]]]]:
    """Реквизиты заказчика и исполнителя. ИНН и ОГРН — в одной строке."""
    left = [
        [("Заказчик:", _dash(customer.get("name")))],
        [
            ("ИНН:", _dash(customer.get("inn"))),
            ("ОГРН (ОГРНИП):", _dash(customer.get("ogrn"))),
        ],
        [("Адрес:", _dash(customer.get("address")))],
    ]
    right = [
        [("Исполнитель:", settings.executor_name)],
        [
            ("ИНН:", settings.executor_inn),
            ("ОГРН:", settings.executor_ogrn),
        ],
        [("Адрес:", settings.executor_address)],
    ]
    if with_license:
        right.append([("Лицензия", settings.executor_license)])
    right += [[("Тел:", settings.executor_phone)], [("Email:", settings.executor_email)]]
    return left, right


def build_spec(
    *,
    medical: bool,
    title: str,
    rows: Sequence[Mapping[str, Any]],
    customer: Mapping[str, Any],
    settings: Settings,
    period: tuple[str, str] | None = None,
    stamp: Mapping[str, str] | None = None,
    redacted: bool = True,
) -> RegistrySpec:
    """Собирает описание документа для журнала медосмотров или техконтроля.

    redacted - показатели скрыты (N/A); только тогда под таблицей пояснение про 323-ФЗ.
    """
    left, right = _parties(customer, settings, with_license=medical)
    full_title = f"{title}\nв период с {period[0]} по {period[1]}" if period else title
    stamp_lines = (
        [
            f"Файл подписан электронной цифровой подписью {settings.executor_name}",
            f"Сертификат: {stamp['serial']}",
            f"Владелец: {stamp['subject']}",
            f"Действителен с {stamp['valid_from']} по {stamp['valid_to']}",
        ]
        if stamp
        else None
    )
    if medical:
        return RegistrySpec(
            title=full_title,
            left=left,
            right=right,
            header=MEDICAL_HEADER,
            widths_pct=MEDICAL_WIDTHS,
            aligns=MEDICAL_ALIGNS,
            rows=[medical_cells(r) for r in rows],
            notice=MEDICAL_PRIVACY_NOTICE if redacted else None,
            stamp=stamp_lines,
            header_rows=2,
        )
    return RegistrySpec(
        title=full_title,
        left=left,
        right=right,
        header=TECHNICAL_HEADER,
        widths_pct=TECHNICAL_WIDTHS,
        aligns=TECHNICAL_ALIGNS,
        rows=[technical_cells(r) for r in rows],
        stamp=stamp_lines,
        header_rows=1,
    )
