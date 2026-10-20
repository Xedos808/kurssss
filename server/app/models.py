"""
Модели таблиц PostgreSQL (SQLAlchemy ORM).

Таблицы:
    computers      — компьютеры в классе, с которых приходят данные;
    activity_logs  — журнал активности: посещенные сайты и поисковые запросы.
"""

from datetime import datetime

from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from .database import Base


class Computer(Base):
    """Компьютер в классе. Создается автоматически при первом обращении агента."""

    __tablename__ = "computers"

    id = Column(Integer, primary_key=True, index=True)
    hostname = Column(String(255), unique=True, nullable=False, index=True)  # имя ПК в сети
    ip_address = Column(String(45), nullable=True)  # последний известный IP-адрес
    first_seen = Column(DateTime, default=datetime.utcnow, nullable=False)  # первое появление
    last_seen = Column(DateTime, default=datetime.utcnow, nullable=False)   # последняя активность

    # Связь с журналом: при удалении компьютера удаляются и его логи.
    logs = relationship(
        "ActivityLog",
        back_populates="computer",
        cascade="all, delete-orphan",
    )


class ActivityLog(Base):
    """Одна запись о посещении сайта (или поисковом запросе) учащимся."""

    __tablename__ = "activity_logs"

    # Составной уникальный ключ защищает от дубликатов:
    # одна и та же запись (компьютер + время + URL) не может быть вставлена дважды,
    # даже если агент отправит её повторно.
    __table_args__ = (
        UniqueConstraint(
            "computer_id",
            "visited_at",
            "url",
            name="uq_computer_visit",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    computer_id = Column(
        Integer,
        ForeignKey("computers.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    browser_name = Column(String(64), nullable=False, default="Unknown")  # название браузера
    url = Column(Text, nullable=False)         # адрес посещенной страницы
    title = Column(Text, nullable=True)        # заголовок страницы
    visited_at = Column(DateTime, nullable=False, index=True)  # время посещения
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)  # время записи в БД

    computer = relationship("Computer", back_populates="logs")