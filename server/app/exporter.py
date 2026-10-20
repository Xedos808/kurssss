"""
Построитель Excel-отчетов (.xlsx).

Pandas формирует таблицу данных, OpenPyXL отвечает за «красивое»
форматирование: заливка и стиль заголовков, автоподбор ширины колонок,
рамки, формат времени, закрепленная шапка и автофильтр.
"""

import io
import urllib.parse
from datetime import date, datetime

import pandas as pd
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .database import SessionLocal
from .models import ActivityLog, Computer

# Колонки итогового отчета (в том же порядке, что в требованиях задания).
HEADERS = [
    "№",
    "Время посещения",
    "Имя ПК",
    "IP-адрес",
    "Браузер",
    "Заголовок страницы",
    "URL / Поисковый запрос",
]

# Параметры поисковых запросов популярных поисковиков.
SEARCH_PARAMS = {
    "yandex": "text",
    "google": "q",
    "bing": "q",
    "duckduckgo": "q",
    "mail": "q",
    "search": "q",
}


def extract_search_query(url: str):
    """
    Пытается «вытащить» поисковый запрос из URL поисковой системы.

    Если URL не является поисковой выдачей — возвращает None.
    Например: https://yandex.ru/search/?text=физика -> "физика"
    """
    parsed = urllib.parse.urlparse(url)
    host = parsed.netloc.lower()
    for domain, param in SEARCH_PARAMS.items():
        if domain in host:
            query = urllib.parse.parse_qs(parsed.query).get(param)
            if query and query[0].strip():
                return query[0].strip()
    return None


def format_url_or_query(url: str) -> str:
    """
    Возвращает либо исходный URL, либо поисковый запрос,
    если страница является выдачей поисковой системы.
    """
    query = extract_search_query(url)
    return f"Поиск: {query}" if query else url


def _fetch_rows(target_date: date) -> list:
    """
    Делает выборку из БД за указанную дату и возвращает список строк,
    готовых к записи в Excel.

    Диапазон даты строится от 00:00:00 до 23:59:59 выбранного дня.
    """
    start = datetime.combine(target_date, datetime.min.time())
    end = datetime.combine(target_date, datetime.max.time())

    db = SessionLocal()
    try:
        records = (
            db.query(ActivityLog, Computer.hostname, Computer.ip_address)
            .join(Computer, Computer.id == ActivityLog.computer_id)
            .filter(ActivityLog.visited_at >= start, ActivityLog.visited_at <= end)
            .order_by(ActivityLog.visited_at.asc())
            .all()
        )
    finally:
        db.close()

    rows = []
    for number, (log, hostname, ip) in enumerate(records, start=1):
        rows.append(
            [
                number,                     # №
                log.visited_at,             # Время посещения
                hostname,                   # Имя ПК
                ip or "—",                  # IP-адрес
                log.browser_name,           # Браузер
                log.title or "—",           # Заголовок страницы
                format_url_or_query(log.url),  # URL / Поисковый запрос
            ]
        )
    return rows


def build_excel_report(target_date: date) -> bytes:
    """
    Собирает .xlsx-файл суточного отчета и возвращает его содержимое
    в виде байтов (для потоковой передачи клиенту).
    """
    rows = _fetch_rows(target_date)
    df = pd.DataFrame(rows, columns=HEADERS)

    output = io.BytesIO()
    sheet_name = f"Отчет {target_date.isoformat()}"
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name=sheet_name)
        _style_worksheet(writer.sheets[sheet_name], df)
    return output.getvalue()


def _style_worksheet(ws, df: pd.DataFrame) -> None:
    """Применяет к листу Excel форматирование: шапку, ширину, рамки, фильтр."""

    # --- Оформление строки заголовков ---
    header_font = Font(bold=True, color="FFFFFF", size=11)
    header_fill = PatternFill("solid", fgColor="2F5496")
    thin = Side(style="thin", color="BFBFBF")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    center = Alignment(horizontal="center", vertical="center")
    left_wrap = Alignment(horizontal="left", vertical="top", wrap_text=True)

    for col_idx in range(1, len(HEADERS) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = center
        cell.border = border

    # --- Автоподбор ширины колонок по максимальной длине содержимого ---
    for col_idx, header in enumerate(HEADERS, start=1):
        max_len = len(str(header))
        for row in df.itertuples(index=False):
            max_len = max(max_len, len(str(row[col_idx - 1])))
        # Ограничиваем ширину, чтобы очень длинные URL не раздували таблицу.
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max_len + 2, 60)

    # --- Рамки для всех ячеек, формат времени и перенос длинного текста ---
    for row in ws.iter_rows(min_row=2, max_col=len(HEADERS)):
        for cell in row:
            cell.border = border
            if cell.column == 1:
                cell.alignment = center            # №
            elif cell.column == 2:
                cell.number_format = "DD.MM.YYYY HH:MM"  # время в понятном виде
                cell.alignment = center
            elif cell.column in (6, 7):
                cell.alignment = left_wrap         # заголовок / URL с переносом
            else:
                cell.alignment = center

    # Закрепляем шапку при прокрутке и включаем автофильтр.
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions