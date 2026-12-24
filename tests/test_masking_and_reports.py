"""Врачебная тайна и отчётные PDF."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.domain.enums import (
    HarmfulFactors,
    InspectionPhase,
    InspectionResult,
    JournalKind,
    RecordSource,
    RecordStatus,
)
from app.domain.masking import NOT_AVAILABLE, redact_medical
from app.models.documents import RecordDocument
from app.models.records import MedicalRecord, TechnicalRecord
from app.modules.reports.rows import medical_row, technical_row
from app.modules.reports.service import render_registry_pdf, render_single_record_pdf

MSK = timezone(timedelta(hours=3))
SNAP = {
    "organization": {
        "inn": "7707083893",
        "name": "ООО «Тест»",
        "short_name": "Тест",
        "legal_address": "Москва",
    },
    "driver": {
        "full_name": "Ефимов Андрей Константинович",
        "birth_date": "1974-07-21",
        "gender": "M",
    },
    "vehicle": {"brand": "Грузовой ГАЗон", "model": "2824ЕИ", "plate": "О224ЕК790"},
    "specialist": {"full_name": "Абдуллаева Гульзана Абутдиновна"},
}


def _medical() -> MedicalRecord:
    """Несохранённая запись медосмотра с характерными значениями."""
    return MedicalRecord(
        id=uuid.uuid4(),
        status=RecordStatus.SIGNED,
        source=RecordSource.MANUAL,
        phase=InspectionPhase.PRE,
        performed_at=datetime(2026, 10, 14, 8, 20, tzinfo=MSK),
        snapshot=SNAP,
        complaints="жалоб-нет-секрет",
        bp_systolic=137,
        bp_diastolic=84,
        pulse=72,
        temperature=Decimal("36.6"),
        alcohol_permille=Decimal("0.00"),
        harmful_factors=HarmfulFactors.ABSENT,
        result=InspectionResult.ADMITTED,
        specialist_user_id=uuid.uuid4(),
    )


def _doc(record_id: uuid.UUID, kind: JournalKind) -> RecordDocument:
    """Электронный документ с данными сертификата."""
    return RecordDocument(
        record_kind=kind,
        record_id=record_id,
        cert_serial="f18dd73747eccc4ab0d2b1ee00d4040e",
        cert_subject="Абдуллаева Гульзана Абутдиновна",
        cert_valid_from=datetime(2024, 9, 17, tzinfo=MSK),
        cert_valid_to=datetime(2039, 6, 19, tzinfo=MSK),
    )


def test_redact_medical_hides_only_secret_fields() -> None:
    """Скрываются показатели здоровья, ФИО и заключение остаются."""
    row = redact_medical(
        {"driver_name": "Иванов", "pulse": 72, "complaints": "x", "conclusion": "допущен"}
    )
    assert row["pulse"] == row["complaints"] == NOT_AVAILABLE
    assert row["driver_name"] == "Иванов"
    assert row["conclusion"] == "допущен"


def test_medical_row_shows_certificate_and_catalog_gender() -> None:
    """В PDF-строке — номер сертификата и пол из картотеки, если в снимке его нет."""
    rec = _medical()
    rec.snapshot = {**SNAP, "driver": {**SNAP["driver"], "gender": None}}
    row = medical_row(1, rec, _doc(rec.id, JournalKind.MEDICAL), "F")
    assert row["gender"] == "Ж"
    assert row["signature"]["serial"] == "f18dd73747eccc4ab0d2b1ee00d4040e"
    assert "Абдуллаева" in row["signature"]["owner"]


def test_medical_row_never_contains_vitals() -> None:
    """В строке отчёта нет ни одного медицинского показателя."""
    rec = _medical()
    row = medical_row(1, rec, _doc(rec.id, JournalKind.MEDICAL))
    flat = " ".join(str(v) for v in row.values())
    for secret in ("137/84", "36,6", "жалоб-нет-секрет", "72"):
        assert secret not in flat
    assert row["date"] == "14.10.2026"
    assert row["time"] == "08:20"
    assert row["conclusion"] == "допущен"


def _text(pdf: bytes) -> str:
    """Весь текст PDF (для проверок содержимого)."""
    from io import BytesIO

    from pypdf import PdfReader

    return "\n".join(page.extract_text() for page in PdfReader(BytesIO(pdf)).pages)


async def test_registry_pdf_hides_medical_data_and_has_privacy_notice() -> None:
    """В выгрузке — дисклеймер 323-ФЗ, показатели скрыты (N/A), ФИО и заключение на месте."""
    rec = _medical()
    pdf = await render_registry_pdf(
        kind=JournalKind.MEDICAL,
        customer={
            "name": "Тест",
            "inn": "7707083893",
            "ogrn": "1027700132195",
            "address": "Москва",
        },
        records=[rec],
        docs={rec.id: _doc(rec.id, JournalKind.MEDICAL)},
        period_from="01.10.2026",
        period_to="31.10.2026",
    )
    text = _text(pdf)
    assert pdf.startswith(b"%PDF")
    for visible in (
        "323-ФЗ",
        "N/A",
        "Ефимов",
        "допущен",
        "14.10.2026",
        "08:20",
        "стр. 1 из 1",
        "п. 18 Порядка",
        "Прошёл предрейсовый",
        "mg/L",
        "ОГРН (ОГРНИП)",
        "1027700132195",
        "1165027050077",
        "в период с 01.10.2026 по 31.10.2026",
    ):
        assert visible in text, visible
    for secret in ("137/84", "36,6", "жалоб-нет-секрет"):
        assert secret not in text, secret
    assert "Файл подписан" not in text  # без плашки, пока журнал не подписан


async def test_signed_registry_pdf_has_stamp_on_last_page() -> None:
    """Подписанный журнал: плашка с данными сертификата на последней странице."""
    recs = [_medical() for _ in range(40)]
    for r in recs:
        r.id = uuid.uuid4()
    stamp = {
        "serial": "0f18dd73747eccc4ab0d2b1ee00d4040",
        "subject": "ООО «ПРЕДРЕЙС»",
        "valid_from": "17.09.2024",
        "valid_to": "19.06.2039",
    }
    pdf = await render_registry_pdf(
        kind=JournalKind.MEDICAL,
        customer={"name": "Тест", "inn": "7707083893", "address": None},
        records=recs,
        docs={r.id: _doc(r.id, JournalKind.MEDICAL) for r in recs},
        period_from="01.10.2026",
        period_to="31.10.2026",
        stamp=stamp,
    )
    from io import BytesIO

    from pypdf import PdfReader

    pages = PdfReader(BytesIO(pdf)).pages
    assert len(pages) > 1
    last = pages[-1].extract_text()
    assert "Файл подписан электронной цифровой подписью" in last and stamp["serial"] in last
    assert "Файл подписан" not in pages[0].extract_text()
    assert f"стр. {len(pages)} из {len(pages)}" in last
    # Шапка таблицы повторяется на каждой странице.
    assert all("Ф.И.О. водителя" in p.extract_text() for p in pages[:-1])


async def test_long_words_and_empty_values_do_not_break_layout() -> None:
    """Очень длинные слова режутся, пустые значения (нет адреса ИП, нет подписи) не мешают."""
    rec = _medical()
    snap = {**SNAP, "driver": {**SNAP["driver"], "full_name": "Ы" * 120}}
    rec.snapshot = snap
    pdf = await render_registry_pdf(
        kind=JournalKind.MEDICAL,
        customer={"name": "ИП " + "Я" * 90, "inn": "770000000000", "address": None},
        records=[rec],
        docs={},
        period_from="01.10.2026",
        period_to="31.10.2026",
    )
    assert pdf.startswith(b"%PDF") and "—" in _text(pdf)


@pytest.mark.parametrize("kind", [JournalKind.MEDICAL, JournalKind.TECHNICAL])
async def test_single_record_pdf_is_generated(kind: JournalKind) -> None:
    """PDF электронной записи формируется без ошибок."""
    if kind is JournalKind.MEDICAL:
        rec: MedicalRecord | TechnicalRecord = _medical()
    else:
        rec = TechnicalRecord(
            id=uuid.uuid4(),
            status=RecordStatus.SIGNED,
            source=RecordSource.MANUAL,
            performed_at=datetime(2026, 10, 14, 8, 36, tzinfo=MSK),
            snapshot=SNAP,
            odometer=1167,
            result=InspectionResult.ADMITTED,
            specialist_user_id=uuid.uuid4(),
        )
        assert technical_row(1, rec, None)["conclusion"] == "пройден"
    pdf = await render_single_record_pdf(kind, rec, _doc(rec.id, kind))
    assert pdf.startswith(b"%PDF")
    assert len(pdf) > 1000


def test_technical_row_with_trailer() -> None:
    """Прицеп - в той же строке журнала, что и ТС: осмотр и подпись общие."""
    trailer = {
        "brand": "Kässbohrer",
        "model": "CS",
        "vehicle_type": "полуприцеп",
        "plate": "ВР286078",
    }
    rec = TechnicalRecord(
        id=uuid.uuid4(),
        status=RecordStatus.SIGNED,
        source=RecordSource.EPL,
        performed_at=datetime(2026, 12, 24, 8, 36, tzinfo=MSK),
        snapshot={**SNAP, "trailers": [trailer]},
        odometer=1167,
        result=InspectionResult.ADMITTED,
        specialist_user_id=uuid.uuid4(),
    )
    row = technical_row(1, rec, None)
    assert row["vehicle_name"] == "Грузовой ГАЗон 2824ЕИ\nполуприцеп Kässbohrer CS"
    assert row["plate"] == "О224ЕК790\nВР286078"
    rec.snapshot = SNAP
    assert technical_row(1, rec, None)["plate"] == "О224ЕК790"


def test_medical_header_matches_protocol_form() -> None:
    """Шапка медосмотров: графы 12–13 объединены, тексты п. 18 полные, без поворота."""
    from app.modules.reports.layouts import (
        ADMISSION_TITLE,
        ALCOHOL_TITLE,
        CONCLUSION_GROUP_TITLE,
        HARMFUL_FACTORS_TITLE,
        MEDICAL_HEADER,
        MEDICAL_WIDTHS,
        RESULTS_GROUP_TITLE,
    )

    assert sum(MEDICAL_WIDTHS) == 100
    assert all(not cell.rotate for cell in MEDICAL_HEADER)
    by_pos = {(c.col, c.row): c for c in MEDICAL_HEADER}
    assert by_pos[(6, 0)].colspan == 5 and by_pos[(6, 0)].text == RESULTS_GROUP_TITLE
    conclusion = by_pos[(11, 0)]
    assert conclusion.colspan == 2 and conclusion.text == CONCLUSION_GROUP_TITLE
    assert by_pos[(11, 1)].text == HARMFUL_FACTORS_TITLE
    assert by_pos[(12, 1)].text == ADMISSION_TITLE
    assert by_pos[(10, 1)].text == ALCOHOL_TITLE
    assert "(mg/L)" in ALCOHOL_TITLE  # латиницей, по просьбе заказчика 02.12.2026


def test_report_title_and_ogrn_layout() -> None:
    """Период — с новой строки; ИНН и ОГРН в одной строке; пустой ОГРН заказчика — тире."""
    from app.core.config import Settings
    from app.modules.reports.layouts import build_spec
    from app.modules.reports.service import MEDICAL_TITLE, TECHNICAL_TITLE

    settings = Settings()
    medical = build_spec(
        medical=True,
        title=MEDICAL_TITLE,
        rows=[],
        customer={"name": "Тест", "inn": "7707083893", "ogrn": "1027700132195", "address": "x"},
        settings=settings,
        period=("01.11.2026", "30.11.2026"),
    )
    technical = build_spec(
        medical=False,
        title=TECHNICAL_TITLE,
        rows=[],
        customer={"name": "ИП Тест", "inn": "770000000000", "ogrn": None, "address": None},
        settings=settings,
        period=("01.11.2026", "30.11.2026"),
    )
    assert medical.title == f"{MEDICAL_TITLE}\nв период с 01.11.2026 по 30.11.2026"
    assert technical.title == f"{TECHNICAL_TITLE}\nв период с 01.11.2026 по 30.11.2026"
    assert medical.left[1] == [
        ("ИНН:", "7707083893"),
        ("ОГРН (ОГРНИП):", "1027700132195"),
    ]
    assert technical.left[1] == [("ИНН:", "770000000000"), ("ОГРН (ОГРНИП):", "—")]
    assert medical.right[1] == [("ИНН:", "5027236147"), ("ОГРН:", "1165027050077")]
    assert technical.right[1] == medical.right[1]


def test_medical_header_keeps_long_words_intact() -> None:
    """Шапка: «медицинского» целиком, без обрыва «медицинско / го»."""
    from app.modules.reports.layouts import MEDICAL_HEADER, MEDICAL_WIDTHS
    from app.modules.reports.pdf import (
        FONT_BOLD,
        HEAD_PT,
        MARGIN_X,
        PAD,
        PAGE_W,
        _wrap,
        register_fonts,
    )

    register_fonts()
    usable = PAGE_W - 2 * MARGIN_X
    widths = [usable * p / sum(MEDICAL_WIDTHS) for p in MEDICAL_WIDTHS]
    date_w = widths[1] - 2 * PAD
    time_w = widths[2] - 2 * PAD
    date_lines = _wrap(MEDICAL_HEADER[1].text, FONT_BOLD, HEAD_PT, date_w, hyphenate=True)
    time_lines = _wrap(MEDICAL_HEADER[2].text, FONT_BOLD, HEAD_PT, time_w, hyphenate=True)
    assert any("медицинского" in line for line in date_lines)
    assert any("медицинского" in line for line in time_lines)
    assert "го" not in date_lines and "го" not in time_lines


def test_certificate_serial_fits_signature_column() -> None:
    """Серийник сертификата в графе подписи медосмотра помещается в одну строку."""
    from app.modules.reports.layouts import MEDICAL_WIDTHS
    from app.modules.reports.pdf import FONT, MARGIN_X, PAD, PAGE_W, SIG_PT, _wrap, register_fonts

    register_fonts()
    usable = PAGE_W - 2 * MARGIN_X
    inner = usable * MEDICAL_WIDTHS[-1] / sum(MEDICAL_WIDTHS) - 2 * PAD
    serial = "01db4483c6fee797b74e07c9fb01a0674d"
    assert _wrap(serial, FONT, SIG_PT, inner) == [serial]


def test_texts_match_the_specification_verbatim() -> None:
    """Названия документов и реквизиты исполнителя совпадают с ТЗ дословно (стр. 19-21)."""
    from app.core.config import Settings
    from app.domain.masking import MEDICAL_PRIVACY_NOTICE
    from app.modules.reports.service import (
        JOURNAL_TITLES,
        MEDICAL_RECORD_TITLE,
        MEDICAL_TITLE,
        TECHNICAL_RECORD_TITLE,
        TECHNICAL_TITLE,
    )

    assert MEDICAL_TITLE == (
        "Отчёт о проведённом предрейсовом (предсменном), послерейсовом (послесменном) "
        "медицинском осмотре водителей"
    )
    assert TECHNICAL_TITLE == (
        "Отчёт о проведённом предрейсовом (предсменном) контроле технического состояния "
        "транспортных средств"
    )
    assert MEDICAL_RECORD_TITLE == (
        "Электронная запись о предрейсовом (предсменном) или послерейсовом (послесменном) "
        "медицинском осмотре водителя"
    )
    assert TECHNICAL_RECORD_TITLE == (
        "Электронная запись о предрейсовом контроле технического состояния транспортного средства"
    )
    assert list(JOURNAL_TITLES.values()) == [
        "Электронный журнал предрейсовых (предсменных) и послерейсовых (послесменных) "
        "медицинских осмотров водителей",
        "Электронный журнал предрейсового контроля технического состояния транспортных средств",
    ]
    s = Settings()
    assert s.executor_name == "ООО «ПРЕДРЕЙС»" and s.executor_inn == "5027236147"
    assert s.executor_ogrn == "1165027050077"
    assert s.executor_address == (
        "140032, Московская область, г. Люберцы, пгт. Малаховка, ул. Шоссейная, д. 40, "
        "этаж 1, пом.19,20"
    )
    assert s.executor_license == (
        "№ Л041-01162-50/00331687 от 23.05.2019 выдана Министерством здравоохранения "
        "Московской области"
    )
    assert (
        s.executor_phone == "+7 (925) 028-87-55" and s.executor_email == "predreis@predreis.online"
    )
    assert MEDICAL_PRIVACY_NOTICE == (
        "Информация, имеющая отношение к врачебной тайне, скрыта в соответствии со ст. 13 "
        "Федерального закона от 21.11.2011 № 323-ФЗ «Об основах охраны здоровья граждан в "
        "Российской Федерации»."
    )


async def test_signed_record_and_journal_show_medical_data() -> None:
    """Подписанная запись и электронный журнал: показатели видны, плашки 323-ФЗ нет.

    Обычная выгрузка (ЛК клиента) по-прежнему скрывает их - см. тест выше.
    """
    rec = _medical()
    doc = _doc(rec.id, JournalKind.MEDICAL)
    single = _text(await render_single_record_pdf(JournalKind.MEDICAL, rec, doc, redact=False))
    journal = _text(
        await render_registry_pdf(
            kind=JournalKind.MEDICAL,
            customer={"name": "Тест", "inn": "7707083893", "address": "Москва"},
            records=[rec],
            docs={rec.id: doc},
            period_from="01.10.2026",
            period_to="31.10.2026",
            redact=False,
        )
    )
    for text in (single, journal):
        flat = "".join(text.split())  # длинные слова переносятся по ячейке
        for value in ("137/84", "36,6", "жалоб-нет-секрет"):
            assert value in flat, value
        assert "323-ФЗ" not in text
    masked = _text(await render_single_record_pdf(JournalKind.MEDICAL, rec, doc))
    assert "137/84" not in masked and "323-ФЗ" in masked
