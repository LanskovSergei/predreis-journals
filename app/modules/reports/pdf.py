"""Быстрая постраничная отрисовка реестров в PDF (ReportLab, канвас без Platypus).

Раскладка считается заранее (высоты строк, разбиение на страницы), затем страницы рисуются потоком.
Это на порядок быстрее и экономнее по памяти, чем HTML→PDF: память почти не растёт с объёмом.
Шрифт DejaVu лежит в репозитории (`app/assets/fonts`), системных шрифтов и библиотек не требуется.
"""

from __future__ import annotations

import asyncio
import io
from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.units import mm
from reportlab.lib.utils import simpleSplit
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

FONTS_DIR = Path(__file__).resolve().parents[2] / "assets" / "fonts"
FONT, FONT_BOLD = "DejaVuSans", "DejaVuSans-Bold"
PAGE_W, PAGE_H = landscape(A4)
MARGIN_X, MARGIN_TOP, MARGIN_BOTTOM = 10 * mm, 12 * mm, 16 * mm
BODY_PT, HEAD_PT, TITLE_PT, PARTY_PT = 7.5, 5.2, 10.0, 8.0
# Серийник ЭЦП в графе подписи медосмотра — чуть мельче, чтобы держался в одну строку.
SIG_PT = 6.5
PAD = 2.0
_PARTY_GAP = 10.0
_VOWELS = frozenset("аеёиоуыэюяАЕЁИОУЫЭЮЯ")
GREY = colors.HexColor("#f0f0f0")
BLUE = colors.HexColor("#1f4e9c")
BLUE_FILL = colors.HexColor("#eaf1fb")


@lru_cache
def register_fonts() -> None:
    """Регистрирует встроенные шрифты один раз."""
    pdfmetrics.registerFont(TTFont(FONT, str(FONTS_DIR / "DejaVuSans.ttf")))
    pdfmetrics.registerFont(TTFont(FONT_BOLD, str(FONTS_DIR / "DejaVuSans-Bold.ttf")))


@dataclass(frozen=True, slots=True)
class HeaderCell:
    """Ячейка шапки таблицы: позиция в сетке и объединения."""

    text: str
    col: int
    row: int
    colspan: int = 1
    rowspan: int = 1
    rotate: bool = False


@dataclass(slots=True)
class RegistrySpec:
    """Документ: реквизиты сторон, шапка и строки таблицы, примечание и плашка подписи."""

    title: str
    # Строки реквизитов: в одной строке может быть несколько полей (ИНН и ОГРН рядом).
    left: list[list[tuple[str, str]]]
    right: list[list[tuple[str, str]]]
    header: list[HeaderCell]
    widths_pct: list[float]
    aligns: list[str]  # "c" — по центру, "l" — по левому краю
    rows: Sequence[Sequence[str]]
    notice: str | None = None
    stamp: list[str] | None = None
    header_rows: int = 2
    extra: dict[str, str] = field(default_factory=dict)


def _hyphen_points(word: str) -> list[int]:
    """Индексы, после которых можно перенести русское слово по слогам (не по буквам)."""
    n = len(word)
    points: list[int] = []
    for i in range(2, n - 1):
        a, b = word[i - 1], word[i]
        if a.isalpha() and b.isalpha() and (a in _VOWELS) != (b in _VOWELS):
            points.append(i)
    return points


def _fit(line: str, font: str, size: float, width: float, *, hyphenate: bool = False) -> list[str]:
    """Переносит слишком длинное слово: в шапке — по слогам, иначе по символам."""
    if stringWidth(line, font, size) <= width:
        return [line]
    if hyphenate:
        for i in reversed(_hyphen_points(line)):
            first = line[:i] + "-"
            if stringWidth(first, font, size) <= width:
                return [first, *_fit(line[i:], font, size, width, hyphenate=True)]
    out: list[str] = []
    current = ""
    for ch in line:
        if current and stringWidth(current + ch, font, size) > width:
            out.append(current)
            current = ch
        else:
            current += ch
    if current:
        out.append(current)
    return out or [""]


def _wrap(
    text: str, font: str, size: float, width: float, *, hyphenate: bool = False
) -> list[str]:
    """Переносит текст по словам в заданную ширину; явные переводы строк сохраняются."""
    lines: list[str] = []
    for part in text.split("\n"):
        if stringWidth(part, font, size) <= width:
            lines.append(part)
            continue
        for chunk in simpleSplit(part, font, size, width) or [""]:
            lines.extend(_fit(chunk, font, size, width, hyphenate=hyphenate))
    return lines


def _lines_height(count: int, size: float) -> float:
    """Высота блока из count строк."""
    return count * size * 1.22


def _party_value_lines(label: str, value: str, width: float) -> list[str]:
    """Перенос значения поля реквизитов с учётом ширины жирной подписи."""
    offset = stringWidth(label + " ", FONT_BOLD, PARTY_PT)
    return _wrap(value, FONT, PARTY_PT, max(width - offset, 8))


def _distribute_party_row(
    row: list[tuple[str, str]], width: float
) -> list[tuple[str, str, float]]:
    """Делит ширину колонки между полями одной строки (ИНН занимает своё место, ОГРН — остаток)."""
    if not row:
        return []
    if len(row) == 1:
        return [(row[0][0], row[0][1], width)]
    gaps = _PARTY_GAP * (len(row) - 1)
    used = 0.0
    out: list[tuple[str, str, float]] = []
    for i, (label, value) in enumerate(row):
        if i == len(row) - 1:
            out.append((label, value, max(width - used, 8)))
            continue
        natural = stringWidth(label + " ", FONT_BOLD, PARTY_PT) + stringWidth(
            value, FONT, PARTY_PT
        )
        field_w = min(natural, max(width - gaps - used - 40, 8))
        out.append((label, value, field_w))
        used += field_w + _PARTY_GAP
    return out


def _party_height(rows: list[list[tuple[str, str]]], width: float) -> float:
    """Высота блока реквизитов одной стороны."""
    height = 0.0
    for row in rows:
        nlines = 1
        for label, value, field_w in _distribute_party_row(row, width):
            nlines = max(nlines, len(_party_value_lines(label, value, field_w)))
        height += _lines_height(nlines, PARTY_PT)
    return height


@dataclass(slots=True)
class _Layout:
    """Результат раскладки: размеры колонок и шапки, высоты строк, разбиение на страницы."""

    xs: list[float]
    head_heights: list[float]
    row_heights: list[float]
    cell_lines: list[list[list[str]]]
    col_pts: list[float]
    pages: list[tuple[int, int]]
    first_top: float
    tail_page: bool
    total_pages: int


def _layout(spec: RegistrySpec) -> _Layout:
    """Считает раскладку документа."""
    usable = PAGE_W - 2 * MARGIN_X
    widths = [usable * p / sum(spec.widths_pct) for p in spec.widths_pct]
    xs = [MARGIN_X]
    for w in widths:
        xs.append(xs[-1] + w)

    # шапка: высоты строк с учётом объединений
    head = [0.0] * spec.header_rows
    spanned: list[tuple[HeaderCell, float]] = []
    for cell in spec.header:
        width = sum(widths[cell.col : cell.col + cell.colspan]) - 2 * PAD
        if cell.rotate:
            need = stringWidth(cell.text, FONT_BOLD, HEAD_PT) + 4 * PAD
        else:
            need = (
                _lines_height(
                    len(_wrap(cell.text, FONT_BOLD, HEAD_PT, width, hyphenate=True)), HEAD_PT
                )
                + 2 * PAD
            )
        if cell.rowspan == 1:
            head[cell.row] = max(head[cell.row], need)
        else:
            spanned.append((cell, need))
    for cell, need in spanned:
        total = sum(head[cell.row : cell.row + cell.rowspan])
        if total < need:
            head[cell.row + cell.rowspan - 1] += need - total
    head_h = sum(head)

    # строки: переносы и высоты; в мед. журнале графа подписи чуть мельче (серийник в одну строку)
    sig_col = len(spec.widths_pct) - 1 if spec.header_rows == 2 else -1
    col_pts = [SIG_PT if i == sig_col else BODY_PT for i in range(len(spec.widths_pct))]
    cell_lines: list[list[list[str]]] = []
    heights: list[float] = []
    for row in spec.rows:
        lines = [_wrap(str(v), FONT, col_pts[i], widths[i] - 2 * PAD) for i, v in enumerate(row)]
        cell_lines.append(lines)
        heights.append(
            max(_lines_height(len(lines[i]), col_pts[i]) for i in range(len(lines))) + 2 * PAD
        )

    # верх первой страницы: реквизиты сторон и заголовок
    half = (usable - 12) / 2
    parties_h = max(_party_height(spec.left, half), _party_height(spec.right, half))
    title_lines = _wrap(spec.title, FONT_BOLD, TITLE_PT, usable)
    first_top = parties_h + 10 + _lines_height(len(title_lines), TITLE_PT) + 10

    # страницы
    bottom = PAGE_H - MARGIN_TOP - MARGIN_BOTTOM
    pages: list[tuple[int, int]] = []
    start, used, cap = 0, 0.0, bottom - first_top - head_h
    for i, h in enumerate(heights):
        if used + h > cap and i > start:
            pages.append((start, i))
            start, used, cap = i, 0.0, bottom - head_h
        used += h
    pages.append((start, len(heights)))
    left_on_last = cap - used

    # примечание и плашка подписи после таблицы
    tail_h = 0.0
    if spec.notice:
        tail_h += _lines_height(len(_wrap(spec.notice, FONT, 7, usable)), 7) + 8
    if spec.stamp:
        tail_h += _lines_height(len(spec.stamp), 8) + 2 * PAD * 3 + 14
    tail_page = tail_h > left_on_last
    return _Layout(
        xs,
        head,
        heights,
        cell_lines,
        col_pts,
        pages,
        first_top,
        tail_page,
        len(pages) + (1 if tail_page else 0),
    )


def _draw_parties(c: Canvas, spec: RegistrySpec, y: float) -> float:
    """Рисует реквизиты заказчика и исполнителя; возвращает координату низа блока."""
    usable = PAGE_W - 2 * MARGIN_X
    half = (usable - 12) / 2
    bottoms = []
    for rows, x in ((spec.left, MARGIN_X), (spec.right, MARGIN_X + half + 12)):
        cursor = y
        for row in rows:
            row_bottom = cursor
            x_cursor = x
            for label, value, field_w in _distribute_party_row(row, half):
                offset = stringWidth(label + " ", FONT_BOLD, PARTY_PT)
                field_y = cursor
                for n, text in enumerate(_party_value_lines(label, value, field_w)):
                    baseline = field_y - PARTY_PT
                    if n == 0:
                        c.setFont(FONT_BOLD, PARTY_PT)
                        c.drawString(x_cursor, baseline, label)
                    c.setFont(FONT, PARTY_PT)
                    c.drawString(x_cursor + offset, baseline, text)
                    field_y -= _lines_height(1, PARTY_PT)
                row_bottom = min(row_bottom, field_y)
                x_cursor += field_w + _PARTY_GAP
            cursor = row_bottom
        bottoms.append(cursor)
    return min(bottoms)


def _draw_title(c: Canvas, spec: RegistrySpec, y: float) -> float:
    """Рисует заголовок по центру."""
    c.setFont(FONT_BOLD, TITLE_PT)
    for line in _wrap(spec.title, FONT_BOLD, TITLE_PT, PAGE_W - 2 * MARGIN_X):
        c.drawCentredString(PAGE_W / 2, y - TITLE_PT, line)
        y -= _lines_height(1, TITLE_PT)
    return y


def _draw_header(c: Canvas, spec: RegistrySpec, lay: _Layout, y: float) -> float:
    """Рисует шапку таблицы; возвращает координату её низа."""
    tops = [y]
    for h in lay.head_heights:
        tops.append(tops[-1] - h)
    c.setLineWidth(0.4)
    for cell in spec.header:
        x0, x1 = lay.xs[cell.col], lay.xs[cell.col + cell.colspan]
        top, bottom = tops[cell.row], tops[cell.row + cell.rowspan]
        c.setFillColor(GREY)
        c.setStrokeColor(colors.black)
        c.rect(x0, bottom, x1 - x0, top - bottom, stroke=1, fill=1)
        c.setFillColor(colors.black)
        c.setFont(FONT_BOLD, HEAD_PT)
        if cell.rotate:
            c.saveState()
            c.translate((x0 + x1) / 2, (top + bottom) / 2)
            c.rotate(90)
            c.drawCentredString(0, -HEAD_PT * 0.35, cell.text)
            c.restoreState()
        else:
            lines = _wrap(cell.text, FONT_BOLD, HEAD_PT, x1 - x0 - 2 * PAD, hyphenate=True)
            block = _lines_height(len(lines), HEAD_PT)
            baseline = (top + bottom) / 2 + block / 2 - HEAD_PT
            for line in lines:
                c.drawCentredString((x0 + x1) / 2, baseline, line)
                baseline -= _lines_height(1, HEAD_PT)
    return tops[-1]


def _draw_rows(
    c: Canvas, spec: RegistrySpec, lay: _Layout, first: int, last: int, y: float
) -> float:
    """Рисует строки таблицы страницы; возвращает координату низа таблицы."""
    xs = lay.xs
    c.setLineWidth(0.4)
    c.setStrokeColor(colors.black)
    for i in range(first, last):
        h = lay.row_heights[i]
        c.grid(xs, [y, y - h])
        for col, lines in enumerate(lay.cell_lines[i]):
            pt = lay.col_pts[col]
            c.setFont(FONT, pt)
            centered = spec.aligns[col] == "c"
            baseline = y - PAD - pt
            for line in lines:
                if centered:
                    c.drawCentredString((xs[col] + xs[col + 1]) / 2, baseline, line)
                else:
                    c.drawString(xs[col] + PAD, baseline, line)
                baseline -= _lines_height(1, pt)
        y -= h
    return y


def _draw_tail(c: Canvas, spec: RegistrySpec, y: float) -> None:
    """Рисует примечание и плашку подписи."""
    usable = PAGE_W - 2 * MARGIN_X
    if spec.notice:
        c.setFont(FONT, 7)
        y -= 6
        for line in _wrap(spec.notice, FONT, 7, usable):
            c.drawString(MARGIN_X, y - 7, line)
            y -= _lines_height(1, 7)
        y -= 2
    if spec.stamp:
        width = usable * 0.6
        height = _lines_height(len(spec.stamp), 8) + 2 * PAD * 3
        top = y - 14
        c.setStrokeColor(BLUE)
        c.setFillColor(BLUE_FILL)
        c.setLineWidth(1)
        c.rect(MARGIN_X, top - height, width, height, stroke=1, fill=1)
        c.setFillColor(BLUE)
        baseline = top - 3 * PAD - 8 + 2
        for n, line in enumerate(spec.stamp):
            c.setFont(FONT_BOLD if n == 0 else FONT, 8)
            c.drawString(MARGIN_X + 4 * PAD, baseline, line)
            baseline -= _lines_height(1, 8)
        c.setFillColor(colors.black)


def render_pdf(spec: RegistrySpec) -> bytes:
    """Формирует PDF документа (синхронно, CPU-bound)."""
    register_fonts()
    lay = _layout(spec)
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=(PAGE_W, PAGE_H), pageCompression=1)
    c.setTitle(spec.title)
    c.setAuthor("ПРЕДРЕЙС")

    def footer(n: int) -> None:
        """Номер страницы «стр. N из M»."""
        c.setFillColor(colors.black)
        c.setFont(FONT, 8)
        c.drawCentredString(PAGE_W / 2, MARGIN_BOTTOM / 2, f"стр. {n} из {lay.total_pages}")

    for n, (first, last) in enumerate(lay.pages, 1):
        y = PAGE_H - MARGIN_TOP
        if n == 1:
            y = _draw_parties(c, spec, y) - 10
            y = _draw_title(c, spec, y) - 10
        y = _draw_header(c, spec, lay, y)
        y = _draw_rows(c, spec, lay, first, last, y)
        if n == len(lay.pages) and not lay.tail_page:
            _draw_tail(c, spec, y)
        footer(n)
        c.showPage()
    if lay.tail_page:
        _draw_tail(c, spec, PAGE_H - MARGIN_TOP)
        footer(lay.total_pages)
        c.showPage()
    c.save()
    return buf.getvalue()


async def render_pdf_async(spec: RegistrySpec) -> bytes:
    """Формирует PDF в отдельном потоке, не блокируя event loop."""
    return await asyncio.to_thread(render_pdf, spec)
