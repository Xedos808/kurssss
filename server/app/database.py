"""
Настройка SQLAlchemy: движок подключения, фабрика сессий и базовый класс моделей.
Поддерживает динамическое переподключение при изменении настроек БД.
"""

from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

from ..config import build_database_url, load_settings

engine = create_engine(build_database_url(load_settings()), pool_pre_ping=True)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def reload_engine() -> None:
    """Пересоздает подключение SQLAlchemy после сохранения новых настроек БД."""
    global engine, SessionLocal
    try:
        engine.dispose()
    except Exception:
        pass
    new_url = build_database_url(load_settings())
    engine = create_engine(new_url, pool_pre_ping=True)
    SessionLocal.configure(bind=engine)


def get_db():
    """FastAPI-зависимость (Dependency Injection)."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()