"""
Настройка SQLAlchemy: движок подключения, фабрика сессий и базовый класс моделей.

Единая точка инициализации базы данных — все остальные модули
импортируют отсюда `engine`, `SessionLocal` и `Base`.
"""

from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

from ..config import DATABASE_URL

# Движок SQLAlchemy.
# pool_pre_ping=True перед выдачей соединения из пула проверяет, «живо» ли оно, —
# это спасает от ошибок после перезапуска PostgreSQL.
engine = create_engine(DATABASE_URL, pool_pre_ping=True)

# Фабрика сессий. Каждый HTTP-запрос получает собственную сессию.
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

# Базовый класс, от которого наследуются все ORM-модели таблиц.
Base = declarative_base()


def get_db():
    """
    FastAPI-зависимость (Dependency Injection).

    Открывает сессию на время обработки запроса и гарантированно
    закрывает её после завершения (даже при ошибке).
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()