"""
Основной модуль FastAPI-сервера.

Эндпоинты:
    POST /api/v1/telemetry     — прием логов от клиентских агентов;
    GET  /api/v1/logs          — выборка логов для веб-панели (JSON);
    GET  /api/v1/computers     — список известных компьютеров;
    GET  /api/v1/export/excel  — скачивание суточного Excel-отчета;
    GET  /                     — веб-панель преподавателя.

Запуск из корня проекта:
    uvicorn server.app.main:app --host 0.0.0.0 --port 8000
"""

import io
import sys
from datetime import date, datetime
from pathlib import Path

from fastapi import Depends, FastAPI, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from . import models, schemas
from .database import Base, engine, get_db
from .exporter import build_excel_report, format_url_or_query

# Создаем таблицы, если их еще нет.
# Для курсового проекта этого достаточно; в «боевых» проектах
# применяются миграции (Alembic).
Base.metadata.create_all(bind=engine)

def _resource_path(name: str) -> Path:
    """
    Путь к ресурсам приложения (templates, static).

    Работает и в режиме исходников, и внутри собранного EXE.
    PyInstaller распаковывает данные (--add-data) в sys._MEIPASS,
    сохраняя структуру пакета: ...\_MEIPASS\server\app\templates и static.
    """
    if getattr(sys, "frozen", False):
        base = Path(sys._MEIPASS) / "server" / "app"
    else:
        base = Path(__file__).resolve().parent
    return base / name


# Шаблоны и статика: пути, устойчивые к запуску из EXE.
templates = Jinja2Templates(directory=str(_resource_path("templates")))

app = FastAPI(title="Мониторинг веб-активности", version="1.0.0")
app.mount("/static", StaticFiles(directory=str(_resource_path("static"))), name="static")


# ---------------------------------------------------------------------------
# Обработка ошибок
# ---------------------------------------------------------------------------

@app.exception_handler(OperationalError)
async def db_unavailable_handler(request: Request, exc: OperationalError):
    """Если PostgreSQL недоступен — возвращаем понятный ответ с кодом 503."""
    return JSONResponse(
        status_code=503,
        content={
            "detail": "База данных недоступна. Проверьте подключение к PostgreSQL."
        },
    )


# ---------------------------------------------------------------------------
# Прием телеметрии от клиентских агентов
# ---------------------------------------------------------------------------

@app.post("/api/v1/telemetry", response_model=schemas.TelemetryResponse)
def receive_telemetry(payload: schemas.TelemetryPayload, db: Session = Depends(get_db)):
    """
    Принимает пакет логов от агента.

    Компьютер ищется по hostname:
      - не найден  -> создается новая запись в computers;
      - найден     -> обновляются ip_address и last_seen.

    Новые записи добавляются в activity_logs. Вставка использует
    ON CONFLICT DO NOTHING, поэтому дубликаты (компьютер + время + URL)
    автоматически игнорируются базой данных.
    """
    now = datetime.utcnow()
    computer = (
        db.query(models.Computer)
        .filter(models.Computer.hostname == payload.hostname)
        .first()
    )

    if computer is None:
        # Первое появление компьютера в системе.
        computer = models.Computer(
            hostname=payload.hostname,
            ip_address=payload.ip_address,
            first_seen=now,
            last_seen=now,
        )
        db.add(computer)
        db.flush()  # flush, чтобы получить id нового компьютера
    else:
        computer.ip_address = payload.ip_address
        computer.last_seen = now

    if payload.logs:
        values = [
            {
                "computer_id": computer.id,
                "browser_name": item.browser_name,
                "url": item.url,
                "title": item.title,
                "visited_at": item.visited_at,
            }
            for item in payload.logs
        ]
        stmt = pg_insert(models.ActivityLog).values(values)
        stmt = stmt.on_conflict_do_nothing(
            index_elements=["computer_id", "visited_at", "url"]
        )
        db.execute(stmt)

    db.commit()
    return {"status": "ok", "received": len(payload.logs)}


# ---------------------------------------------------------------------------
# Данные для веб-панели преподавателя
# ---------------------------------------------------------------------------

@app.get("/api/v1/logs")
def get_logs(
    target_date: date = Query(default=date.today(), alias="date"),
    hostname: str | None = Query(default=None, max_length=255),
    limit: int = Query(default=1000, ge=1, le=5000),
    db: Session = Depends(get_db),
):
    """
    Выборка логов для веб-панели.
    Фильтры: дата (обязательный) и имя ПК (опциональный).
    """
    start = datetime.combine(target_date, datetime.min.time())
    end = datetime.combine(target_date, datetime.max.time())

    query = (
        db.query(models.ActivityLog, models.Computer.hostname, models.Computer.ip_address)
        .join(models.Computer, models.Computer.id == models.ActivityLog.computer_id)
        .filter(
            models.ActivityLog.visited_at >= start,
            models.ActivityLog.visited_at <= end,
        )
    )
    if hostname:
        query = query.filter(models.Computer.hostname == hostname)

    records = (
        query.order_by(models.ActivityLog.visited_at.desc()).limit(limit).all()
    )

    return [
        {
            "id": log.id,
            "visited_at": log.visited_at,
            "hostname": host,
            "ip_address": ip,
            "browser_name": log.browser_name,
            "title": log.title,
            "url": log.url,
            "display_url": format_url_or_query(log.url),
        }
        for log, host, ip in records
    ]


@app.get("/api/v1/computers")
def get_computers(db: Session = Depends(get_db)):
    """Список всех известных системе компьютеров (для фильтра в панели)."""
    records = db.query(models.Computer).order_by(models.Computer.hostname).all()
    return [
        {
            "id": c.id,
            "hostname": c.hostname,
            "ip_address": c.ip_address,
            "last_seen": c.last_seen,
        }
        for c in records
    ]


# ---------------------------------------------------------------------------
# Экспорт в Excel
# ---------------------------------------------------------------------------

@app.get("/api/v1/export/excel")
def export_excel(target_date: date = Query(default=date.today(), alias="date")):
    """
    Формирует суточный Excel-отчет и отдает его потоком байтов.

    Заголовок Content-Disposition заставляет браузер скачать файл
    с именем вида web_report_2026-10-03.xlsx.
    """
    data = build_excel_report(target_date)
    filename = f"web_report_{target_date.isoformat()}.xlsx"
    return StreamingResponse(
        io.BytesIO(data),
        media_type=(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        ),
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ---------------------------------------------------------------------------
# Веб-панель преподавателя
# ---------------------------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    """Отдает HTML-страницу панели преподавателя."""
    return templates.TemplateResponse(request=request, name="index.html")


if __name__ == "__main__":
    # Удобный способ запуска: python -m server.app.main
    import uvicorn

    from ..config import SERVER_HOST, SERVER_PORT

    uvicorn.run(
        "server.app.main:app",
        host=SERVER_HOST,
        port=SERVER_PORT,
        reload=True,
    )