"""
Конфигурация серверной части системы мониторинга веб-активности.

Все настройки можно переопределить через переменные окружения,
чтобы не менять код при развертывании на другом компьютере.
"""

import os

# Строка подключения к PostgreSQL.
# Формат: postgresql+psycopg2://<пользователь>:<пароль>@<хост>:<порт>/<имя_базы>
# Перед первым запуском необходимо создать базу данных, например:
#   CREATE DATABASE web_monitor;
DATABASE_URL = os.environ.get(
    "MONITOR_DATABASE_URL",
    "postgresql+psycopg2://postgres:123@localhost:5432/web_monitor",
)

# Хост и порт, на которых будет работать веб-сервер преподавателя.
# 0.0.0.0 — принимать подключения со всей локальной сети класса.
SERVER_HOST = os.environ.get("MONITOR_SERVER_HOST", "0.0.0.0")
SERVER_PORT = int(os.environ.get("MONITOR_SERVER_PORT", "8000"))