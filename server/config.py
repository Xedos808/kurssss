"""
Конфигурация серверной части системы мониторинга веб-активности.
"""

from __future__ import annotations

import json
import os
import urllib.parse

# Путь к файлу сохранения настроек БД
CONFIG_FILE = os.path.join(
    os.environ.get("APPDATA", os.path.expanduser("~")),
    "web_monitor_db.json",
)

DEFAULT_SETTINGS = {
    "db_host": "localhost",
    "db_port": 5432,
    "db_user": "postgres",
    "db_password": "123",
    "db_name": "web_monitor",
    "server_host": "0.0.0.0",
    "server_port": 8000,
}


def load_settings() -> dict:
    settings = DEFAULT_SETTINGS.copy()
    if os.path.isfile(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict):
                settings.update(saved)
        except (OSError, json.JSONDecodeError):
            pass
    return settings


def save_settings(new_settings: dict) -> dict:
    settings = load_settings()
    settings.update(new_settings)
    try:
        os.makedirs(os.path.dirname(CONFIG_FILE), exist_ok=True)
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(settings, f, ensure_ascii=False, indent=2)
    except OSError:
        pass
    return settings


def build_database_url(settings: dict | None = None) -> str:
    if os.environ.get("MONITOR_DATABASE_URL"):
        return os.environ["MONITOR_DATABASE_URL"]

    cfg = settings or load_settings()
    user = urllib.parse.quote_plus(str(cfg.get("db_user", "postgres")))
    password = urllib.parse.quote_plus(str(cfg.get("db_password", "")))
    host = str(cfg.get("db_host", "localhost")).strip() or "localhost"
    port = int(cfg.get("db_port", 5432))
    db_name = str(cfg.get("db_name", "web_monitor")).strip() or "web_monitor"

    return f"postgresql+psycopg2://{user}:{password}@{host}:{port}/{db_name}"


def test_and_ensure_database(settings: dict) -> tuple[bool, str]:
    import psycopg2
    from psycopg2 import sql

    host = str(settings.get("db_host", "localhost")).strip() or "localhost"
    port = int(settings.get("db_port", 5432))
    user = str(settings.get("db_user", "postgres")).strip() or "postgres"
    password = str(settings.get("db_password", ""))
    db_name = str(settings.get("db_name", "web_monitor")).strip() or "web_monitor"

    try:
        conn = psycopg2.connect(
            host=host,
            port=port,
            user=user,
            password=password,
            dbname=db_name,
            connect_timeout=5,
        )
        conn.close()
        return True, f"Успешное подключение к базе данных «{db_name}» ({host}:{port})."
    except psycopg2.OperationalError as exc:
        err_msg = str(exc)
        if f'"{db_name}"' in err_msg or "does not exist" in err_msg or "не существует" in err_msg:
            try:
                sys_conn = psycopg2.connect(
                    host=host,
                    port=port,
                    user=user,
                    password=password,
                    dbname="postgres",
                    connect_timeout=5,
                )
                sys_conn.autocommit = True
                with sys_conn.cursor() as cur:
                    cur.execute(
                        sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db_name))
                    )
                sys_conn.close()
                return True, f"База данных «{db_name}» успешно создана на {host}:{port}!"
            except Exception as create_exc:
                return False, f"База «{db_name}» не найдена, и создать её не удалось:\n{create_exc}"
        return False, f"Ошибка подключения к PostgreSQL ({host}:{port}):\n{err_msg}"
    except Exception as exc:
        return False, f"Ошибка подключения:\n{exc}"


_current = load_settings()

DATABASE_URL = build_database_url(_current)
SERVER_HOST = os.environ.get("MONITOR_SERVER_HOST", str(_current.get("server_host", "0.0.0.0")))
SERVER_PORT = int(os.environ.get("MONITOR_SERVER_PORT", _current.get("server_port", 8000)))