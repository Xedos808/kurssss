"""
Основной модуль FastAPI-сервера.

Эндпоинты:
    GET  /api/v1/health        — проверка состояния сервера и подключения к БД;
    POST /api/v1/telemetry     — прием логов от клиентских агентов;
    GET  /api/v1/logs          — выборка логов с лимитом и поиском (JSON);
    GET  /api/v1/computers     — список известных компьютеров;
    GET  /api/v1/export/excel  — скачивание суточного Excel-отчета;
    GET  /                     — веб-панель преподавателя.
"""

import io
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import or_, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session

from . import models, schemas
from .database import Base, get_db, reload_engine
from .exporter import build_excel_report, format_url_or_query


def ensure_tables() -> bool:
    """Безопасно инициализирует таблицы в БД, не роняя процесс при ошибке пароля/порта."""
    from . import database
    try:
        Base.metadata.create_all(bind=database.engine)
        return True
    except Exception:
        return False


ensure_tables()


def _resource_path(name: str) -> Path:
    if getattr(sys, "frozen", False):
        base = Path(sys._MEIPASS) / "server" / "app"
    else:
        base = Path(__file__).resolve().parent
    return base / name


templates = Jinja2Templates(directory=str(_resource_path("templates")))

app = FastAPI(title="Мониторинг веб-активности", version="1.1.0")
app.mount("/static", StaticFiles(directory=str(_resource_path("static"))), name="static")


# ---------------------------------------------------------------------------
# Обработка ошибок БД
# ---------------------------------------------------------------------------

@app.exception_handler(OperationalError)
async def db_unavailable_handler(request: Request, exc: OperationalError):
    return JSONResponse(
        status_code=503,
        content={
            "detail": "База данных недоступна. Проверьте настройки подключения к PostgreSQL."
        },
    )


@app.get("/api/v1/health")
def health_check():
    """Проверяет доступность сервера и текущее состояние подключения к PostgreSQL."""
    from . import database
    try:
        with database.engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        ensure_tables()
        return {"status": "ok", "db_connected": True}
    except SQLAlchemyError as exc:
        return JSONResponse(
            status_code=503,
            content={"status": "error", "db_connected": False, "detail": str(exc)},
        )


@app.post("/api/v1/reload-db")
def reload_db_endpoint():
    """Перечитывает конфигурацию БД из файла настроек на лету."""
    reload_engine()
    ok = ensure_tables()
    if ok:
        return {"status": "ok", "db_connected": True}
    return JSONResponse(
        status_code=503,
        content={"status": "error", "db_connected": False, "detail": "Не удалось подключиться к БД"},
    )


# ---------------------------------------------------------------------------
# Прием телеметрии от клиентских агентов
# ---------------------------------------------------------------------------

@app.post("/api/v1/telemetry", response_model=schemas.TelemetryResponse)
def receive_telemetry(payload: schemas.TelemetryPayload, db: Session = Depends(get_db)):
    ensure_tables()
    now = datetime.utcnow()
    computer = (
        db.query(models.Computer)
        .filter(models.Computer.hostname == payload.hostname)
        .first()
    )

    if computer is None:
        computer = models.Computer(
            hostname=payload.hostname,
            ip_address=payload.ip_address,
            first_seen=now,
            last_seen=now,
        )
        db.add(computer)
        db.flush()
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
# Данные для веб-панели и десктоп-окна преподавателя
# ---------------------------------------------------------------------------

@app.get("/api/v1/logs")
def get_logs(
    target_date: date = Query(default=date.today(), alias="date"),
    hostname: Optional[str] = Query(default=None, max_length=255),
    search: Optional[str] = Query(default=None, max_length=255),
    limit: int = Query(default=500, ge=1, le=5000),
    db: Session = Depends(get_db),
):
    """
    Выборка логов с фильтрацией по дате, имени ПК, поисковой строке и строгим лимитом.
    """
    ensure_tables()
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

    if search and search.strip():
        pattern = f"%{search.strip()}%"
        query = query.filter(
            or_(
                models.ActivityLog.url.ilike(pattern),
                models.ActivityLog.title.ilike(pattern),
                models.ActivityLog.browser_name.ilike(pattern),
            )
        )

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
    ensure_tables()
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
    ensure_tables()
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
    return templates.TemplateResponse(request=request, name="index.html")


if __name__ == "__main__":
    import uvicorn
    from ..config import load_settings

    cfg = load_settings()
    uvicorn.run(
        "server.app.main:app",
        host=str(cfg.get("server_host", "0.0.0.0")),
        port=int(cfg.get("server_port", 8000)),
        reload=True,
    )