"""
Клиентский агент мониторинга веб-активности.
"""

import argparse
import json
import os
import socket
import sys
import time
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import requests  # noqa: E402
import config  # noqa: E402
from parsers import datetime_to_chromium_time, read_chromium_history  # noqa: E402


def log(message: str) -> None:
    line = f"[{datetime.now():%d.%m.%Y %H:%M:%S}] {message}"
    try:
        print(line)
    except Exception:
        pass
    try:
        with open(config.LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def get_local_ip() -> str:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


def load_state() -> dict:
    try:
        with open(config.STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {"last_read": None, "pending": []}


def save_state(state: dict) -> None:
    try:
        with open(config.STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
    except OSError as exc:
        log(f"[ошибка] не удалось сохранить состояние: {exc}")


# Список папок, которые не содержат пользовательских профилей
SKIP_DIRS = {
    "system profile", "guest profile", "crashpad", "shadercache",
    "grshadercache", "swreporter", "snapshots"
}


def find_history_files(user_data_dir: str) -> list:
    """Ищет файл History во всех профилях (Default, Profile 1, Profile 6 и т.д.)."""
    if not user_data_dir or not os.path.isdir(user_data_dir):
        return []

    found = []
    direct_history = os.path.join(user_data_dir, config.HISTORY_DB)
    if os.path.isfile(direct_history):
        found.append(direct_history)

    try:
        for entry in os.scandir(user_data_dir):
            if not entry.is_dir():
                continue
            if entry.name.lower() in SKIP_DIRS:
                continue
            candidate = os.path.join(entry.path, config.HISTORY_DB)
            if os.path.isfile(candidate):
                found.append(candidate)
    except OSError:
        pass

    return found


def collect_new_logs(last_read_ts) -> tuple:
    now_ts = datetime_to_chromium_time(datetime.now())
    if last_read_ts is None:
        since_ts = datetime_to_chromium_time(datetime.now() - timedelta(hours=24))
    else:
        since_ts = last_read_ts

    browser_roots = getattr(config, "BROWSER_USER_DATA", config.BROWSER_PROFILES)
    logs = []

    for browser_name, user_data_dir in browser_roots.items():
        history_files = find_history_files(user_data_dir)
        for history_path in history_files:
            try:
                entries = read_chromium_history(history_path, since_ts)
            except Exception:
                entries = []
            for entry in entries:
                entry["browser_name"] = browser_name
                logs.append(entry)

    logs.sort(key=lambda item: item["visited_at"])
    return logs, now_ts


def dedupe(logs: list) -> list:
    seen = set()
    unique = []
    for item in logs:
        url = str(item.get("url", ""))[:500]
        if not url:
            continue
        item["url"] = url
        if item.get("title"):
            item["title"] = str(item["title"])[:250]

        key = (item["browser_name"], item["url"], item["visited_at"])
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique


def send_batch(payload: dict) -> bool:
    try:
        resp = requests.post(
            f"{config.SERVER_URL}/api/v1/telemetry",
            json=payload,
            timeout=config.REQUEST_TIMEOUT,
        )
        return resp.status_code == 200
    except requests.RequestException:
        return False


def run_once(state: dict) -> None:
    hostname = socket.gethostname()
    ip_address = get_local_ip()

    new_logs, new_last_read = collect_new_logs(state.get("last_read"))

    # Очищаем старую очередь pending на случай если там были длинные ссылки
    raw_pending = state.get("pending", []) + new_logs
    pending = dedupe(raw_pending)

    if len(pending) > config.MAX_PENDING:
        pending = pending[-config.MAX_PENDING:]

    if not pending:
        state["last_read"] = new_last_read
        log("новых записей нет, отправка пропущена")
        return

    payload = {
        "hostname": hostname,
        "ip_address": ip_address,
        "logs": pending,
    }
    log(f"отправка {len(pending)} записей...")

    if send_batch(payload):
        state["pending"] = []
        state["last_read"] = new_last_read
        log("сервер подтвердил прием")
    else:
        state["pending"] = pending
        log("сервер недоступен, логи сохранены в очереди")


def install_autostart() -> None:
    try:
        import winreg
    except ImportError:
        return
    exe = os.path.abspath(sys.argv[0])
    try:
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0,
            winreg.KEY_SET_VALUE,
        )
        winreg.SetValueEx(key, "WebMonitorAgent", 0, winreg.REG_SZ, f'"{exe}"')
        winreg.CloseKey(key)
        log(f"агент добавлен в автозагрузку: {exe}")
    except OSError as exc:
        log(f"[ошибка] не удалось изменить реестр: {exc}")


def remove_autostart() -> None:
    try:
        import winreg
    except ImportError:
        return
    try:
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0,
            winreg.KEY_SET_VALUE,
        )
        winreg.DeleteValue(key, "WebMonitorAgent")
        winreg.CloseKey(key)
        log("агент удален из автозагрузки")
    except FileNotFoundError:
        pass
    except OSError as exc:
        log(f"[ошибка] не удалось изменить реестр: {exc}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Агент мониторинга веб-активности")
    parser.add_argument("--install", action="store_true")
    parser.add_argument("--remove", action="store_true")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--interval", type=int, default=None)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.interval:
        config.SEND_INTERVAL = max(5, args.interval)
    if args.install:
        install_autostart()
        return
    if args.remove:
        remove_autostart()
        return

    log("=" * 50)
    log(f"Агент мониторинга (PID {os.getpid()})")
    log(f"Сервер: {config.SERVER_URL}")
    while True:
        try:
            state = load_state()
            run_once(state)
            save_state(state)
        except Exception as exc:
            log(f"[ошибка] {exc}")
        if args.once:
            break
        time.sleep(config.SEND_INTERVAL)


if __name__ == "__main__":
    main()