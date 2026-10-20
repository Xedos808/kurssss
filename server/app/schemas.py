"""
Pydantic-схемы: описывают структуру JSON-пакета, который присылает
клиентский агент, и автоматически валидируют входящие данные.
Если поле не проходит валидацию — FastAPI вернет ошибку 422.
"""

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field


class LogItem(BaseModel):
    """Одна запись журнала активности, приходящая от агента."""

    browser_name: str = Field(..., max_length=64)  # Google Chrome / Edge / Яндекс.Браузер
    url: str = Field(..., min_length=1)            # адрес страницы
    title: Optional[str] = None                    # заголовок страницы (может отсутствовать)
    visited_at: datetime                           # время посещения


class TelemetryPayload(BaseModel):
    """
    Пакет телеметрии от одного компьютера:
    информация о самом ПК + список записей журнала.
    """

    hostname: str = Field(..., max_length=255)     # имя ПК (socket.gethostname())
    ip_address: Optional[str] = Field(None, max_length=45)
    logs: List[LogItem] = Field(default_factory=list)


class TelemetryResponse(BaseModel):
    """Ответ сервера агенту после приема пакета."""

    status: str
    received: int